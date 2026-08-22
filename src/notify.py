"""Multi-channel notify senders (feishu/dingtalk/wecom/telegram) over a shared Message model."""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

import httpx

from config import AppSettings
from state import DeviceState, Event

TZ = ZoneInfo("Asia/Shanghai")
RETRY_WAIT = 5


def shanghai_ts(ts: int | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), TZ)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


# --- 消息内容层:渠道无关的 Message 模型(config Task 2) ---

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _clean(value: str) -> str:
    """Strip control chars/CR/LF and cap length — remote data is untrusted."""
    return _CTRL_RE.sub("", str(value or ""))[:128]


@dataclass(frozen=True)
class Message:
    title: str
    lines: list[str]
    color: str
    glyph: str


_KIND_MAP = {
    "online": ("设备上线", "green", "🟢"),
    "offline": ("设备下线", "red", "🔴"),
}


def build_content(ev: Event, when: str, source: str = "轮询") -> Message:
    d = ev.detail or {}
    if ev.type == "observer_degraded":
        label, color, glyph = "疑似本机与组网失联", "orange", "🟠"
    elif ev.type == "poll_error":
        label, color, glyph = "采集异常", "orange", "🟠"
    else:
        label, color, glyph = _KIND_MAP.get(ev.type, (ev.type, "blue", "🔵"))
    hostname = _clean(ev.hostname)
    title = f"EasyTier | {label}" + (f":{hostname}" if hostname else "")
    lines = [
        f"主机名: {hostname or '-'}",
        f"EasyTier IPv4: {_clean(str(d.get('ipv4') or '')) or '-'}",
        f"peer id: {_clean(str(d.get('peer_id') or '')) or '-'}",
        f"版本: {_clean(str(d.get('version') or '')) or '-'}",
        f"延迟(最后观测): {_clean(str(d.get('lat_ms') or '-'))}",
        f"丢包率(最后观测): {_clean(str(d.get('loss_rate') or '-'))}",
        f"事件时间: {when}",
        f"检测方式: {source}",
    ]
    if ev.type == "offline" and d.get("confirm_rounds") is not None:
        lines.append(f"已连续 {d.get('confirm_rounds')} 轮未检出")
    return Message(title=title, lines=lines, color=color, glyph=glyph)


# --- 渠道渲染层:renderer / is_ok 判定 / 渠道注册表(config Task 3) ---

_MD_CHARS_RE = re.compile(r"[<>\[\]`]")


def _md_neutral(value: str) -> str:
    """Remove chars that enable WeCom/DingTalk mention/link/code syntax."""
    return _MD_CHARS_RE.sub("", value)


def render_feishu(msg: Message) -> dict:
    body = "\n".join([f"{msg.glyph} **{msg.title}**"] + msg.lines)
    return {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": msg.title},
                "template": msg.color,
            },
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": body}}],
        },
    }


def render_dingtalk(msg: Message) -> dict:
    title = _md_neutral(msg.title)
    lines = [_md_neutral(ln) for ln in msg.lines]
    text = "\n\n".join([f"{msg.glyph} **{title}**"] + lines)
    return {"msgtype": "markdown", "markdown": {"title": title, "text": text}}


def render_wecom(msg: Message) -> dict:
    title = _md_neutral(msg.title)
    lines = [_md_neutral(ln) for ln in msg.lines]
    text = "\n".join([f"{msg.glyph} **{title}**"] + lines)
    return {"msgtype": "markdown", "markdown": {"content": text}}


def render_telegram(msg: Message, chat_id: str = "") -> dict:
    esc = lambda s: html.escape(s, quote=True)  # noqa: E731
    text = "\n".join(
        [f"{msg.glyph} <b>{esc(msg.title)}</b>"] + [esc(ln) for ln in msg.lines]
    )
    return {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }


def is_ok_feishu(status_code: int | None, json_body: dict | None) -> bool:
    return status_code == 200 and isinstance(json_body, dict) and json_body.get("code") == 0


def is_ok_errcode(status_code: int | None, json_body: dict | None) -> bool:
    return status_code == 200 and isinstance(json_body, dict) and json_body.get("errcode") == 0


def is_ok_telegram(status_code: int | None, json_body: dict | None) -> bool:
    return status_code == 200 and isinstance(json_body, dict) and json_body.get("ok") is True


class _Renderer(Protocol):
    """单参 renderer 契约(飞书/钉钉/企微)。"""

    def __call__(self, msg: Message) -> dict: ...


