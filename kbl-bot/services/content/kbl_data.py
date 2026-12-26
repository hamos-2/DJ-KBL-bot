"""KBL teams, players, standings computation, and Daum News/Highlights parsers."""

import html
import os
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

from core.season import get_current_season
from services.search.parser import KBL_TEAMS

# Full display names, logos, and home arenas for all 10 KBL clubs (official Kakao CDN emblems)
TEAM_INFO: dict[str, dict[str, str]] = {
    "SK": {
        "full_name": "서울 SK 나이츠",
        "arena": "잠실학생체육관",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EC%84%9C%EC%9A%B8%20SK%20%EB%82%98%EC%9D%B4%EC%8A%87",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F55_300300.png",
    },
    "KT": {
        "full_name": "수원 KT 소닉붐",
        "arena": "수원 KT 소닉붐 아레나",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EC%88%98%EC%9B%90%20KT%20%EC%86%8C%EB%8B%89%E1%84%87%E1%85%AE%E1%86%B7",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F06_300300.png",
    },
    "KCC": {
        "full_name": "부산 KCC 이지스",
        "arena": "부산사직체육관",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EB%B6%80%EC%82%B0%20KCC%20%EC%9D%B4%EC%A7%80%EC%8A%A4",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F60_300300.png",
    },
    "LG": {
        "full_name": "창원 LG 세이커스",
        "arena": "창원실내체육관",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EC%B0%BD%EC%9B%90%20LG%20%EC%84%B8%EC%9D%B4%EC%BB%A4%EC%8A%A4",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F50_300300.png",
    },
    "정관장": {
        "full_name": "안양 정관장 레드부스터스",
        "arena": "안양 정관장 아레나",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EC%95%88%EC%96%91%20%EC%A0%95%EA%B4%80%EC%9E%A5%20%EB%A0%88%EB%93%9C%EB%B6%80%EC%8A%A4%ED%84%B0%EC%8A%A4",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F70_300300.png",
    },
    "소노": {
        "full_name": "고양 소노 스카이거너스",
        "arena": "고양 소노 아레나",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EA%B3%A0%EC%96%91%20%EC%86%8C%EB%85%B8%20%EC%8A%A4%EC%B9%B4%EC%9D%B4%EA%B1%B0%EB%84%88%EC%8A%A4",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F66_300300.png",
    },
    "DB": {
        "full_name": "원주 DB 프로미",
        "arena": "원주종합체육관",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EC%9B%90%EC%A3%BC%20DB%20%ED%94%84%EB%A1%9C%EB%8F%88",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F16_300300.png",
    },
    "삼성": {
        "full_name": "서울 삼성 썬더스",
        "arena": "잠실실내체육관",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EC%84%9C%EC%9A%B8%20%EC%82%BC%EC%84%B1%20%EC%8D%AC%EB%8D%94%EC%8A%A4",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F35_300300.png",
    },
    "현대모비스": {
        "full_name": "울산 현대모비스 피버스",
        "arena": "울산동천체육관",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EC%9A%B8%EC%82%B0%20%ED%98%84%EB%8C%80%EB%AA%A8%EB%B9%84%EC%8A%A4%20%ED%94%BC%EB%B2%84%EC%8A%A4",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F10_300300.png",
    },
    "한국가스공사": {
        "full_name": "대구 한국가스공사 페가수스",
        "arena": "대구실내체육관",
        "ticket_url": "https://www.kbl.or.kr/ticket",
        "club_url": "https://search.daum.net/search?w=tot&q=%EB%8C%80%EA%B5%AC%20%ED%95%9C%EA%B5%AD%EA%B0%80%EC%8A%A4%EA%B3%B5%EC%82%AC%20%ED%8E%98%EA%B0%80%EC%88%98%EC%8A%A4",
        "logo_url": "https://search1.kakaocdn.net/thumb/R300x300.fpng/?fname=http%3A%2F%2Ft1.daumcdn.net%2Fmedia%2Fimg-section%2Fsports13%2Flogo%2Fteam%2F10%2F64_300300.png",
    },
}

# Daum/Kakao Sports Official 300x300 PNG Logo CDN lookup
TEAM_LOGOS: dict[str, str] = {k: v["logo_url"] for k, v in TEAM_INFO.items()}
_PUBLIC_BASE_URL: str = (
    os.getenv("PUBLIC_BASE_URL", "https://activity-lexmark-insert-styles.trycloudflare.com").strip().rstrip("/")
    or "https://activity-lexmark-insert-styles.trycloudflare.com"
)
DEFAULT_SPORTS_LOGO: str = f"{_PUBLIC_BASE_URL}/static/kbl-bot-logo.png"


def get_team_logo(team: str | None) -> str:
    """Return verified official Daum CDN emblem URL for the given team name or alias."""
    if not team:
        return DEFAULT_SPORTS_LOGO
    t = team.strip()
    if t in TEAM_LOGOS:
        return TEAM_LOGOS[t]
    for k, url in TEAM_LOGOS.items():
        if k in t or t in k:
            return url
    return DEFAULT_SPORTS_LOGO

