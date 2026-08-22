"""FastAPI routes and static WebUI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from config import apply_patch, load_settings, public_dict
from db import insert_event, list_events, load_devices
from notify import CHANNELS, channel_ready, send_payload, test_card
from state import DeviceState

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
VERSION = "0.1.0"


def _do_send(endpoint: str, payload: dict, is_ok) -> tuple[bool, str]:
    result = send_payload(endpoint, payload, is_ok)
    return result.ok, (result.text or result.transport_error)


def _dev_dict(d: DeviceState) -> dict[str, Any]:
    pending = 0
    if d.state == "PENDING_OFFLINE":
        pending = d.miss_rounds
    elif d.state == "PENDING_ONLINE":
        pending = d.hit_rounds
    return {
        "hostname": d.hostname,
        "ipv4": d.ipv4,
        "peer_id": d.peer_id,
        "version": d.version,
        "lat_ms": d.lat_ms,
        "loss_rate": d.loss_rate,
        "is_public_server": d.is_public_server,
        "monitored": d.monitored,
        "state": d.state,
        "miss_rounds": d.miss_rounds,
        "hit_rounds": d.hit_rounds,
        "pending": pending,
        "first_seen_at": d.first_seen_at,
        "last_seen_at": d.last_seen_at,
        "last_change_at": d.last_change_at,
    }


def create_app(runtime: Any) -> FastAPI:
    app = FastAPI(title="ET Notify", version=VERSION)
    app.state.rt = runtime

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        rt = app.state.rt
        return {
            "status": "ok",
            "last_poll_at": rt.last_poll_at,
            "last_poll_ok": rt.last_poll_ok,
            "version": VERSION,
        }

    @app.get("/api/devices")
    def devices() -> dict[str, Any]:
        items = [_dev_dict(d) for d in load_devices(app.state.rt.conn).values()]
        items.sort(key=lambda x: (x["is_public_server"], x["hostname"]))
        return {"devices": items}

    @app.get("/api/events")
    def events(limit: int = 100) -> dict[str, Any]:
        limit = max(1, min(500, int(limit)))
        return {"events": list_events(app.state.rt.conn, limit=limit)}

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        s = load_settings(app.state.rt.conn)
        return public_dict(s)

    @app.put("/api/settings")
    async def put_settings(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, f"invalid json: {exc}") from exc
        if not isinstance(body, dict):
            raise HTTPException(400, "object required")
        s = apply_patch(app.state.rt.conn, body)
        app.state.rt.wake.set()
        return public_dict(s)

    @app.post("/api/test-notify")
    def test_notify() -> dict[str, Any]:
        s = load_settings(app.state.rt.conn)
        if not channel_ready(s):
            missing = [
                k for k in CHANNELS[s.notify_channel].required_keys
                if not (getattr(s, k, "") or "").strip()
            ]
            raise HTTPException(400, f"{s.notify_channel} 渠道未配置,缺少: {', '.join(missing)}")
        ch = CHANNELS[s.notify_channel]
        ok, resp = _do_send(ch.endpoint(s), test_card(s), ch.is_ok)
        insert_event(
            app.state.rt.conn,
            ts=int(__import__("time").time()),
            hostname="",
            type="test",
            detail={"ok": ok, "response": resp[:1000]},
            notified=1 if ok else 2,
        )
        return {"ok": ok, "response": resp[:1000]}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    if WEB_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    return app