@dataclass(frozen=True)
class Channel:
    # 飞书/钉钉/企微为 _Renderer 单参;Telegram 为 (Message, chat_id) 双参,
    # 由 render_payload 统一注入 chat_id —— 外部一律走 render_payload。
    render: Callable[..., dict]
    is_ok: Callable[[int | None, dict | None], bool]
    endpoint: Callable[[AppSettings], str]
    required_keys: tuple[str, ...]

    def render_payload(self, msg: Message, settings: AppSettings) -> dict:
        """统一入口:Telegram 渠道把 chat_id 作为渲染上下文传入。"""
        if self.required_keys == ("telegram_bot_token", "telegram_chat_id"):
            return self.render(msg, (settings.telegram_chat_id or "").strip())
        return self.render(msg)


def _ep_feishu(s: AppSettings) -> str:
    return (s.feishu_webhook_url or "").strip()


def _ep_dingtalk(s: AppSettings) -> str:
    return (s.dingtalk_webhook_url or "").strip()


def _ep_wecom(s: AppSettings) -> str:
    return (s.wecom_webhook_url or "").strip()


def _ep_telegram(s: AppSettings) -> str:
    token = (s.telegram_bot_token or "").strip()
    return f"https://api.telegram.org/bot{token}/sendMessage"


CHANNELS: dict[str, Channel] = {
    "feishu": Channel(render_feishu, is_ok_feishu, _ep_feishu, ("feishu_webhook_url",)),
    "dingtalk": Channel(render_dingtalk, is_ok_errcode, _ep_dingtalk, ("dingtalk_webhook_url",)),
    "wecom": Channel(render_wecom, is_ok_errcode, _ep_wecom, ("wecom_webhook_url",)),
    "telegram": Channel(render_telegram, is_ok_telegram, _ep_telegram,
                        ("telegram_bot_token", "telegram_chat_id")),
}


def channel_ready(settings: AppSettings) -> bool:
    ch = CHANNELS[settings.notify_channel]
    vals = {
        "feishu_webhook_url": settings.feishu_webhook_url,
        "dingtalk_webhook_url": settings.dingtalk_webhook_url,
        "wecom_webhook_url": settings.wecom_webhook_url,
        "telegram_bot_token": settings.telegram_bot_token,
        "telegram_chat_id": settings.telegram_chat_id,
    }
    return all((vals[k] or "").strip() for k in ch.required_keys)


# --- 发送层:统一契约(config Task 4) ---

@dataclass(frozen=True)
class SendResult:
    status_code: int | None
    json_body: dict | None
    text: str
    transport_error: str
    ok: bool


def _sanitize(text: str, endpoint: str) -> str:
    out = (text or "").replace(endpoint, "[redacted]") if endpoint else (text or "")
    return out[:2000]


def send_payload(endpoint: str, payload: dict, is_ok) -> SendResult:
    last: SendResult | None = None
    for attempt in range(2):
        status: int | None = None
        body: dict | None = None
        text = ""
        terr = ""
        try:
            r = httpx.post(endpoint, json=payload, timeout=10.0)
            status = r.status_code
            try:
                body = r.json()
                if not isinstance(body, dict):
                    body = None
            except Exception:
                body = None
            text = _sanitize(r.text[:4000], endpoint)[:2000]
        except httpx.HTTPError as exc:
            terr = _sanitize(str(exc), endpoint)[:2000]
        ok = is_ok(status, body)
        last = SendResult(status, body, text, terr, ok)
        if ok:
            return last
        if attempt == 0:
            time.sleep(RETRY_WAIT)
    assert last is not None
    return last


def should_push(ev: Event, settings: AppSettings, devices: dict[str, DeviceState]) -> bool:
    if not channel_ready(settings):
        return False
    if ev.type == "process_restart":
        return False
    if ev.type == "online" and not settings.notify_on_online:
        return False
    if ev.type == "offline" and not settings.notify_on_offline:
        return False
    muted = set(settings.muted_devices or [])
    if ev.hostname and ev.hostname in muted:
        return False
    if ev.hostname:
        dev = devices.get(ev.hostname)
        if dev is not None and dev.monitored == 0:
            return False
        if dev is None and ev.hostname.startswith("PublicServer_") and not settings.monitor_public_servers:
            return False
    return True


def push_event(settings, ev, devices, when=None) -> tuple[int, str]:
    if not should_push(ev, settings, devices):
        return 0, ""
    ch = CHANNELS[settings.notify_channel]
    msg = build_content(ev, when or shanghai_ts())
    result = send_payload(ch.endpoint(settings), ch.render_payload(msg, settings), ch.is_ok)
    # M4:网络失败时 text 为空,回退 transport_error(已在 send_payload 内脱敏),保住诊断信息
    return (1 if result.ok else 2), (result.text or result.transport_error)


def test_card(settings: AppSettings) -> dict:
    msg = Message(
        title=f"EasyTier | 测试消息:{settings.notify_channel}",
        lines=[f"渠道: {settings.notify_channel}", f"事件时间: {shanghai_ts()}"],
        color="green", glyph="🟢",
    )
    return CHANNELS[settings.notify_channel].render_payload(msg, settings)