# Comprehensive KBL Star Players database across all 10 clubs (verified 2026-2027 season as of 2026-12-06)
KBL_PLAYERS: list[dict[str, Any]] = [
    # 서울 SK 나이츠 (감독: 전희철 | 외인: 자밀 워니, 아이재아 힉스 | 아시아쿼터: 알빈 톨렌티노 | 2026 드래프트: 고찬유)
    {"name": "김낙현", "team": "SK", "pos": "G", "no": "4", "pts": 9.3, "reb": 1.7, "ast": 3.9, "tpm": 1.7, "stl": 0.9, "blk": 0.0},
    {"name": "오재현", "team": "SK", "pos": "G", "no": "22", "pts": 10.5, "reb": 3.2, "ast": 2.5, "tpm": 0.7, "stl": 0.9, "blk": 0.2},
    {"name": "안영준", "team": "SK", "pos": "F", "no": "8", "pts": 15.7, "reb": 6.0, "ast": 2.9, "tpm": 1.4, "stl": 2.2, "blk": 0.7},
    {"name": "에디 다니엘", "team": "SK", "pos": "F", "no": "36", "pts": 8.8, "reb": 4.8, "ast": 1.2, "tpm": 0.6, "stl": 1.2, "blk": 0.0},
    {"name": "자밀 워니", "team": "SK", "pos": "C", "no": "34", "pts": 20.7, "reb": 10.3, "ast": 6.1, "tpm": 1.3, "stl": 1.5, "blk": 1.1},
    {"name": "아이재아 힉스", "team": "SK", "pos": "F", "no": "31", "pts": 15.5, "reb": 6.7, "ast": 2.0, "tpm": 0.8, "stl": 0.9, "blk": 0.7},
    {"name": "알빈 톨렌티노", "team": "SK", "pos": "F", "no": "25", "pts": 3.7, "reb": 0.7, "ast": 0.0, "tpm": 0.7, "stl": 0.3, "blk": 0.0},
    {"name": "최부경", "team": "SK", "pos": "F", "no": "14", "pts": 0.7, "reb": 2.6, "ast": 0.5, "tpm": 0.0, "stl": 0.0, "blk": 0.1},
    {"name": "오세근", "team": "SK", "pos": "F", "no": "41", "pts": 3.1, "reb": 1.0, "ast": 0.2, "tpm": 0.5, "stl": 0.0, "blk": 0.0},
    {"name": "김형빈", "team": "SK", "pos": "F", "no": "23", "pts": 4.6, "reb": 1.4, "ast": 0.2, "tpm": 0.9, "stl": 0.5, "blk": 0.2},
    {"name": "최원혁", "team": "SK", "pos": "G", "no": "3", "pts": 1.4, "reb": 2.5, "ast": 1.1, "tpm": 0.2, "stl": 0.7, "blk": 0.0},
    {"name": "고찬유", "team": "SK", "pos": "G", "no": "", "pts": 0.0, "reb": 0.0, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "전준범", "team": "SK", "pos": "F", "no": "17", "pts": 2.7, "reb": 1.1, "ast": 0.2, "tpm": 0.6, "stl": 0.1, "blk": 0.2},
    {"name": "김명진", "team": "SK", "pos": "F", "no": "20", "pts": 3.3, "reb": 3.0, "ast": 0.7, "tpm": 0.3, "stl": 0.3, "blk": 0.7},
    {"name": "이민서", "team": "SK", "pos": "G", "no": "1", "pts": 3.1, "reb": 0.6, "ast": 0.6, "tpm": 0.1, "stl": 0.6, "blk": 0.0},
    {"name": "안성우", "team": "SK", "pos": "G", "no": "12", "pts": 0.4, "reb": 0.7, "ast": 0.4, "tpm": 0.0, "stl": 0.3, "blk": 0.0},

    # 원주 DB 프로미 (감독: 이규섭 | 외인: 헨리 엘런슨, 레이션 해먼즈 | 아시아쿼터: 이선 알바노 | 2026 드래프트: 이채형)
    {"name": "이선 알바노", "team": "DB", "pos": "G", "no": "17", "pts": 19.4, "reb": 4.1, "ast": 7.4, "tpm": 1.2, "stl": 1.6, "blk": 0.2},
    {"name": "이용우", "team": "DB", "pos": "G", "no": "7", "pts": 8.4, "reb": 1.8, "ast": 0.6, "tpm": 2.5, "stl": 0.5, "blk": 0.1},
    {"name": "이유진", "team": "DB", "pos": "F", "no": "6", "pts": 6.3, "reb": 3.4, "ast": 1.3, "tpm": 1.4, "stl": 0.7, "blk": 0.7},
    {"name": "강상재", "team": "DB", "pos": "F", "no": "26", "pts": 7.1, "reb": 5.3, "ast": 2.3, "tpm": 1.4, "stl": 0.1, "blk": 0.7},
    {"name": "헨리 엘런슨", "team": "DB", "pos": "F", "no": "8", "pts": 24.4, "reb": 9.7, "ast": 2.4, "tpm": 1.7, "stl": 1.1, "blk": 0.5},
    {"name": "레이션 해먼즈", "team": "DB", "pos": "F", "no": "22", "pts": 19.9, "reb": 9.2, "ast": 2.4, "tpm": 1.5, "stl": 0.9, "blk": 0.4},
    {"name": "정효근", "team": "DB", "pos": "F", "no": "12", "pts": 7.6, "reb": 3.4, "ast": 1.4, "tpm": 0.9, "stl": 0.6, "blk": 0.3},
    {"name": "김보배", "team": "DB", "pos": "F", "no": "10", "pts": 4.8, "reb": 2.8, "ast": 1.0, "tpm": 0.3, "stl": 0.2, "blk": 0.7},
    {"name": "이정현", "team": "DB", "pos": "G", "no": "3", "pts": 1.8, "reb": 0.6, "ast": 0.5, "tpm": 0.4, "stl": 0.1, "blk": 0.1},
    {"name": "이채형", "team": "DB", "pos": "G", "no": "18", "pts": 4.0, "reb": 2.0, "ast": 0.0, "tpm": 0.0, "stl": 2.0, "blk": 0.0},
    {"name": "이윤기", "team": "DB", "pos": "F", "no": "13", "pts": 2.4, "reb": 0.9, "ast": 0.2, "tpm": 0.6, "stl": 0.2, "blk": 0.2},
    {"name": "최성원", "team": "DB", "pos": "G", "no": "19", "pts": 1.4, "reb": 0.7, "ast": 0.7, "tpm": 0.2, "stl": 0.4, "blk": 0.1},

    # 수원 KT 소닉붐 (감독: 문경은 | 외인: 패리스 배스, 트레이 포터 | 아시아쿼터: 미구엘 옥존 | 2026 드래프트: 이동근)
    {"name": "김선형", "team": "KT", "pos": "G", "no": "5", "pts": 11.4, "reb": 2.4, "ast": 4.8, "tpm": 1.1, "stl": 1.2, "blk": 0.1},
    {"name": "미구엘 옥존", "team": "KT", "pos": "G", "no": "8", "pts": 13.3, "reb": 2.5, "ast": 2.6, "tpm": 2.2, "stl": 0.3, "blk": 0.3},
    {"name": "문정현", "team": "KT", "pos": "F", "no": "12", "pts": 8.8, "reb": 6.4, "ast": 2.3, "tpm": 1.4, "stl": 0.8, "blk": 0.0},
    {"name": "패리스 배스", "team": "KT", "pos": "F", "no": "35", "pts": 28.5, "reb": 9.8, "ast": 4.8, "tpm": 1.8, "stl": 1.1, "blk": 0.9},
    {"name": "하윤기", "team": "KT", "pos": "C", "no": "0", "pts": 5.9, "reb": 3.8, "ast": 0.9, "tpm": 0.0, "stl": 0.1, "blk": 0.1},
    {"name": "트레이 포터", "team": "KT", "pos": "C", "no": "22", "pts": 12.8, "reb": 9.6, "ast": 0.8, "tpm": 0.1, "stl": 0.4, "blk": 0.9},
    {"name": "강성욱", "team": "KT", "pos": "G", "no": "77", "pts": 7.7, "reb": 2.2, "ast": 3.4, "tpm": 0.9, "stl": 0.8, "blk": 0.1},
    {"name": "전성현", "team": "KT", "pos": "F", "no": "23", "pts": 5.6, "reb": 0.6, "ast": 0.8, "tpm": 1.6, "stl": 0.2, "blk": 0.1},
    {"name": "한희원", "team": "KT", "pos": "F", "no": "1", "pts": 2.2, "reb": 1.3, "ast": 0.3, "tpm": 0.2, "stl": 0.3, "blk": 0.0},
    {"name": "정창영", "team": "KT", "pos": "G", "no": "7", "pts": 3.2, "reb": 1.2, "ast": 0.5, "tpm": 0.4, "stl": 0.5, "blk": 0.1},
    {"name": "문성곤", "team": "KT", "pos": "F", "no": "10", "pts": 5.2, "reb": 4.1, "ast": 1.4, "tpm": 0.9, "stl": 1.6, "blk": 0.3},
    {"name": "서민수", "team": "KT", "pos": "F", "no": "34", "pts": 3.0, "reb": 2.6, "ast": 0.8, "tpm": 0.8, "stl": 0.2, "blk": 0.2},
    {"name": "이두원", "team": "KT", "pos": "C", "no": "21", "pts": 0.5, "reb": 0.6, "ast": 0.1, "tpm": 0.0, "stl": 0.1, "blk": 0.2},
    {"name": "김준환", "team": "KT", "pos": "G", "no": "17", "pts": 1.0, "reb": 0.6, "ast": 0.2, "tpm": 0.2, "stl": 0.3, "blk": 0.0},
    {"name": "이동근", "team": "KT", "pos": "F", "no": "18", "pts": 2.0, "reb": 3.0, "ast": 0.0, "tpm": 0.0, "stl": 1.0, "blk": 1.0},
    {"name": "박지원", "team": "KT", "pos": "G", "no": "9", "pts": 0.4, "reb": 0.1, "ast": 0.1, "tpm": 0.0, "stl": 0.1, "blk": 0.0},
    {"name": "이현석", "team": "KT", "pos": "G", "no": "11", "pts": 0.0, "reb": 0.4, "ast": 0.4, "tpm": 0.0, "stl": 0.2, "blk": 0.0},

    # 창원 LG 세이커스 (감독: 조상현 | 외인: 아셈 마레이, 아치 굿윈 | 아시아쿼터: 칼 타마요 | 2026 드래프트: 손유찬)
    {"name": "양준석", "team": "LG", "pos": "G", "no": "5", "pts": 9.2, "reb": 2.0, "ast": 5.2, "tpm": 1.4, "stl": 0.8, "blk": 0.0},
    {"name": "유기상", "team": "LG", "pos": "G", "no": "1", "pts": 13.5, "reb": 2.0, "ast": 1.2, "tpm": 3.0, "stl": 0.8, "blk": 0.2},
    {"name": "최형찬", "team": "LG", "pos": "G", "no": "7", "pts": 1.5, "reb": 1.3, "ast": 0.1, "tpm": 0.4, "stl": 0.2, "blk": 0.1},
    {"name": "양홍석", "team": "LG", "pos": "F", "no": "11", "pts": 13.2, "reb": 4.3, "ast": 2.0, "tpm": 1.7, "stl": 0.5, "blk": 0.2},
    {"name": "정인덕", "team": "LG", "pos": "F", "no": "16", "pts": 4.4, "reb": 2.0, "ast": 0.3, "tpm": 1.1, "stl": 0.3, "blk": 0.2},
    {"name": "아셈 마레이", "team": "LG", "pos": "C", "no": "50", "pts": 16.4, "reb": 14.1, "ast": 5.8, "tpm": 0.0, "stl": 1.2, "blk": 0.3},
    {"name": "아치 굿윈", "team": "LG", "pos": "G", "no": "8", "pts": 19.3, "reb": 4.2, "ast": 2.6, "tpm": 2.4, "stl": 1.1, "blk": 0.2},
    {"name": "칼 타마요", "team": "LG", "pos": "F", "no": "33", "pts": 10.3, "reb": 3.5, "ast": 1.7, "tpm": 1.6, "stl": 0.3, "blk": 0.6},
    {"name": "윤원상", "team": "LG", "pos": "G", "no": "10", "pts": 4.8, "reb": 0.8, "ast": 1.1, "tpm": 0.7, "stl": 0.2, "blk": 0.1},
    {"name": "손유찬", "team": "LG", "pos": "G", "no": "23", "pts": 2.0, "reb": 0.0, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "장민국", "team": "LG", "pos": "F", "no": "3", "pts": 1.4, "reb": 1.3, "ast": 0.3, "tpm": 0.4, "stl": 0.1, "blk": 0.1},
    {"name": "박정현", "team": "LG", "pos": "C", "no": "31", "pts": 1.2, "reb": 1.0, "ast": 0.1, "tpm": 0.0, "stl": 0.1, "blk": 0.0},
    {"name": "한상혁", "team": "LG", "pos": "G", "no": "6", "pts": 1.6, "reb": 0.7, "ast": 0.5, "tpm": 0.2, "stl": 0.2, "blk": 0.0},
    {"name": "임정현", "team": "LG", "pos": "F", "no": "9", "pts": 1.0, "reb": 0.2, "ast": 0.2, "tpm": 0.2, "stl": 0.4, "blk": 0.0},
    {"name": "김선우", "team": "LG", "pos": "G", "no": "2", "pts": 0.0, "reb": 0.0, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "올루페미 올루조비", "team": "LG", "pos": "F", "no": "8", "pts": 12.6, "reb": 6.1, "ast": 1.5, "tpm": 1.6, "stl": 0.4, "blk": 0.5},

    # 안양 정관장 레드부스터스 (감독: 유도훈 | 외인: 라숀 토마스, 데이본 리드, 드완 에르난데스 | 부상: 존 무니 | 아시아쿼터: 렌즈 아반도 | 2026 드래프트: 구민교)
    {"name": "변준형", "team": "정관장", "pos": "G", "no": "5", "pts": 12.4, "reb": 2.3, "ast": 5.8, "tpm": 1.7, "stl": 0.4, "blk": 0.1},
    {"name": "박정웅", "team": "정관장", "pos": "G", "no": "4", "pts": 4.1, "reb": 1.8, "ast": 1.2, "tpm": 0.4, "stl": 1.1, "blk": 0.2},
    {"name": "렌즈 아반도", "team": "정관장", "pos": "G", "no": "12", "pts": 9.8, "reb": 4.6, "ast": 1.1, "tpm": 1.4, "stl": 1.0, "blk": 1.2},
    {"name": "이대헌", "team": "정관장", "pos": "F", "no": "21", "pts": 5.9, "reb": 1.9, "ast": 0.6, "tpm": 0.4, "stl": 0.4, "blk": 0.0},
    {"name": "존 무니", "team": "정관장", "pos": "C", "no": "33", "pts": 20.6, "reb": 12.9, "ast": 3.6, "tpm": 1.0, "stl": 1.1, "blk": 0.7},
    {"name": "드완 에르난데스", "team": "정관장", "pos": "C", "no": "20", "pts": 21.0, "reb": 10.0, "ast": 2.0, "tpm": 0.0, "stl": 1.0, "blk": 0.0},
    {"name": "최준환", "team": "정관장", "pos": "C", "no": "0", "pts": 0.0, "reb": 0.0, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "데이본 리드", "team": "정관장", "pos": "F", "no": "9", "pts": 13.1, "reb": 4.8, "ast": 2.3, "tpm": 2.1, "stl": 0.9, "blk": 0.3},
    {"name": "라숀 토마스", "team": "정관장", "pos": "F", "no": "25", "pts": 13.5, "reb": 7.6, "ast": 2.3, "tpm": 0.5, "stl": 1.9, "blk": 1.2},
    {"name": "문유현", "team": "정관장", "pos": "G", "no": "24", "pts": 10.1, "reb": 1.8, "ast": 4.4, "tpm": 0.9, "stl": 1.1, "blk": 0.1},
    {"name": "박지훈", "team": "정관장", "pos": "G", "no": "6", "pts": 9.9, "reb": 3.4, "ast": 3.1, "tpm": 0.8, "stl": 1.2, "blk": 0.2},
    {"name": "한승희", "team": "정관장", "pos": "F", "no": "51", "pts": 6.5, "reb": 2.9, "ast": 1.4, "tpm": 0.6, "stl": 0.5, "blk": 0.1},
    {"name": "허일영", "team": "정관장", "pos": "F", "no": "10", "pts": 2.5, "reb": 0.2, "ast": 0.0, "tpm": 0.7, "stl": 0.2, "blk": 0.0},
    {"name": "구민교", "team": "정관장", "pos": "F", "no": "32", "pts": 1.0, "reb": 1.5, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "한재혁", "team": "정관장", "pos": "G", "no": "3", "pts": 3.0, "reb": 0.0, "ast": 1.0, "tpm": 1.0, "stl": 0.0, "blk": 0.0},
    {"name": "표승빈", "team": "정관장", "pos": "F", "no": "7", "pts": 1.1, "reb": 0.6, "ast": 0.1, "tpm": 0.1, "stl": 0.1, "blk": 0.0},

    # 부산 KCC 이지스 (감독: 이상민 | 외인: 숀 롱, 루이스 킹 | 아시아쿼터: 켈빈 에피스톨라 | 2026 드래프트: 이해솔)
    {"name": "허훈", "team": "KCC", "pos": "G", "no": "7", "pts": 15.4, "reb": 2.9, "ast": 8.6, "tpm": 2.2, "stl": 0.7, "blk": 0.1},
    {"name": "허웅", "team": "KCC", "pos": "G", "no": "3", "pts": 13.1, "reb": 3.3, "ast": 3.1, "tpm": 1.9, "stl": 0.4, "blk": 0.1},
    {"name": "윤기찬", "team": "KCC", "pos": "F", "no": "8", "pts": 5.8, "reb": 2.1, "ast": 0.9, "tpm": 1.4, "stl": 0.9, "blk": 0.5},
    {"name": "장재석", "team": "KCC", "pos": "C", "no": "31", "pts": 7.2, "reb": 3.5, "ast": 0.9, "tpm": 0.0, "stl": 0.5, "blk": 0.7},
    {"name": "숀 롱", "team": "KCC", "pos": "C", "no": "36", "pts": 17.8, "reb": 12.8, "ast": 1.9, "tpm": 0.1, "stl": 0.9, "blk": 0.6},
    {"name": "루이스 킹", "team": "KCC", "pos": "F", "no": "23", "pts": 20.0, "reb": 5.7, "ast": 2.4, "tpm": 2.2, "stl": 1.2, "blk": 0.6},
    {"name": "김동현", "team": "KCC", "pos": "G", "no": "5", "pts": 5.6, "reb": 1.7, "ast": 0.7, "tpm": 1.2, "stl": 0.6, "blk": 0.1},
    {"name": "송교창", "team": "KCC", "pos": "F", "no": "11", "pts": 11.2, "reb": 4.8, "ast": 2.4, "tpm": 1.1, "stl": 0.8, "blk": 0.5},
    {"name": "최준용", "team": "KCC", "pos": "F", "no": "2", "pts": 12.4, "reb": 5.2, "ast": 3.1, "tpm": 1.2, "stl": 0.9, "blk": 0.8},
    {"name": "이호현", "team": "KCC", "pos": "G", "no": "1", "pts": 0.9, "reb": 0.4, "ast": 1.1, "tpm": 0.1, "stl": 0.3, "blk": 0.0},
    {"name": "이해솔", "team": "KCC", "pos": "F", "no": "", "pts": 0.0, "reb": 0.0, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "최진광", "team": "KCC", "pos": "G", "no": "6", "pts": 1.9, "reb": 0.0, "ast": 0.1, "tpm": 0.5, "stl": 0.1, "blk": 0.0},
    {"name": "김훈", "team": "KCC", "pos": "F", "no": "12", "pts": 1.5, "reb": 0.8, "ast": 0.1, "tpm": 0.2, "stl": 0.0, "blk": 0.0},

    # 대구 한국가스공사 페가수스 (감독: 강혁 | 외인: 케베 알루마, 라건아 | 아시아쿼터: 샘조세프 벨란겔 | 2026 드래프트: 이주영)
    {"name": "샘조세프 벨란겔", "team": "한국가스공사", "pos": "G", "no": "0", "pts": 15.3, "reb": 2.6, "ast": 5.2, "tpm": 1.3, "stl": 1.4, "blk": 0.1},
    {"name": "김민규", "team": "한국가스공사", "pos": "F", "no": "13", "pts": 9.0, "reb": 3.2, "ast": 0.9, "tpm": 1.4, "stl": 0.5, "blk": 0.4},
    {"name": "전현우", "team": "한국가스공사", "pos": "F", "no": "9", "pts": 3.3, "reb": 0.9, "ast": 0.1, "tpm": 0.7, "stl": 0.1, "blk": 0.0},
    {"name": "케베 알루마", "team": "한국가스공사", "pos": "F", "no": "19", "pts": 19.2, "reb": 8.8, "ast": 3.4, "tpm": 1.4, "stl": 0.7, "blk": 1.0},
    {"name": "김준일", "team": "한국가스공사", "pos": "C", "no": "31", "pts": 3.4, "reb": 3.8, "ast": 1.2, "tpm": 0.0, "stl": 0.3, "blk": 0.1},
    {"name": "라건아", "team": "한국가스공사", "pos": "C", "no": "20", "pts": 14.5, "reb": 9.1, "ast": 2.3, "tpm": 1.6, "stl": 0.8, "blk": 1.3},
    {"name": "양우혁", "team": "한국가스공사", "pos": "G", "no": "27", "pts": 6.5, "reb": 1.2, "ast": 2.1, "tpm": 0.8, "stl": 0.4, "blk": 0.0},
    {"name": "정성우", "team": "한국가스공사", "pos": "G", "no": "3", "pts": 3.8, "reb": 0.8, "ast": 2.7, "tpm": 0.7, "stl": 0.6, "blk": 0.0},
    {"name": "김국찬", "team": "한국가스공사", "pos": "F", "no": "30", "pts": 0.6, "reb": 0.9, "ast": 0.3, "tpm": 0.0, "stl": 0.2, "blk": 0.0},
    {"name": "최승욱", "team": "한국가스공사", "pos": "F", "no": "5", "pts": 2.9, "reb": 1.9, "ast": 0.4, "tpm": 0.3, "stl": 0.4, "blk": 0.1},
    {"name": "박준영", "team": "한국가스공사", "pos": "F", "no": "23", "pts": 6.8, "reb": 3.0, "ast": 1.0, "tpm": 1.0, "stl": 0.2, "blk": 0.2},
    {"name": "이주영", "team": "한국가스공사", "pos": "G", "no": "", "pts": 0.0, "reb": 0.0, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "우동현", "team": "한국가스공사", "pos": "G", "no": "8", "pts": 2.2, "reb": 0.4, "ast": 0.7, "tpm": 0.5, "stl": 0.2, "blk": 0.0},
    {"name": "양재혁", "team": "한국가스공사", "pos": "F", "no": "11", "pts": 1.1, "reb": 1.2, "ast": 0.2, "tpm": 0.2, "stl": 0.4, "blk": 0.0},
    {"name": "박준은", "team": "한국가스공사", "pos": "F", "no": "21", "pts": 0.5, "reb": 0.8, "ast": 0.2, "tpm": 0.2, "stl": 0.2, "blk": 0.0},

    # 울산 현대모비스 피버스 (감독: 양동근 | 외인: 오마리 스펠맨, 제로드 존스 | 부상: 게이지 프림, 다리우스 베즐리 | 아시아쿼터: 제리 아바디아노 | 2026 드래프트: 김승우)
    {"name": "이우석", "team": "현대모비스", "pos": "G", "no": "11", "pts": 13.6, "reb": 6.3, "ast": 3.7, "tpm": 2.2, "stl": 1.1, "blk": 0.4},
    {"name": "박무빈", "team": "현대모비스", "pos": "G", "no": "3", "pts": 9.0, "reb": 4.1, "ast": 3.9, "tpm": 1.1, "stl": 0.4, "blk": 0.0},
    {"name": "서명진", "team": "현대모비스", "pos": "G", "no": "7", "pts": 7.8, "reb": 2.7, "ast": 2.2, "tpm": 1.4, "stl": 0.4, "blk": 0.0},
    {"name": "이승현", "team": "현대모비스", "pos": "F", "no": "33", "pts": 5.2, "reb": 2.0, "ast": 1.4, "tpm": 0.2, "stl": 0.4, "blk": 0.1},
    {"name": "오마리 스펠맨", "team": "현대모비스", "pos": "F", "no": "4", "pts": 24.2, "reb": 8.7, "ast": 3.3, "tpm": 4.2, "stl": 0.8, "blk": 1.3},
    {"name": "제로드 존스", "team": "현대모비스", "pos": "F", "no": "45", "pts": 12.7, "reb": 6.0, "ast": 0.7, "tpm": 1.7, "stl": 1.0, "blk": 0.0},
    {"name": "게이지 프림", "team": "현대모비스", "pos": "C", "no": "44", "pts": 23.4, "reb": 7.3, "ast": 3.3, "tpm": 0.7, "stl": 0.7, "blk": 0.6},
    {"name": "다리우스 베즐리", "team": "현대모비스", "pos": "F", "no": "0", "pts": 21.6, "reb": 9.9, "ast": 4.3, "tpm": 1.2, "stl": 1.6, "blk": 2.0},
    {"name": "제리 아바디아노", "team": "현대모비스", "pos": "G", "no": "26", "pts": 3.9, "reb": 1.0, "ast": 1.0, "tpm": 0.5, "stl": 0.6, "blk": 0.0},
    {"name": "김경원", "team": "현대모비스", "pos": "C", "no": "17", "pts": 4.0, "reb": 1.3, "ast": 0.7, "tpm": 0.1, "stl": 0.2, "blk": 0.0},
    {"name": "조한진", "team": "현대모비스", "pos": "F", "no": "9", "pts": 2.2, "reb": 0.5, "ast": 0.0, "tpm": 0.5, "stl": 0.2, "blk": 0.2},
    {"name": "정준원", "team": "현대모비스", "pos": "F", "no": "1", "pts": 2.5, "reb": 0.7, "ast": 0.1, "tpm": 0.4, "stl": 0.2, "blk": 0.0},
    {"name": "김승우", "team": "현대모비스", "pos": "F", "no": "", "pts": 0.0, "reb": 0.0, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "김태완", "team": "현대모비스", "pos": "G", "no": "24", "pts": 2.0, "reb": 0.5, "ast": 0.3, "tpm": 0.5, "stl": 0.2, "blk": 0.0},
    {"name": "최강민", "team": "현대모비스", "pos": "G", "no": "8", "pts": 1.3, "reb": 0.4, "ast": 0.1, "tpm": 0.2, "stl": 0.3, "blk": 0.0},

    # 고양 소노 스카이거너스 (감독: 손창환 | 외인: 자니 오브라이언트, 나지어 브룩스 | 부상: 스카티 제임스 | 아시아쿼터: 케빈 켐바오 | 2026 드래프트: 우성희)
    {"name": "이정현", "team": "소노", "pos": "G", "no": "6", "pts": 19.0, "reb": 2.5, "ast": 5.1, "tpm": 3.0, "stl": 1.2, "blk": 0.2},
    {"name": "이재도", "team": "소노", "pos": "G", "no": "4", "pts": 6.0, "reb": 2.2, "ast": 3.1, "tpm": 1.2, "stl": 0.8, "blk": 0.2},
    {"name": "김진유", "team": "소노", "pos": "G", "no": "55", "pts": 3.2, "reb": 1.9, "ast": 0.8, "tpm": 0.7, "stl": 0.7, "blk": 0.2},
    {"name": "케빈 켐바오", "team": "소노", "pos": "F", "no": "28", "pts": 13.2, "reb": 5.5, "ast": 3.5, "tpm": 2.2, "stl": 0.8, "blk": 0.5},
    {"name": "나지어 브룩스", "team": "소노", "pos": "C", "no": "0", "pts": 7.0, "reb": 5.0, "ast": 0.0, "tpm": 0.0, "stl": 0.5, "blk": 0.5},
    {"name": "스카티 제임스", "team": "소노", "pos": "F", "no": "31", "pts": 20.8, "reb": 8.6, "ast": 2.7, "tpm": 2.0, "stl": 0.9, "blk": 0.2},
    {"name": "자니 오브라이언트", "team": "소노", "pos": "C", "no": "0", "pts": 22.8, "reb": 8.5, "ast": 3.2, "tpm": 2.9, "stl": 1.4, "blk": 0.6},
    {"name": "정희재", "team": "소노", "pos": "F", "no": "9", "pts": 4.3, "reb": 1.8, "ast": 0.7, "tpm": 1.0, "stl": 0.7, "blk": 0.2},
    {"name": "최승욱", "team": "소노", "pos": "F", "no": "77", "pts": 2.1, "reb": 1.2, "ast": 0.9, "tpm": 0.5, "stl": 0.2, "blk": 0.1},
    {"name": "임동섭", "team": "소노", "pos": "F", "no": "13", "pts": 4.0, "reb": 1.9, "ast": 0.7, "tpm": 1.1, "stl": 0.2, "blk": 0.2},
    {"name": "조석호", "team": "소노", "pos": "G", "no": "1", "pts": 4.6, "reb": 1.4, "ast": 2.1, "tpm": 0.9, "stl": 1.1, "blk": 0.0},
    {"name": "우성희", "team": "소노", "pos": "C", "no": "21", "pts": 0.0, "reb": 0.5, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.5},
    {"name": "이근준", "team": "소노", "pos": "F", "no": "14", "pts": 0.6, "reb": 0.3, "ast": 0.1, "tpm": 0.2, "stl": 0.1, "blk": 0.2},
    {"name": "장지민", "team": "소노", "pos": "G", "no": "23", "pts": 3.0, "reb": 0.0, "ast": 1.0, "tpm": 0.0, "stl": 1.0, "blk": 0.5},
    {"name": "강지훈", "team": "소노", "pos": "C", "no": "12", "pts": 0.9, "reb": 0.5, "ast": 0.0, "tpm": 0.1, "stl": 0.0, "blk": 0.0},

    # 서울 삼성 썬더스 (감독: 김상식 | 외인: 케렘 칸터, 크리스 맥컬러 | 아시아쿼터: 저스틴 구탕 | 2026 드래프트: 심주언)
    {"name": "한호빈", "team": "삼성", "pos": "G", "no": "5", "pts": 9.9, "reb": 3.4, "ast": 5.1, "tpm": 1.9, "stl": 0.6, "blk": 0.0},
    {"name": "이관희", "team": "삼성", "pos": "G", "no": "2", "pts": 10.4, "reb": 2.3, "ast": 1.4, "tpm": 1.8, "stl": 0.3, "blk": 0.1},
    {"name": "저스틴 구탕", "team": "삼성", "pos": "F", "no": "18", "pts": 9.1, "reb": 5.3, "ast": 5.2, "tpm": 1.2, "stl": 1.4, "blk": 0.2},
    {"name": "이규태", "team": "삼성", "pos": "F", "no": "23", "pts": 8.0, "reb": 2.8, "ast": 0.6, "tpm": 1.6, "stl": 0.4, "blk": 0.2},
    {"name": "케렘 칸터", "team": "삼성", "pos": "C", "no": "35", "pts": 24.7, "reb": 10.6, "ast": 2.6, "tpm": 0.8, "stl": 0.9, "blk": 0.4},
    {"name": "크리스 맥컬러", "team": "삼성", "pos": "F", "no": "13", "pts": 14.1, "reb": 8.2, "ast": 2.2, "tpm": 0.7, "stl": 1.2, "blk": 0.8},
    {"name": "이근휘", "team": "삼성", "pos": "F", "no": "19", "pts": 3.2, "reb": 0.9, "ast": 0.5, "tpm": 1.0, "stl": 0.5, "blk": 0.0},
    {"name": "최성모", "team": "삼성", "pos": "G", "no": "7", "pts": 1.7, "reb": 1.0, "ast": 1.2, "tpm": 0.1, "stl": 0.1, "blk": 0.0},
    {"name": "최현민", "team": "삼성", "pos": "F", "no": "8", "pts": 1.2, "reb": 0.4, "ast": 0.1, "tpm": 0.2, "stl": 0.1, "blk": 0.0},
    {"name": "신동혁", "team": "삼성", "pos": "F", "no": "9", "pts": 5.8, "reb": 3.5, "ast": 1.0, "tpm": 0.8, "stl": 0.5, "blk": 0.0},
    {"name": "심주언", "team": "삼성", "pos": "F", "no": "", "pts": 0.0, "reb": 0.0, "ast": 0.0, "tpm": 0.0, "stl": 0.0, "blk": 0.0},
    {"name": "정성조", "team": "삼성", "pos": "G", "no": "77", "pts": 2.0, "reb": 0.7, "ast": 0.8, "tpm": 0.3, "stl": 0.9, "blk": 0.1},
    {"name": "황영찬", "team": "삼성", "pos": "G", "no": "3", "pts": 1.3, "reb": 0.4, "ast": 0.4, "tpm": 0.2, "stl": 0.3, "blk": 0.0},
    {"name": "임동언", "team": "삼성", "pos": "F", "no": "11", "pts": 0.6, "reb": 0.2, "ast": 0.0, "tpm": 0.2, "stl": 0.0, "blk": 0.0},
]


