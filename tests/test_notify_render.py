"""四渠道 renderer 与渠道注册表。"""

from __future__ import annotations

import html
import json
from pathlib import Path

from config import AppSettings
from notify import (CHANNELS, build_content, render_dingtalk, render_feishu,
                    render_telegram, render_wecom)
from state import Event

S = AppSettings(
    feishu_webhook_url="https://open.feishu.cn/hook/F",
    notify_channel="telegram",
    dingtalk_webhook_url="https://oapi.dingtalk.com/robot/send?access_token=D",
    wecom_webhook_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=W",
    telegram_bot_token="123:ABC",
    telegram_chat_id="-100",
)

FEISHU_FIXTURE = Path(__file__).parent / "fixtures" / "feishu_legacy_cards.json"


def _msg():
    return build_content(Event(
        hostname="demo-host", type="online",
        detail={"ipv4": "10.126.126.5", "peer_id": "1", "version": "2.6.4",
                "lat_ms": "1.0", "loss_rate": "0.0%"},
    ), when="2026-08-21 12:00:00")


def test_feishu_equivalence_with_legacy_build_card_four_kinds():
    # v3 §5:四类事件 render_feishu(build_content(ev)) 与存量 build_card/card_from_event
    # 固化在 fixture 的标准答案逐字段全等(header.template、title、正文首行、空字段 `-` 回退)。
    # cases 必须与 Task 2 Step 0 固化脚本完全一致。
    expected = json.loads(FEISHU_FIXTURE.read_text(encoding="utf-8"))
    cases = {
        "online": Event(hostname="demo-host", type="online",
                        detail={"ipv4": "10.126.126.5", "peer_id": "76905000", "version": "2.6.4-8428a89d",
                                "lat_ms": "12.67", "loss_rate": "21.0%"}),
        "offline": Event(hostname="demo-host", type="offline",
                         detail={"ipv4": "10.126.126.5", "peer_id": "76905000", "version": "2.6.4",
                                 "lat_ms": "-", "loss_rate": "-", "confirm_rounds": 2}),
        "observer_degraded": Event(hostname="", type="observer_degraded",
                                   detail={"n": 3, "missing": 2, "threshold": 2}),
        "poll_error": Event(hostname="", type="poll_error", detail={"streak": 3}),
    }
    for ev_type, ev in cases.items():
        assert render_feishu(build_content(ev, when="2026-08-21 12:00:00")) \
            == expected[ev_type]


def test_feishu_payload_matches_legacy_shape():
    p = render_feishu(_msg())
    assert p["msg_type"] == "interactive"
    hdr = p["card"]["header"]
    assert hdr["template"] == "green" and hdr["title"]["content"] == "EasyTier | 设备上线:demo-host"
    body = p["card"]["elements"][0]["text"]["content"]
    assert body.startswith("🟢 **EasyTier | 设备上线:demo-host**\n")


def test_dingtalk_payload():
    p = render_dingtalk(_msg())
    assert p["msgtype"] == "markdown"
    md = p["markdown"]
    assert md["title"] == "EasyTier | 设备上线:demo-host"
    assert "\n\n" in md["text"]  # 行间双换行
    assert md["text"].startswith("🟢 **EasyTier | 设备上线:demo-host**\n\n")


def test_wecom_payload():
    p = render_wecom(_msg())
    assert p["msgtype"] == "markdown"
    c = p["markdown"]["content"]
    assert c.startswith("🟢 **EasyTier | 设备上线:demo-host**\n")
    assert "\n\n" not in c


def test_telegram_escapes_title_and_lines():
    ev = Event(hostname="<b>evil</b>", type="online",
               detail={"version": "x&y", "peer_id": "1"})
    m = build_content(ev, when="t")
    text = render_telegram(m, chat_id="-100")["text"]
    assert "<b>evil</b>" not in text          # 未转义动态 HTML 不得出现
    assert html.escape("<b>evil</b>", quote=True) in text
    assert "&amp;" in text
    assert text.startswith("🟢 <b>" + html.escape("EasyTier | 设备上线:<b>evil</b>", quote=True) + "</b>\n")


def test_md_neutral_kills_mention_link_code():
    from notify import _md_neutral
    assert "<@" not in _md_neutral("<@userid>")
    assert "](http" not in _md_neutral("[x](http://evil)")
    assert "`" not in _md_neutral("`code`")
    for ch in "<>[]`":
        assert ch not in _md_neutral(f"a{ch}b")


def test_dingtalk_wecom_neutralize_all_three_injections():
    # M4 端到端:三类注入输入进 hostname 与 version,两个 renderer 最终字符串均不得出现语法
    ev = Event(hostname="<@userid>[x](http://evil)`code`", type="online",
               detail={"version": "[y](http://evil2)<@z>`sh`"})
    for r in (render_dingtalk(build_content(ev, when="t"),),
              render_wecom(build_content(ev, when="t"),)):
        blob = str(r)
        assert "<@" not in blob
        assert "](" not in blob
        assert "`" not in blob


def test_is_ok_verdicts():
    from notify import is_ok_errcode, is_ok_feishu, is_ok_telegram
    assert is_ok_feishu(200, {"code": 0})
    assert not is_ok_feishu(200, {"code": 19021})
    assert is_ok_errcode(200, {"errcode": 0})
    assert not is_ok_errcode(200, {"errcode": 310000})
    assert not is_ok_errcode(500, {"errcode": 0})   # HTTP 非 200 一律失败
    assert is_ok_telegram(200, {"ok": True})
    assert not is_ok_telegram(429, {"ok": False})
    for fn in (is_ok_feishu, is_ok_errcode, is_ok_telegram):
        assert not fn(None, None)                    # 传输失败
        assert not fn(200, None)                     # 非 JSON


def test_channel_registry_complete():
    assert set(CHANNELS) == {"feishu", "dingtalk", "wecom", "telegram"}
    assert CHANNELS["telegram"].endpoint(S) == "https://api.telegram.org/bot123:ABC/sendMessage"
    assert CHANNELS["feishu"].endpoint(S) == "https://open.feishu.cn/hook/F"
    assert CHANNELS["telegram"].required_keys == ("telegram_bot_token", "telegram_chat_id")
