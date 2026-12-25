"""CS2 Game State Integration (GSI) live tracker and clip time-window matcher."""

from __future__ import annotations

import threading
import time
from collections import Counter, deque
from datetime import datetime
from typing import Any

from .cs2_constants import format_clutch_label, normalize_map_name, normalize_weapon_name
from .models import ClipMetadata, KillEvent


class GSITracker:
    """
    Receives real-time CS2 Game State Integration JSON payloads, maintains a
    rolling timeline of kills/weapons/rounds/clutches, and resolves metadata
    for newly saved clips based on their recording time window.
    """

    def __init__(self, expected_token: str = "", retention_seconds: int = 900) -> None:
        self.expected_token = expected_token
        self.retention_seconds = retention_seconds
        self._lock = threading.RLock()

        # Live match state
        self.last_heartbeat: float | None = None
        self.current_map_raw: str = ""
        self.current_map: str = "Unknown"
        self.current_round: int = 0
        self.round_phase: str = ""
        self.player_name: str = ""
        self.player_steamid: str = ""
        self.player_team: str = ""
        self.active_weapon: str = ""
        self.score_ct: int = 0
        self.score_t: int = 0

        # Per-round tracking
        self._prev_round_kills: int = 0
        self._prev_round_killhs: int = 0
        self._prev_round_num: int = -1
        self._prev_map_raw: str = ""
        self._last_non_grenade_weapon: str = ""

        # Clutch state per round
        # Maps round_num -> {"max_enemies_1vX": int, "won": bool, "ts": float, "exact": bool}
        self._round_clutch: dict[int, dict[str, Any]] = {}
        self._current_round_clutch_max: int = 0
        self._current_round_clutch_exact: bool = False
        self._was_alive_at_round_end: bool = False

        # Rolling history
        self._kills: deque[KillEvent] = deque(maxlen=500)
        self._map_history: deque[tuple[float, str, int]] = deque(maxlen=2000)

    def _prune(self, now: float) -> None:
        cutoff = now - self.retention_seconds
        while self._kills and self._kills[0].timestamp < cutoff:
            self._kills.popleft()
        while self._map_history and self._map_history[0][0] < cutoff:
            self._map_history.popleft()

    @staticmethod
    def _extract_active_weapon(player: dict[str, Any]) -> str:
        weapons = player.get("weapons") or {}
        if not isinstance(weapons, dict):
            return ""
        # Prefer weapon with state == "active"
        for w in weapons.values():
            if isinstance(w, dict) and w.get("state") == "active":
                return normalize_weapon_name(w.get("name", ""))
        # Fallback: weapon currently reloading
        for w in weapons.values():
            if isinstance(w, dict) and w.get("state") == "reloading":
                return normalize_weapon_name(w.get("name", ""))
        return ""

    @staticmethod
    def _count_alive_by_team(allplayers: dict[str, Any]) -> dict[str, int]:
        counts = {"CT": 0, "T": 0}
        for pdata in allplayers.values():
            if not isinstance(pdata, dict):
                continue
            team = str(pdata.get("team", "")).upper()
            state = pdata.get("state") or {}
            health = int(state.get("health", 0) or 0)
            if team in counts and health > 0:
                counts[team] += 1
        return counts

    def process_payload(self, payload: dict[str, Any], now: float | None = None) -> dict[str, Any]:
        """Ingest one CS2 GSI JSON payload. Returns summary of any newly recorded events."""
        ts = now if now is not None else time.time()

        # Optional auth token check
        if self.expected_token:
            auth = payload.get("auth") or {}
            if auth.get("token") and auth.get("token") != self.expected_token:
                return {"accepted": False, "reason": "invalid_token"}

        with self._lock:
            self.last_heartbeat = ts
            self._prune(ts)

            provider = payload.get("provider") or {}
            provider_steamid = str(provider.get("steamid", "") or "")
            if provider_steamid:
                self.player_steamid = provider_steamid

            map_info = payload.get("map") or {}
            round_info = payload.get("round") or {}
            player = payload.get("player") or {}
            allplayers = payload.get("allplayers") or {}

            # Update map & score
            map_raw = str(map_info.get("name", "") or "")
            if map_raw:
                if map_raw != self._prev_map_raw:
                    # Map changed: reset round counters
                    self._prev_map_raw = map_raw
                    self._prev_round_num = -1
                    self._prev_round_kills = 0
                    self._prev_round_killhs = 0
                    self._current_round_clutch_max = 0
                    self._current_round_clutch_exact = False
                self.current_map_raw = map_raw
                self.current_map = normalize_map_name(map_raw)

            team_ct = map_info.get("team_ct") or {}
            team_t = map_info.get("team_t") or {}
            if "score" in team_ct:
                self.score_ct = int(team_ct.get("score") or 0)
            if "score" in team_t:
                self.score_t = int(team_t.get("score") or 0)

            round_num = int(map_info.get("round", self.current_round) or 0)
            phase = str(round_info.get("phase", "") or "")
            if round_num != self._prev_round_num:
                self._prev_round_num = round_num
                self._prev_round_kills = 0
                self._prev_round_killhs = 0
                self._current_round_clutch_max = 0
                self._current_round_clutch_exact = False
                self._was_alive_at_round_end = False

            self.current_round = round_num
            self.round_phase = phase

            if self.current_map != "Unknown":
                self._map_history.append((ts, self.current_map, round_num))

            # Filter out spectated players: only count kills when `player.steamid` matches `provider.steamid`
            # (or when provider_steamid is absent in synthetic/custom payloads).
            p_steamid = str(player.get("steamid", "") or "")
            is_local_player = (
                not provider_steamid
                or not p_steamid
                or p_steamid == provider_steamid
            )

            recorded_kills: list[KillEvent] = []

            if is_local_player and player:
                if player.get("name"):
                    self.player_name = str(player["name"])
                if player.get("team"):
                    self.player_team = str(player["team"]).upper()

                active_weapon = self._extract_active_weapon(player)
                if active_weapon:
                    self.active_weapon = active_weapon
                    if active_weapon not in {"C4", "Flash", "Smoke", "Decoy"}:
                        self._last_non_grenade_weapon = active_weapon

                state = player.get("state") or {}
                health = int(state.get("health", 0) or 0)
                round_kills = int(state.get("round_kills", 0) or 0)
                round_killhs = int(state.get("round_killhs", 0) or 0)

                # Track exact 1vX clutch if `allplayers` is available (GOTV/demo/custom server)
                alive_teammates: int | None = None
                alive_enemies: int | None = None
                if isinstance(allplayers, dict) and allplayers and self.player_team in {"CT", "T"}:
                    counts = self._count_alive_by_team(allplayers)
                    enemy_team = "T" if self.player_team == "CT" else "CT"
                    alive_teammates = counts[self.player_team]
                    alive_enemies = counts[enemy_team]
                    if health > 0 and alive_teammates == 1 and alive_enemies >= 1 and phase == "live":
                        if alive_enemies > self._current_round_clutch_max:
                            self._current_round_clutch_max = alive_enemies
                            self._current_round_clutch_exact = True

                # Detect round kill increments
                if round_kills < self._prev_round_kills:
                    # Round reset or warmup restart
                    self._prev_round_kills = round_kills
                    self._prev_round_killhs = round_killhs
                elif round_kills > self._prev_round_kills:
                    delta_kills = round_kills - self._prev_round_kills
                    delta_hs = max(0, round_killhs - self._prev_round_killhs)
                    weapon_used = self.active_weapon or self._last_non_grenade_weapon

                    for idx in range(delta_kills):
                        is_hs = idx < delta_hs
                        event = KillEvent(
                            timestamp=ts,
                            map_name=self.current_map,
                            round_num=round_num,
                            weapon=weapon_used,
                            headshot=is_hs,
                            round_kills_total=self._prev_round_kills + idx + 1,
                            alive_teammates=alive_teammates,
                            alive_enemies=alive_enemies,
                        )
                        self._kills.append(event)
                        recorded_kills.append(event)

                    self._prev_round_kills = round_kills
                    self._prev_round_killhs = round_killhs

                # Record clutch outcome when round ends
                win_team = str(round_info.get("win_team", "") or "").upper()
                if phase == "over" and win_team and self.player_team:
                    self._was_alive_at_round_end = health > 0
                    if win_team == self.player_team and self._was_alive_at_round_end:
                        if self._current_round_clutch_exact and self._current_round_clutch_max >= 1:
                            self._round_clutch[round_num] = {
                                "label": f"1v{self._current_round_clutch_max}Clutch",
                                "exact": True,
                                "ts": ts,
                            }
                        elif (
                            not allplayers
                            and round_kills >= 3
                            and round_info.get("bomb") in {"defused", "exploded"}
                        ):
                            # Live matchmaking doesn't expose `allplayers`, so tag high-impact
                            # bomb-objective round-winning multi-kills as probable Clutch.
                            self._round_clutch[round_num] = {
                                "label": "Clutch",
                                "exact": False,
                                "ts": ts,
                            }

            return {
                "accepted": True,
                "map": self.current_map,
                "round": self.current_round,
                "new_kills": len(recorded_kills),
            }

    def query_clip_window(
        self,
        clip_end_ts: float,
        duration_seconds: float,
        clip_date: str | None = None,
        pad_before: float = 3.0,
        pad_after: float = 2.0,
    ) -> ClipMetadata | None:
        """
        Look up what happened in CS2 during `[clip_end_ts - duration_seconds, clip_end_ts]`.
        Returns None if GSI had no activity overlapping the clip window.
        """
        start_ts = clip_end_ts - max(duration_seconds, 5.0) - pad_before
        end_ts = clip_end_ts + pad_after

        with self._lock:
            window_kills = [k for k in self._kills if start_ts <= k.timestamp <= end_ts]
            window_maps = [m for m in self._map_history if start_ts <= m[0] <= end_ts]

            if not window_kills and not window_maps:
                return None

            # Determine map (prefer kills' map, then most frequent map in window)
            if window_kills:
                map_name = Counter(k.map_name for k in window_kills if k.map_name != "Unknown").most_common(1)
                resolved_map = map_name[0][0] if map_name else self.current_map
            else:
                resolved_map = Counter(m[1] for m in window_maps).most_common(1)[0][0]

            # Primary weapon: most frequent weapon among kills (tie-break by last kill)
            weapons_in_order = [k.weapon for k in window_kills if k.weapon]
            primary_weapon = ""
            unique_weapons: list[str] = []
            if weapons_in_order:
                counts = Counter(weapons_in_order)
                max_count = max(counts.values())
                # Pick last weapon that achieved max_count
                for w in reversed(weapons_in_order):
                    if counts[w] == max_count:
                        primary_weapon = w
                        break
                seen: set[str] = set()
                for w in weapons_in_order:
                    if w not in seen:
                        seen.add(w)
                        unique_weapons.append(w)

            # Determine round number & clutch status
            rounds_in_window = [k.round_num for k in window_kills] or [m[2] for m in window_maps]
            primary_round = Counter(rounds_in_window).most_common(1)[0][0] if rounds_in_window else None

            clutch_label = ""
            for rnum in set(rounds_in_window):
                cinfo = self._round_clutch.get(rnum)
                if cinfo and cinfo.get("label"):
                    clutch_label = format_clutch_label(cinfo["label"])
                    break
            # Also check if player is currently in an active 1vX kill sequence in this window
            if not clutch_label and window_kills:
                max_1vx = max(
                    (
                        k.alive_enemies or 0
                        for k in window_kills
                        if k.alive_teammates == 1 and (k.alive_enemies or 0) >= 1
                    ),
                    default=0,
                )
                if max_1vx >= 1 and len(window_kills) >= max_1vx:
                    clutch_label = f"1v{max_1vx}Clutch"

            date_str = clip_date or datetime.fromtimestamp(clip_end_ts).strftime("%Y-%m-%d")
            headshots = sum(1 for k in window_kills if k.headshot)

            return ClipMetadata(
                map_name=resolved_map or "Unknown",
                kills=len(window_kills),
                headshots=headshots,
                weapon=primary_weapon,
                weapons=unique_weapons,
                date=date_str,
                clutch=clutch_label,
                round_num=primary_round,
                source="gsi",
                confidence=1.0,
                notes=f"Matched {len(window_kills)} kill(s) from live CS2 GSI",
            )

    def get_status(self) -> dict[str, Any]:
        """Return live telemetry snapshot for the dashboard."""
        with self._lock:
            now = time.time()
            connected = (
                self.last_heartbeat is not None
                and (now - self.last_heartbeat) < 30.0
            )
            recent_kills = [k.model_dump() for k in list(self._kills)[-15:]]
            return {
                "connected": connected,
                "last_heartbeat": self.last_heartbeat,
                "seconds_since_heartbeat": (
                    round(now - self.last_heartbeat, 1) if self.last_heartbeat else None
                ),
                "map": self.current_map,
                "round": self.current_round,
                "round_phase": self.round_phase,
                "score_ct": self.score_ct,
                "score_t": self.score_t,
                "player_name": self.player_name,
                "player_team": self.player_team,
                "active_weapon": self.active_weapon,
                "buffered_kills_count": len(self._kills),
                "recent_kills": list(reversed(recent_kills)),
            }
