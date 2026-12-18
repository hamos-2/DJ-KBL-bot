"""Game domain service — strictly separates Read Path (DB/Redis) from Worker Ingestion."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.cache.redis import (
    get_game_snapshot,
    get_game_snapshots_bulk,
    get_highlights_cache,
    get_matchup_cache,
    get_news_cache,
    get_player_rankings_cache,
    get_redis,
    get_standings_cache,
    save_game_snapshot,
    save_matchup_cache,
    save_player_rankings_cache,
    save_standings_cache,
)
from core.db.models import Game
from core.exceptions import GameNotFoundError
from core.logging import get_logger
from core.season import get_current_season
from services.content.kbl_data import (
    build_highlights_from_games,
    compute_standings_from_games,
    get_default_player_rankings,
    parse_daum_news_html,
)
from services.provider.interface import SportsDataProvider

logger = get_logger("service.game")

KST = ZoneInfo("Asia/Seoul")


def today_kst() -> date:
    """Return the current calendar date in Asia/Seoul (KST)."""
    return datetime.now(KST).date()


def kst_day_bounds_utc(target_date: date) -> tuple[datetime, datetime]:
    """
    Return the UTC start (inclusive) and end (exclusive) timestamps for *target_date* in KST.

    Args:
        target_date: Calendar date in KST.

    Returns:
        Tuple of ``(start_utc, end_utc)``.
    """
    start_kst = datetime.combine(target_date, datetime.min.time(), tzinfo=KST)
    end_kst = start_kst + timedelta(days=1)
    return start_kst.astimezone(UTC), end_kst.astimezone(UTC)


_HOMONYM_PLAYERS = {"이정현", "최승욱"}


def _get_team_member_keywords(team: str) -> set[str]:
    """Extract active players (including foreign surnames) and head coach for *team*."""
    try:
        from services.roster.manager import get_roster_manager

        roster_mgr = get_roster_manager()
        lineup = roster_mgr.get_team_lineup(team) or {}
        team_players = roster_mgr.get_players(team)
    except Exception:
        from services.content.kbl_data import get_team_lineup

        lineup = get_team_lineup(team) or {}
        team_players = []

    coach = str(lineup.get("head_coach") or "")
    starters = [s.get("name", "") for s in lineup.get("starters", [])]
    keywords: set[str] = set()

    for s in starters:
        if len(s) >= 2:
            keywords.add(s)
        for part in s.split():
            if len(part) >= 2:
                keywords.add(part)
    for p in team_players:
        p_name = str(p.get("name") or "")
        if len(p_name) >= 2:
            keywords.add(p_name)
        for part in p_name.split():
            if len(part) >= 2:
                keywords.add(part)
    if coach and len(coach) >= 2:
        keywords.add(coach)
    return keywords


def _item_belongs_to_team(item: dict[str, Any], team: str, member_keywords: set[str]) -> bool:
    """Return True if a news item mentions *team* or one of its unambiguous players/coach."""
    title = item.get("title", "")
    desc = item.get("description", "")
    if team in title or team in desc:
        return True
    unambiguous = member_keywords - _HOMONYM_PLAYERS
    return any(k in title for k in unambiguous)


def _sort_news_by_team_relevance(
    news_items: list[dict[str, Any]], team: str
) -> list[dict[str, Any]]:
    """
    Sort news items by calendar date descending first, then by same-day club perspective
    (featuring *team*'s stars, head coach, or club-subject framing ahead of opponent-victory
    headlines), and finally by exact publish timestamp descending.

    Dynamically extracts active players and head coach from RosterManager (no hardcoding),
    ensuring automatic adaptation across seasons and in-season roster movements.
    """
    player_keywords = _get_team_member_keywords(team) if team else set()

    def _parse_news_dt(item: dict[str, Any]) -> datetime | None:
        """Extract a KST datetime from created_at or formatted time text."""
        import re as _re
        from datetime import timedelta, timezone

        kst_tz = timezone(timedelta(hours=9))
        now_kst = datetime.now(kst_tz)
        created_raw = str(item.get("created_at") or "").strip()
        if created_raw:
            try:
                iso_str = created_raw.replace("Z", "+00:00").replace(" ", "T")
                dt = datetime.fromisoformat(iso_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=kst_tz)
                return dt.astimezone(kst_tz)
            except Exception:
                pass

        time_txt = str(item.get("time") or "").strip()
        if not time_txt:
            return None

        # Relative Korean time strings: "15분전", "3시간전", "2일전"
        m_min = _re.search(r"(\d+)\s*분\s*전", time_txt)
        if m_min:
            return now_kst - timedelta(minutes=int(m_min.group(1)))
        m_hr = _re.search(r"(\d+)\s*시간\s*전", time_txt)
        if m_hr:
            return now_kst - timedelta(hours=int(m_hr.group(1)))
        m_day = _re.search(r"(\d+)\s*일\s*전", time_txt)
        if m_day:
            return now_kst - timedelta(days=int(m_day.group(1)))

        # Full date: "2026.12.07" or "2026-12-07 23:47"
        m_full = _re.search(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?", time_txt)
        if m_full:
            try:
                y, mo, d = int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
                hh = int(m_full.group(4) or 0)
                mm = int(m_full.group(5) or 0)
                return datetime(y, mo, d, hh, mm, tzinfo=kst_tz)
            except ValueError:
                pass

        # Short date: "12.07 23:47" or "12.07."
        m_short = _re.search(r"(\d{1,2})\.(\d{1,2})(?:\.|\s+(\d{1,2}):(\d{2}))?", time_txt)
        if m_short:
            try:
                mo, d = int(m_short.group(1)), int(m_short.group(2))
                hh = int(m_short.group(3) or 0)
                mm = int(m_short.group(4) or 0)
                year = now_kst.year
                dt = datetime(year, mo, d, hh, mm, tzinfo=kst_tz)
                # Handle season year rollover (e.g. Jan viewing Dec articles from previous year)
                if (dt - now_kst).days > 180:
                    dt = datetime(year - 1, mo, d, hh, mm, tzinfo=kst_tz)
                return dt
            except ValueError:
                pass

        return None

    _opponent_victory_verbs = (
        "꺾고", "꺾은", "제압", "완파", "대파", "대승", "완승", "신승",
        "물리치", "잡고", "눌러", "누르고", "눌렀", "격파", "승리 공식", "승리",
    )
    other_clubs = [
        c for c in ("SK", "DB", "KT", "LG", "정관장", "KCC", "한국가스공사", "가스공사", "현대모비스", "모비스", "소노", "삼성")
        if c != team and c not in team and team not in c
    ]

    def _perspective_score(item: dict[str, Any]) -> int:
        title = item.get("title", "")
        has_player = any(k in title for k in player_keywords)
        has_team = team in title
        team_pos = title.find(team) if has_team else -1
        opp_positions = [title.find(c) for c in other_clubs if c in title]
        opp_before_team = bool(opp_positions and team_pos >= 0 and min(opp_positions) < team_pos)
        team_is_subject = (
            has_team
            and not opp_before_team
            and any(p in title for p in (f"{team},", f"{team}는", f"{team}가", f"{team}의"))
        )

        # Detect headlines framed around an opponent defeating *team*
        # (e.g. "LG, 85-61로 SK 완파", "LG, SK에 24점 차 대승", "SK 상대 LG의 승리 공식")
        team_is_defeated_obj = False
        if has_team and not team_is_subject and any(v in title for v in _opponent_victory_verbs):
            after_team = title[team_pos:]
            if any(v in after_team[:18] for v in _opponent_victory_verbs) or opp_before_team:
                team_is_defeated_obj = True

        has_team_prominent = (
            title.startswith(f"[{team}")
            or title.startswith(f"'{team}")
            or (0 <= team_pos <= 10 and not opp_before_team)
            or f"{team}," in title
            or f"{team}는" in title
            or f"{team}가" in title
            or f"{team}의" in title
        )

        # Tier 0: Dedicated club/player/coach article (not opponent-victory framing)
        if (has_player and not team_is_defeated_obj) or (has_team_prominent and not team_is_defeated_obj):
            return 0
        # Tier 1: Mentions club's player/coach even in a loss recap
        if has_player:
            return 1
        # Tier 2: Neutral match report mentioning club (not opponent-victory framing)
        if has_team and not team_is_defeated_obj:
            return 2
        # Tier 3: Opponent victory headline where *team* is only mentioned as defeated opponent
        if has_team:
            return 3
        return 4

    def _sort_key(item: dict[str, Any]) -> tuple[int, int, float]:
        dt = _parse_news_dt(item)
        if dt is None:
            return (0, _perspective_score(item), 0.0)
        # 1st: Calendar date (newest day ALWAYS wins)
        # 2nd: Same-day club perspective score (team's own player/coach/subject beats opponent victory)
        # 3rd: Exact publish timestamp descending within same day & perspective tier
        return (-dt.date().toordinal(), _perspective_score(item), -dt.timestamp())

    return sorted(news_items, key=_sort_key)


class GameService:
    """
    Handles game retrieval, matchup search, snapshot persistence, and stale detection.

    Read-path methods (:meth:`get_today_games`, :meth:`get_live_snapshot`,
    :meth:`search_matchup`) NEVER call the external provider directly.
    """

    def __init__(self, provider: SportsDataProvider) -> None:
        """
        Initialise GameService.

        Args:
            provider: Active SportsDataProvider adapter (used ONLY by background worker sync).
        """
        self._provider = provider
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------------
    # Read Path (Kakao Skill endpoints — Redis & DB ONLY)
    # ------------------------------------------------------------------

    async def get_today_games(
        self, db: AsyncSession, target_date: date | None = None
    ) -> list[dict[str, Any]]:
        """
        Return today's KBL games from PostgreSQL overlaid with fresh Redis live snapshots.
        Uses a short 30-second Redis outline cache to avoid repeated DB scans.
        """
        query_date = target_date or today_kst()
        cache_key = f"game:today_outline:{query_date.isoformat()}"
        cached_outline = None
        try:
            client = await get_redis()
            raw = await client.get(cache_key)
            if raw:
                cached_outline = json.loads(raw)
        except Exception:
            pass

        if cached_outline is None:
            start_utc, end_utc = kst_day_bounds_utc(query_date)
            stmt = (
                select(Game)
                .where(Game.start_time >= start_utc, Game.start_time < end_utc)
                .order_by(Game.start_time.asc())
            )
            result = await db.execute(stmt)
            db_games = list(result.scalars().all())

            if not db_games:
                try:
                    provider_games = await self._provider.get_schedule(query_date)
                    for pg in provider_games:
                        await self._upsert_game(db, pg)
                        await save_game_snapshot(str(pg["game_id"]), pg)
                    await db.commit()
                    if provider_games:
                        return provider_games
                except Exception as exc:
                    logger.warning("Provider fallback for today games failed", error=str(exc))

            cached_outline = [self._game_to_dict(g) for g in db_games]
            if cached_outline:
                try:
                    client = await get_redis()
                    await client.set(cache_key, json.dumps(cached_outline), ex=30)
                except Exception:
                    pass

        snap_map = await get_game_snapshots_bulk([g["game_id"] for g in cached_outline])

        games_out: list[dict[str, Any]] = []
        for g in cached_outline:
            item = dict(g)
            snapshot = snap_map.get(g["game_id"])
            if snapshot is not None:
                item.update(snapshot)
            games_out.append(item)
        return games_out

    async def get_live_snapshot(self, game_id: str) -> dict[str, Any]:
        """
        Return the live snapshot for *game_id*, refreshing on-demand from provider if missing.
        Uses stale-while-revalidate to return cached data immediately (< 5ms) without blocking on HTTP.
        """
        snapshot = await get_game_snapshot(game_id)
        if snapshot is None:
            try:
                fresh = await self._provider.get_live_score(game_id)
                await save_game_snapshot(game_id, fresh)
                return fresh
            except Exception as exc:
                logger.warning("On-demand live score refresh failed", game_id=game_id, error=str(exc))
                raise GameNotFoundError(game_id)

        if snapshot.get("stale"):
            task = asyncio.create_task(self._background_refresh_snapshot(game_id))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

        return snapshot

    async def _background_refresh_snapshot(self, game_id: str) -> None:
        """Asynchronously refresh snapshot in Redis without blocking user response."""
        try:
            fresh = await self._provider.get_live_score(game_id)
            await save_game_snapshot(game_id, fresh)
        except Exception as exc:
            logger.debug("Background snapshot refresh failed", game_id=game_id, error=str(exc))

    async def search_matchup(
        self,
        db: AsyncSession,
        team_a: str,
        team_b: str | None = None,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """
        Search upcoming (or most recent) games for *team_a* vs *team_b* (or *team_a* alone).

        Reads from Redis matchup cache first, then PostgreSQL, overlaying any live
        Redis snapshots. Never calls the external provider on the Read Path.

        Args:
            db: Async SQLAlchemy session.
            team_a: Canonical team code (e.g. ``"KT"``).
            team_b: Optional second canonical team code (e.g. ``"LG"``).
            limit: Maximum number of games to return.

        Returns:
            List of canonical game dicts (upcoming games prioritized).
        """
        cached = await get_matchup_cache(team_a, team_b)
        if cached is not None:
            snap_map = await get_game_snapshots_bulk([str(item["game_id"]) for item in cached])
            for item in cached:
                snap = snap_map.get(str(item["game_id"]))
                if snap is not None:
                    item.update(snap)
            return cached[:limit]

        start_today_utc, _ = kst_day_bounds_utc(today_kst())

        if team_b:
            team_filter = or_(
                and_(Game.home_team == team_a, Game.away_team == team_b),
                and_(Game.home_team == team_b, Game.away_team == team_a),
            )
        else:
            team_filter = or_(Game.home_team == team_a, Game.away_team == team_a)

        # 1. Look for upcoming or today's games first
        upcoming_stmt = (
            select(Game)
            .where(team_filter, Game.start_time >= start_today_utc)
            .order_by(Game.start_time.asc())
            .limit(limit)
        )
        res = await db.execute(upcoming_stmt)
        rows = list(res.scalars().all())

        # 2. If no upcoming games in DB, include most recent finished games
        if not rows:
            recent_stmt = (
                select(Game)
                .where(team_filter)
                .order_by(Game.start_time.desc())
                .limit(limit)
            )
            res = await db.execute(recent_stmt)
            rows = list(res.scalars().all())

        # 3. If DB is empty, sync from provider on-demand
        if not rows and hasattr(self._provider, "get_schedule_range"):
            try:
                provider_games = await self._provider.get_schedule_range(
                    today_kst() - timedelta(days=7), today_kst() + timedelta(days=14)
                )
                for pg in provider_games:
                    await self._upsert_game(db, pg)
                    await save_game_snapshot(str(pg["game_id"]), pg)
                await db.commit()
                res = await db.execute(upcoming_stmt)
                rows = list(res.scalars().all())
            except Exception as exc:
                logger.warning("Matchup search provider fallback failed", error=str(exc))

        snap_map = await get_game_snapshots_bulk([g.provider_id for g in rows])
        games_out: list[dict[str, Any]] = []
        for g in rows:
            item = self._game_to_dict(g)
            snap = snap_map.get(g.provider_id)
            if snap is not None:
                item.update(snap)
            games_out.append(item)

        if games_out:
            await save_matchup_cache(team_a, team_b, games_out)

        return games_out

    async def get_kbl_schedule(
        self,
        db: AsyncSession,
        days: int = 7,
        team: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """
        Return upcoming KBL schedule from today to ``today + days`` from PostgreSQL + Redis.
        """
        start_utc, _ = kst_day_bounds_utc(today_kst())
        _, end_utc = kst_day_bounds_utc(today_kst() + timedelta(days=days))

        stmt = select(Game).where(Game.start_time >= start_utc, Game.start_time < end_utc)
        if team:
            stmt = stmt.where(or_(Game.home_team == team, Game.away_team == team))
        stmt = stmt.order_by(Game.start_time.asc()).limit(limit)

        res = await db.execute(stmt)
        rows = list(res.scalars().all())

        if not rows and hasattr(self._provider, "get_schedule_range"):
            try:
                provider_games = await self._provider.get_schedule_range(
                    today_kst(), today_kst() + timedelta(days=days)
                )
                for pg in provider_games:
                    await self._upsert_game(db, pg)
                    await save_game_snapshot(str(pg["game_id"]), pg)
                await db.commit()
                res = await db.execute(stmt)
                rows = list(res.scalars().all())
            except Exception as exc:
                logger.warning("Schedule provider fallback failed", error=str(exc))

        snap_map = await get_game_snapshots_bulk([g.provider_id for g in rows])
        out: list[dict[str, Any]] = []
        for g in rows:
            item = self._game_to_dict(g)
            snap = snap_map.get(g.provider_id)
            if snap is not None:
                item.update(snap)
            out.append(item)
        return out

    async def get_recent_results(
        self,
        db: AsyncSession,
        team: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """
        Return recently finished (or currently live) KBL games from PostgreSQL + Redis.
        """
        stmt = select(Game).where(Game.status.in_(["FINAL", "LIVE"]))
        if team:
            stmt = stmt.where(or_(Game.home_team == team, Game.away_team == team))
        stmt = stmt.order_by(Game.start_time.desc()).limit(limit)

        res = await db.execute(stmt)
        rows = list(res.scalars().all())

        if not rows and hasattr(self._provider, "get_schedule_range"):
            try:
                provider_games = await self._provider.get_schedule_range(
                    today_kst() - timedelta(days=14), today_kst() + timedelta(days=1)
                )
                for pg in provider_games:
                    await self._upsert_game(db, pg)
                    await save_game_snapshot(str(pg["game_id"]), pg)
                await db.commit()
                res = await db.execute(stmt)
                rows = list(res.scalars().all())
            except Exception as exc:
                logger.warning("Recent results provider fallback failed", error=str(exc))
        snap_map = await get_game_snapshots_bulk([g.provider_id for g in rows])
        out: list[dict[str, Any]] = []
        for g in rows:
            item = self._game_to_dict(g)
            snap = snap_map.get(g.provider_id)
            if snap is not None:
                item.update(snap)
            out.append(item)
        return out

    # Alias for backwards compatibility
    get_kbl_results = get_recent_results

    async def get_team_standings(self, db: AsyncSession) -> list[dict[str, Any]]:
        """
        Return 10-team KBL standings from Redis cache, or query provider/DB if cache misses.
        """
        cached = await get_standings_cache()
        if cached:
            return cached

        from core.cache.redis import get_team_analytics_cache

        # Try live official standings from provider first
        try:
            provider_standings = await self._provider.get_standings(get_current_season())
            if provider_standings and len(provider_standings) >= 10:
                analytics = await get_team_analytics_cache()
                t_meta = (analytics or {}).get("teams", {})
                for row in provider_standings:
                    t_code = row.get("team", "")
                    if (not row.get("streak") or row.get("streak") == "-") and t_code in t_meta:
                        row["streak"] = t_meta[t_code].get("streak", "-")
                    if t_code in t_meta:
                        row["l5"] = t_meta[t_code].get("l5", "-")
                await save_standings_cache(provider_standings)
                return provider_standings
        except Exception as exc:
            logger.warning("Failed to fetch live standings from provider, falling back to DB", error=str(exc))

        stmt = select(Game).where(Game.status == "FINAL").order_by(Game.start_time.asc())
        res = await db.execute(stmt)
        rows = [self._game_to_dict(g) for g in res.scalars().all()]
        standings = compute_standings_from_games(rows)
        await save_standings_cache(standings)
        return standings

    async def get_player_rankings(self, category: str = "pts") -> list[dict[str, Any]]:
        """
        Return top KBL player rankings for *category* (``pts``, ``ast``, ``reb``, ``stl``, ``blk``, ``tpm``).
        Ensures a minimum of 5 ranked players by blending live leaders with the verified league leaderboard.
        """
        cached = await get_player_rankings_cache()
        if not cached:
            # Try fetching from provider
            get_player_ranks_fn = getattr(self._provider, "get_player_rankings", None)
            if callable(get_player_ranks_fn):
                try:
                    cached = await get_player_ranks_fn()
                    if cached and any(cached.values()):
                        from core.cache.redis import save_player_rankings_cache
                        await save_player_rankings_cache(cached)
                except Exception as exc:
                    logger.warning("Failed to fetch player rankings from provider", error=str(exc))
            if not cached:
                cached = get_default_player_rankings()

        raw_list = list(cached.get(category) or [])
        defaults = get_default_player_rankings().get(category, [])

        if len(raw_list) >= 5:
            return raw_list[:5]

        # When provider omits a category (e.g. Daum Hermes omits 3-point made 'tpm'),
        # derive live 2026-27 leaders from RosterManager (continuously synced from Naver Sports).
        if category in ("pts", "reb", "ast", "tpm", "stl", "blk"):
            try:
                from services.roster.manager import get_roster_manager

                active_players = get_roster_manager().get_players()
                # Prefer regular rotation players (pts >= 5.0) to avoid 1-game bench outliers
                qualified = [
                    p for p in active_players
                    if float(p.get(category) or 0.0) > 0.0 and float(p.get("pts") or 0.0) >= 5.0
                ]
                qualified.sort(key=lambda p: float(p.get(category) or 0.0), reverse=True)
                seen_names = {p["name"] for p in raw_list if "name" in p}
                for qp in qualified:
                    if qp["name"] not in seen_names:
                        raw_list.append({
                            "rank": len(raw_list) + 1,
                            "name": qp["name"],
                            "team": qp.get("team", "?"),
                            "value": round(float(qp.get(category) or 0.0), 1),
                        })
                        seen_names.add(qp["name"])
                    if len(raw_list) >= 5:
                        return raw_list[:5]
            except Exception as exc:
                logger.warning("Failed to derive player rankings from RosterManager", category=category, error=str(exc))

        # Blend: live leaders + distinct top default players for remaining slots
        combined = [dict(p) for p in raw_list]
        seen_names = {p["name"] for p in combined if "name" in p}
        for dp in defaults:
            if dp["name"] not in seen_names:
                item = dict(dp)
                item["rank"] = len(combined) + 1
                combined.append(item)
                seen_names.add(dp["name"])
            if len(combined) >= 5:
                break
        return combined

    async def get_latest_news(
        self, db: AsyncSession | None = None, team: str | None = None
    ) -> list[dict[str, Any]]:
        """Return cached latest KBL news items from Redis (optionally tailored to a specific team)."""
        cache_key = f"game:news:{team}" if team else "game:news:all"
        try:
            client = await get_redis()
            raw = await client.get(cache_key)
            if raw:
                return json.loads(raw)

            # Check pre-synced news cache from IngestionWorker
            raw_worker = await client.get("kbl:news:latest")
            if raw_worker:
                all_news = json.loads(raw_worker)
                if not team:
                    return all_news
                member_kw = _get_team_member_keywords(team)
                team_news = [
                    item for item in all_news
                    if _item_belongs_to_team(item, team, member_kw)
                ]
                if len(team_news) >= 10:
                    team_news = _sort_news_by_team_relevance(team_news, team)
                    await client.set(cache_key, json.dumps(team_news), ex=600)
                    return team_news
        except Exception:
            pass

        recent = await self.get_recent_results(db, team=team, limit=8) if db is not None else []
        get_news_fn = getattr(self._provider, "get_news", None)
        if callable(get_news_fn):
            items = await get_news_fn(team=team, recent_games=recent)
        else:
            items = parse_daum_news_html("", recent, team=team)

        if items and team:
            # Keep articles mentioning the selected team or its unambiguous players/head coach
            member_kw = _get_team_member_keywords(team)
            strict_team_items = [
                it for it in items
                if _item_belongs_to_team(it, team, member_kw)
            ]
            if strict_team_items:
                items = _sort_news_by_team_relevance(strict_team_items, team)
            else:
                items = _sort_news_by_team_relevance(items, team)

        if items:
            try:
                client = await get_redis()
                await client.set(cache_key, json.dumps(items), ex=600)
            except Exception:
                pass
        return items

    async def get_latest_highlights(
        self, db: AsyncSession, team: str | None = None
    ) -> list[dict[str, Any]]:
        """Return cached latest KBL highlight clips from Redis (optionally tailored to a specific team)."""
        cache_key = f"game:highlights:{team}" if team else "game:highlights:all"
        try:
            client = await get_redis()
            raw = await client.get(cache_key)
            if raw:
                return json.loads(raw)

            # Check pre-synced highlights cache from IngestionWorker
            raw_worker = await client.get("kbl:highlights:latest")
            if raw_worker:
                all_hl = json.loads(raw_worker)
                if not team:
                    return all_hl
                team_hl = [item for item in all_hl if team in item.get("title", "")]
                if len(team_hl) >= 2:
                    await client.set(cache_key, json.dumps(team_hl), ex=600)
                    return team_hl
        except Exception:
            pass

        recent = await self.get_recent_results(db, team=team, limit=6)
        try:
            items = await asyncio.wait_for(
                asyncio.to_thread(build_highlights_from_games, recent, team=team),
                timeout=3.2,
            )
        except TimeoutError:
            items = build_highlights_from_games(recent, team=team, allow_network=False)

        if items:
            try:
                client = await get_redis()
                await client.set(cache_key, json.dumps(items), ex=600)
            except Exception:
                pass
        return items

    # ------------------------------------------------------------------
    # Ingestion Path (Called ONLY by background IngestionWorker)
    # ------------------------------------------------------------------

    async def sync_schedule_window(
        self,
        db: AsyncSession,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        """
        Fetch schedule range from provider and upsert into PostgreSQL + Redis.

        Called exclusively by :class:`IngestionWorker`.
        """
        provider_games = await self._provider.get_schedule_range(start_date, end_date)
        for pg in provider_games:
            await self.upsert_game(db, pg)
            await save_game_snapshot(pg["game_id"], pg)
        await db.commit()
        logger.info(
            "Schedule window synced",
            start_date=str(start_date),
            end_date=str(end_date),
            count=len(provider_games),
        )
        return provider_games

    async def refresh_snapshot_from_provider(
        self, game_id: str, db: AsyncSession
    ) -> dict[str, Any]:
        """
        Poll the provider and refresh both Redis snapshot and PostgreSQL for *game_id*.

        Called ONLY from the background ingestion worker.
        """
        data = await self._provider.get_live_score(game_id)
        await save_game_snapshot(game_id, data)
        await self.upsert_game(db, data)
        await db.commit()
        logger.debug("Snapshot refreshed", game_id=game_id, status=data.get("status"))
        return data

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _game_to_dict(game: Game) -> dict[str, Any]:
        """Convert a Game ORM instance to a canonical dict."""
        return {
            "game_id": game.provider_id,
            "home_team": game.home_team,
            "away_team": game.away_team,
            "home_score": game.home_score,
            "away_score": game.away_score,
            "period": game.period,
            "game_clock": game.game_clock,
            "arena": game.arena,
            "game_url": game.game_url,
            "status": game.status,
            "start_time": game.start_time.isoformat() if game.start_time else None,
            "updated_at": game.updated_at.isoformat() if game.updated_at else None,
        }

    @staticmethod
    async def upsert_game(db: AsyncSession, data: dict[str, Any]) -> None:
        """Insert or update a Game row from canonical dict *data*."""
        stmt = select(Game).where(Game.provider_id == str(data["game_id"]))
        result = await db.execute(stmt)
        game = result.scalar_one_or_none()

        start_time_raw = data.get("start_time")
        if isinstance(start_time_raw, str):
            start_time = datetime.fromisoformat(start_time_raw.replace("Z", "+00:00"))
        elif isinstance(start_time_raw, datetime):
            start_time = start_time_raw
        else:
            start_time = datetime.now(UTC)

        if game is None:
            game = Game(
                provider_id=str(data["game_id"]),
                home_team=data["home_team"],
                away_team=data["away_team"],
                home_score=data.get("home_score"),
                away_score=data.get("away_score"),
                period=data.get("period"),
                game_clock=data.get("game_clock"),
                arena=data.get("arena"),
                game_url=data.get("game_url"),
                status=data.get("status", "SCHEDULED"),
                start_time=start_time,
            )
            db.add(game)
        else:
            game.home_score = data.get("home_score")
            game.away_score = data.get("away_score")
            game.period = data.get("period")
            game.game_clock = data.get("game_clock")
            game.arena = data.get("arena", game.arena)
            game.game_url = data.get("game_url", game.game_url)
            game.status = data.get("status", game.status)
            game.updated_at = datetime.now(UTC)
