"""State machine tests — DESIGN.md §11 matrix (13 cases)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from state import (
    Event,
    PeerSnapshot,
    StepConfig,
    StepResult,
    step,
)

FIXTURE = Path(__file__).parent / "fixtures" / "peer_list_2.6.4.json"

CFG = StepConfig(
    offline_confirm_rounds=2,
    online_confirm_rounds=1,
    monitor_public_servers=False,
)


def peer(
    hostname: str,
    peer_id: str = "1",
    ipv4: str = "10.126.126.10",
    cost: str = "p2p",
    lat_ms: str = "1.00",
    loss_rate: str = "0.0%",
    version: str = "2.6.4-8428a89d",
    cidr: str = "",
) -> PeerSnapshot:
    return PeerSnapshot(
        hostname=hostname,
        peer_id=peer_id,
        ipv4=ipv4,
        cidr=cidr or (f"{ipv4}/24" if ipv4 else ""),
        cost=cost,
        lat_ms=lat_ms,
        loss_rate=loss_rate,
        version=version,
    )


def types_of(events: list[Event]) -> list[str]:
    return [e.type for e in events]


def by_type(events: list[Event], typ: str) -> list[Event]:
    return [e for e in events if e.type == typ]


def baseline(peers: list[PeerSnapshot], now: int = 1000) -> dict:
    result = step({}, peers, CFG, now=now, observer_streak=0)
    assert types_of(result.events) == []
    return result.devices


def apply(
    devices: dict,
    peers: list[PeerSnapshot] | None,
    *,
    now: int = 2000,
    observer_streak: int = 0,
    config: StepConfig | None = None,
) -> StepResult:
    return step(
        copy.deepcopy(devices),
        peers,
        config or CFG,
        now=now,
        observer_streak=observer_streak,
    )


def test_1_offline_confirm_notifies_only_after_threshold():
    devices = baseline([peer("office-pc", "100"), peer("home-nas", "200")])
    r1 = apply(devices, [peer("home-nas", "200")], now=2000)
    assert r1.devices["office-pc"].state == "PENDING_OFFLINE"
    assert r1.devices["office-pc"].miss_rounds == 1
    assert by_type(r1.events, "offline") == []

    r2 = apply(r1.devices, [peer("home-nas", "200")], now=3000)
    assert r2.devices["office-pc"].state == "OFFLINE"
    assert r2.devices["office-pc"].miss_rounds >= 2
    offs = by_type(r2.events, "offline")
    assert len(offs) == 1
    assert offs[0].hostname == "office-pc"
    assert offs[0].detail.get("confirm_rounds") == 2


def test_2_online_confirm_counts_hits():
    cfg = StepConfig(offline_confirm_rounds=2, online_confirm_rounds=2)
    devices = baseline([peer("office-pc", "100")], now=1000)
    gone = apply(devices, [], now=2000, config=cfg)
    gone = apply(gone.devices, [], now=3000, config=cfg)
    assert gone.devices["office-pc"].state == "OFFLINE"

    r1 = apply(gone.devices, [peer("office-pc", "100")], now=4000, config=cfg)
    assert r1.devices["office-pc"].state == "PENDING_ONLINE"
    assert r1.devices["office-pc"].hit_rounds == 1
    assert by_type(r1.events, "online") == []

    r2 = apply(r1.devices, [peer("office-pc", "100")], now=5000, config=cfg)
    assert r2.devices["office-pc"].state == "ONLINE"
    ons = by_type(r2.events, "online")
    assert len(ons) == 1 and ons[0].hostname == "office-pc"


def test_3_pending_offline_flap_absorbed():
    devices = baseline([peer("office-pc", "100"), peer("home-nas", "200")])
    r1 = apply(devices, [peer("home-nas", "200")])
    assert r1.devices["office-pc"].state == "PENDING_OFFLINE"
    r2 = apply(r1.devices, [peer("office-pc", "100"), peer("home-nas", "200")])
    assert r2.devices["office-pc"].state == "ONLINE"
    assert r2.devices["office-pc"].miss_rounds == 0
    assert by_type(r2.events, "offline") == []
    assert by_type(r2.events, "online") == []


def test_4_pending_online_disappear_returns_offline_without_notify():
    cfg = StepConfig(offline_confirm_rounds=2, online_confirm_rounds=2)
    devices = baseline([peer("office-pc", "100")])
    gone = apply(devices, [], now=2000, config=cfg)
    gone = apply(gone.devices, [], now=3000, config=cfg)
    assert gone.devices["office-pc"].state == "OFFLINE"

    r1 = apply(gone.devices, [peer("office-pc", "100")], now=4000, config=cfg)
    assert r1.devices["office-pc"].state == "PENDING_ONLINE"
    r2 = apply(r1.devices, [], now=5000, config=cfg)
    assert r2.devices["office-pc"].state == "OFFLINE"
    assert r2.devices["office-pc"].hit_rounds == 0
    assert by_type(r2.events, "online") == []
    assert by_type(r2.events, "offline") == []


def test_5_new_device_after_baseline_follows_online_confirm():
    devices = baseline([peer("office-pc", "100")])
    r = apply(devices, [peer("office-pc", "100"), peer("windows-pc", "900")])
    assert r.devices["windows-pc"].state == "ONLINE"
    ons = by_type(r.events, "online")
    assert [e.hostname for e in ons] == ["windows-pc"]
    assert by_type(r.events, "offline") == []


def test_6_cold_start_baseline_all_online_zero_events():
    peers = [peer("office-pc", "100"), peer("home-nas", "200"), peer("linux-box", "1", cost="Local")]
    r = step({}, peers, CFG, now=1000, observer_streak=0)
    assert "linux-box" not in r.devices
    assert set(r.devices) == {"office-pc", "home-nas"}
    assert all(d.state == "ONLINE" for d in r.devices.values())
    assert r.events == []


def test_7_hot_restart_continues_comparison():
    devices = baseline([peer("office-pc", "100"), peer("home-nas", "200")])
    assert devices  # non-empty = not baseline
    r = apply(devices, [peer("home-nas", "200")])
    assert r.devices["office-pc"].state == "PENDING_OFFLINE"
    assert by_type(r.events, "offline") == []


def test_8_process_restart_same_hostname_new_id_no_up_down():
    devices = baseline([peer("office-pc", "100")])
    r = apply(devices, [peer("office-pc", "999")])
    assert r.devices["office-pc"].state == "ONLINE"
    assert r.devices["office-pc"].peer_id == "999"
    restarts = by_type(r.events, "process_restart")
    assert len(restarts) == 1 and restarts[0].hostname == "office-pc"
    assert by_type(r.events, "online") == []
    assert by_type(r.events, "offline") == []


def test_8b_pending_online_id_change_still_confirms_online():
    cfg = StepConfig(offline_confirm_rounds=2, online_confirm_rounds=2)
    devices = baseline([peer("office-pc", "100")])
    gone = apply(devices, [], now=2000, config=cfg)
    gone = apply(gone.devices, [], now=3000, config=cfg)
    r1 = apply(gone.devices, [peer("office-pc", "100")], now=4000, config=cfg)
    assert r1.devices["office-pc"].state == "PENDING_ONLINE"
    r2 = apply(r1.devices, [peer("office-pc", "777")], now=5000, config=cfg)
    assert r2.devices["office-pc"].peer_id == "777"
    assert r2.devices["office-pc"].state == "ONLINE"
    assert by_type(r2.events, "process_restart")
    assert by_type(r2.events, "online")


def test_9_public_server_switch_on_does_not_backfill_online():
    ps = peer("PublicServer_demo-relay-3", "166", ipv4="", lat_ms="35.00")
    office = peer("office-pc", "100")
    devices = baseline([ps, office])
    assert devices["PublicServer_demo-relay-3"].state == "ONLINE"
    assert devices["PublicServer_demo-relay-3"].is_public_server == 1
    assert devices["PublicServer_demo-relay-3"].monitored == 0

    on = StepConfig(monitor_public_servers=True)
    r = apply(devices, [ps, office], config=on)
    assert r.devices["PublicServer_demo-relay-3"].monitored == 1
    assert r.devices["PublicServer_demo-relay-3"].state == "ONLINE"
    assert by_type(r.events, "online") == []


def test_10_poll_failure_none_does_not_advance_miss():
    devices = baseline([peer("office-pc", "100")])
    original = copy.deepcopy(devices)
    r = apply(devices, None)
    assert r.devices["office-pc"].state == "ONLINE"
    assert r.devices["office-pc"].miss_rounds == original["office-pc"].miss_rounds
    assert r.events == []
    assert r.observer_streak == 0


def test_11_observer_protection_threshold_and_two_rounds():
    """N=5, threshold max(2, ceil(2.5))=3. Three missing for 2 rounds freeze miss."""
    names = ["a", "b", "c", "d", "e"]
    peers = [peer(n, str(i)) for i, n in enumerate(names)]
    devices = baseline(peers)
    present = [peer("d", "3"), peer("e", "4")]  # a,b,c missing = 3

    r1 = apply(devices, present, observer_streak=0)
    assert r1.observer_streak == 1
    assert r1.devices["a"].state == "ONLINE"
    assert r1.devices["a"].miss_rounds == 0
    assert by_type(r1.events, "observer_degraded") == []
    assert by_type(r1.events, "offline") == []

    r2 = apply(r1.devices, present, observer_streak=r1.observer_streak)
    assert r2.observer_streak == 2
    assert r2.devices["a"].state == "ONLINE"
    assert by_type(r2.events, "observer_degraded")
    assert by_type(r2.events, "offline") == []

    # recover below threshold: 1 missing → normal miss path
    four = [peer(n, str(i)) for i, n in enumerate(names) if n != "a"]
    r3 = apply(r2.devices, four, observer_streak=r2.observer_streak)
    assert r3.observer_streak == 0
    assert r3.devices["a"].state == "PENDING_OFFLINE"
    assert r3.devices["a"].miss_rounds == 1


def test_12_local_cost_row_is_ignored():
    local = peer("linux-box", "3483113166", ipv4="10.126.126.3", cost="Local", lat_ms="-", loss_rate="-")
    office = peer("office-pc", "100", ipv4="10.126.126.4")
    r = step({}, [local, office], CFG, now=1000, observer_streak=0)
    assert "linux-box" not in r.devices
    assert "office-pc" in r.devices


def test_13_real_2_6_4_fixture_string_shapes():
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(raw, list) and len(raw) >= 8
    peers = [PeerSnapshot.from_dict(row) for row in raw]
    local = [p for p in peers if p.cost == "Local"]
    assert local and local[0].lat_ms == "-" and local[0].loss_rate == "-"
    relays = [p for p in peers if p.hostname.startswith("PublicServer_")]
    assert relays and all(p.ipv4 == "" for p in relays)
    assert any(p.loss_rate.endswith("%") for p in peers)
    # documented string form "21.0%" must be stored as-is, never parsed to float
    extra = peer("office-pc", "100", loss_rate="21.0%", lat_ms="12.67")
    r = step({}, [extra], CFG, now=1, observer_streak=0)
    assert r.devices["office-pc"].loss_rate == "21.0%"
    assert r.devices["office-pc"].lat_ms == "12.67"
    r2 = step({}, peers, CFG, now=2, observer_streak=0)
    assert "linux-box" not in r2.devices
    assert r2.devices["PublicServer_demo-relay-3"].is_public_server == 1
    assert r2.devices["PublicServer_demo-relay-3"].monitored == 0
    assert r2.devices["office-pc"].state == "ONLINE"
    assert r2.events == []