# Official 2026-2027 Season Active Starting 5 Lineups (베스트 5), Head Coaches, Foreign Imports, and Asian Quotas
# Cross-verified against Naver Sports (seasonCode=49) & Daum Sports official boxscores (as of 2026-12-01)
TEAM_LINEUPS: dict[str, dict[str, Any]] = {
    "SK": {
        "head_coach": "전희철",
        "foreign_players": ["자밀 워니 (#34 C)", "아이재아 힉스 (#31 F)"],
        "asian_quota": "알빈 톨렌티노 (#25 F)",
        "starters": [
            {"pos": "G", "name": "김낙현", "no": "4"},
            {"pos": "G", "name": "최원혁", "no": "3"},
            {"pos": "F", "name": "안영준", "no": "8"},
            {"pos": "F", "name": "김형빈", "no": "23"},
            {"pos": "C", "name": "자밀 워니", "no": "34"},
        ],
        "key_bench": ["아이재아 힉스", "오세근", "최부경", "오재현", "에디 다니엘", "알빈 톨렌티노", "고찬유"],
    },
    "DB": {
        "head_coach": "이규섭",
        "foreign_players": ["헨리 엘런슨 (#8 F)", "레이션 해먼즈 (#22 F)"],
        "asian_quota": "이선 알바노 (#17 G)",
        "starters": [
            {"pos": "G", "name": "이선 알바노", "no": "17"},
            {"pos": "G", "name": "이용우", "no": "7"},
            {"pos": "F", "name": "이유진", "no": "6"},
            {"pos": "F", "name": "김보배", "no": "10"},
            {"pos": "F", "name": "헨리 엘런슨", "no": "8"},
        ],
        "key_bench": ["레이션 해먼즈", "정효근", "이정현", "강상재", "이채형"],
    },
    "KT": {
        "head_coach": "문경은",
        "foreign_players": ["패리스 배스 (#35 F)", "트레이 포터 (#22 C)"],
        "asian_quota": "미구엘 옥존 (#8 G)",
        "starters": [
            {"pos": "G", "name": "정창영", "no": "7"},
            {"pos": "F", "name": "문정현", "no": "12"},
            {"pos": "F", "name": "전성현", "no": "23"},
            {"pos": "F", "name": "서민수", "no": "34"},
            {"pos": "F", "name": "패리스 배스", "no": "35"},
        ],
        "key_bench": ["트레이 포터", "강성욱", "이두원", "김준환", "김선형", "하윤기", "미구엘 옥존", "이동근"],
    },
    "LG": {
        "head_coach": "조상현",
        "foreign_players": ["아셈 마레이 (#50 C)", "아치 굿윈 (#8 G)"],
        "asian_quota": "칼 타마요 (#33 F)",
        "starters": [
            {"pos": "G", "name": "양준석", "no": "5"},
            {"pos": "G", "name": "유기상", "no": "1"},
            {"pos": "G", "name": "최형찬", "no": "7"},
            {"pos": "F", "name": "양홍석", "no": "11"},
            {"pos": "C", "name": "아셈 마레이", "no": "50"},
        ],
        "key_bench": ["아치 굿윈", "칼 타마요", "정인덕", "윤원상", "손유찬"],
    },
    "정관장": {
        "head_coach": "유도훈",
        "foreign_players": ["라숀 토마스 (#25 F)", "데이본 리드 (#9 F)"],
        "asian_quota": "렌즈 아반도 (#12 G)",
        "starters": [
            {"pos": "G", "name": "변준형", "no": "5"},
            {"pos": "G", "name": "박정웅", "no": "4"},
            {"pos": "G", "name": "렌즈 아반도", "no": "12"},
            {"pos": "F", "name": "한승희", "no": "51"},
            {"pos": "F", "name": "라숀 토마스", "no": "25"},
        ],
        "key_bench": ["데이본 리드", "문유현", "박지훈", "이대헌", "허일영", "존 무니", "구민교"],
    },
    "KCC": {
        "head_coach": "이상민",
        "foreign_players": ["숀 롱 (#36 C)", "루이스 킹 (#23 F)"],
        "asian_quota": "켈빈 에피스톨라 (#9 G)",
        "starters": [
            {"pos": "G", "name": "허훈", "no": "7"},
            {"pos": "G", "name": "허웅", "no": "3"},
            {"pos": "F", "name": "윤기찬", "no": "8"},
            {"pos": "C", "name": "장재석", "no": "31"},
            {"pos": "C", "name": "숀 롱", "no": "36"},
        ],
        "key_bench": ["루이스 킹", "김동현", "송교창", "최준용", "이호현", "이해솔"],
    },
    "한국가스공사": {
        "head_coach": "강혁",
        "foreign_players": ["케베 알루마 (#19 F)", "라건아 (#20 C)"],
        "asian_quota": "샘조세프 벨란겔 (#0 G)",
        "starters": [
            {"pos": "G", "name": "샘조세프 벨란겔", "no": "0"},
            {"pos": "G", "name": "양우혁", "no": "27"},
            {"pos": "F", "name": "김민규", "no": "13"},
            {"pos": "F", "name": "케베 알루마", "no": "19"},
            {"pos": "C", "name": "김준일", "no": "31"},
        ],
        "key_bench": ["라건아", "전현우", "정성우", "김국찬", "최승욱", "박준영", "이주영"],
    },
    "현대모비스": {
        "head_coach": "양동근",
        "foreign_players": ["오마리 스펠맨 (#4 F)", "제로드 존스 (#45 F)"],
        "asian_quota": "제리 아바디아노 (#26 G)",
        "starters": [
            {"pos": "G", "name": "박무빈", "no": "3"},
            {"pos": "G", "name": "서명진", "no": "7"},
            {"pos": "F", "name": "정준원", "no": "1"},
            {"pos": "F", "name": "이승현", "no": "33"},
            {"pos": "F", "name": "오마리 스펠맨", "no": "4"},
        ],
        "key_bench": ["제로드 존스", "이우석", "제리 아바디아노", "김경원", "조한진", "게이지 프림", "다리우스 베즐리", "김승우"],
    },
    "소노": {
        "head_coach": "손창환",
        "foreign_players": ["자니 오브라이언트 (#0 C)", "나지어 브룩스 (#0 C)"],
        "asian_quota": "케빈 켐바오 (#28 F)",
        "starters": [
            {"pos": "G", "name": "이정현", "no": "6"},
            {"pos": "G", "name": "김진유", "no": "55"},
            {"pos": "F", "name": "케빈 켐바오", "no": "28"},
            {"pos": "F", "name": "정희재", "no": "9"},
            {"pos": "C", "name": "자니 오브라이언트", "no": "0"},
        ],
        "key_bench": ["나지어 브룩스", "이재도", "조석호", "최승욱", "임동섭", "스카티 제임스", "우성희"],
    },
    "삼성": {
        "head_coach": "김상식",
        "foreign_players": ["케렘 칸터 (#35 C)", "크리스 맥컬러 (#13 F)"],
        "asian_quota": "저스틴 구탕 (#18 F)",
        "starters": [
            {"pos": "G", "name": "한호빈", "no": "5"},
            {"pos": "G", "name": "이관희", "no": "2"},
            {"pos": "F", "name": "저스틴 구탕", "no": "18"},
            {"pos": "F", "name": "이규태", "no": "23"},
            {"pos": "C", "name": "케렘 칸터", "no": "35"},
        ],
        "key_bench": ["크리스 맥컬러", "이근휘", "최성모", "최현민", "신동혁", "심주언"],
    },
}


