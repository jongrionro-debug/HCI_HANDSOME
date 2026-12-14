"""When the clothes will be worn (final LUMI app, LUMI_APP=on).

"다음주 데이트" says nothing about the season by itself; counted from today it does. Code finds the time words,
works out the date from today (Asia/Seoul) and its Korean season, and gives both to the models. Only a season is
used (봄·여름·가을·겨울), never a weather forecast.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

SEASONS = {12: "겨울", 1: "겨울", 2: "겨울", 3: "봄", 4: "봄", 5: "봄", 6: "여름", 7: "여름", 8: "여름",
           9: "가을", 10: "가을", 11: "가을"}
# Month edges feel like the next season ("2월 말" is still cold but spring clothes start; "11월 말" is winter).
FEEL = {"초": 5, "중순": 15, "말": 25}
_SEASON_WORD = re.compile(r"봄|여름|가을|겨울|간절기|환절기")
_NUM = r"(\d{1,2}|한|두|세|네|다섯|여섯)"
_KO_NUM = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6}


def today() -> date:
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


def season_of(d: date) -> str:
    if d.month == 2 and d.day >= 25:
        return "봄"
    if d.month == 11 and d.day >= 25:
        return "겨울"
    return SEASONS[d.month]


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _n(word: str) -> int:
    return _KO_NUM.get(word) or int(word)


RULES: list[tuple[re.Pattern[str], Any]] = [
    (re.compile(r"오늘|지금|요즘"), lambda t, m: t),
    (re.compile(r"내일"), lambda t, m: t + timedelta(days=1)),
    (re.compile(r"모레"), lambda t, m: t + timedelta(days=2)),
    (re.compile(r"이번\s*주(?:말)?"), lambda t, m: t + timedelta(days=max(0, 5 - t.weekday()))),
    (re.compile(r"다다음\s*주(?:말)?"), lambda t, m: t + timedelta(days=14)),
    (re.compile(r"다음\s*주(?:말)?"), lambda t, m: t + timedelta(days=7)),
    (re.compile(_NUM + r"\s*주\s*(?:후|뒤)"), lambda t, m: t + timedelta(days=7 * _n(m.group(1)))),
    (re.compile(r"다다음\s*달"), lambda t, m: _add_months(t, 2)),
    (re.compile(r"다음\s*달"), lambda t, m: _add_months(t, 1)),
    (re.compile(_NUM + r"\s*(?:개월|달)\s*(?:후|뒤)"), lambda t, m: _add_months(t, _n(m.group(1)))),
    (re.compile(r"크리스마스|성탄절"), lambda t, m: _next(t, 12, 25)),
    (re.compile(r"연말|송년회"), lambda t, m: _next(t, 12, 28)),
    (re.compile(r"새해|신정"), lambda t, m: _next(t, 1, 1)),
    (re.compile(r"(\d{1,2})\s*월\s*(초|중순|말)?"), lambda t, m: _month(t, int(m.group(1)), m.group(2))),
]


def _next(t: date, month: int, day: int) -> date:
    d = date(t.year, month, day)
    return d if d >= t else date(t.year + 1, month, day)


def _month(t: date, month: int, part: str | None) -> date | None:
    if not 1 <= month <= 12:
        return None
    if month == t.month and not part:
        return t
    return _next(t, month, FEEL.get(part or "", 15))


def hints(text: str, now: date | None = None) -> list[dict[str, str]]:
    """[{quote, date, season}] for each time phrase, in order. An explicit season word is left to the reader."""
    now = now or today()
    found: list[tuple[int, dict[str, str]]] = []
    taken: list[range] = []
    for pattern, rule in RULES:
        for m in pattern.finditer(text or ""):
            if any(m.start() in r for r in taken):
                continue
            d = rule(now, m)
            if d is None:
                continue
            taken.append(range(m.start(), m.end()))
            found.append((m.start(), {"quote": m.group().strip(), "date": d.isoformat(), "season": season_of(d)}))
    return [h for _, h in sorted(found, key=lambda x: x[0])]


def view(text: str, now: date | None = None) -> dict[str, Any]:
    """Payload block for a model: today and the dates the user's time words point to."""
    now = now or today()
    return {"today": now.isoformat(), "season_now": season_of(now), "time_hints": hints(text, now)}


NOTE = ("`when` = today's date in Korea, its season, and the dates/seasons the user's time words point to "
        "(computed by code). When they plan for a time, dress for THAT season in Korea (layering, fabric "
        "weight, warmth); never mention weather numbers.")


def add_season(intent: dict[str, Any], sources: list[dict[str, Any]], turn_tag: str) -> dict[str, Any] | None:
    """A time phrase and no season said: record the season it falls in as a situation quoting those words."""
    if any(s.get("key") == "season" for s in intent.get("situations", [])):
        return None
    for source in sources:
        if source.get("kind") != "user_text":
            continue
        text = source.get("content") or ""
        if _SEASON_WORD.search(text):
            return None
        found = [h for h in hints(text) if h["quote"] not in ("오늘", "지금", "요즘")]
        if found:
            h = found[0]
            item = {"id": f"{turn_tag}-when", "key": "season", "value": h["season"], "raw": h["quote"],
                    "quote": h["quote"], "source_ids": [source["source_id"]]}
            intent["situations"] = [*intent.get("situations", []), item]
            return item
    return None
