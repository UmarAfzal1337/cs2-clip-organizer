"""Tests for CS2 GSI live event ingestion, spectator filtering, weapon & clutch tracking."""

from __future__ import annotations

from cs2_clip_organizer.gsi_tracker import GSITracker


def _payload(
    *,
    token: str = "secret",
    provider_id: str = "1001",
    player_id: str = "1001",
    map_name: str = "de_mirage",
    round_num: int = 8,
    phase: str = "live",
    win_team: str = "",
    team: str = "CT",
    health: int = 100,
    round_kills: int = 0,
    round_killhs: int = 0,
    weapon: str = "weapon_ak47",
    allplayers: dict | None = None,
) -> dict:
    data = {
        "auth": {"token": token},
        "provider": {"steamid": provider_id},
        "map": {"name": map_name, "round": round_num, "team_ct": {"score": 5}, "team_t": {"score": 3}},
        "round": {"phase": phase, **({"win_team": win_team} if win_team else {})},
        "player": {
            "steamid": player_id,
            "name": "Creator",
            "team": team,
            "state": {"health": health, "round_kills": round_kills, "round_killhs": round_killhs},
            "weapons": {"weapon_0": {"name": weapon, "state": "active"}},
        },
    }
    if allplayers is not None:
        data["allplayers"] = allplayers
    return data


def test_gsi_tracks_multikill_weapon_and_window_matching():
    tracker = GSITracker(expected_token="secret")
    t0 = 1_700_000_000.0

    # Round 8: 3 kills (2 with AK47, 1 with Deagle)
    tracker.process_payload(_payload(round_kills=1, round_killhs=1, weapon="weapon_ak47"), now=t0)
    tracker.process_payload(_payload(round_kills=2, round_killhs=1, weapon="weapon_ak47"), now=t0 + 4)
    tracker.process_payload(_payload(round_kills=3, round_killhs=2, weapon="weapon_deagle"), now=t0 + 9)

    meta = tracker.query_clip_window(clip_end_ts=t0 + 12, duration_seconds=30.0, clip_date="2026-12-25")
    assert meta is not None
    assert meta.map_name == "Mirage"
    assert meta.kills == 3
    assert meta.headshots == 2
    assert meta.weapon == "AK47"
    assert meta.weapons == ["AK47", "Deagle"]
    assert meta.date == "2026-12-25"
    assert meta.clutch == ""


def test_gsi_ignores_spectated_teammate_kills():
    tracker = GSITracker(expected_token="secret")
    t0 = 1_700_000_000.0

    # Local player is 1001, spectating teammate 2002 getting a 4K
    tracker.process_payload(_payload(provider_id="1001", player_id="2002", round_kills=1), now=t0)
    tracker.process_payload(_payload(provider_id="1001", player_id="2002", round_kills=4), now=t0 + 5)

    meta = tracker.query_clip_window(clip_end_ts=t0 + 8, duration_seconds=20.0)
    assert meta is not None
    assert meta.map_name == "Mirage"
    assert meta.kills == 0


def test_gsi_detects_exact_1v3_clutch():
    tracker = GSITracker(expected_token="secret")
    t0 = 1_700_000_100.0

    # Last CT alive vs 3 Ts
    p_1v3 = {
        "1001": {"team": "CT", "state": {"health": 42}},
        "e1": {"team": "T", "state": {"health": 100}},
        "e2": {"team": "T", "state": {"health": 100}},
        "e3": {"team": "T", "state": {"health": 100}},
    }
    p_1v2 = {**p_1v3, "e1": {"team": "T", "state": {"health": 0}}}
    p_1v1 = {**p_1v2, "e2": {"team": "T", "state": {"health": 0}}}

    tracker.process_payload(_payload(map_name="de_inferno", round_num=12, round_kills=1, weapon="weapon_awp", allplayers=p_1v3), now=t0)
    tracker.process_payload(_payload(map_name="de_inferno", round_num=12, round_kills=2, weapon="weapon_awp", allplayers=p_1v2), now=t0 + 3)
    tracker.process_payload(_payload(map_name="de_inferno", round_num=12, round_kills=3, weapon="weapon_awp", allplayers=p_1v1), now=t0 + 7)
    tracker.process_payload(
        _payload(map_name="de_inferno", round_num=12, phase="over", win_team="CT", health=42, round_kills=3, weapon="weapon_awp"),
        now=t0 + 9,
    )

    meta = tracker.query_clip_window(clip_end_ts=t0 + 11, duration_seconds=30.0, clip_date="2026-12-25")
    assert meta is not None
    assert meta.map_name == "Inferno"
    assert meta.kills == 3
    assert meta.weapon == "AWP"
    assert meta.clutch == "1v3Clutch"


def test_gsi_rejects_wrong_token():
    tracker = GSITracker(expected_token="correct")
    res = tracker.process_payload(_payload(token="wrong", round_kills=2))
    assert res["accepted"] is False
    assert tracker.get_status()["buffered_kills_count"] == 0
