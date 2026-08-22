"""SQLite WAL store for devices, events, settings."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

from state import DeviceState

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    hostname TEXT PRIMARY KEY,
    ipv4 TEXT,
    peer_id TEXT,
    version TEXT,
    lat_ms TEXT,
    loss_rate TEXT,
    is_public_server INT,
    monitored INT,
    state TEXT,
    miss_rounds INT,
    hit_rounds INT,
    first_seen_at INT,
    last_seen_at INT,
    last_change_at INT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INT,
    hostname TEXT,
    type TEXT,
    detail TEXT,
    notified INT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def load_devices(conn: sqlite3.Connection) -> dict[str, DeviceState]:
    out: dict[str, DeviceState] = {}
    for row in conn.execute("SELECT * FROM devices"):
        out[row["hostname"]] = DeviceState(
            hostname=row["hostname"],
            ipv4=row["ipv4"] or "",
            peer_id=row["peer_id"] or "",
            version=row["version"] or "",
            lat_ms=row["lat_ms"] or "-",
            loss_rate=row["loss_rate"] or "-",
            is_public_server=int(row["is_public_server"] or 0),
            monitored=int(row["monitored"] or 0),
            state=row["state"] or "OFFLINE",
            miss_rounds=int(row["miss_rounds"] or 0),
            hit_rounds=int(row["hit_rounds"] or 0),
            first_seen_at=int(row["first_seen_at"] or 0),
            last_seen_at=int(row["last_seen_at"] or 0),
            last_change_at=int(row["last_change_at"] or 0),
        )
    return out


def save_devices(conn: sqlite3.Connection, devices: dict[str, DeviceState]) -> None:
    conn.execute("DELETE FROM devices")
    conn.executemany(
        """INSERT INTO devices (
            hostname, ipv4, peer_id, version, lat_ms, loss_rate,
            is_public_server, monitored, state, miss_rounds, hit_rounds,
            first_seen_at, last_seen_at, last_change_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            (
                d.hostname, d.ipv4, d.peer_id, d.version, d.lat_ms, d.loss_rate,
                d.is_public_server, d.monitored, d.state, d.miss_rounds, d.hit_rounds,
                d.first_seen_at, d.last_seen_at, d.last_change_at,
            )
            for d in devices.values()
        ],
    )
    conn.commit()


def insert_event(
    conn: sqlite3.Connection,
    *,
    ts: int,
    hostname: str,
    type: str,
    detail: dict[str, Any] | str,
    notified: int,
) -> int:
    payload = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
    cur = conn.execute(
        "INSERT INTO events (ts, hostname, type, detail, notified) VALUES (?,?,?,?,?)",
        (ts, hostname, type, payload, notified),
    )
    conn.commit()
    return int(cur.lastrowid)


def list_events(conn: sqlite3.Connection, limit: int = 100) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, ts, hostname, type, detail, notified FROM events ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    out = []
    for r in rows:
        try:
            detail = json.loads(r["detail"] or "{}")
        except json.JSONDecodeError:
            detail = {"raw": r["detail"]}
        out.append(
            {
                "id": r["id"],
                "ts": r["ts"],
                "hostname": r["hostname"],
                "type": r["type"],
                "detail": detail,
                "notified": r["notified"],
            }
        )
    return out


def get_setting(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return None if row is None else row["value"]


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()


def all_settings(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
