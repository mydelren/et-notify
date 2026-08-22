"""Settings defaults and typed read/write. Extra DESIGN keys are readable but unused in v1 UI."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, asdict
from typing import Any

from db import all_settings, set_setting

VALID_CHANNELS = ("feishu", "dingtalk", "wecom", "telegram")

DEFAULTS: dict[str, str] = {
    "feishu_webhook_url": "",
    "notify_channel": "feishu",
    "dingtalk_webhook_url": "",
    "wecom_webhook_url": "",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "poll_interval_sec": "300",
    "offline_confirm_rounds": "2",
    "online_confirm_rounds": "1",
    "monitor_public_servers": "false",
    "muted_devices": "[]",
    "notify_on_offline": "true",
    "notify_on_online": "true",
}

# DESIGN extra keys: stored if written, not shown in v1 UI
RESERVED = (
    "ui_token",
    "webhook_secret",
    "feishu_secret",
    "quiet_hours_start",
    "quiet_hours_end",
    "events_retention_days",
)


def _as_bool(v: str) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _as_int(v: str, default: int, lo: int, hi: int) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _as_list(v: str) -> list[str]:
    s = (v or "").strip()
    if not s:
        return []
    try:
        data = json.loads(s)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
    except json.JSONDecodeError:
        pass
    return [p.strip() for p in s.split(",") if p.strip()]


def _muted_from_value(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    if isinstance(value, str):
        return _as_list(value)
    return []


@dataclass
class AppSettings:
    feishu_webhook_url: str = ""
    notify_channel: str = "feishu"
    dingtalk_webhook_url: str = ""
    wecom_webhook_url: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    poll_interval_sec: int = 300
    offline_confirm_rounds: int = 2
    online_confirm_rounds: int = 1
    monitor_public_servers: bool = False
    muted_devices: list[str] | None = None
    notify_on_offline: bool = True
    notify_on_online: bool = True

    def __post_init__(self) -> None:
        if self.muted_devices is None:
            self.muted_devices = []


def load_settings(conn: sqlite3.Connection) -> AppSettings:
    raw = {**DEFAULTS, **all_settings(conn)}
    channel = (raw.get("notify_channel") or "").strip()
    if channel not in VALID_CHANNELS:
        channel = "feishu"
    return AppSettings(
        feishu_webhook_url=raw.get("feishu_webhook_url") or "",
        notify_channel=channel,
        dingtalk_webhook_url=raw.get("dingtalk_webhook_url") or "",
        wecom_webhook_url=raw.get("wecom_webhook_url") or "",
        telegram_bot_token=raw.get("telegram_bot_token") or "",
        telegram_chat_id=raw.get("telegram_chat_id") or "",
        poll_interval_sec=_as_int(raw.get("poll_interval_sec", "300"), 300, 60, 3600),
        offline_confirm_rounds=_as_int(raw.get("offline_confirm_rounds", "2"), 2, 1, 10),
        online_confirm_rounds=_as_int(raw.get("online_confirm_rounds", "1"), 1, 1, 10),
        monitor_public_servers=_as_bool(raw.get("monitor_public_servers", "false")),
        muted_devices=_as_list(raw.get("muted_devices", "[]")),
        notify_on_offline=_as_bool(raw.get("notify_on_offline", "true")),
        notify_on_online=_as_bool(raw.get("notify_on_online", "true")),
    )


def ensure_defaults(conn: sqlite3.Connection) -> None:
    existing = all_settings(conn)
    for k, v in DEFAULTS.items():
        if k not in existing:
            set_setting(conn, k, v)


def apply_patch(conn: sqlite3.Connection, patch: dict[str, Any]) -> AppSettings:
    current = load_settings(conn)
    allowed = set(DEFAULTS)
    for key, value in patch.items():
        if key not in allowed:
            continue
        if key == "muted_devices":
            names = _muted_from_value(value)
            set_setting(conn, key, json.dumps(names, ensure_ascii=False))
        elif key in ("monitor_public_servers", "notify_on_offline", "notify_on_online"):
            if isinstance(value, bool):
                set_setting(conn, key, "true" if value else "false")
            else:
                set_setting(conn, key, "true" if _as_bool(str(value)) else "false")
        elif key == "poll_interval_sec":
            set_setting(conn, key, str(_as_int(str(value), current.poll_interval_sec, 60, 3600)))
        elif key == "offline_confirm_rounds":
            set_setting(conn, key, str(_as_int(str(value), current.offline_confirm_rounds, 1, 10)))
        elif key == "online_confirm_rounds":
            set_setting(conn, key, str(_as_int(str(value), current.online_confirm_rounds, 1, 10)))
        elif key == "feishu_webhook_url":
            set_setting(conn, key, str(value or "").strip())
        elif key == "notify_channel":
            v = str(value or "").strip()
            if v in VALID_CHANNELS:
                set_setting(conn, key, v)
        elif key in ("dingtalk_webhook_url", "wecom_webhook_url", "telegram_bot_token", "telegram_chat_id"):
            set_setting(conn, key, str(value or "").strip())
    return load_settings(conn)


SECRET_KEYS = ("feishu_webhook_url", "dingtalk_webhook_url", "wecom_webhook_url", "telegram_bot_token")


def public_dict(s: AppSettings) -> dict[str, Any]:
    d = asdict(s)
    for k in SECRET_KEYS:
        if d.get(k):
            d[k] = mask_secret(d[k])
    return d


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "****"
    return value[:6] + "****" + value[-4:]