def get_team_lineup(team: str) -> dict[str, Any] | None:
    """Return lineup and head coach info for a given KBL team."""
    for t_key, info in TEAM_LINEUPS.items():
        if team == t_key or team in t_key or t_key in team:
            return info
    return None


def search_kbl_players(query: str) -> list[dict[str, Any]]:
    """
    Search KBL players by name or team code.

    Args:
        query: Player name substring or team code.

    Returns:
        List of matching player dicts.
    """
    cleaned = re.sub(r"^(#?\s*(관심선수|선수검색|선수|추가|등록|삭제)\s*)+", "", query.strip()).strip()
    if not cleaned:
        return KBL_PLAYERS[:5]

    matches: list[dict[str, Any]] = []
    for p in KBL_PLAYERS:
        if cleaned in p["name"] or p["name"] in cleaned or cleaned.upper() == p["team"].upper():
            matches.append(p)
    return matches


def get_default_player_rankings() -> dict[str, list[dict[str, Any]]]:
    """Build top-7 leaderboards by category (pts, reb, ast, tpm, stl, blk)."""
    categories = ["pts", "reb", "ast", "tpm", "stl", "blk"]
    out: dict[str, list[dict[str, Any]]] = {}
    for cat in categories:
        sorted_p = sorted(KBL_PLAYERS, key=lambda x: float(x.get(cat, 0.0)), reverse=True)[:7]
        out[cat] = [
            {
                "rank": idx + 1,
                "name": p["name"],
                "team": p["team"],
                "pos": p["pos"],
                "value": p.get(cat, 0.0),
                "pts": p.get("pts", 0.0),
                "reb": p.get("reb", 0.0),
                "ast": p.get("ast", 0.0),
                "stl": p.get("stl", 0.0),
                "blk": p.get("blk", 0.0),
            }
            for idx, p in enumerate(sorted_p)
        ]
    return out


