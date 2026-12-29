"""Unit tests for RosterManager and dynamic in-season roster synchronization."""

import pytest
from services.roster.manager import RosterManager, get_roster_manager
import services.content.kbl_data as kbl_data


@pytest.fixture
def roster_mgr() -> RosterManager:
    """Return a fresh RosterManager instance for testing."""
    return RosterManager()


class TestRosterManagerBaseline:
    """Verify that RosterManager initializes with correct real-world official baseline."""

    def test_all_10_teams_present(self, roster_mgr: RosterManager) -> None:
        teams = ["SK", "DB", "KT", "LG", "정관장", "KCC", "한국가스공사", "현대모비스", "소노", "삼성"]
        for t in teams:
            lineup = roster_mgr.get_team_lineup(t)
            assert lineup is not None, f"Team {t} lineup missing"
            assert len(lineup["starters"]) == 5
            assert lineup["head_coach"]

    def test_verified_head_coaches(self, roster_mgr: RosterManager) -> None:
        assert roster_mgr.get_team_lineup("SK")["head_coach"] == "전희철"
        assert roster_mgr.get_team_lineup("DB")["head_coach"] == "이규섭"
        assert roster_mgr.get_team_lineup("KT")["head_coach"] == "문경은"
        assert roster_mgr.get_team_lineup("LG")["head_coach"] == "조상현"
        assert roster_mgr.get_team_lineup("KCC")["head_coach"] == "이상민"
        assert roster_mgr.get_team_lineup("한국가스공사")["head_coach"] == "강혁"
        assert roster_mgr.get_team_lineup("현대모비스")["head_coach"] == "양동근"
        assert roster_mgr.get_team_lineup("정관장")["head_coach"] == "유도훈"
        assert roster_mgr.get_team_lineup("소노")["head_coach"] == "손창환"
        assert roster_mgr.get_team_lineup("삼성")["head_coach"] == "김상식"

    def test_retired_player_exclusion(self, roster_mgr: RosterManager) -> None:
        players = roster_mgr.get_players()
        assert not any(p["name"] == "함지훈" for p in players)
        mobis_starters = [s["name"] for s in roster_mgr.get_team_lineup("현대모비스")["starters"]]
        assert "함지훈" not in mobis_starters

    def test_kim_sun_hyung_exclusion_from_sk(self, roster_mgr: RosterManager) -> None:
        sk_starters = [s["name"] for s in roster_mgr.get_team_lineup("SK")["starters"]]
        assert "김선형" not in sk_starters
        kt_players = [p["name"] for p in roster_mgr.get_players("KT")]
        assert "김선형" in kt_players


class TestInSeasonMutations:
    """Verify dynamic mutations during the season (coach replacement, trades, starters)."""

    def test_update_head_coach(self, roster_mgr: RosterManager) -> None:
        # Simulate mid-season coach change
        tx = roster_mgr.update_head_coach("소노", "이정석", reason="시즌 중 감독 대행 선임")
        assert tx["type"] == "COACH_CHANGE"
        assert tx["old_coach"] == "손창환"
        assert tx["new_coach"] == "이정석"
        assert roster_mgr.get_team_lineup("소노")["head_coach"] == "이정석"

        # Revert back to 손창환
        roster_mgr.update_head_coach("소노", "손창환", reason="원복")
        assert roster_mgr.get_team_lineup("소노")["head_coach"] == "손창환"

    def test_transfer_player(self, roster_mgr: RosterManager) -> None:
        # Simulate mid-season player transfer
        tx = roster_mgr.transfer_player("김국찬", "DB", pos="F", back_number="9", reason="DB 트레이드")
        assert tx["type"] == "PLAYER_TRANSFER"
        player = roster_mgr.get_player_by_name("김국찬")
        assert player is not None
        assert player["team"] == "DB"

    def test_transfer_kim_sun_hyung_sk_prevented(self, roster_mgr: RosterManager) -> None:
        with pytest.raises(ValueError, match="Constraint violation"):
            roster_mgr.transfer_player("김선형", "SK")

    def test_update_starters_constraint_validation(self, roster_mgr: RosterManager) -> None:
        # Attempt to insert retired Ham Ji-hoon must raise
        illegal_starters = [
            {"pos": "G", "name": "서명진", "no": "3"},
            {"pos": "G", "name": "박무빈", "no": "28"},
            {"pos": "F", "name": "이우석", "no": "1"},
            {"pos": "C", "name": "함지훈", "no": "12"},
            {"pos": "C", "name": "게이지 프림", "no": "0"},
        ]
        with pytest.raises(ValueError, match="Retired player 함지훈"):
            roster_mgr.update_starters("현대모비스", illegal_starters)

    def test_retire_or_waive_player(self, roster_mgr: RosterManager) -> None:
        # Add a dummy player and waive them
        roster_mgr.transfer_player("테스트선수", "DB")
        assert roster_mgr.get_player_by_name("테스트선수") is not None

        roster_mgr.retire_or_waive_player("테스트선수", "DB")
        assert roster_mgr.get_player_by_name("테스트선수") is None


class TestLiveStatsSync:
    """Verify live leaderboard stats sync into player roster."""

    def test_sync_with_live_leaderboard(self, roster_mgr: RosterManager) -> None:
        mock_rankings = {
            "pts": [
                {"rank": 1, "name": "자밀 워니", "team": "SK", "pts": 22.5, "value": 22.5},
                {"rank": 2, "name": "허훈", "team": "KT", "pts": 18.2, "value": 18.2},
            ],
            "ast": [
                {"rank": 1, "name": "허훈", "team": "KT", "ast": 9.1, "value": 9.1},
                {"rank": 2, "name": "이선 알바노", "team": "DB", "ast": 8.0, "value": 8.0},
            ],
        }
        updated = roster_mgr.sync_with_live_leaderboard(mock_rankings)
        assert updated >= 4

        warney = roster_mgr.get_player_by_name("자밀 워니")
        assert warney["pts"] == 22.5

        heo_hoon = roster_mgr.get_player_by_name("허훈")
        assert heo_hoon["pts"] == 18.2
        assert heo_hoon["ast"] == 9.1


