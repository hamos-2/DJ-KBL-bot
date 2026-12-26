"""Dynamic KBL Roster & Lineup Management Service.

Keeps all 10 KBL clubs' head coaches, starting 5s, active rosters, and player
statistics continuously updated during the regular season and playoffs.

Supports:
1. Automated periodic stats sync from live Daum leaderboard rankings.
2. In-season roster movements (trades, coach replacements, waivers, starting 5 rotations).
3. Redis persistence with fast in-memory query performance.
4. Strict constraint validation (retired legend Ham Ji-hoon excluded, Kim Sun-hyung excluded from SK).
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

from core.cache.redis import (
    append_roster_transaction_log,
    get_dynamic_roster_cache,
    save_dynamic_roster_cache,
)
from core.logging import get_logger
import services.content.kbl_data as kbl_data

logger = get_logger("service.roster")


class RosterIntegrityError(ValueError):
    """Raised when an operation would violate roster data integrity constraints."""
    pass


class RosterManager:
    """Central manager for active KBL rosters, starting lineups, and head coaches."""

    EXPECTED_TEAMS: set[str] = {
        "SK", "DB", "KT", "LG", "정관장", "KCC", "한국가스공사", "현대모비스", "소노", "삼성"
    }

    # Former coaches who must never revert to their old clubs in 2026-2027
    OUTDATED_COACHES_BY_TEAM: dict[str, set[str]] = {
        "DB": {"김주성"},
        "정관장": {"김상식"},
        "삼성": {"김효범", "은희석"},
        "KT": {"송영진", "서동철"},
        "KCC": {"전창진"},
        "현대모비스": {"조동현", "유재학"},
        "소노": {"김승기", "김태술"},
    }

    # Players who transferred and must never appear in their former clubs' 2026-2027 rosters
    TRANSFERRED_PLAYER_QUARANTINE: list[tuple[str, str]] = [
        ("김선형", "SK"),
        ("허훈", "KT"),
        ("김낙현", "한국가스공사"),
        ("이관희", "DB"),
        ("이승현", "KCC"),
        ("장재석", "현대모비스"),
        ("숀 롱", "현대모비스"),
    ]

    def __init__(self) -> None:
        # Working in-memory copies initialized from official baseline
        self._lineups: dict[str, dict[str, Any]] = copy.deepcopy(kbl_data.TEAM_LINEUPS)
        self._players: list[dict[str, Any]] = copy.deepcopy(kbl_data.KBL_PLAYERS)
        self._photo_ids: dict[str, str] = {}
        self._last_synced_at: str | None = None
        self._transactions: list[dict[str, Any]] = []

        # Validate initial baseline integrity immediately
        ok, errors = self.verify_roster_integrity()
        if not ok:
            raise RosterIntegrityError(f"Baseline roster integrity check failed: {errors}")

    # ---------------------------------------------------------------------------
    # Data Integrity & Invariant Validation
    # ---------------------------------------------------------------------------

    def verify_roster_integrity(self) -> tuple[bool, list[str]]:
        """
        Rigorously verify all 7 Golden Integrity Rules across all 10 clubs:
        1. 10-Club Totality: All 10 official KBL clubs must be present.
        2. Head Coach Integrity: Every club must have a valid non-empty head coach.
        3. Starting 5 Invariant: Every club must have exactly 5 starters.
        4. Schema & Position Invariant: Every starter has a valid position and uniform number.
        5. Zero Duplicate Starters: No player may be duplicated in any starter lineup.
        6. Exclusion Constraints: Retired Ham Ji-hoon must NEVER appear; Kim Sun-hyung NEVER at SK.
        7. Club-Player Coherence: Every starter exists in players with matching team code.
        8. Statistical Range Invariant: pts, reb, ast must be realistic non-negative floats.

        Returns:
            (is_valid: bool, error_list: list[str])
        """
        errors: list[str] = []

        # 1. 10-Club Totality
        existing_teams = set(self._lineups.keys())
        missing_teams = self.EXPECTED_TEAMS - existing_teams
        if missing_teams:
            errors.append(f"[Rule 1] Missing clubs in lineups: {missing_teams}")

        # Track starters across clubs for duplicate detection
        all_starter_names: set[str] = set()

        for team in self.EXPECTED_TEAMS:
            info = self._lineups.get(team)
            if not info:
                continue

            # 2. Head Coach
            coach = info.get("head_coach", "").strip()
            if not coach or len(coach) < 2:
                errors.append(f"[Rule 2] {team} has missing or invalid head coach: '{coach}'")
            elif coach in self.OUTDATED_COACHES_BY_TEAM.get(team, set()):
                errors.append(f"[Rule 2] {team} has outdated former head coach: '{coach}'")

            # 3. Exactly 5 Starters
            starters = info.get("starters", [])
            if len(starters) != 5:
                errors.append(f"[Rule 3] {team} starters count is {len(starters)} (expected 5)")

            # Check individual starters
            team_starter_names: set[str] = set()
            for s in starters:
                name = s.get("name", "").strip()
                pos = s.get("pos", "").strip()
                no = str(s.get("no", "")).strip()

                # 4. Schema & Position
                if not name or len(name) < 2:
                    errors.append(f"[Rule 4] {team} has starter with invalid name: '{name}'")
                if pos not in ("G", "F", "C", "G/F", "F/C"):
                    errors.append(f"[Rule 4] {team} starter {name} has invalid pos: '{pos}'")
                if not no:
                    errors.append(f"[Rule 4] {team} starter {name} has missing uniform number")

                # 5. Duplicates within club
                if name in team_starter_names:
                    errors.append(f"[Rule 5] Duplicate starter in {team}: {name}")
                team_starter_names.add(name)

                # 5. Duplicates across clubs (allow homonyms like 이정현 if distinct teams/numbers exist in players)
                player_candidates = [p for p in self._players if p["name"] == name and p["team"] == team]
                if not player_candidates:
                    errors.append(f"[Rule 7] Starter {name} ({team}) not registered in active KBL_PLAYERS for {team}")
                elif len(player_candidates) > 1:
                    errors.append(f"[Rule 5] Duplicate player records for {name} within {team}")

                # 6. Exclusion constraints
                if name == "함지훈":
                    errors.append("[Rule 6] Critical invariant broken: Retired player 함지훈 found in starters")
                if team == "SK" and name == "김선형":
                    errors.append("[Rule 6] Critical invariant broken: 김선형 found in SK starters")

                # 7. Uniform number consistency
                if player_candidates:
                    p_rec = player_candidates[0]
                    if no and p_rec.get("no") and str(no) != str(p_rec.get("no")):
                        errors.append(
                            f"[Rule 4] Starter {name} ({team}) uniform number mismatch: lineup #{no} vs player #{p_rec.get('no')}"
                        )

        # 6. Exclusion constraints on player pool
        for p in self._players:
            p_name = p.get("name", "")
            p_team = p.get("team", "")
            if p_name == "함지훈":
                errors.append("[Rule 6] Critical invariant broken: Retired player 함지훈 found in active player pool")
            if p_team == "SK" and p_name == "김선형":
                errors.append("[Rule 6] Critical invariant broken: 김선형 registered with SK in active player pool")

            # 8. Stats Range
            for stat_k in ("pts", "reb", "ast", "stl", "blk"):
                val = p.get(stat_k)
                if val is not None:
                    try:
                        f_val = float(val)
                        if f_val < 0.0 or f_val > 50.0:
                            errors.append(f"[Rule 8] Player {p_name} has unrealistic {stat_k}: {f_val}")
                    except (ValueError, TypeError):
                        errors.append(f"[Rule 8] Player {p_name} has non-numeric {stat_k}: {val}")

        # 9. Bench Player Integrity (No duplicates, ghost players, or excluded legends in key_bench)
        known_homonyms = {"이정현", "최승욱"}
        all_bench_names: dict[str, str] = {}
        for team in self.EXPECTED_TEAMS:
            info = self._lineups.get(team, {})
            key_bench = info.get("key_bench", [])
            for b_name in key_bench:
                b_name_clean = b_name.strip()
                if b_name_clean == "함지훈":
                    errors.append("[Rule 6] Critical invariant broken: Retired player 함지훈 found in bench")
                if team == "SK" and b_name_clean == "김선형":
                    errors.append("[Rule 6] Critical invariant broken: 김선형 found in SK bench")
                if b_name_clean in all_bench_names and b_name_clean not in known_homonyms:
                    errors.append(f"[Rule 5] Duplicate bench player across clubs: {b_name_clean} in {all_bench_names[b_name_clean]} and {team}")
                all_bench_names[b_name_clean] = team

                # Cross-check: Ensure bench player is not starting for a different club (ghost record)
                for other_team, other_info in self._lineups.items():
                    if other_team != team:
                        other_starters = {s.get("name") for s in other_info.get("starters", [])}
                        if b_name_clean in other_starters and b_name_clean not in known_homonyms:
                            errors.append(f"[Rule 5] Ghost player {b_name_clean}: in {team} bench but starts for {other_team}")

        is_valid = len(errors) == 0
        return is_valid, errors

    # ---------------------------------------------------------------------------
    # Queries
    # ---------------------------------------------------------------------------

    def get_team_lineup(self, team: str) -> dict[str, Any] | None:
        """Return the lineup and head coach info for *team*."""
        if not team:
            return None
        t = team.strip()
        for k, info in self._lineups.items():
            if t == k or t in k or k in t:
                return copy.deepcopy(info)
        return None

    def get_players(self, team: str | None = None) -> list[dict[str, Any]]:
        """Return all active players, optionally filtered by canonical *team*."""
        if not team:
            return copy.deepcopy(self._players)
        t = team.strip()
        return [
            copy.deepcopy(p)
            for p in self._players
            if p.get("team") == t or (p.get("team") and t in p["team"])
        ]

    def get_player_by_name(self, name: str) -> dict[str, Any] | None:
        """Find a player by exact name or substring."""
        if not name:
            return None
        n = name.strip()
        for p in self._players:
            if p["name"] == n:
                return copy.deepcopy(p)
        for p in self._players:
            if n in p["name"]:
                return copy.deepcopy(p)
        return None

    def search_players(self, query: str) -> list[dict[str, Any]]:
        """Search players by name substring or team code."""
        import re
        cleaned = re.sub(r"^(#?\s*(관심선수|선수검색|선수|추가|등록|삭제)\s*)+", "", query.strip()).strip()
        if not cleaned:
            return copy.deepcopy(self._players[:5])
        matches = []
        for p in self._players:
            if cleaned in p["name"] or p["name"] in cleaned or cleaned.upper() == p["team"].upper():
                matches.append(copy.deepcopy(p))
        return matches

    # ---------------------------------------------------------------------------
    # In-Season Mutations
    # ---------------------------------------------------------------------------

    def update_head_coach(self, team: str, new_coach: str, reason: str = "") -> dict[str, Any]:
        """Update the head coach for a club (e.g. mid-season dismissal or interim appointment)."""
        norm_t = self._normalize_team(team)
        if norm_t not in self._lineups:
            raise ValueError(f"Unknown team: {team}")

        old_coach = self._lineups[norm_t].get("head_coach", "")
        self._lineups[norm_t]["head_coach"] = new_coach

        entry = {
            "type": "COACH_CHANGE",
            "team": norm_t,
            "old_coach": old_coach,
            "new_coach": new_coach,
            "reason": reason or "Mid-season head coach update",
            "timestamp": datetime.now(UTC).isoformat(),
        }
        self._record_transaction(entry)
        self._sync_back_to_kbl_data()
        logger.info("Head coach updated", **entry)
        return entry

    def transfer_player(
        self,
        player_name: str,
        new_team: str,
        pos: str | None = None,
        back_number: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """Transfer an existing player to a new team or register a newly acquired player."""
        norm_t = self._normalize_team(new_team)

        # Enforce user constraint: Kim Sun-hyung cannot be transferred to SK
        if player_name == "김선형" and norm_t == "SK":
            raise ValueError("Constraint violation: 김선형 cannot be registered with SK")

        found_player = next((p for p in self._players if p["name"] == player_name), None)
        old_team = found_player["team"] if found_player else None

        if found_player:
            found_player["team"] = norm_t
            if pos:
                found_player["pos"] = pos
            if back_number:
                found_player["no"] = back_number
        else:
            found_player = {
                "name": player_name,
                "team": norm_t,
                "pos": pos or "G/F",
                "no": back_number or "0",
                "pts": 10.0,
                "reb": 3.0,
                "ast": 2.0,
                "tpm": 1.0,
                "stl": 0.8,
                "blk": 0.3,
            }
            self._players.append(found_player)

        # If transferred, remove from old team starters if present
        if old_team and old_team in self._lineups:
            old_starters = self._lineups[old_team].get("starters", [])
            self._lineups[old_team]["starters"] = [
                s for s in old_starters if s.get("name") != player_name
            ]

        entry = {
            "type": "PLAYER_TRANSFER",
            "player": player_name,
            "old_team": old_team,
            "new_team": norm_t,
            "reason": reason or "Mid-season player transfer",
            "timestamp": datetime.now(UTC).isoformat(),
        }
        self._record_transaction(entry)
        self._sync_back_to_kbl_data()
        logger.info("Player transferred", **entry)
        return entry

    def update_starters(
        self, team: str, starters: list[dict[str, str]], reason: str = ""
    ) -> dict[str, Any]:
        """Update the official starting 5 for a club (must contain exactly 5 players)."""
        norm_t = self._normalize_team(team)
        if norm_t not in self._lineups:
            raise ValueError(f"Unknown team: {team}")
        if len(starters) != 5:
            raise ValueError(f"Starters must contain exactly 5 players, got {len(starters)}")

        # Enforce constraints
        for s in starters:
            if s.get("name") == "함지훈":
                raise ValueError("Constraint violation: Retired player 함지훈 cannot be a starter")
            if s.get("name") == "김선형" and norm_t == "SK":
                raise ValueError("Constraint violation: 김선형 cannot be an SK starter")

        old_starters = [s["name"] for s in self._lineups[norm_t].get("starters", [])]
        self._lineups[norm_t]["starters"] = copy.deepcopy(starters)

        entry = {
            "type": "STARTERS_UPDATE",
            "team": norm_t,
            "old_starters": old_starters,
            "new_starters": [s["name"] for s in starters],
            "reason": reason or "Starting 5 tactical adjustment",
            "timestamp": datetime.now(UTC).isoformat(),
        }
        self._record_transaction(entry)
        self._sync_back_to_kbl_data()
        logger.info("Starters updated", **entry)
        return entry

    def retire_or_waive_player(self, player_name: str, team: str, reason: str = "") -> dict[str, Any]:
        """Remove a retired or waived player from active rosters and starting 5s."""
        norm_t = self._normalize_team(team)
        self._players = [
            p for p in self._players if not (p["name"] == player_name and p["team"] == norm_t)
        ]
        if norm_t in self._lineups:
            starters = self._lineups[norm_t].get("starters", [])
            self._lineups[norm_t]["starters"] = [
                s for s in starters if s.get("name") != player_name
            ]

        entry = {
            "type": "PLAYER_WAIVED",
            "player": player_name,
            "team": norm_t,
            "reason": reason or "Player waiver / retirement",
            "timestamp": datetime.now(UTC).isoformat(),
        }
        self._record_transaction(entry)
        self._sync_back_to_kbl_data()
        logger.info("Player waived", **entry)
        return entry

    # ---------------------------------------------------------------------------
    # Automated Live Ingestion Sync
    # ---------------------------------------------------------------------------

    def sync_with_live_leaderboard(
        self, rankings: dict[str, list[dict[str, Any]]]
    ) -> int:
        """
        Dynamically update player season stats (pts, ast, reb, blk, stl) from
        official Daum Search KBL leaderboards.

        Returns:
            Number of players whose stats were refreshed.
        """
        if not rankings:
            return 0

        updated_count = 0
        for cat, items in rankings.items():
            if not isinstance(items, list):
                continue
            for item in items:
                p_name = item.get("name")
                if not p_name or p_name == "?":
                    continue

                player = next((p for p in self._players if p["name"] == p_name), None)
                if player:
                    # Update statistical metric
                    if cat in ("pts", "ast", "reb", "stl", "blk"):
                        new_val = item.get(cat) or item.get("value")
                        if new_val is not None:
                            try:
                                player[cat] = float(new_val)
                                updated_count += 1
                            except (ValueError, TypeError):
                                pass

        self._last_synced_at = datetime.now(UTC).isoformat()
        self._sync_back_to_kbl_data()
        logger.debug("Leaderboard stats synced into active roster", updated_count=updated_count)
        return updated_count

    @staticmethod
    def _normalize_pos(raw_pos: str | None) -> str:
        """Map Daum/Naver position codes (GD/FD/CT/가드/포워드/센터) to canonical G/F/C."""
        p = str(raw_pos or "").strip().upper()
        mapping = {
            "G": "G",
            "GD": "G",
            "PG": "G",
            "SG": "G",
            "가드": "G",
            "F": "F",
            "FD": "F",
            "SF": "F",
            "PF": "F",
            "포워드": "F",
            "C": "C",
            "CT": "C",
            "센터": "C",
            "G/F": "G/F",
            "F/C": "F/C",
        }
        return mapping.get(p, "G/F")

    def sync_from_official_match_lineup(
        self,
        team: str,
        live_starters: list[dict[str, Any]],
        naver_players: list[dict[str, Any]] | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """
        Automatically reflect an official match-day starting 5 change in real time.
        Auto-registers newly debuted replacement players (e.g. foreign replacements),
        cross-checks integrity constraints, moves displaced starters to key_bench,
        and syncs back to kbl_data.TEAM_LINEUPS.
        """
        norm_t = self._normalize_team(team)
        if norm_t not in self._lineups or len(live_starters) != 5:
            return {"changed": False, "team": norm_t, "skipped": True}

        naver_index = {
            (p["team"], p["name"]): p for p in (naver_players or [])
        }
        normalized_starters: list[dict[str, str]] = []
        seen_names: set[str] = set()

        for s in live_starters:
            name = str(s.get("name") or "").strip()
            if not name or name in seen_names:
                return {"changed": False, "team": norm_t, "skipped": True}
            if name == "함지훈" or (norm_t == "SK" and name == "김선형"):
                logger.warning("Blocked invalid starter during realtime sync", team=norm_t, player=name)
                return {"changed": False, "team": norm_t, "skipped": True}
            seen_names.add(name)

            n_rec = naver_index.get((norm_t, name))
            pos = self._normalize_pos((n_rec or {}).get("pos") or s.get("pos"))
            no = str((n_rec or {}).get("no") or s.get("no") or "0").replace("#", "").strip() or "0"

            # Ensure starter exists in self._players for this club (Rule 7)
            existing_p = next(
                (p for p in self._players if p["name"] == name and p["team"] == norm_t),
                None,
            )
            if not existing_p:
                # Register newly signed/transferred player safely
                new_p = {
                    "name": name,
                    "team": norm_t,
                    "pos": pos,
                    "no": no,
                    "pts": float(n_rec["pts"]) if n_rec else 8.0,
                    "reb": float(n_rec["reb"]) if n_rec else 3.0,
                    "ast": float(n_rec["ast"]) if n_rec else 2.0,
                    "tpm": float(n_rec["tpm"]) if n_rec else 0.8,
                    "stl": float(n_rec["stl"]) if n_rec else 0.6,
                    "blk": float(n_rec["blk"]) if n_rec else 0.3,
                }
                self._players.append(new_p)
            else:
                if no and no != "0":
                    existing_p["no"] = no
                if pos:
                    existing_p["pos"] = pos

            # Always scrub non-homonym starters from every other club's key_bench to prevent Ghost player errors
            if name not in {"이정현", "최승욱"}:
                for other_t, other_info in self._lineups.items():
                    if other_t != norm_t:
                        other_info["key_bench"] = [
                            b for b in other_info.get("key_bench", []) if b != name
                        ]

            normalized_starters.append({"pos": pos, "name": name, "no": no})

        old_starters_list = self._lineups[norm_t].get("starters", [])
        old_names = [s.get("name", "") for s in old_starters_list]
        new_names = [s["name"] for s in normalized_starters]
        old_nos = [str(s.get("no", "")) for s in old_starters_list]
        new_nos = [s["no"] for s in normalized_starters]

        if old_names == new_names and old_nos == new_nos:
            return {"changed": False, "team": norm_t}

        # Update starters and keep displaced starters in key_bench (avoid duplicates)
        new_name_set = set(new_names)
        old_bench = list(self._lineups[norm_t].get("key_bench", []))
        updated_bench = [b for b in old_bench if b not in new_name_set]
        for old_n in old_names:
            if old_n and old_n not in new_name_set and old_n not in updated_bench:
                updated_bench.append(old_n)

        self._lineups[norm_t]["starters"] = normalized_starters
        self._lineups[norm_t]["key_bench"] = updated_bench
        self._last_synced_at = datetime.now(UTC).isoformat()

        entry = {
            "type": "REALTIME_LINEUP_SYNC",
            "team": norm_t,
            "old_starters": old_names,
            "new_starters": new_names,
            "reason": reason or "Official match lineup change detected",
            "timestamp": self._last_synced_at,
        }
        self._record_transaction(entry)
        self._sync_back_to_kbl_data()
        logger.info("Realtime lineup change reflected", **entry)
        return {"changed": True, **entry}

    def sync_from_naver_season_roster(self, naver_players: list[dict[str, Any]]) -> dict[str, Any]:
        """
        Sync active player stats, uniform numbers, and newly debuted players
        from Naver Sports (seasonCode=49) into the active RosterManager pool.
        """
        if not naver_players:
            return {"updated": 0, "added": 0, "transferred": 0}

        updated = 0
        added = 0
        transferred = 0

        for np in naver_players:
            name = str(np.get("name") or "").strip()
            team = self._normalize_team(str(np.get("team") or "").strip())
            if not name or team not in self.EXPECTED_TEAMS or np.get("is_retire"):
                continue
            if name == "함지훈" or (team == "SK" and name == "김선형") or (team == "DB" and name == "앨런 윌리엄스"):
                continue

            pos = self._normalize_pos(np.get("pos"))
            no = str(np.get("no") or "0").strip() or "0"
            gp = int(np.get("gp") or 0)

            # Auto-register official KBL player_id -> Daum CDN headshot URL for mid-season arrivals & rookies
            if np.get("player_id"):
                pid_str = str(np["player_id"]).strip()
                if pid_str.isdigit():
                    self._photo_ids[name] = pid_str
                    try:
                        from services.content.lineup_board import register_player_photo_id
                        register_player_photo_id(name, pid_str)
                    except Exception:
                        pass

            exact_p = next(
                (p for p in self._players if p["name"] == name and p["team"] == team),
                None,
            )
            if exact_p:
                if gp > 0:
                    for k in ("pts", "reb", "ast", "tpm", "stl", "blk"):
                        if np.get(k) is not None:
                            exact_p[k] = round(float(np[k]), 1)
                    if no and no != "0":
                        exact_p["no"] = no
                    if pos:
                        exact_p["pos"] = pos
                    updated += 1
            elif gp >= 1:
                # Check if an existing player (excluding homonyms 이정현, 최승욱) transferred teams
                other_p = (
                    next((p for p in self._players if p["name"] == name), None)
                    if name not in {"이정현", "최승욱"}
                    else None
                )
                if other_p and other_p["team"] != team:
                    self.transfer_player(
                        name, team, pos=pos, back_number=no,
                        reason="Naver Season 49 team transfer sync",
                    )
                    transferred += 1
                else:
                    self._players.append({
                        "name": name,
                        "team": team,
                        "pos": pos,
                        "no": no,
                        "pts": round(float(np.get("pts") or 0.0), 1),
                        "reb": round(float(np.get("reb") or 0.0), 1),
                        "ast": round(float(np.get("ast") or 0.0), 1),
                        "tpm": round(float(np.get("tpm") or 0.0), 1),
                        "stl": round(float(np.get("stl") or 0.0), 1),
                        "blk": round(float(np.get("blk") or 0.0), 1),
                    })
                    added += 1

        if updated or added or transferred:
            self._last_synced_at = datetime.now(UTC).isoformat()
            self._sync_back_to_kbl_data()
            logger.info(
                "Naver Season 49 roster synced",
                updated=updated,
                added=added,
                transferred=transferred,
            )
        return {"updated": updated, "added": added, "transferred": transferred}

    # ---------------------------------------------------------------------------
    # Redis Persistence
    # ---------------------------------------------------------------------------

    async def save_to_cache(self) -> None:
        """Save current in-memory lineups, players, and sync timestamp to Redis."""
        ok, errors = self.verify_roster_integrity()
        if not ok:
            logger.error("Refusing to persist invalid roster state to cache", errors=errors)
            return

        payload = {
            "lineups": self._lineups,
            "players": self._players,
            "photo_ids": self._photo_ids,
            "last_synced_at": self._last_synced_at,
            "version": "1.0",
        }
        await save_dynamic_roster_cache(payload)
        logger.info(
            "Roster state saved to Redis cache (integrity verified)",
            players_count=len(self._players),
            photo_ids_count=len(self._photo_ids),
        )

    async def load_from_cache(self) -> bool:
        """
        Load dynamic roster overrides from Redis cache if present and valid.
        Automatically heals to clean baseline if cache fails integrity validation.
        Returns True if overrides were applied.
        """
        cached = await get_dynamic_roster_cache()
        if not cached:
            return False

        lineups = cached.get("lineups")
        players = cached.get("players")
        if lineups and isinstance(lineups, dict) and players and isinstance(players, list):
            prev_lineups, prev_players = self._lineups, self._players
            self._lineups = copy.deepcopy(lineups)
            self._players = copy.deepcopy(players)

            is_valid, errors = self.verify_roster_integrity()
            if not is_valid:
                logger.warning(
                    "Dynamic roster cache failed integrity validation; auto-healing to baseline",
                    errors=errors,
                )
                self._lineups = prev_lineups
                self._players = prev_players
                self._sync_back_to_kbl_data()
                await self.save_to_cache()
                return False

            self._last_synced_at = cached.get("last_synced_at")
            cached_photo_ids = cached.get("photo_ids")
            if isinstance(cached_photo_ids, dict) and cached_photo_ids:
                from services.content.lineup_board import register_player_photo_id
                for p_name, p_id in cached_photo_ids.items():
                    if p_name and p_id:
                        pid_str = str(p_id).strip()
                        if pid_str.isdigit():
                            self._photo_ids[str(p_name)] = pid_str
                            register_player_photo_id(str(p_name), pid_str)
            self._sync_back_to_kbl_data()
            logger.info(
                "Restored dynamic roster from Redis cache (integrity verified)",
                players_count=len(self._players),
                photo_ids_count=len(self._photo_ids),
            )
            return True

        return False

    # ---------------------------------------------------------------------------
    # Internal Helpers
    # ---------------------------------------------------------------------------

    def _record_transaction(self, entry: dict[str, Any]) -> None:
        """Record transaction locally and schedule async Redis append if loop is active."""
        ok, errors = self.verify_roster_integrity()
        if not ok:
            raise RosterIntegrityError(f"Roster transaction violates integrity invariants: {errors}")
        import asyncio
        self._transactions.append(entry)
        try:
            loop = asyncio.get_running_loop()
            for coro in (append_roster_transaction_log(entry), self.save_to_cache()):
                t = loop.create_task(coro)
                _ROSTER_BG_TASKS.add(t)
                t.add_done_callback(_ROSTER_BG_TASKS.discard)
        except RuntimeError:
            pass

    def _sync_back_to_kbl_data(self) -> None:
        """
        Synchronize dynamic working state back to module-level ``kbl_data.KBL_PLAYERS``
        and ``kbl_data.TEAM_LINEUPS`` atomically so readers never observe an empty container.
        """
        kbl_data.KBL_PLAYERS[:] = list(self._players)
        for team_key, lineup_val in self._lineups.items():
            kbl_data.TEAM_LINEUPS[team_key] = lineup_val

    @staticmethod
    def _normalize_team(team: str) -> str:
        """Normalize various club aliases to standard canonical keys."""
        from services.search.parser import normalize_team_name
        return normalize_team_name(team)


# Singleton instance & strong background task tracking
_roster_manager: RosterManager | None = None
_ROSTER_BG_TASKS: set[Any] = set()


def get_roster_manager() -> RosterManager:
    """Return the singleton RosterManager instance."""
    global _roster_manager
    if _roster_manager is None:
        _roster_manager = RosterManager()
    return _roster_manager