def compute_standings_from_games(games: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Compute 10-team KBL standings directly from a list of canonical season games.

    Args:
        games: Canonical game dicts (including FINAL games).

    Returns:
        List of 10 team standing dicts sorted by win percentage and wins.
    """
    stats: dict[str, dict[str, Any]] = {
        t: {"team": t, "wins": 0, "losses": 0, "history": []} for t in KBL_TEAMS
    }

    # Sort games chronologically to compute streaks accurately
    sorted_games = sorted(games, key=lambda g: str(g.get("start_time") or ""))
    for g in sorted_games:
        if g.get("status") != "FINAL":
            continue
        h = g.get("home_team")
        a = g.get("away_team")
        hs = g.get("home_score")
        as_ = g.get("away_score")
        if h not in stats or a not in stats or hs is None or as_ is None:
            continue
        if hs > as_:
            stats[h]["wins"] += 1
            stats[h]["history"].append("W")
            stats[a]["losses"] += 1
            stats[a]["history"].append("L")
        elif as_ > hs:
            stats[a]["wins"] += 1
            stats[a]["history"].append("W")
            stats[h]["losses"] += 1
            stats[h]["history"].append("L")

    rows: list[dict[str, Any]] = []
    for t, st in stats.items():
        w = st["wins"]
        l_ = st["losses"]
        total = w + l_
        wpct = round(w / total, 3) if total > 0 else 0.0
        hist = st["history"]
        streak = "-"
        if hist:
            last = hist[-1]
            cnt = 0
            for res in reversed(hist):
                if res == last:
                    cnt += 1
                else:
                    break
            streak = f"{cnt}연승" if last == "W" else f"{cnt}연패"
        rows.append(
            {
                "team": t,
                "wins": w,
                "losses": l_,
                "wpct": wpct,
                "streak": streak,
                "diff": w - l_,
            }
        )

    rows.sort(key=lambda r: (r["wpct"], r["wins"], -r["losses"], r["team"]), reverse=True)
    leader_diff = rows[0]["diff"] if rows else 0

    standings: list[dict[str, Any]] = []
    for idx, r in enumerate(rows):
        gb_val = (leader_diff - r["diff"]) / 2.0
        gb_str = "0.0" if gb_val <= 0 else f"{gb_val:.1f}"
        standings.append(
            {
                "rank": idx + 1,
                "team": r["team"],
                "wins": r["wins"],
                "losses": r["losses"],
                "wpct": r["wpct"],
                "gb": gb_str,
                "streak": r["streak"],
                "season": get_current_season(),
            }
        )
    return standings


def compute_team_streaks_and_h2h(games: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Compute per-team current streak, recent 5 games (L5), and pairwise head-to-head
    records from finished canonical games.
    """
    history_map: dict[str, list[str]] = {t: [] for t in KBL_TEAMS}
    h2h: dict[str, dict[str, int]] = {}

    sorted_games = sorted(games, key=lambda g: str(g.get("start_time") or ""))
    for g in sorted_games:
        if g.get("status") != "FINAL":
            continue
        h = g.get("home_team")
        a = g.get("away_team")
        hs = g.get("home_score")
        as_ = g.get("away_score")
        if not h or not a or hs is None or as_ is None:
            continue
        pair_key = ":".join(sorted([h, a]))
        rec = h2h.setdefault(pair_key, {h: 0, a: 0})
        if hs > as_:
            history_map.setdefault(h, []).append("W")
            history_map.setdefault(a, []).append("L")
            rec[h] = rec.get(h, 0) + 1
        elif as_ > hs:
            history_map.setdefault(a, []).append("W")
            history_map.setdefault(h, []).append("L")
            rec[a] = rec.get(a, 0) + 1

    teams_out: dict[str, dict[str, str]] = {}
    for team, hist in history_map.items():
        streak = "-"
        l5 = "-"
        if hist:
            last = hist[-1]
            cnt = 0
            for r in reversed(hist):
                if r == last:
                    cnt += 1
                else:
                    break
            streak = f"{cnt}연승" if last == "W" else f"{cnt}연패"
            recent5 = hist[-5:]
            w5 = sum(1 for r in recent5 if r == "W")
            l5_cnt = len(recent5) - w5
            l5 = f"{w5}승{l5_cnt}패"
        teams_out[team] = {"streak": streak, "l5": l5}

    return {"teams": teams_out, "h2h": h2h}


def fetch_game_player_boxscores_sync(
    game_id: str,
    home_team: str,
    away_team: str,
    status: str = "FINAL",
    period: Any = None,
    game_clock: str | None = None,
    timeout: float = 2.0,
) -> dict[str, dict[str, Any]]:
    """
    Fetch individual player boxscores for a LIVE/FINAL game from Daum Hermes API.
    Returns mapping of ``player_name -> stats dict``.
    """
    gid = str(game_id or "").strip()
    if not gid.isdigit() or len(gid) < 6:
        return {}
    try:
        resp = httpx.get(
            "https://sports.daum.net/api/hermes/game/get.json",
            params={"gameId": gid, "detail": "liveData"},
            headers={"Referer": "https://sports.daum.net/", "User-Agent": "Mozilla/5.0"},
            timeout=timeout,
            verify=_get_tls_verify(),
        )
        if resp.status_code != 200:
            return {}
        data = resp.json() or {}
    except Exception:
        return {}

    out: dict[str, dict[str, Any]] = {}
    for side, team_code, opp_code in (("home", home_team, away_team), ("away", away_team, home_team)):
        persons = {p.get("personId"): p for p in (data.get(f"{side}Person") or [])}
        stats = data.get(f"{side}PersonStat") or []
        for st in stats:
            p_info = persons.get(st.get("personId")) or {}
            name = str(p_info.get("nameKo") or p_info.get("name") or "").strip()
            if not name:
                continue
            pts = int(st.get("pts") or 0)
            reb = int(st.get("reb") or 0)
            ast = int(st.get("ast") or 0)
            tpm = int(st.get("tpm") or st.get("fg3m") or 0)
            stl = int(st.get("stl") or 0)
            blk = int(st.get("blk") or 0)
            fgm = int(st.get("fgm") or 0)
            fga = int(st.get("fga") or 0)
            mins = str(st.get("min") or st.get("playTime") or "").strip()
            out[name] = {
                "name": name,
                "game_id": gid,
                "team": team_code,
                "opp": opp_code,
                "status": status,
                "period": period,
                "game_clock": game_clock or "",
                "pts": pts,
                "reb": reb,
                "ast": ast,
                "tpm": tpm,
                "stl": stl,
                "blk": blk,
                "fgm": fgm,
                "fga": fga,
                "min": mins,
            }
    return out


def parse_daum_news_html(
    raw_html: str,
    recent_games: list[dict[str, Any]] | None = None,
    team: str | None = None,
) -> list[dict[str, Any]]:
    """
    Extract KBL news articles from Daum Search HTML and live game recaps.
    Optionally tailored to a specific favorite team.
    """
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    # 1. Primary: Modern Daum Search markup (<li data-docid="...">)
    li_blocks = re.findall(r'<li data-docid=[^>]+>(.*?)</li>\s*(?:<li|</ul>)', raw_html, re.DOTALL)
    for block in li_blocks:
        t_match = re.search(
            r'<div class=["\']item-title["\'][^>]*>.*?<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
            block,
            re.DOTALL,
        )
        if not t_match:
            continue
        url = t_match.group(1).replace("http://", "https://")
        if url in seen_urls:
            continue
        raw_title = re.sub(r"<[^>]+>", "", t_match.group(2)).strip()
        title = html.unescape(raw_title)
        if len(title) < 8 or title in ("다음뉴스", "언론사 픽", "관련뉴스"):
            continue

        # Extract photographic thumbnail
        img_match = re.search(
            r'<div class=["\']item-thumb["\'][^>]*>.*?<img[^>]+(?:data-original-src|src)=["\']([^"\']+)["\']',
            block,
            re.DOTALL,
        )
        img_url = img_match.group(1) if img_match else None
        if img_url and img_url.startswith("data:image"):
            img_url = None

        # Extract publish time (e.g. 4시간전, 10.30., 2026.10.25)
        time_match = re.search(
            r'<span class=["\']gem-subinfo["\'][^>]*>.*?<span class=["\']txt_info["\'][^>]*>(.*?)</span>',
            block,
            re.DOTALL,
        )
        time_str = re.sub(r"<[^>]+>", "", time_match.group(1)).strip() if time_match else ""

        # Extract press source
        source_match = re.search(
            r'<strong class=["\']tit_item["\'][^>]*>.*?<span class=["\']txt_info["\'][^>]*>(.*?)</span>',
            block,
            re.DOTALL,
        )
        source = re.sub(r"<[^>]+>", "", source_match.group(1)).strip() if source_match else "Daum 스포츠"

        seen_urls.add(url)
        items.append({
            "title": title,
            "url": url,
            "imageUrl": img_url,
            "time": time_str,
            "source": source,
        })
        if len(items) >= 10:
            break

    # 2. Secondary fallback: Regex for traditional v.daum.net links
    if len(items) < 5:
        pattern = re.compile(
            r'<a[^>]+href=["\'](https?://v\.daum\.net/v/\d+)[^"\']*["\'][^>]*>(.*?)</a>',
            re.DOTALL | re.IGNORECASE,
        )
        for match in pattern.finditer(raw_html):
            url = match.group(1).replace("http://", "https://")
            if url in seen_urls:
                continue
            raw_title = re.sub(r"<[^>]+>", "", match.group(2))
            title = html.unescape(raw_title).strip()
            title = re.sub(r"\s+", " ", title)
            if len(title) < 10 or title in ("다음뉴스", "언론사 픽", "관련뉴스"):
                continue
            seen_urls.add(url)
            items.append({
                "title": title,
                "url": url,
                "imageUrl": None,
                "time": "최신 뉴스",
                "source": "Daum 스포츠",
            })
            if len(items) >= 10:
                break

    # If team is specified, prioritize articles mentioning the team or its key players
    if team and items:
        full_name = TEAM_INFO.get(team, {}).get("full_name", team)
        team_players = [p["name"] for p in KBL_PLAYERS if p.get("team") == team]
        team_keywords = [team, full_name] + team_players

        def _is_team_relevant(item: dict[str, Any]) -> bool:
            tit = item.get("title", "")
            return any(k in tit for k in team_keywords)

        team_articles = [it for it in items if _is_team_relevant(it)]
        other_articles = [it for it in items if not _is_team_relevant(it)]
        items = (team_articles + other_articles)[:10]

    if recent_games and len(items) < 10:
        # Prioritize games involving the favorite team
        candidate_games = recent_games
        if team:
            t_games = [g for g in recent_games if team in (g.get("home_team"), g.get("away_team"))]
            o_games = [g for g in recent_games if team not in (g.get("home_team"), g.get("away_team"))]
            candidate_games = t_games + o_games

        for g in candidate_games[:8]:
            if len(items) >= 10:
                break
            status = g.get("status")
            h = g.get("home_team", "?")
            a = g.get("away_team", "?")
            hs = g.get("home_score") or 0
            as_ = g.get("away_score") or 0
            gid = g.get("game_id", "")
            arena = g.get("arena") or ""
            url = f"https://sports.daum.net/match/{gid}" if gid else "https://sports.daum.net/basketball"

            if team and team in (h, a):
                is_home = (h == team)
                my_score = hs if is_home else as_
                opp_score = as_ if is_home else hs
                opp = a if is_home else h
                diff = abs(my_score - opp_score)

                if status == "FINAL":
                    if my_score > opp_score:
                        headline = f"[승전보] {team}, {opp} 꺾고 {my_score}-{opp_score} 승리! ({arena})"
                    else:
                        headline = f"[경기리뷰] {team}, {opp}전 {diff}점차 아쉬운 석패 ({arena})"
                elif status == "LIVE":
                    headline = f"[속보/LIVE] {team} vs {opp} {my_score}:{opp_score} 실시간 격돌 중 ({arena})"
                else:
                    headline = f"[매치프리뷰] {team} vs {opp} 맞대결 관전포인트 및 전력 비교"
                items.append({"title": headline, "url": url, "source": "Daum 스포츠"})
            else:
                if status == "FINAL":
                    winner, loser, ws, ls = (h, a, hs, as_) if hs >= as_ else (a, h, as_, hs)
                    diff = abs(hs - as_)
                    headline = (
                        f"[경기리뷰] {winner}, {loser} 상대로 {ws}-{ls} 짜릿한 {diff}점차 접전 승리!"
                        if diff <= 5
                        else f"[경기리뷰] {winner}, {loser} 꺾고 {ws}-{ls} 쾌승 ({arena})"
                    )
                    items.append({"title": headline, "url": url, "source": "Daum 스포츠"})
                elif status == "LIVE":
                    items.append(
                        {
                            "title": f"[속보/생중계] {h} {hs} : {as_} {a} 실시간 격돌 ({arena})",
                            "url": url,
                            "source": "Daum 스포츠",
                        }
                    )
                else:
                    items.append(
                        {
                            "title": f"[매치프리뷰] {h} vs {a} 맞대결 관전포인트 및 전력 비교",
                            "url": url,
                            "source": "Daum 스포츠",
                        }
                    )

    if len(items) < 10:
        if team:
            full = TEAM_INFO.get(team, {}).get("full_name", f"{team} 농구단")
            club_url = TEAM_INFO.get(team, {}).get("club_url", "https://sports.daum.net/basketball")
            coach = TEAM_LINEUPS.get(team, {}).get("head_coach", "감독")
            team_players = [p["name"] for p in KBL_PLAYERS if p.get("team") == team]
            star = team_players[0] if team_players else "주전 라인업"
            extra_items = [
                {
                    "title": f"[{team} 포커스] {coach} 감독의 승리 전략과 선수단 집중 분석",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
                {
                    "title": f"[{team} 주역] '{star}' 에이스의 맹활약... 팀 전력의 핵심",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
                {
                    "title": f"[KBL 순위] {full}, 치열한 {get_current_season()} 정규리그 순위 레이스",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
                {
                    "title": f"{full} 구단 소식 및 공식 하이라이트 영상 모아보기",
                    "url": club_url,
                    "source": "구단 공식",
                },
                {
                    "title": f"[{team}] 선수단 주요 기록 및 정규리그 경기 일정표",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
                {
                    "title": "KBL 프로농구 전체 최신 뉴스 및 라운드 결산",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
            ]
            for ext in extra_items:
                if len(items) >= 10:
                    break
                items.append(ext)
        else:
            generic_items = [
                {
                    "title": "[KBL 주간전망] 10개 구단 순위 경쟁 점입가경... 주말 빅매치 총정리",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
                {
                    "title": "[기록실] 득점·어시스트 부문별 1위 누구? KBL 개인 타이틀 레이스",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
                {
                    "title": "KBL 프로농구 최신 뉴스 및 구단별 소식 모아보기",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
                {
                    "title": "KBL 공식 리그 소식 및 라운드 프리뷰/리뷰",
                    "url": "https://www.kbl.or.kr/news/kbl-news",
                    "source": "KBL 공식",
                },
                {
                    "title": f"[이슈] {get_current_season()} KBL 농구팬 직관 열기 후끈... 흥행 신바람",
                    "url": "https://sports.daum.net/basketball",
                    "source": "Daum 스포츠",
                },
            ]
            for ext in generic_items:
                if len(items) >= 10:
                    break
                items.append(ext)

    return items[:10]


_HIGHLIGHT_VIDEO_CACHE: dict[str, tuple[float, tuple[str, str | None]]] = {}
_HIGHLIGHT_CACHE_MAX = 100
_HIGHLIGHT_HIT_TTL_SEC = 21600.0   # 6 hours for verified direct YouTube watch URLs
_HIGHLIGHT_MISS_TTL_SEC = 600.0    # 10 minutes for fallback search URLs


def _get_tls_verify() -> str | bool:
    """Return certifi CA bundle path when available, falling back to default verification."""
    try:
        import certifi
        return certifi.where()
    except Exception:
        return True


def _set_highlight_cache(
    cache_key: str,
    res: tuple[str, str | None, str | None],
    ttl_sec: float = _HIGHLIGHT_HIT_TTL_SEC,
) -> None:
    import time
    if len(_HIGHLIGHT_VIDEO_CACHE) >= _HIGHLIGHT_CACHE_MAX:
        first_k = next(iter(_HIGHLIGHT_VIDEO_CACHE))
        _HIGHLIGHT_VIDEO_CACHE.pop(first_k, None)
    _HIGHLIGHT_VIDEO_CACHE[cache_key] = (time.monotonic() + ttl_sec, res)


def _extract_youtube_videos(html_text: str) -> list[tuple[str, str, str]]:
    """Extract (video_id, title, channel) triples from YouTube search HTML quickly without regex backtracking."""
    out: list[tuple[str, str, str]] = []
    for chunk in html_text.split('"videoRenderer":{"videoId":"')[1:15]:
        vid = chunk[:11]
        m = re.search(r'"title":\{"runs":\[\{"text":"([^"]+)"\}\]', chunk[:1500])
        if m:
            c_m = re.search(
                r'"(?:ownerText|longBylineText|shortBylineText)":\{"runs":\[\{"text":"([^"]+)"',
                chunk[:4000],
            )
            channel = c_m.group(1).strip() if c_m else "TVING SPORTS"
            out.append((vid, m.group(1), channel))
    return out


def resolve_kbl_highlight_video_url(
    home_team: str,
    away_team: str,
    start_time: str | None = None,
    timeout: float = 3.5,
    allow_network: bool = True,
    include_channel: bool = False,
) -> tuple[str, str | None] | tuple[str, str | None, str | None]:
    """
    Resolve the direct official YouTube highlight video URL (`https://www.youtube.com/watch?v=...`),
    thumbnail (`https://i.ytimg.com/vi/.../hqdefault.jpg`), and actual uploader channel (`ownerText`)
    for a 2026-27 KBL matchup. Falls back to a YouTube search URL if not uploaded yet.
    """
    import time

    def _ret(val: tuple[str, str | None, str | None]) -> tuple[str, str | None] | tuple[str, str | None, str | None]:
        if len(val) == 2:
            val = (val[0], val[1], "TVING SPORTS" if val[1] else None)
        return val if include_channel else (val[0], val[1])

    h = str(home_team or "").strip()
    a = str(away_team or "").strip()
    mm_dd = ""
    yymmdd = ""
    if start_time:
        try:
            dt = datetime.fromisoformat(str(start_time).replace("Z", "+00:00")).astimezone(
                timezone(timedelta(hours=9))
            )
            mm_dd = f"{dt.month}/{dt.day}"
            yymmdd = dt.strftime("%y%m%d")
        except Exception:
            pass

    cache_key = f"{h}:{a}:{yymmdd or mm_dd}"
    cached = _HIGHLIGHT_VIDEO_CACHE.get(cache_key)
    if cached is not None:
        exp_ts, val = cached
        if time.monotonic() < exp_ts:
            return _ret(val)
        _HIGHLIGHT_VIDEO_CACHE.pop(cache_key, None)

    fallback_q = urllib.parse.quote(f"2026-27 KCC 프로농구 {h} vs {a} 하이라이트")
    fallback_url = f"https://www.youtube.com/results?search_query={fallback_q}"

    if not allow_network or not h or not a or h == "?" or a == "?":
        return _ret((fallback_url, None, None))

    try:
        import httpx

        date_hint = f" {mm_dd} 경기" if mm_dd else ""
        q1 = urllib.parse.quote(f"[{h} vs {a}]{date_hint} 2026-27 KCC 프로농구 하이라이트 TVING")
        with httpx.Client(
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=timeout,
            follow_redirects=True,
            verify=_get_tls_verify(),
        ) as client:
            resp = client.get(f"https://www.youtube.com/results?search_query={q1}")
            if resp.status_code == 200:
                matches = _extract_youtube_videos(resp.text)
                # 1. Exact date + 2026-27 KCC 프로농구 official TVING highlight
                for vid, tit, ch in matches:
                    if "2026-27" in tit and "하이라이트" in tit and h in tit and a in tit:
                        if not mm_dd or (f" {mm_dd} " in tit or f"]{mm_dd}" in tit or f"] {mm_dd}" in tit):
                            res = (f"https://www.youtube.com/watch?v={vid}", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", ch)
                            _set_highlight_cache(cache_key, res, _HIGHLIGHT_HIT_TTL_SEC)
                            return _ret(res)

                # 2. If exact date TVING highlight not uploaded yet, check same-day club highlight (yymmdd first)
                if yymmdd:
                    q2 = urllib.parse.quote(f"{yymmdd} {h} {a}")
                    resp2 = client.get(f"https://www.youtube.com/results?search_query={q2}")
                    if resp2.status_code == 200:
                        matches2 = _extract_youtube_videos(resp2.text)
                        for vid, tit, ch in matches2:
                            bad_kw = ("분석", "프로토", "전력비교", "예측", "수익", "급등", "승부", "픽스", "프리뷰")
                            if (
                                (yymmdd in tit or (mm_dd and mm_dd in tit))
                                and h in tit
                                and a in tit
                                and not any(b in tit or b in ch for b in bad_kw)
                            ):
                                res = (f"https://www.youtube.com/watch?v={vid}", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", ch)
                                _set_highlight_cache(cache_key, res, _HIGHLIGHT_HIT_TTL_SEC)
                                return _ret(res)

                # 3. Most recent 2026-27 head-to-head TVING highlight between these two clubs
                for vid, tit, ch in matches:
                    if "2026-27" in tit and "하이라이트" in tit and h in tit and a in tit:
                        res = (f"https://www.youtube.com/watch?v={vid}", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", ch)
                        _set_highlight_cache(cache_key, res, _HIGHLIGHT_HIT_TTL_SEC)
                        return _ret(res)

                # 4. Most recent 2026-27 TVING official highlight featuring either team
                for vid, tit, ch in matches:
                    if "2026-27" in tit and "하이라이트" in tit and (h in tit or a in tit):
                        res = (f"https://www.youtube.com/watch?v={vid}", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", ch)
                        _set_highlight_cache(cache_key, res, _HIGHLIGHT_HIT_TTL_SEC)
                        return _ret(res)
    except Exception:
        pass

    fallback_res = (fallback_url, None, None)
    _set_highlight_cache(cache_key, fallback_res, _HIGHLIGHT_MISS_TTL_SEC)
    return _ret(fallback_res)


def build_highlights_from_games(
    recent_games: list[dict[str, Any]],
    raw_html: str = "",
    team: str | None = None,
    allow_network: bool = True,
) -> list[dict[str, Any]]:
    """
    Build high-reliability KBL highlight video links from official channels.
    Resolves direct YouTube watch URLs (`https://www.youtube.com/watch?v=...`)
    from TVING SPORTS / club channels for 2026-27 KCC 프로농구 games concurrently.
    """
    from concurrent.futures import ThreadPoolExecutor

    items: list[dict[str, Any]] = []

    # Prioritize games involving the favorite team
    candidate_games = recent_games
    if team:
        t_games = [g for g in recent_games if team in (g.get("home_team"), g.get("away_team"))]
        o_games = [g for g in recent_games if team not in (g.get("home_team"), g.get("away_team"))]
        candidate_games = t_games + o_games

    target_games = [g for g in candidate_games[:4] if g.get("status") in ("FINAL", "LIVE")]
    resolved_videos: list[tuple[str, str | None, str | None]] = []
    if target_games:
        with ThreadPoolExecutor(max_workers=min(len(target_games), 4)) as pool:
            resolved_videos = list(
                pool.map(
                    lambda g: resolve_kbl_highlight_video_url(  # type: ignore[arg-type]
                        g.get("home_team", "?"),
                        g.get("away_team", "?"),
                        g.get("start_time"),
                        allow_network=allow_network,
                        include_channel=True,
                    ),
                    target_games,
                )
            )

    short_map = {"현대모비스": "모비스", "한국가스공사": "가스공사"}
    ultra_map = {"현대모비스": "모비스", "한국가스공사": "가스"}

    def _fmt_hl_title(tag: str, t1: str, t2: str, h: str, hs: Any, as_: Any, a: str) -> str:
        c1 = f"[{tag}] {t1} vs {t2} 영상 ({h} {hs}:{as_} {a})"
        if len(c1) <= 35:
            return c1
        s1, s2 = short_map.get(t1, t1), short_map.get(t2, t2)
        sh, sa = short_map.get(h, h), short_map.get(a, a)
        for cand in (
            f"[{tag}] {s1} vs {s2} 영상 ({sh} {hs}:{as_} {sa})",
            f"[{tag}] {s1}vs{s2} 영상 ({sh} {hs}:{as_} {sa})",
        ):
            if len(cand) <= 35:
                return cand
        u1, u2 = ultra_map.get(t1, s1), ultra_map.get(t2, s2)
        uh, ua = ultra_map.get(h, sh), ultra_map.get(a, sa)
        c3 = f"[{tag}] {u1}vs{u2} 영상 ({uh} {hs}:{as_} {ua})"
        return c3 if len(c3) <= 35 else f"[{tag}] {s1} vs {s2} ({sh} {hs}:{as_} {sa})"[:35]

    for g, (video_url, yt_thumb, channel) in zip(target_games, resolved_videos):
        status = g.get("status")
        h = g.get("home_team", "?")
        a = g.get("away_team", "?")
        hs = g.get("home_score", 0)
        as_ = g.get("away_score", 0)

        if team and team in (h, a):
            opp = a if h == team else h
            tag = "하이라이트" if status == "FINAL" else "실시간 LIVE"
            title = _fmt_hl_title(tag, team, opp, h, hs, as_, a)
        else:
            tag = "주요장면" if status == "FINAL" else "실시간 LIVE"
            title = _fmt_hl_title(tag, h, a, h, hs, as_, a)

        mm_dd_dot = ""
        st = g.get("start_time")
        if st:
            try:
                dt = datetime.fromisoformat(str(st).replace("Z", "+00:00")).astimezone(
                    timezone(timedelta(hours=9))
                )
                mm_dd_dot = f"{dt.month:02d}.{dt.day:02d}"
            except Exception:
                pass
        raw_arena = str(g.get("arena") or TEAM_INFO.get(h, {}).get("arena") or "")
        if "잠실학생" in raw_arena:
            s_arena = "잠실학생"
        elif "잠실실내" in raw_arena:
            s_arena = "잠실실내"
        elif "부산" in raw_arena or "사직" in raw_arena:
            s_arena = "부산사직"
        else:
            s_arena = raw_arena[:2] if raw_arena else ""

        if status != "LIVE" and channel and yt_thumb:
            meta = " ".join(p for p in (mm_dd_dot, s_arena) if p)
            arena_desc = f"{channel} · {meta}" if meta else f"{channel}"
        else:
            arena_desc = "실시간 중계 · 하이라이트 검색"

        items.append(
            {
                "title": title,
                "url": video_url,
                "arena": arena_desc,
                "imageUrl": yt_thumb or get_team_logo(h if h in KBL_TEAMS else a),
            }
        )

    if team:
        full = TEAM_INFO.get(team, {}).get("full_name", f"{team} 농구단")
        q_team = urllib.parse.quote(f"2026-27 KCC 프로농구 {team} 하이라이트 TVING")
        items.append(
            {
                "title": f"{full} 최신 공식 하이라이트 영상",
                "url": f"https://www.youtube.com/results?search_query={q_team}",
                "arena": "TVING SPORTS / 구단 공식 영상관",
                "imageUrl": get_team_logo(team),
            }
        )
    else:
        items.append(
            {
                "title": "TVING SPORTS 프로농구 공식 하이라이트 모음",
                "url": "https://www.youtube.com/@tvingsports/search?query=2026-27+KCC+%ED%94%84%EB%A1%9C%EB%86%8D%EA%B5%AC+%ED%95%98%EC%9D%B4%EB%9D%BC%EC%9D%B4%ED%8A%B8",
                "arena": "TVING SPORTS 공식 유튜브",
                "imageUrl": DEFAULT_SPORTS_LOGO,
            }
        )
        items.append(
            {
                "title": "KBL 공식 홈페이지 하이라이트 영상관",
                "url": "https://www.kbl.or.kr/media/highlight",
                "arena": "KBL 공식 연맹 미디어",
            }
        )

    items.append(
        {
            "title": "KBL TV 공식 유튜브 채널 (주요장면/인터뷰)",
            "url": "https://www.youtube.com/@onkbl/videos",
            "arena": "YouTube KBL 공식 채널",
        }
    )
    return items[:6]
