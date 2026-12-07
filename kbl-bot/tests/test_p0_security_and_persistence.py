"""Unit tests for P0 admin allowlist guard, DB durability fallbacks, and FINAL auto-settlement."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.kakao.router import _dispatch_command, _is_admin_operator
from core.config import get_settings
from services.user.persistence import settle_game_predictions_chunked


def test_admin_operator_guard_fail_closed_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    """In production, roster mutation commands deny non-allowlisted users by default."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ADMIN_USER_HMACS", "")
    get_settings.cache_clear()
    try:
        assert _is_admin_operator("random_user_hmac") is False
        monkeypatch.setenv("ADMIN_USER_HMACS", "admin_hmac_1, admin_hmac_2")
        get_settings.cache_clear()
        assert _is_admin_operator("random_user_hmac") is False
        assert _is_admin_operator("admin_hmac_2") is True
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_dispatch_blocks_unauthorized_roster_commands_in_prod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#감독변경 / #트레이드 / #로스터동기화 are blocked for non-admins in production."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ADMIN_USER_HMACS", "only_admin_hmac")
    get_settings.cache_clear()
    try:
        db = AsyncMock()
        game_svc = MagicMock()
        user_svc = MagicMock()
        user = SimpleNamespace(kakao_user_key_hmac="intruder_hmac", favorite_team="SK")

        for cmd in ("#감독변경 SK 홍길동", "#트레이드 김선형 SK", "#로스터동기화"):
            resp = await _dispatch_command(cmd, db, game_svc, user_svc, user)
            assert resp is not None
            text = resp.template.outputs[0]["simpleText"]["text"]
            assert "운영자 권한이 필요한 명령입니다" in text
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_settle_game_predictions_chunked_processes_batches_cleanly() -> None:
    """FINAL transition settles PredictionVote rows in bounded chunks and updates points/streak."""
    v1 = SimpleNamespace(user_hmac="u_win", game_id="80109999", selected_team="SK", settled=False, is_hit=None, points_awarded=0)
    v2 = SimpleNamespace(user_hmac="u_lose", game_id="80109999", selected_team="KT", settled=False, is_hit=None, points_awarded=0)

    call_count = {"n": 0}

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return SimpleNamespace(all=lambda: self._rows)

    class _FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, stmt):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return _FakeResult([v1, v2])
            if call_count["n"] in (2, 3):  # pg_insert upserts
                return MagicMock()
            return _FakeResult([])

        async def commit(self):
            return None

    with (
        patch("services.user.persistence.settle_prediction_hit", new=AsyncMock(side_effect=[(True, 60), (False, 10)])) as mock_hit,
        patch("services.user.persistence.update_user_streak", new=AsyncMock(side_effect=[(3, 30), (0, 0)])) as mock_stk,
    ):
        settled = await settle_game_predictions_chunked(
            {"game_id": "80109999", "home_team": "SK", "away_team": "KT", "home_score": 85, "away_score": 78, "status": "FINAL"},
            chunk_size=50,
            session_factory=lambda: _FakeSession(),
        )

    assert settled == 2
    assert v1.settled is True and v1.is_hit is True and v1.points_awarded == 80
    assert v2.settled is True and v2.is_hit is False and v2.points_awarded == 0
    assert mock_hit.await_count == 2
    assert mock_stk.await_count == 2


@pytest.mark.asyncio
async def test_prediction_results_includes_all_historical_db_votes():
    """Verify '예측결과' counts ALL persisted DB votes even beyond recent_results(limit=10)."""
    from apps.kakao.router import _dispatch_command
    from core.db.models import User

    class _DummyGameSvc:
        async def get_today_games(self, db):
            return [
                {"game_id": "G_LIVE", "home_team": "LG", "away_team": "SK", "status": "LIVE", "home_score": 50, "away_score": 48, "period": 3, "game_clock": "05:00", "start_time": "2026-12-07T10:00:00Z"},
            ]

        async def get_recent_results(self, db, limit=10):
            # Intentionally does NOT contain older November games G_OLD_1..G_OLD_5
            return []

    class _DummyUserSvc:
        pass

    historical_db_votes = [
        {"game_id": "G_LIVE", "user_pick": "SK", "settled": False, "is_hit": None, "home_team": "LG", "away_team": "SK", "status": "LIVE", "home_score": 50, "away_score": 48, "period": 3, "game_clock": "05:00", "start_time": "2026-12-07T10:00:00Z"},
        {"game_id": "G_OLD_1", "user_pick": "SK", "settled": True, "is_hit": True, "home_team": "SK", "away_team": "DB", "status": "FINAL", "home_score": 90, "away_score": 80, "start_time": "2026-11-10T10:00:00Z"},
        {"game_id": "G_OLD_2", "user_pick": "KT", "settled": True, "is_hit": False, "home_team": "KT", "away_team": "LG", "status": "FINAL", "home_score": 70, "away_score": 82, "start_time": "2026-11-12T10:00:00Z"},
        {"game_id": "G_OLD_3", "user_pick": "KCC", "settled": True, "is_hit": True, "home_team": "KCC", "away_team": "삼성", "status": "FINAL", "home_score": 88, "away_score": 79, "start_time": "2026-11-14T10:00:00Z"},
        {"game_id": "G_OLD_4", "user_pick": "DB", "settled": True, "is_hit": True, "home_team": "DB", "away_team": "소노", "status": "FINAL", "home_score": 85, "away_score": 77, "start_time": "2026-11-16T10:00:00Z"},
        {"game_id": "G_OLD_5", "user_pick": "정관장", "settled": True, "is_hit": False, "home_team": "정관장", "away_team": "현대모비스", "status": "FINAL", "home_score": 74, "away_score": 81, "start_time": "2026-11-18T10:00:00Z"},
    ]

    user = User(kakao_user_key_hmac="test_hist_hmac", encrypted_kakao_user_key="enc", favorite_team="SK")
    with (
        patch("apps.kakao.router.get_all_user_votes_with_games_db", new=AsyncMock(return_value=historical_db_votes)),
        patch("apps.kakao.router.get_user_prediction_for_game", new=AsyncMock(return_value=None)),
        patch("apps.kakao.router.settle_prediction_hit", new=AsyncMock(return_value=(False, 340))),
        patch("apps.kakao.router.persist_settlement_db", new=AsyncMock()),
        patch("apps.kakao.router.get_user_points", new=AsyncMock(return_value=340)),
    ):
        resp = await _dispatch_command("승부예측결과", AsyncMock(), _DummyGameSvc(), _DummyUserSvc(), user)

    cards = resp.template.outputs[0]["carousel"]["items"]
    # 1 summary card + max 4 individual cards = 5 cards (Kakao carousel safe)
    assert len(cards) == 5
    summary_title = cards[0]["title"]
    summary_desc = cards[0]["description"]
    assert "3승 2패 (60%)" in summary_title
    assert "총 6경기 (진행중 1경기)" in summary_desc

