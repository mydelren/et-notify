import pytest
from fastapi.testclient import TestClient

import api as api_mod
from api import create_app
from config import apply_patch, ensure_defaults
from db import connect


class RT:
    def __init__(self, conn):
        self.conn = conn
        self.last_poll_at = 0
        self.last_poll_ok = False
        self.wake = None


@pytest.fixture()
def client(tmp_path, monkeypatch):
    conn = connect(tmp_path / "t.db")
    ensure_defaults(conn)
    app = create_app(RT(conn))
    yield TestClient(app), conn


def test_test_notify_unconfigured_400(client):
    tc, conn = client
    r = tc.post("/api/test-notify")
    assert r.status_code == 400
    assert "feishu" in r.json()["detail"]


def test_test_notify_telegram_missing_chat_id(client):
    tc, conn = client
    apply_patch(conn, {"notify_channel": "telegram", "telegram_bot_token": "tok"})
    r = tc.post("/api/test-notify")
    assert r.status_code == 400
    assert "chat_id" in r.json()["detail"]


def test_test_notify_sends_via_saved_channel(client, monkeypatch):
    tc, conn = client
    sent = {}
    def fake_send(url, payload, is_ok):
        sent.update(url=url, payload=payload, is_ok=is_ok)
        return True, '{"ok": true}'
    monkeypatch.setattr(api_mod, "_do_send", fake_send)
    apply_patch(conn, {"notify_channel": "telegram",
                       "telegram_bot_token": "123:ABC", "telegram_chat_id": "-100"})
    r = tc.post("/api/test-notify")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert sent["url"] == "https://api.telegram.org/bot123:ABC/sendMessage"
    assert sent["payload"]["chat_id"] == "-100"
    assert sent["is_ok"] is not None          # 渠道成功判定契约:路由必须传入 is_ok
    assert sent["is_ok"](200, {"ok": True})   # 且是 telegram 的 ok 判定(非飞书 code==0)
    assert "response" in r.json()
