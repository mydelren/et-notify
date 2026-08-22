import json

import httpx
import pytest

import notify
from config import AppSettings
from notify import SendResult, push_event, send_payload
from state import DeviceState, Event


class FakeResp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body
        self.text = text if text is not None else json.dumps(body or {})

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def _is_ok(status, body):
    return status == 200 and isinstance(body, dict) and body.get("code") == 0


def _patch_post(monkeypatch, responses):
    calls = []

    def fake_post(url, json=None, timeout=None):
        calls.append(url)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(httpx, "post", fake_post)
    return calls


def test_success_first_try(monkeypatch):
    calls = _patch_post(monkeypatch, [FakeResp(body={"code": 0})])
    r = send_payload("https://e.example/hook?access_token=SECRET", {}, _is_ok)
    assert r.ok is True and r.status_code == 200
    assert calls == ["https://e.example/hook?access_token=SECRET"]


def test_retry_on_business_fail_then_success(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    calls = _patch_post(monkeypatch, [FakeResp(body={"code": 1}), FakeResp(body={"code": 0})])
    r = send_payload("https://e/x", {}, _is_ok)
    assert r.ok is True and len(calls) == 2


def test_both_fail_returns_last_result(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    calls = _patch_post(monkeypatch, [FakeResp(body={"code": 1}), FakeResp(body={"code": 9})])
    r = send_payload("https://e/x", {}, _is_ok)
    assert r.ok is False and r.json_body == {"code": 9}   # 末次真实结果


def test_transport_error_then_give_up(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    calls = _patch_post(monkeypatch, [httpx.ConnectError("boom"), httpx.ConnectError("boom2")])
    r = send_payload("https://e/x", {}, _is_ok)
    assert r.ok is False and r.status_code is None
    assert "boom2" in r.transport_error


def test_non_json_response_fails(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    # send_payload 返回末次尝试结果(spec §3):两次响应均非 JSON,末次 text 含 gateway2 不含首次的 gateway
    _patch_post(monkeypatch, [FakeResp(text="<html>gateway</html>"), FakeResp(text="<html>gateway2</html>")])
    r = send_payload("https://e/x", {}, _is_ok)
    assert r.ok is False and r.json_body is None
    assert "gateway2" in r.text and ">gateway<" not in r.text


def test_text_redacts_endpoint_url(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    # 两次响应文本都含完整请求 URL(模拟 httpx 异常/响应回显 URL 的泄漏面)
    url = "https://e/hook?access_token=TOPSECRET"
    _patch_post(monkeypatch, [
        FakeResp(body={"code": 19021}, text=f'request to {url} failed: keyword not found'),
        FakeResp(body={"code": 19021}, text=f'request to {url} failed: keyword not found'),
    ])
    r = send_payload(url, {}, _is_ok)
    assert "TOPSECRET" not in r.text and "[redacted]" in r.text


def test_transport_error_redacts_url(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    url = "https://e/hook?access_token=TOPSECRET"
    _patch_post(monkeypatch, [
        httpx.ConnectError(f"request to {url} timed out"),
        httpx.ConnectError(f"request to {url} refused"),
    ])
    r = send_payload(url, {}, _is_ok)
    assert r.ok is False and r.status_code is None
    assert "TOPSECRET" not in r.transport_error and "[redacted]" in r.transport_error


def test_push_event_notified_codes(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    s = AppSettings(feishu_webhook_url="https://f/hook", notify_channel="feishu")
    ev = Event(hostname="demo-host", type="online", detail={})
    devs: dict[str, DeviceState] = {}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: FakeResp(body={"code": 0}))
    notified, text = push_event(s, ev, devs, when="t")
    assert notified == 1
    # 未配置渠道 → 0 且不发
    s2 = AppSettings(feishu_webhook_url="", notify_channel="feishu")
    notified2, _ = push_event(s2, ev, devs, when="t")
    assert notified2 == 0
    # process_restart 不推
    notified3, _ = push_event(s, Event(hostname="demo-host", type="process_restart", detail={}), devs, when="t")
    assert notified3 == 0


def test_push_event_retry_then_success_notified_1(monkeypatch):
    """v3 spec §5 端到端硬要求:首次业务失败、第二次成功 → notified==1 且请求 2 次。"""
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    s = AppSettings(feishu_webhook_url="https://f/hook", notify_channel="feishu")
    ev = Event(hostname="demo-host", type="online", detail={})
    responses = [FakeResp(body={"code": 1}), FakeResp(body={"code": 0})]

    def fake_post(*a, **k):
        return responses.pop(0)

    monkeypatch.setattr(httpx, "post", fake_post)
    notified, text = push_event(s, ev, {}, when="t")
    assert notified == 1 and not responses


def test_push_event_transport_failure_returns_sanitized_error(monkeypatch):
    """M4:网络失败时返回摘要来自 transport_error(脱敏),供 events/API 存档。"""
    monkeypatch.setattr(notify, "RETRY_WAIT", 0)
    url = "https://f/hook?access_token=TOK"
    s = AppSettings(feishu_webhook_url=url, notify_channel="feishu")
    monkeypatch.setattr(httpx, "post",
                        lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError(f"request to {url} refused")))
    notified, text = push_event(s, Event(hostname="h", type="online"), {}, when="t")
    assert notified == 2
    assert "TOK" not in text and "refused" in text


def test_should_push_by_channel_readiness():
    from notify import should_push
    tg_missing = AppSettings(notify_channel="telegram", telegram_bot_token="t", telegram_chat_id="")
    assert not should_push(Event(hostname="h", type="online"), tg_missing, {})
    tg_full = AppSettings(notify_channel="telegram", telegram_bot_token="t", telegram_chat_id="-1")
    assert should_push(Event(hostname="h", type="online"), tg_full, {})