class TestRosterIntegrityRules:
    """Verify that all 7 Golden Integrity Rules are rigorously checked."""

    def test_baseline_passes_integrity_check(self, roster_mgr: RosterManager) -> None:
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is True, f"Integrity check failed with errors: {errors}"
        assert len(errors) == 0

    def test_integrity_catches_missing_coach(self, roster_mgr: RosterManager) -> None:
        roster_mgr._lineups["SK"]["head_coach"] = ""
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("Rule 2" in e for e in errors)

    def test_integrity_catches_starter_count_mismatch(self, roster_mgr: RosterManager) -> None:
        roster_mgr._lineups["KT"]["starters"].pop()
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("Rule 3" in e for e in errors)

    def test_integrity_catches_duplicate_starter_across_clubs(self, roster_mgr: RosterManager) -> None:
        # Copy Heo Hoon from KCC to KT starters without KT registration
        heo_starter = next(s for s in roster_mgr._lineups["KCC"]["starters"] if s["name"] == "허훈")
        roster_mgr._lineups["KT"]["starters"][0] = heo_starter
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("Rule 7" in e or "Rule 5" in e for e in errors)

    def test_integrity_catches_ham_ji_hoon_in_starters(self, roster_mgr: RosterManager) -> None:
        roster_mgr._lineups["현대모비스"]["starters"][0] = {"pos": "C", "name": "함지훈", "no": "12"}
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("함지훈" in e for e in errors)

    def test_integrity_catches_kim_sun_hyung_in_sk(self, roster_mgr: RosterManager) -> None:
        roster_mgr._lineups["SK"]["starters"][0] = {"pos": "G", "name": "김선형", "no": "5"}
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("김선형" in e for e in errors)

    def test_integrity_catches_duplicate_bench_across_clubs(self, roster_mgr: RosterManager) -> None:
        # Add '최부경' to KT bench while he is in SK bench
        roster_mgr._lineups["KT"]["key_bench"].append("최부경")
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("Duplicate bench player across clubs: 최부경" in e for e in errors)

    def test_integrity_catches_ghost_bench_player_who_starts_elsewhere(self, roster_mgr: RosterManager) -> None:
        # Put '허훈' (starts for KT) into DB bench (ghost record)
        roster_mgr._lineups["DB"]["key_bench"].append("허훈")
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("Ghost player 허훈" in e for e in errors)

    def test_integrity_catches_ham_ji_hoon_in_bench(self, roster_mgr: RosterManager) -> None:
        roster_mgr._lineups["현대모비스"]["key_bench"].append("함지훈")
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("Retired player 함지훈 found in bench" in e for e in errors)

    def test_integrity_catches_kim_sun_hyung_in_sk_bench(self, roster_mgr: RosterManager) -> None:
        roster_mgr._lineups["SK"]["key_bench"].append("김선형")
        ok, errors = roster_mgr.verify_roster_integrity()
        assert ok is False
        assert any("김선형 found in SK bench" in e for e in errors)


class TestPlayerPhotoSync:
    def test_newly_mapped_active_players_have_official_photo_urls(self) -> None:
        from services.content.lineup_board import PLAYER_PHOTO_URLS

        expected_ids = {
            "존 무니": "291883",
            "김승우": "291963",
            "고찬유": "291943",
            "한재혁": "291950",
            "이해솔": "291960",
            "송정우": "291956",
            "김두진": "291958",
            "장지민": "291941",
            "차민석": "291362",
            "김서원": "291937",
            "심주언": "291936",
            "김선우": "291865",
        }
        for name, pid in expected_ids.items():
            assert name in PLAYER_PHOTO_URLS
            assert PLAYER_PHOTO_URLS[name].endswith((f"/{pid}.jpg", f"/{pid}.png"))

    @pytest.mark.asyncio
    async def test_photo_ids_roundtrip_through_redis_cache(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from services.content.lineup_board import PLAYER_PHOTO_URLS

        stored: dict = {}

        async def _fake_save(payload: dict) -> None:
            stored.clear()
            stored.update(payload)

        async def _fake_get() -> dict | None:
            return stored or None

        monkeypatch.setattr("services.roster.manager.save_dynamic_roster_cache", _fake_save)
        monkeypatch.setattr("services.roster.manager.get_dynamic_roster_cache", _fake_get)

        mgr1 = RosterManager()
        mgr1.sync_from_naver_season_roster([
            {"name": "테스트신인", "team": "SK", "pos": "G", "no": "99", "gp": 1, "pts": 4.0, "player_id": "299999"}
        ])
        await mgr1.save_to_cache()
        assert stored.get("photo_ids", {}).get("테스트신인") == "299999"

        # Simulate fresh API process without the dynamic photo URL in memory
        PLAYER_PHOTO_URLS.pop("테스트신인", None)
        mgr2 = RosterManager()
        loaded = await mgr2.load_from_cache()
        assert loaded is True
        assert PLAYER_PHOTO_URLS.get("테스트신인", "").endswith("/299999.jpg")
        # Clean up test entry
        PLAYER_PHOTO_URLS.pop("테스트신인", None)
