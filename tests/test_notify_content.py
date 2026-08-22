"""Message 模型与 build_content:渠道无关的消息内容层。"""

from __future__ import annotations

from notify import Message, build_content
from state import Event


def _ev(type_: str, hostname: str = "demo-host", **detail) -> Event:
    base = {"ipv4": "10.126.126.5", "peer_id": "76905000", "version": "2.6.4-8428a89d",
            "lat_ms": "12.67", "loss_rate": "21.0%"}
    base.update(detail)
    return Event(hostname=hostname, type=type_, detail=base)


def test_online_message():
    m = build_content(_ev("online"), when="2026-08-21 12:00:00")
    assert isinstance(m, Message)
    assert m.title == "EasyTier | 设备上线:demo-host"
    assert m.color == "green" and m.glyph == "🟢"
    joined = "\n".join(m.lines)
    assert "主机名: demo-host" in joined and "EasyTier IPv4: 10.126.126.5" in joined
    assert "事件时间: 2026-08-21 12:00:00" in joined and "检测方式: 轮询" in joined


def test_offline_message_has_confirm_rounds():
    m = build_content(_ev("offline", confirm_rounds=2), when="t")
    assert m.title == "EasyTier | 设备下线:demo-host"
    assert m.color == "red" and m.glyph == "🔴"
    assert any("已连续 2 轮未检出" in ln for ln in m.lines)


def test_observer_and_poll_error_kinds():
    o = build_content(Event(hostname="", type="observer_degraded", detail={}), when="t")
    assert o.title.startswith("EasyTier | 疑似本机与组网失联") and o.color == "orange"
    p = build_content(Event(hostname="", type="poll_error", detail={}), when="t")
    assert p.title.startswith("EasyTier | 采集异常") and p.color == "orange"


def test_dynamic_fields_sanitized():
    m = build_content(_ev("online", hostname="bad\x01host\nINJECT", version="2.6.4\r\nX"), when="t")
    assert "\n" not in m.lines[0].split(": ", 1)[1]  # 主机名行无换行
    all_text = m.title + "".join(m.lines)
    assert "\x01" not in all_text and "\r" not in all_text


def test_long_field_truncated_to_128():
    m = build_content(_ev("online", hostname="h" * 300), when="t")
    host_line = next(ln for ln in m.lines if ln.startswith("主机名: "))
    assert len(host_line) <= len("主机名: ") + 128


def test_empty_fields_fall_back_to_dash():
    # 与现 build_card 的 `value or '-'` 语义一致(H1 存量等价)
    m = build_content(Event(hostname="", type="poll_error", detail={}), when="t")
    assert "主机名: -" in m.lines
    assert "EasyTier IPv4: -" in m.lines and "peer id: -" in m.lines and "版本: -" in m.lines
