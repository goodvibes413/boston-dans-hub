#!/usr/bin/env python3
"""pipeline_dates.py — one definition of "which day is this run about".

Every fetcher used to derive its own target from the wall clock
(`datetime.now(timezone.utc) - timedelta(days=1)`), and update_store.py keyed the
rolling store from `datetime.now(timezone.utc)`. Five independent copies meant a
run could not be pinned to a day, and a forced re-run later in the same day was
not reproducible — which is how the 2026-09-07 re-run at 20:42 UTC ended up
publishing that afternoon's game as if it were the previous day's.

Two functions, one env var:

    AS_OF_DATE=YYYY-MM-DD    the run's "today"

`as_of_date()` is that day; `target_game_date()` is the slate being recapped, one
day earlier. Deriving the game day from the run day rather than carrying two env
vars keeps the rolling-store key and the box-score date from drifting apart.

"Today" is the Boston calendar day, not the UTC one. GitHub's scheduler can run a
slot hours late; on 2026-11-23 the 15:00 UTC safety net fired at 01:56 UTC on the
24th — 8:56 PM Monday in Boston — and a UTC "today" filed a Tuesday brew that
recapped Monday night's games before they had finished. Every cron slot (08:00–
15:00 UTC) falls on the same calendar day in both zones, so ET only changes the
answer for exactly those late runs.

Stdlib only, per the project's dependency rule.
"""

import os
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

AS_OF_ENV = "AS_OF_DATE"
ET = ZoneInfo("America/New_York")


def today_et(now: datetime | None = None) -> date:
    """The current calendar day in Boston."""
    return (now or datetime.now(timezone.utc)).astimezone(ET).date()


def _parse(raw: str | None) -> date | None:
    """Parse YYYY-MM-DD, returning None for anything unusable.

    A malformed override must never silently become "today" without saying so —
    a wrong date is the whole bug class this module exists to prevent.
    """
    if not raw or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        print(f"  warn: {AS_OF_ENV}={raw!r} is not YYYY-MM-DD — falling back to today (ET)")
        return None


def as_of_date() -> date:
    """The run's "today" — the AS_OF_DATE override, else the current ET date."""
    return _parse(os.environ.get(AS_OF_ENV)) or today_et()


def target_game_date() -> date:
    """The day whose games this run recaps: the day before as_of_date()."""
    return as_of_date() - timedelta(days=1)


def as_of_iso() -> str:
    return as_of_date().isoformat()


def target_game_iso() -> str:
    return target_game_date().isoformat()


# ---------------------------------------------------------------------------
# Schedule timestamps: UTC instants vs Boston calendar dates
# ---------------------------------------------------------------------------
# Every fetcher stores a game's start as a UTC timestamp. For any evening game
# that timestamp is already the NEXT calendar day: a 7:30 PM ET tip-off on
# Wednesday 2026-12-02 is 00:30 UTC on Thursday. Slicing "2026-12-03T00:30Z"[:10]
# or comparing it to a UTC midnight therefore names the wrong day, and it did,
# twice in one week: the judge read an 8 PM Tuesday puck drop as a Wednesday game
# (2026-12-01), and the Upcoming list kept a game that had finished before the
# run (2026-12-03). These two helpers are the only conversion the pipeline needs.


def parse_instant(raw) -> datetime | None:
    """
    An aware UTC datetime from an ISO-8601 timestamp ("2026-12-03T00:30Z",
    "2026-12-03T00:30:00+00:00"). A naive timestamp is read as UTC, the
    fetchers' convention. A bare date or anything unparseable gives None: a
    calendar date is not an instant.
    """
    if isinstance(raw, datetime):
        dt = raw
    else:
        text = str(raw or "").strip()
        if len(text) <= 10:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def et_date_iso(raw) -> str | None:
    """
    The Boston calendar date of a schedule value, as YYYY-MM-DD.

    A bare "YYYY-MM-DD" is returned as is: fetch_schedule.py already writes
    `date` in ET. A timestamp is converted to America/New_York first, never
    sliced. None when the value is neither.
    """
    instant = parse_instant(raw)
    if instant is not None:
        return instant.astimezone(ET).date().isoformat()
    text = str(raw or "").strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Relative day words: tonight, tomorrow, last night, Sunday
# ---------------------------------------------------------------------------
# On 2026-12-22 the brew said the Bruins were "back at it tomorrow" against the
# Islanders. The game was that night at 7:00 PM ET. The prompt gave the date and
# the weekday and left "is that today or tomorrow?" to the model. day_word() is
# the one place that step is taken; the prompt states its answer beside every
# game and the judge's day-word check compares the draft against it.
#
# Worked out when the prompt is built and never stored in data/: a saved
# "tomorrow" is wrong a day later (the 2026-12-08 post showed one).

EVENING_STARTS_AT = 17  # 5 PM ET: from here on a game "today" is "tonight"


def start_hour_et(time_et) -> float | None:
    """'7:00 PM ET' as 19.0. None for 'TBD' or anything unreadable."""
    m = re.match(r"\s*(\d{1,2}):(\d{2})\s*([AP])\.?M", str(time_et or ""), re.IGNORECASE)
    if not m:
        return None
    return int(m.group(1)) % 12 + (12 if m.group(3).upper() == "P" else 0) + int(m.group(2)) / 60


