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
