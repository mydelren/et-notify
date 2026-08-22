"""PUT settings must end the current poll sleep immediately (DESIGN §8)."""

from __future__ import annotations

import threading
import time

from main import Runtime, wait_interval


def test_wait_interval_wake_returns_before_old_interval():
    rt = Runtime(conn=None)
    interval = {"v": 300}

    def get_interval() -> int:
        return interval["v"]

    def fire() -> None:
        time.sleep(0.25)
        interval["v"] = 60
        rt.wake.set()

    threading.Thread(target=fire, daemon=True).start()
    t0 = time.monotonic()
    wait_interval(rt, get_interval, tick=5.0)
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0, f"sleep was not interrupted: {elapsed:.2f}s"


def test_wait_interval_respects_stop():
    rt = Runtime(conn=None)

    def fire() -> None:
        time.sleep(0.2)
        rt.stop.set()
        rt.wake.set()

    threading.Thread(target=fire, daemon=True).start()
    t0 = time.monotonic()
    wait_interval(rt, lambda: 300, tick=5.0)
    assert time.monotonic() - t0 < 2.0