def day_word(game_date, today_iso: str, time_et=None) -> str | None:
    """
    What a Boston fan calls `game_date` on `today_iso`, both ET calendar dates:
    "tonight" (or "today" before 5 PM ET or with no time announced), "tomorrow",
    "last night or yesterday" (box scores carry no start time), a bare weekday
    within six days either way, and a weekday with its date beyond that.
    None when either date is unreadable.
    """
    game_iso = et_date_iso(game_date)
    try:
        game_day, today = date.fromisoformat(game_iso or ""), date.fromisoformat(today_iso)
    except (TypeError, ValueError):
        return None
    offset = (game_day - today).days
    if offset == 0:
        hour = start_hour_et(time_et)
        return "tonight" if hour is not None and hour >= EVENING_STARTS_AT else "today"
    if offset == 1:
        return "tomorrow"
    if offset == -1:
        return "last night or yesterday"
    name = game_day.strftime("%A")
    return name if abs(offset) <= 6 else f"{name}, {game_day.strftime('%B')} {game_day.day}"


# ---------------------------------------------------------------------------
# The period a set of stats covers: "last 3 games (Dec 26-30)"
# ---------------------------------------------------------------------------
# On 2027-01-01 a trend card said Pritchard had been hot "during this entire
# month of play". Every game behind it was in December, and January was one day
# old. Nothing in the prompt said which dates the stats covered.

def date_span(first: date, last: date) -> str:
    """'Dec 30', 'Dec 26-30' or 'Dec 28-Jan 2'."""
    start = f"{first.strftime('%b')} {first.day}"
    if first == last:
        return start
    if (first.year, first.month) == (last.year, last.month):
        return f"{start}-{last.day}"
    return f"{start}-{last.strftime('%b')} {last.day}"


def in_current_period(first: date, last: date, today: date, period: str) -> bool:
    """
    True when first..last sits wholly inside `today`'s calendar "month" or "week".
    Weeks run Monday to Sunday, so Sunday's post can call Monday's game "this week".
    """
    if period == "month":
        return all((d.year, d.month) == (today.year, today.month) for d in (first, last))
    monday = today - timedelta(days=today.weekday())
    return monday <= first and last <= monday + timedelta(days=6)


# ---------------------------------------------------------------------------
# Which games are still ahead of this run
# ---------------------------------------------------------------------------
# The 2026-12-03 post's Upcoming list led with "WED 2 Charlotte Hornets at Boston
# Celtics 7:30 PM ET", a game that had ended hours before the run. fetch_nba.py
# opened its window at the run day's 00:00 UTC, which is 7 PM ET the evening
# before, so a 7:30 PM ET tip-off (00:30 UTC) passed a "today or later" test.

_FINAL_STATUSES = ("final", "game over", "completed", "post")


def is_replay_run(now: datetime | None = None) -> bool:
    """True when AS_OF_DATE pins the run to a day other than today in Boston."""
    pinned = _parse(os.environ.get(AS_OF_ENV))
    return pinned is not None and pinned != today_et(now)


def run_instant(now: datetime | None = None) -> datetime:
    """
    The moment this run stands at, as an aware UTC datetime: the wall clock, or,
    on an AS_OF_DATE replay of another day, 00:00 ET at the start of that day.
    A replay is "as of that morning", so its own day's games are still ahead.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    pinned = _parse(os.environ.get(AS_OF_ENV))
    if pinned is None or pinned == today_et(now):
        return now
    return datetime(pinned.year, pinned.month, pinned.day, tzinfo=ET).astimezone(timezone.utc)


def is_final_status(status) -> bool:
    """A schedule status that means the game is over ("Final", "Final/OT", "Game Over")."""
    return str(status or "").strip().lower().startswith(_FINAL_STATUSES)


def is_upcoming_game(game: dict, run_at: datetime | None = None, *,
                     replay: bool | None = None) -> bool:
    """
    Whether an upcoming_schedule.json game is still ahead of the run.

    Dropped: a game that is final, a game whose Boston date is before the run's
    Boston date, and a game with a known start time before the run. A game with
    no announced time ("TBD") is judged by its date alone, since its stored
    timestamp is a placeholder.

    On a replay the APIs report today's status, not the replayed day's, so a
    game that has since finished is not dropped for being final; its start time
    decides.
    """
    if not isinstance(game, dict):
        return False
    if run_at is None:
        run_at = run_instant()
    if replay is None:
        replay = is_replay_run()
    if not replay and is_final_status(game.get("status")):
        return False
    run_date = run_at.astimezone(ET).date().isoformat()
    game_date = et_date_iso(game.get("date")) or et_date_iso(game.get("datetime_utc"))
    if game_date and game_date < run_date:
        return False
    if str(game.get("time_et", "")).strip().upper() != "TBD":
        start = parse_instant(game.get("datetime_utc")) or parse_instant(game.get("date"))
        if start is not None and start < run_at:
            return False
    return True
