import httpx

import main as main_mod
from config import AppSettings
from state import Event


class FakeRT:
    def __init__(self, conn):
        self.conn = conn
        self.poll_lock = __import__("threading").Lock()
        self.observer_streak = 0
        self.last_poll_at = 0
        self.last_poll_ok = False
        self.poll_fail_streak = 3      # 已达告警阈值
        self.last_fail_alert_at = 0
        self.stop = __import__("threading").Event()
        self.wake = __import__("threading").Event()


def test_poll_fail_alert_uses_current_channel(tmp_path, monkeypatch):
    from config import apply_patch, ensure_defaults
    from db import connect
    conn = connect(tmp_path / "t.db")
    ensure_defaults(conn)
    apply_patch(conn, {"notify_channel": "dingtalk",
                       "dingtalk_webhook_url": "https://d/hook"})   # 必须写库,poll_once 从库里读
    rt = FakeRT(conn)
    pushed = {}
    monkeypatch.setattr(main_mod, "fetch_peers", lambda: None)          # 采集失败
    monkeypatch.setattr(main_mod, "push_event",
                        lambda s, ev, d, when=None: pushed.update(channel=s.notify_channel, detail=ev.detail) or (1, "{}"))
    monkeypatch.setattr(httpx, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no http")))
    main_mod.poll_once(rt)
    assert pushed.get("channel") == "dingtalk"     # 告警走当前渠道而非硬编码飞书

    # 告警事件 detail 键必须是 response 而非 feishu_response(M5)
    rows = conn.execute("SELECT detail FROM events WHERE type='poll_error' AND detail LIKE '%alert%'").fetchall()
    assert rows, "告警事件未入库"
    import json as _json
    d = _json.loads(rows[-1][0])
    assert "response" in d and "feishu_response" not in d
