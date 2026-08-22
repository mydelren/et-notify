"""Settings patch helpers."""

from __future__ import annotations

from pathlib import Path

from config import apply_patch, ensure_defaults
from db import connect


def _conn(tmp_path: Path):
    conn = connect(tmp_path / "t.db")
    ensure_defaults(conn)
    return conn


def test_muted_devices_list_roundtrip(tmp_path: Path):
    conn = _conn(tmp_path)
    s = apply_patch(conn, {"muted_devices": ["office", "win10b"]})
    assert s.muted_devices == ["office", "win10b"]


def test_muted_devices_comma_string_splits(tmp_path: Path):
    conn = _conn(tmp_path)
    s = apply_patch(conn, {"muted_devices": "office,win10b"})
    assert s.muted_devices == ["office", "win10b"]


def test_muted_devices_json_string(tmp_path: Path):
    conn = _conn(tmp_path)
    s = apply_patch(conn, {"muted_devices": '["office", "win10b"]'})
    assert s.muted_devices == ["office", "win10b"]


# --- 多渠道推送:新设置键(config Task 1) ---

from config import VALID_CHANNELS, load_settings, public_dict  # noqa: E402


def test_new_channel_defaults(tmp_path):
    conn = _conn(tmp_path)
    s = load_settings(conn)
    assert s.notify_channel == "feishu"
    assert s.dingtalk_webhook_url == ""
    assert s.wecom_webhook_url == ""
    assert s.telegram_bot_token == ""
    assert s.telegram_chat_id == ""


def test_invalid_channel_in_db_falls_back_to_feishu(tmp_path):
    conn = _conn(tmp_path)
    from db import set_setting
    set_setting(conn, "notify_channel", "slack")  # 直接改库模拟脏数据
    assert load_settings(conn).notify_channel == "feishu"


def test_apply_patch_rejects_invalid_channel(tmp_path):
    conn = _conn(tmp_path)
    s = apply_patch(conn, {"notify_channel": "slack"})
    assert s.notify_channel == "feishu"


def test_apply_patch_accepts_each_channel(tmp_path):
    conn = _conn(tmp_path)
    for ch in VALID_CHANNELS:
        assert apply_patch(conn, {"notify_channel": ch}).notify_channel == ch


def test_public_dict_masks_new_secrets(tmp_path):
    conn = _conn(tmp_path)
    apply_patch(conn, {
        "dingtalk_webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=SECRET123456",
        "wecom_webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=SECRET123456",
        "telegram_bot_token": "123456:ABC-DEF_secret",
        "telegram_chat_id": "-100123",
    })
    d = public_dict(load_settings(conn))
    assert "****" in d["dingtalk_webhook_url"]
    assert "****" in d["wecom_webhook_url"]
    assert "****" in d["telegram_bot_token"]
    assert d["telegram_chat_id"] == "-100123"  # chat_id 明文
