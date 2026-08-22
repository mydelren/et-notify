"""Entry: poll loop + FastAPI."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import uvicorn

# Allow `python src/main.py` from repo root
_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from api import VERSION, create_app  # noqa: E402
from config import AppSettings, ensure_defaults, load_settings, mask_secret  # noqa: E402
from db import connect, insert_event, load_devices, save_devices  # noqa: E402
from notify import channel_ready, push_event, shanghai_ts  # noqa: E402
from poller import fetch_peers  # noqa: E402
from state import Event, StepConfig, step  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")


def jlog(level: str, msg: str, **kw) -> None:
    rec = {
        "ts": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "level": level,
        "msg": msg,
    }
    rec.update(kw)
    if "webhook_url" in rec:
        rec["webhook_url"] = mask_secret(str(rec["webhook_url"]))
    print(json.dumps(rec, ensure_ascii=False), flush=True)


class Runtime:
    def __init__(self, conn) -> None:
        self.conn = conn
        self.poll_lock = threading.Lock()
        self.observer_streak = 0
        self.last_poll_at = 0
        self.last_poll_ok = False
        self.poll_fail_streak = 0
        self.last_fail_alert_at = 0
        self.stop = threading.Event()
        self.wake = threading.Event()


def wait_interval(rt: Runtime, get_interval, tick: float = 5.0) -> None:
    """Sleep until poll_interval elapses, stop, or PUT settings wakes us.

    A wake (settings change) ends the wait immediately so the next poll
    uses the new interval (DESIGN §8 即时生效 / 重启轮询定时器).
    """
    start = time.monotonic()
    while not rt.stop.is_set():
        interval = max(60, int(get_interval()))
        remaining = interval - (time.monotonic() - start)
        if remaining <= 0:
            return
        if rt.wake.wait(timeout=min(tick, remaining)):
            rt.wake.clear()
            return


def _cfg(s: AppSettings) -> StepConfig:
    return StepConfig(
        offline_confirm_rounds=s.offline_confirm_rounds,
        online_confirm_rounds=s.online_confirm_rounds,
        monitor_public_servers=s.monitor_public_servers,
    )


def _handle_events(rt: Runtime, settings: AppSettings, devices, events: list[Event], now: int) -> None:
    for ev in events:
        notified, resp = push_event(settings, ev, devices, when=shanghai_ts(now))
        detail = dict(ev.detail or {})
        if resp:
            detail["response"] = resp[:1000]
        insert_event(
            rt.conn,
            ts=now,
            hostname=ev.hostname,
            type=ev.type,
            detail=detail,
            notified=notified,
        )


def poll_once(rt: Runtime) -> None:
    if not rt.poll_lock.acquire(blocking=False):
        jlog("warn", "skip overlapping poll")
        return
    try:
        settings = load_settings(rt.conn)
        now = int(time.time())
        peers = fetch_peers()
        rt.last_poll_at = now
        if peers is None:
            rt.last_poll_ok = False
            rt.poll_fail_streak += 1
            insert_event(rt.conn, ts=now, hostname="", type="poll_error", detail={"streak": rt.poll_fail_streak}, notified=0)
            jlog("error", "poll failed", streak=rt.poll_fail_streak)
            if (
                rt.poll_fail_streak >= 3
                and channel_ready(settings)
                and now - rt.last_fail_alert_at >= 86400
            ):
                ev = Event(hostname="", type="poll_error", detail={"streak": rt.poll_fail_streak})
                notified, resp = push_event(settings, ev, {}, when=shanghai_ts(now))
                insert_event(
                    rt.conn, ts=now, hostname="", type="poll_error",
                    detail={"alert": True, "response": resp[:1000]}, notified=notified,
                )
                rt.last_fail_alert_at = now
            return

        rt.last_poll_ok = True
        rt.poll_fail_streak = 0
        devices = load_devices(rt.conn)
        result = step(devices, peers, _cfg(settings), now=now, observer_streak=rt.observer_streak)
        rt.observer_streak = result.observer_streak
        save_devices(rt.conn, result.devices)
        _handle_events(rt, settings, result.devices, result.events, now)
        jlog(
            "info",
            "poll ok",
            devices=len(result.devices),
            events=len(result.events),
            observer_streak=rt.observer_streak,
        )
    finally:
        rt.poll_lock.release()


def poll_loop(rt: Runtime) -> None:
    while not rt.stop.is_set():
        try:
            poll_once(rt)
        except Exception as exc:
            jlog("error", "poll loop error", error=str(exc))
        wait_interval(rt, lambda: load_settings(rt.conn).poll_interval_sec)


def data_dir() -> Path:
    raw = os.environ.get("ET_DATA_DIR") or "/app/data"
    p = Path(raw)
    p.mkdir(parents=True, exist_ok=True)
    return p


def listen_host_port() -> tuple[str, int]:
    spec = os.environ.get("ET_LISTEN") or "0.0.0.0:8390"
    host, _, port = spec.rpartition(":")
    return (host or "0.0.0.0"), int(port or 8390)


def main() -> None:
    db_path = data_dir() / "et-notify.db"
    conn = connect(db_path)
    ensure_defaults(conn)
    rt = Runtime(conn)
    app = create_app(rt)
    t = threading.Thread(target=poll_loop, args=(rt,), name="poller", daemon=True)
    t.start()
    host, port = listen_host_port()
    jlog("info", "et-notify start", host=host, port=port, db=str(db_path), version=VERSION)
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
