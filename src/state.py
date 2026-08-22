"""Pure EasyTier peer state machine. No I/O."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any, Optional

ONLINE = "ONLINE"
PENDING_OFFLINE = "PENDING_OFFLINE"
OFFLINE = "OFFLINE"
PENDING_ONLINE = "PENDING_ONLINE"
PUBLIC_PREFIX = "PublicServer_"


@dataclass
class PeerSnapshot:
    hostname: str
    peer_id: str
    ipv4: str = ""
    cidr: str = ""
    cost: str = ""
    lat_ms: str = "-"
    loss_rate: str = "-"
    version: str = ""
    tunnel_proto: str = ""
    nat_type: str = ""

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "PeerSnapshot":
        return cls(
            hostname=str(row.get("hostname") or ""),
            peer_id=str(row.get("id") or ""),
            ipv4=str(row.get("ipv4") or ""),
            cidr=str(row.get("cidr") or ""),
            cost=str(row.get("cost") or ""),
            lat_ms=str(row.get("lat_ms") if row.get("lat_ms") is not None else "-"),
            loss_rate=str(row.get("loss_rate") if row.get("loss_rate") is not None else "-"),
            version=str(row.get("version") or ""),
            tunnel_proto=str(row.get("tunnel_proto") or ""),
            nat_type=str(row.get("nat_type") or ""),
        )


@dataclass
class DeviceState:
    hostname: str
    ipv4: str
    peer_id: str
    version: str
    lat_ms: str
    loss_rate: str
    is_public_server: int
    monitored: int
    state: str
    miss_rounds: int
    hit_rounds: int
    first_seen_at: int
    last_seen_at: int
    last_change_at: int


@dataclass
class Event:
    hostname: str
    type: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class StepConfig:
    offline_confirm_rounds: int = 2
    online_confirm_rounds: int = 1
    monitor_public_servers: bool = False


@dataclass
class StepResult:
    devices: dict[str, DeviceState]
    events: list[Event]
    observer_streak: int


def is_public_server(hostname: str) -> bool:
    return hostname.startswith(PUBLIC_PREFIX)


def is_monitored(hostname: str, monitor_public_servers: bool) -> bool:
    return (not is_public_server(hostname)) or monitor_public_servers


def observer_threshold(n: int) -> int:
    if n <= 0:
        return 2
    return max(2, math.ceil(n * 0.5))


def _fields(obj: PeerSnapshot | DeviceState, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    pid = obj.peer_id
    d = {
        "ipv4": obj.ipv4,
        "peer_id": pid,
        "version": obj.version,
        "lat_ms": obj.lat_ms,
        "loss_rate": obj.loss_rate,
    }
    if extra:
        d.update(extra)
    return d


def _stamp(p: PeerSnapshot, now: int, monitor_public: bool, state: str, miss: int, hit: int) -> DeviceState:
    return DeviceState(
        hostname=p.hostname,
        ipv4=p.ipv4,
        peer_id=p.peer_id,
        version=p.version,
        lat_ms=p.lat_ms,
        loss_rate=p.loss_rate,
        is_public_server=1 if is_public_server(p.hostname) else 0,
        monitored=1 if is_monitored(p.hostname, monitor_public) else 0,
        state=state,
        miss_rounds=miss,
        hit_rounds=hit,
        first_seen_at=now,
        last_seen_at=now,
        last_change_at=now,
    )


def _refresh(dev: DeviceState, p: PeerSnapshot, now: int, monitor_public: bool) -> None:
    dev.ipv4 = p.ipv4
    dev.version = p.version
    dev.lat_ms = p.lat_ms
    dev.loss_rate = p.loss_rate
    dev.last_seen_at = now
    dev.is_public_server = 1 if is_public_server(p.hostname) else 0
    dev.monitored = 1 if is_monitored(p.hostname, monitor_public) else 0


def _promote_online(dev: DeviceState, now: int, rounds: int, events: list[Event], p: PeerSnapshot) -> None:
    dev.state = ONLINE
    dev.hit_rounds = 0
    dev.miss_rounds = 0
    dev.last_change_at = now
    events.append(Event(hostname=dev.hostname, type="online", detail=_fields(p, {"confirm_rounds": rounds})))


def _mark_offline(dev: DeviceState, now: int, rounds: int, events: list[Event]) -> None:
    dev.state = OFFLINE
    dev.last_change_at = now
    events.append(Event(hostname=dev.hostname, type="offline", detail=_fields(dev, {"confirm_rounds": rounds})))


def step(
    devices: dict[str, DeviceState],
    snapshot: Optional[list[PeerSnapshot]],
    config: StepConfig,
    now: int = 0,
    observer_streak: int = 0,
) -> StepResult:
    if snapshot is None:
        return StepResult(
            devices=copy.deepcopy(devices),
            events=[],
            observer_streak=observer_streak,
        )

    peers = [p for p in snapshot if p.cost != "Local" and p.hostname]
    by_host = {p.hostname: p for p in peers}
    mp = config.monitor_public_servers
    out = {h: copy.deepcopy(d) for h, d in devices.items()}
    events: list[Event] = []

    for d in out.values():
        d.is_public_server = 1 if is_public_server(d.hostname) else 0
        d.monitored = 1 if is_monitored(d.hostname, mp) else 0

    if not devices:
        for p in peers:
            out[p.hostname] = _stamp(p, now, mp, ONLINE, 0, 0)
        return StepResult(devices=out, events=[], observer_streak=0)

    denom = [
        d for d in out.values()
        if d.monitored == 1 and d.state in (ONLINE, PENDING_OFFLINE)
    ]
    n = len(denom)
    missing_n = sum(1 for d in denom if d.hostname not in by_host)
    thr = observer_threshold(n)
    freeze_miss = False
    new_streak = observer_streak
    if n > 0 and missing_n >= thr:
        new_streak = observer_streak + 1
        freeze_miss = True
        if new_streak == 2:
            events.append(Event(hostname="", type="observer_degraded", detail={"n": n, "missing": missing_n, "threshold": thr}))
    else:
        new_streak = 0

    seen: set[str] = set()
    for p in peers:
        seen.add(p.hostname)
        if p.hostname not in out:
            hit = 1
            if hit >= config.online_confirm_rounds:
                dev = _stamp(p, now, mp, ONLINE, 0, 0)
                events.append(Event(hostname=p.hostname, type="online", detail=_fields(p, {"confirm_rounds": config.online_confirm_rounds})))
            else:
                dev = _stamp(p, now, mp, PENDING_ONLINE, 0, hit)
            out[p.hostname] = dev
            continue

        dev = out[p.hostname]
        old_state = dev.state
        old_id = dev.peer_id
        _refresh(dev, p, now, mp)
        id_changed = bool(old_id) and old_id != p.peer_id
        if id_changed:
            dev.peer_id = p.peer_id

        if id_changed and old_state != OFFLINE:
            events.append(Event(hostname=dev.hostname, type="process_restart", detail={"old_peer_id": old_id, "peer_id": p.peer_id}))
            if old_state == PENDING_ONLINE:
                dev.hit_rounds += 1
                if dev.hit_rounds >= config.online_confirm_rounds:
                    _promote_online(dev, now, config.online_confirm_rounds, events, p)
            elif old_state == PENDING_OFFLINE:
                dev.state = ONLINE
                dev.miss_rounds = 0
                dev.last_change_at = now
            continue

        if old_state == OFFLINE:
            dev.hit_rounds = 1
            dev.miss_rounds = 0
            if dev.hit_rounds >= config.online_confirm_rounds:
                _promote_online(dev, now, config.online_confirm_rounds, events, p)
            else:
                dev.state = PENDING_ONLINE
                dev.last_change_at = now
        elif old_state == PENDING_OFFLINE:
            dev.state = ONLINE
            dev.miss_rounds = 0
            dev.last_change_at = now
        elif old_state == PENDING_ONLINE:
            dev.hit_rounds += 1
            if dev.hit_rounds >= config.online_confirm_rounds:
                _promote_online(dev, now, config.online_confirm_rounds, events, p)

    if freeze_miss:
        return StepResult(devices=out, events=events, observer_streak=new_streak)

    for h, dev in out.items():
        if h in seen:
            continue
        if dev.state == ONLINE:
            dev.miss_rounds = 1
            dev.hit_rounds = 0
            if dev.miss_rounds >= config.offline_confirm_rounds:
                _mark_offline(dev, now, config.offline_confirm_rounds, events)
            else:
                dev.state = PENDING_OFFLINE
                dev.last_change_at = now
        elif dev.state == PENDING_OFFLINE:
            dev.miss_rounds += 1
            if dev.miss_rounds >= config.offline_confirm_rounds:
                _mark_offline(dev, now, config.offline_confirm_rounds, events)
        elif dev.state == PENDING_ONLINE:
            dev.state = OFFLINE
            dev.hit_rounds = 0
            dev.last_change_at = now

    return StepResult(devices=out, events=events, observer_streak=new_streak)
