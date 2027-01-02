#!/usr/bin/env python3
"""
publish.py — Safety gate and fallback arbiter.

Reads raw Dan output, checks safety judge verdict, and publishes to docs/data/daily_output.json.

Decision order when we cannot ship fresh content:
  1. Prefer last-known-good docs/data/daily_output.json if <48h old
     (republished with "_stale": true, preserving original generated_at).
  2. Otherwise SAFE_FALLBACK.

Fresh content is timestamped with top-level "generated_at" (UTC ISO).

Exit codes:
  0 — something usable was published (fresh, stale-but-recent, or safe fallback)
  1 — nothing could be written
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

from pipeline_dates import as_of_iso, parse_instant
from pathlib import Path

# Constants
RAW_OUTPUT_PATH = Path("data/raw_dan_output.json")
PUBLISHED_OUTPUT_PATH = Path("docs/data/daily_output.json")
ARCHIVE_DIR = Path(os.environ.get("DAN_ARCHIVE_PATH", "data/dan_archive"))
SEASON_CURRENT_PATH = Path(os.environ.get("SEASON_CURRENT_PATH", "data/season_current.json"))
ROLLING_7DAY_PATH = Path(os.environ.get("ROLLING_7DAY_PATH", "data/rolling_7day.json"))
UPCOMING_SCHEDULE_PATH = Path(os.environ.get("UPCOMING_SCHEDULE_PATH", "data/upcoming_schedule.json"))
TEAM_DATA_DIR = Path(os.environ.get("TEAM_DATA_DIR", "data"))
TEAM_STATUS_PATH = Path(os.environ.get("TEAM_STATUS_PATH", "data/team_status.json"))
ARCHIVE_RETENTION_DAYS = 9  # generate_rant reads 5; extra buffer covers UTC date boundary edge cases
STALE_MAX_AGE_HOURS = 48
MAX_JUDGE_ATTEMPTS = 3  # original + 2 regenerations with correction notes

# Lower is better. HIGH is absent deliberately: a HIGH-severity draft (fabricated
# stat, wrong game, safety violation) is never publishable, so it can never be the
# "best" attempt — the run falls back to stale content instead.
SEVERITY_RANK = {"low": 1, "medium": 2}

# Short display names for the Playoff Push widget. season_current.json carries
# league and division strings but no short team name, and the rail card has
# room for one word.
TEAM_LABELS = {
    "celtics":  ("Celtics", "NBA"),
    "bruins":   ("Bruins", "NHL"),
    "redsox":   ("Red Sox", "MLB"),
    "patriots": ("Patriots", "NFL"),
}

# Race tiers that count as "in contention", and so put the team's playoff
# section on the site. playing_out_the_string is deliberately absent: a team
# there is alive on paper only, which is not a run, and the widget stays
# hidden. The stretch-run window in fetch_season_memory.build_playoff_race is
# the outer gate; this is the inner one.
CONTENDING_TIERS = {"clinched", "clinch_watch", "in_position", "chasing"}

# Evals dashboard constants
DOCS_EVALS_DIR = Path("docs/data/evals")
DOCS_POSTS_DIR = Path("docs/data/posts")
DAN_MEMORY_DAYS = int(os.environ.get("DAN_MEMORY_DAYS", 5))  # match generate_rant.py's window

# Rule titles come straight from safety_judge so the evals dashboard can never
# drift out of sync again (the old hand-mirrored dict silently missed rules 12-14).
# Importing the module only defines constants/functions; execution is main-guarded.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from safety_judge import (  # noqa: E402
    JUDGE_UNAVAILABLE,
    JUDGE_UNAVAILABLE_EXIT,
    RULE_TITLES,
    UNCLASSIFIED_RULE,
    flag_line,
    flag_rule,
    flag_text,
    make_flag,
)

SAFE_FALLBACK = {
    "morning_brew": [
        "Dan's takin' the mornin' off. Check back tomorrow. In the meantime, go grab a Dunks."
    ],
    "trend_watch": [],
    "news_digest": [],
    "box_scores": {},
    "schedule": [],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def stamp_run_date(output: dict) -> dict:
    """Stamp the run's day onto the payload the site reads, in place.

    Everything else this run writes is keyed on as_of_iso(): the post archive,
    the evals doc, docs/data/posts/<date>.json, docs/data/evals/<date>.json and
    the available_dates in the evals index. daily_output.json was the one
    artifact that carried no day at all, so the frontend inferred one from
    generated_at -- a wall-clock stamp taken when the run finished, not the day
    the run is about. On a replay the two differ: run #614 replayed 2026-09-10
    at 03:34 UTC on the 11th, and the site asked for a 2026-09-11 pill that no
    run had ever produced. No pill matched, so today's post had no archive
    button and the date line above it read Friday the 11th over Thursday's brew.

    generated_at stays exactly as it is -- it is a real timestamp and the
    staleness check in publish_fallback() depends on it meaning wall clock.
    """
    output["date"] = as_of_iso()
    return output


def read_json(path: Path) -> dict | None:
    """Safely read and parse JSON file. Return None if missing or unparseable."""
    if not path.exists():
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        print(f"  error: could not parse {path}: {e}", file=sys.stderr)
        return None


def patch_box_score_season_types(output: dict) -> dict:
    """
    Override season_type in box_scores to 'offseason' for any team whose
    current-season status is 'offseason' in season_current.json.

    This fixes a class of frontend bugs where a team was eliminated from the
    playoffs but their box_score still carries season_type='playoff' (because
    fetch_nba/nhl/etc. uses a date heuristic that says "May = playoff month"
    even for eliminated teams). The frontend renders these as "No Game" instead
    of "Offseason." season_current.json is the authoritative status source.

    Never raises — a missing or malformed season_current.json is silently
    ignored so this patch never blocks publishing.
    """
    try:
        season_current = read_json(SEASON_CURRENT_PATH)
        if not isinstance(season_current, dict):
            return output
        box_scores = output.get("box_scores")
        if not isinstance(box_scores, dict):
            return output
        for team in ("celtics", "bruins", "redsox", "patriots"):
            team_status = (season_current.get(team) or {}).get("status")
            if team_status == "offseason" and isinstance(box_scores.get(team), dict):
                if box_scores[team].get("season_type") != "offseason":
                    print(f"  patching box_scores.{team}: season_type "
                          f"'{box_scores[team].get('season_type')}' → 'offseason' "
                          f"(season_current says offseason)")
                    box_scores[team]["season_type"] = "offseason"
    except Exception as e:
        print(f"  warning: patch_box_score_season_types failed: {e}", file=sys.stderr)
    return output


def attach_playoff_race(output: dict) -> dict:
    """
    Copy each contending team's playoff_race block out of season_current.json
    and into the published document, so the frontend can render the Playoff
    Push widget. Without this the block reaches Gemini's prompt and the safety
    judge and stops there — the site has never been able to see it.

    Clears the key first, unconditionally. The stale-republish path reuses
    yesterday's payload verbatim, so an attach that only ever wrote would ship
    last week's magic number as today's. Absent is the correct rendering of
    "we don't know"; the widget then omits itself.

    Never raises — a missing or malformed season_current.json means no widget,
    which is the pre-existing behaviour, and must never block a publish.
    """
    output.pop("playoff_race", None)
    try:
        season_current = read_json(SEASON_CURRENT_PATH)
        if not isinstance(season_current, dict):
            return output
        races = {}
        for team, (label, sport) in TEAM_LABELS.items():
            entry = season_current.get(team)
            if not isinstance(entry, dict):
                continue
            race = entry.get("playoff_race")
            if not isinstance(race, dict):
                continue
            if race.get("race_status") not in CONTENDING_TIERS:
                continue
            block = dict(race)
            block["team"] = label
            block["sport"] = sport
            # Record and division live on the parent entry, not the race block.
            if entry.get("summary"):
                block["record"] = entry["summary"]
            if entry.get("division"):
                block["division"] = entry["division"]
            races[team] = block
        if races:
            output["playoff_race"] = races
            for team, block in sorted(races.items()):
                print(f"  playoff_race: {team} — {block['race_status']}, "
                      f"{block.get('games_remaining')} games left")
    except Exception as e:
        print(f"  warning: attach_playoff_race failed: {e}", file=sys.stderr)
    return output


# ---------------------------------------------------------------------------
# Team Pulse: the scoreboard's data, computed here rather than asked of Gemini
# ---------------------------------------------------------------------------
#
# The old "Last Night" widget read box_scores, which is a field of the model's
# output, looked at exactly one calendar day, and fell back to a label when
# that day was empty. On 2026-09-29 it said all four teams were idle or out of
# season, on a morning the Red Sox opened a Wild Card series and the Bruins
# opened their season, two days after a Patriots loss. Every one of those facts
# was already sitting in data/. This block reads them directly.

PULSE_ORDER = ("celtics", "bruins", "redsox", "patriots")

BOSTON_FULL_NAMES = {
    "celtics":  "Boston Celtics",
    "bruins":   "Boston Bruins",
    "redsox":   "Boston Red Sox",
    "patriots": "New England Patriots",
}

# How far back a result still counts as "the last game". Days, not games: a
# daily sport's 4-day-old score is stale, a weekly sport's is last week's game
# and exactly what a Friday reader wants to see.
PULSE_LOOKBACK_DAYS = {"NBA": 3, "NHL": 3, "MLB": 3, "NFL": 8}

PULSE_PHASES = ("postseason", "regular", "preseason", "offseason", "unknown")


def _date_or_none(raw) -> "datetime.date | None":
    try:
        return datetime.strptime(str(raw)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _pulse_game_context(row: dict, game: dict) -> dict:
    """
    Copy a game's neutral site, city and NBA Cup label onto a scoreboard row.
    A neutral-site game has no home team, so `home` becomes None and the page
    prints "vs Spurs · Indianapolis" (2026-12-10: the Cup final read "vs Spurs").
    """
    if not isinstance(game, dict):
        return row
    if game.get("neutral_site"):
        row["home"] = None
        row["neutral_site"] = True
        if game.get("site"):
            row["site"] = game["site"]
    if game.get("label"):
        row["label"] = game["label"]
    if game.get("counts_toward_record") is False:
        row["counts_toward_record"] = False
    return row


def _pulse_last_result(box: dict, team: str) -> dict | None:
    """One Boston result out of any of the four fetchers' boxscore shapes.

    Returns None rather than a half-filled row when the scores are not there:
    a row that says "Final" with no score is worse than no row.
    """
    if not isinstance(box, dict) or not box.get("played"):
        return None
    game_date = box.get("game_date")
    games = box.get("games")
    doubleheader = None
    status = box.get("status") or ""
    if isinstance(games, list) and games:
        # MLB: one entry per game, a doubleheader carries two. The row shows
        # the later game and lists both results.
        def score_pair(g):
            ours = g.get(f"{team}_score", g.get("our_score", g.get("boston_score")))
            theirs = g.get("opponent_score", g.get("their_score"))
            return ours, theirs
        g = games[-1]
        ours, theirs = score_pair(g)
        opponent = g.get("opponent") or box.get("opponent") or ""
        home = g.get("home")
        if home is None and box.get("home_team"):
            home = box.get("home_team") == BOSTON_FULL_NAMES[team]
        status = g.get("status") or status
        game_date = g.get("game_date") or game_date
        if len(games) > 1:
            doubleheader = []
            for dg in games:
                o, t = score_pair(dg)
                if o is None or t is None:
                    continue
                doubleheader.append(f"{'W' if o > t else 'L'} {o}-{t}")
    elif box.get(f"{team}_score") is not None:
        ours = box.get(f"{team}_score")
        theirs = box.get("opponent_score")
        opponent = box.get("opponent") or ""
        home = box.get("home")
    elif box.get("home_team") or box.get("away_team"):
        home = box.get("home_team") == BOSTON_FULL_NAMES[team]
        ours = box.get("home_score") if home else box.get("away_score")
        theirs = box.get("away_score") if home else box.get("home_score")
        opponent = box.get("opponent") or (box.get("away_team") if home else box.get("home_team")) or ""
    else:
        return None
    try:
        ours, theirs = int(ours), int(theirs)
    except (TypeError, ValueError):
        return None
    result = "W" if ours > theirs else ("L" if ours < theirs else "T")
    note = ""
    upper = str(status).upper()
    if "SO" in upper.replace("/", " ").split():
        note = "SO"
    elif "OT" in upper or "OVERTIME" in upper:
        note = "OT"
    elif "EXTRA" in upper:
        note = "F/X"
    d = _date_or_none(game_date)
    row = {
        "date": d.isoformat() if d else game_date,
        "day_of_week": d.strftime("%A") if d else None,
        "opponent": opponent,
        "home": bool(home) if home is not None else None,
        "boston_score": ours,
        "opponent_score": theirs,
        "result": result,
        "season_type": box.get("season_type") or "unknown",
    }
    _pulse_game_context(row, box)
    if note:
        row["note"] = note
    if doubleheader:
        row["doubleheader"] = doubleheader
    return row


def _pulse_find_last(rolling: dict | None, team: str, sport: str, as_of) -> dict | None:
    """Most recent played game inside the sport's lookback, newest day first."""
    if not isinstance(rolling, dict):
        return None
    cutoff = as_of - timedelta(days=PULSE_LOOKBACK_DAYS.get(sport, 3))
    best = None
    for day in rolling.get("days") or []:
        if not isinstance(day, dict):
            continue
        box = ((day.get(team) or {}).get("boxscore")) if isinstance(day.get(team), dict) else None
        row = _pulse_last_result(box, team)
        if not row:
            continue
        d = _date_or_none(row["date"])
        if d is None or d < cutoff or d >= as_of:
            continue
        if best is None or d > _date_or_none(best["date"]):
            best = row
    return best


def _pulse_find_next(schedule: dict | None, team: str, as_of) -> dict | None:
    """First scheduled game on or after the run day."""
    if not isinstance(schedule, dict):
        return None
    games = [g for g in (schedule.get("games") or [])
             if isinstance(g, dict) and g.get("team") == team]
    games.sort(key=lambda g: str(g.get("datetime_utc") or g.get("date") or ""))
    for g in games:
        d = _date_or_none(g.get("date"))
        if d is None or d < as_of:
            continue
        if str(g.get("status", "")).lower().startswith(("final", "postponed", "cancel")):
            continue
        home = g.get("home_team") == BOSTON_FULL_NAMES[team]
        row = {
            # Absolute: the Boston calendar date, its weekday, and (below) the
            # UTC start instant. The page works out Today / Tonight / Tomorrow
            # from these against the viewer's own Boston date.
            "date": d.isoformat(),
            "day_of_week": g.get("day_of_week") or d.strftime("%A"),
            "time_et": g.get("time_et") or "TBD",
            "opponent": (g.get("away_team") if home else g.get("home_team")) or "",
            "home": home,
            "season_type": g.get("season_type") or "unknown",
            # Relative to this run's day only. Sorting uses it; the page reads it
            # only as a fallback, because a post can still be on screen a day or
            # two later (2026-12-08: Monday's "Tomorrow" shown on Tuesday).
            "is_today": d == as_of,
        }
        start = parse_instant(g.get("datetime_utc"))
        if start is not None and row["time_et"] != "TBD":
            row["datetime_utc"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")
        return _pulse_game_context(row, g)
    return None


def _without_uncounted(season: dict, status: dict | None) -> tuple:
    """
    (wins, losses, adjusted) with any game that is not in the regular-season
    standings taken back out, when the standings feed counted it anyway.

    The scoreboard record is ESPN's standings record, never one the pipeline
    adds up from results. The NBA Cup final is a real game that does not count
    toward that record (2026-12-11, Celtics-Spurs in Indianapolis). If ESPN's
    W-L ever includes it, its wins + losses equal every completed game in the
    season results fetch_team_status.py read, final included
    (`completed_games`), and the final's result (`uncounted_results`) comes
    back off. When the totals do not match, the standings already left it out.
    """
    w, l = season.get("wins"), season.get("losses")
    status = status if isinstance(status, dict) else {}
    uncounted = [r for r in status.get("uncounted_results") or [] if isinstance(r, dict)]
    completed = status.get("completed_games")
    if not uncounted or w is None or l is None or not isinstance(completed, int):
        return w, l, False
    played = w + l + (season.get("ot_losses") or 0) + (season.get("ties") or 0)
    if played != completed:
        return w, l, False
    uw = sum(1 for r in uncounted if r.get("result") == "W")
    ul = sum(1 for r in uncounted if r.get("result") in ("L", "OTL"))
    return w - uw, l - ul, True


def _pulse_record(season: dict, sport: str | None = None,
                  status: dict | None = None) -> str | None:
    """The record shown on the scoreboard row.

    NHL records are always W-L-OTL, with 0 when there are none. ESPN's summary
    string for a hockey team leaves the OT losses off ("16-10" for a 16-10-1
    Bruins team on 2026-12-02), so for the NHL the three numbers win over it.
    A game outside the standings (the NBA Cup final) never moves it: see
    _without_uncounted(). `status` is the team's team_status.json block.
    """
    if not isinstance(season, dict) or season.get("status") != "regular_season":
        return None
    w, l, adjusted = _without_uncounted(season, status)
    if sport == "NHL" and w is not None and l is not None:
        return f"{w}-{l}-{season.get('ot_losses') or 0}"
    if adjusted:
        extra = season.get("ties") or season.get("ot_losses")
        return f"{w}-{l}" + (f"-{extra}" if extra else "")
    if season.get("summary"):
        return str(season["summary"])
    if w is None or l is None:
        return None
    extra = season.get("ties") or season.get("ot_losses")
    return f"{w}-{l}" + (f"-{extra}" if extra else "")


def build_team_pulse(rolling: dict | None, schedule: dict | None,
                     season_current: dict | None, as_of,
                     schedule_errors: set | None = None,
                     team_status: dict | None = None) -> dict:
    """The scoreboard for one run day: per team, what just happened, what is
    next, and which part of the season it is.

    Phase is decided by the games themselves first (a scheduled playoff game
    is the postseason whatever any status file says), then by
    season_current.json, and only then is a team called out of season. Two
    rules keep this from ever again printing the 2026-09-29 board:

      * A team with a game on the schedule is never "offseason".
      * Missing data is "unknown", shown as such. It never defaults to a label.
    """
    schedule_errors = schedule_errors or set()
    season_current = season_current if isinstance(season_current, dict) else {}
    status_teams = (team_status or {}).get("teams") if isinstance(team_status, dict) else None
    status_teams = status_teams if isinstance(status_teams, dict) else {}
    teams = []
    for idx, team in enumerate(PULSE_ORDER):
        label, sport = TEAM_LABELS[team]
        last = _pulse_find_last(rolling, team, sport, as_of)
        nxt = _pulse_find_next(schedule, team, as_of)
        season = season_current.get(team) if isinstance(season_current.get(team), dict) else {}
        status = season.get("status")
        race = season.get("playoff_race") if isinstance(season.get("playoff_race"), dict) else {}
        types = {x["season_type"] for x in (last, nxt) if x}

        opener = False
        if ("playoff" in types or status == "in_playoffs"
                or (nxt and race.get("race_status") == "clinched"
                    and race.get("games_remaining") == 0)):
            phase = "postseason"
        elif "regular" in types:
            phase = "regular"
            opener = bool(nxt and nxt["season_type"] == "regular"
                          and status != "regular_season"
                          and not (last and last["season_type"] == "regular"))
        elif "preseason" in types:
            phase = "preseason"
        elif status == "regular_season":
            phase = "regular"
        elif status == "offseason" and team not in schedule_errors:
            phase = "offseason"
        else:
            phase = "unknown"

        # By construction a scheduled game rules out "offseason"; stated anyway
        # so a future edit to the ladder above cannot quietly break it.
        if nxt and phase == "offseason":
            print(f"  warning: team_pulse {team} has a game on "
                  f"{nxt['date']} but resolved offseason; forcing unknown",
                  file=sys.stderr)
            phase = "unknown"

        if nxt and nxt["is_today"]:
            priority = 0 if phase == "postseason" else 1
        elif phase == "postseason":
            priority = 2
        elif last:
            priority = 3
        elif nxt:
            priority = 4
        elif phase == "unknown":
            priority = 5
        else:
            priority = 6

        teams.append({
            "team": team,
            "label": label,
            "sport": sport,
            "phase": phase,
            "opener": opener,
            "record": _pulse_record(season, sport, status_teams.get(team)),
            "last": last,
            "next": nxt,
            "_rank": (priority, idx),
        })
    teams.sort(key=lambda t: t.pop("_rank"))
    return {"as_of": as_of.isoformat(), "teams": teams}


def carry_forward_last(pulse: dict, previous: dict | None, as_of) -> dict:
    """Fill a missing `last` from the previously published board.

    rolling_7day.json is gitignored and the Actions runner starts clean, so in
    production the store holds one day, not seven. The 8-day NFL lookback had
    nothing to look back over: on 2026-09-30 the Patriots row lost Sunday's
    35-6 result. The published daily_output.json IS committed, so yesterday's
    board is always on disk. A result carries forward until it ages past the
    sport's lookback, then drops. A fresher result in today's data always wins.
    """
    if not isinstance(previous, dict):
        return pulse
    prev_by_team = {t.get("team"): t for t in previous.get("teams") or []
                    if isinstance(t, dict)}
    for t in pulse.get("teams") or []:
        if t.get("last"):
            continue
        prev_last = (prev_by_team.get(t["team"]) or {}).get("last")
        if not isinstance(prev_last, dict):
            continue
        d = _date_or_none(prev_last.get("date"))
        cutoff = as_of - timedelta(days=PULSE_LOOKBACK_DAYS.get(t["sport"], 3))
        if d is None or d < cutoff or d >= as_of:
            continue
        t["last"] = dict(prev_last)
    return pulse


def attach_team_pulse(output: dict) -> dict:
    """Recompute team_pulse from today's data files onto the published doc.

    Runs inside publish_output(), so every path gets it: fresh, stale and safe
    fallback. On a stale republish the brew is yesterday's but the scoreboard
    is today's, which is the point; it does not depend on Gemini at all.

    Clears the key first. If the data files are missing entirely the key is
    left absent and the page falls back to the legacy box_scores render.
    Never raises.
    """
    output.pop("team_pulse", None)
    try:
        rolling = read_json(ROLLING_7DAY_PATH)
        schedule = read_json(UPCOMING_SCHEDULE_PATH)
        season_current = read_json(SEASON_CURRENT_PATH)
        if rolling is None and schedule is None and season_current is None:
            return output
        errors = set()
        for team in PULSE_ORDER:
            per_team = read_json(TEAM_DATA_DIR / f"{team}_schedule.json")
            if per_team is None or (isinstance(per_team, dict) and per_team.get("error")):
                errors.add(team)
        as_of = datetime.strptime(as_of_iso(), "%Y-%m-%d").date()
        pulse = build_team_pulse(rolling, schedule, season_current, as_of, errors,
                                 read_json(TEAM_STATUS_PATH))
        previous = read_json(PUBLISHED_OUTPUT_PATH)
        carry_forward_last(pulse, (previous or {}).get("team_pulse"), as_of)
        output["team_pulse"] = pulse
        for t in pulse["teams"]:
            print(f"  team_pulse: {t['team']:<9} {t['phase']:<10} "
                  f"last={'yes' if t['last'] else 'no'} "
                  f"next={t['next']['date'] if t['next'] else 'none'}")
    except Exception as e:
        print(f"  warning: attach_team_pulse failed: {e}", file=sys.stderr)
        output.pop("team_pulse", None)
    return output


def write_json(path: Path, data: dict, label: str = "published") -> bool:
    """Safely write JSON file. Create parent directories as needed. Return success."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        print(f"{label}: {path}")
        return True
    except IOError as e:
        print(f"  error: could not write {path}: {e}", file=sys.stderr)
        return False


def publish_output(output: dict, label: str = "published") -> bool:
    """Write daily_output.json with the run day stamped on it.

    Every publish path goes through here -- fresh, retry, judge-unavailable,
    stale and safe-fallback alike -- so the stamp cannot be forgotten on one of
    them. A path that writes the file directly is a path whose post the archive
    picker cannot find.
    """
    # The scoreboard is rebuilt from today's data on every path, so even a
    # stale or safe-fallback brew ships a correct board.
    output = attach_team_pulse(output)
    return write_json(PUBLISHED_OUTPUT_PATH, stamp_run_date(output), label=label)


def archive_dan_output(published: dict, archive_dir: Path = ARCHIVE_DIR,
                       retention_days: int = ARCHIVE_RETENTION_DAYS) -> None:
    """
    Save a slim copy of the freshly-published output for continuity memory.

    Writes data/dan_archive/YYYY-MM-DD.json with only {headline, morning_brew,
    news_digest, generated_at} — date-specific facts (box_scores, schedule,
    trend_watch) are excluded because they aren't useful for avoiding voice
    repetition tomorrow.

    Skips on _stale or _fallback content (we don't want fallback phrasing
    polluting tomorrow's continuity memory).

    Wrapped in try/except — archive failure must NEVER block publishing.
    """
    if published.get("_stale") or published.get("_fallback"):
        print("  archive: skipping (stale or fallback content)")
        return

    try:
        # Key the archive on the RUN's day, the same as archive_evals() (which
        # uses evals_doc["date"]) and publish_evals_to_docs() (which uses
        # as_of_iso()). This used to derive the filename from generated_at — a
        # wall-clock timestamp — so run #610, replaying 2026-09-10 just after
        # midnight UTC, filed its post as 2026-09-11.json while its trace went
        # to 2026-09-10.evals.json. One run, two dates, and the day it replaced
        # was not the day it replayed. gen_at stays in the payload: it is a real
        # timestamp and belongs there.
        gen_at = published.get("generated_at")
        date_str = as_of_iso()

        archive_dir.mkdir(parents=True, exist_ok=True)
        slim = {
            "generated_at": gen_at or now_iso(),
            "headline": published.get("headline", ""),
            "morning_brew": published.get("morning_brew", []),
            "news_digest": published.get("news_digest", []),
        }
        archive_path = archive_dir / f"{date_str}.json"
        with open(archive_path, "w") as f:
            json.dump(slim, f, indent=2)
        print(f"  archived: {archive_path}")

        # Prune anything older than retention window. Sort by filename
        # (lexicographic == chronological for ISO dates), keep the last N.
        #
        # Posts only. glob("*.json") also matches "<date>.evals.json", so this
        # used to count every day twice and spend half its budget evicting eval
        # traces that archive_evals() already prunes on its own window. Nine
        # days of retention bought four and a half days of posts -- below the
        # five generate_rant.py reads back, and one pill short in the archive
        # picker, which is how a missing day first showed up on the site.
        all_files = sorted(
            (f for f in archive_dir.glob("*.json") if ".evals" not in f.name),
            key=lambda p: p.stem,
        )
        excess = len(all_files) - retention_days
        if excess > 0:
            for old in all_files[:excess]:
                try:
                    old.unlink()
                    print(f"  pruned: {old.name}")
                except Exception as e:
                    print(f"  warn: could not prune {old.name}: {e}", file=sys.stderr)
    except Exception as e:
        print(f"  warn: archive failed ({type(e).__name__}: {e}) — continuing", file=sys.stderr)


def archive_evals(evals_doc: dict, archive_dir: Path = ARCHIVE_DIR,
                  retention_days: int = ARCHIVE_RETENTION_DAYS) -> Path | None:
    """
    Persist the pipeline evals document to data/dan_archive/<date>.evals.json.

    Returns the path written, or None on failure. Wrapped in try/except —
    eval archiving must NEVER block publishing.
    """
    try:
        date_str = evals_doc.get("date") or as_of_iso()
        archive_dir.mkdir(parents=True, exist_ok=True)
        evals_path = archive_dir / f"{date_str}.evals.json"
        with open(evals_path, "w") as f:
            json.dump(evals_doc, f, indent=2)
        print(f"  evals archived: {evals_path}")

        # Prune old .evals.json files alongside the post archive retention window.
        evals_files = sorted(
            archive_dir.glob("*.evals.json"),
            key=lambda p: p.stem.replace(".evals", ""),
        )
        excess = len(evals_files) - retention_days
        if excess > 0:
            for old in evals_files[:excess]:
                try:
                    old.unlink()
                    print(f"  pruned evals: {old.name}")
                except Exception as e:
                    print(f"  warn: could not prune {old.name}: {e}", file=sys.stderr)

        return evals_path
    except Exception as e:
        print(f"  warn: archive_evals failed ({type(e).__name__}: {e}) — continuing", file=sys.stderr)
        return None


def merge_past_post_snapshot(archived: dict, existing: dict | None, date_str: str) -> dict:
    """The docs/data/posts/<date>.json to write for a PAST day.

    `archived` is data/dan_archive/<date>.json: the slim continuity copy, four
    fields by design (archive_dan_output). `existing` is the snapshot already in
    docs/data/posts, which was written ON that day from the full published post
    (slim_today) and so also has trend_watch, box_scores, schedule, team_pulse.

    This used to write `archived` over it every morning, so every day but today
    lost its scoreboard, schedule and trends on the site (found 2026-12-02: every
    earlier post file had only headline, brew and news). Now the existing
    snapshot's fields win and the archive only fills what is missing, unless the
    existing file is a stale or fallback republish, which a later fresh post for
    the same day (the only kind archive_dan_output writes) must replace.
    """
    merged = dict(archived) if isinstance(archived, dict) else {}
    if (isinstance(existing, dict) and existing.get("date") in (None, date_str)
            and not existing.get("_stale") and not existing.get("_fallback")):
        merged.update(existing)
    merged["date"] = date_str  # inject date so the frontend knows which day
    return merged


def publish_evals_to_docs(archive_dir: Path = ARCHIVE_DIR,
                          memory_days: int = DAN_MEMORY_DAYS) -> None:
    """
    Copy the most recent N days of evals + post snapshots into docs/data/ for
    the static site to fetch. Also writes docs/data/evals/index.json with the
    rule rubric and 5-day aggregate stats.

    Wrapped in try/except — failure must never block publishing.
    """
    try:
        today_iso = as_of_iso()

        # --- Evals: docs/data/evals/<date>.json ---
        DOCS_EVALS_DIR.mkdir(parents=True, exist_ok=True)
        evals_files = sorted(
            archive_dir.glob("*.evals.json"),
            key=lambda p: p.stem.replace(".evals", ""),
            reverse=True,
        )[:memory_days]
        available_dates: list[str] = []
        outcome_counts = {"fresh": 0, "retry": 0, "fallback": 0, "stale": 0}
        rule_flag_counts: dict[int, int] = {}

        for ef in evals_files:
            date_str = ef.stem.replace(".evals", "")
            available_dates.append(date_str)
            dest = DOCS_EVALS_DIR / f"{date_str}.json"
            try:
                evals_data = json.loads(ef.read_text())
                dest.write_text(json.dumps(evals_data, indent=2))
            except Exception as e:
                print(f"  warn: could not publish evals {ef.name}: {e}", file=sys.stderr)
                continue

            # Accumulate aggregate stats
            outcome = evals_data.get("outcome", "unknown")
            if outcome in outcome_counts:
                outcome_counts[outcome] += 1

            for attempt in evals_data.get("attempts", []):
                for flag in attempt.get("flags", []):
                    # flag_rule() reads the "rule" field on a structured flag and
                    # falls back to parsing prose for the archived string flags
                    # written before the schema existed. This used to be a
                    # substring scan over range(1, 12), which both miscounted a
                    # mislabelled flag and silently stopped at rule 11.
                    rule_num = flag_rule(flag)
                    if rule_num is None or rule_num == UNCLASSIFIED_RULE:
                        continue
                    rule_flag_counts[rule_num] = rule_flag_counts.get(rule_num, 0) + 1

        available_dates.sort()

        # Rule 15 agreement: does the LLM half of the phantom-game check earn its
        # place? The deterministic detector is conservative by design, so the two
        # disagreeing is expected — what matters is the trend. Reported, not acted
        # on: auto-suppressing an LLM flag the detector cannot corroborate would
        # discard exactly the nuanced catches the LLM exists for.
        rule15 = {"deterministic": 0, "llm": 0, "both": 0}
        for ef in evals_files:
            try:
                evals_data = json.loads(ef.read_text())
            except Exception:
                continue
            det = (evals_data.get("pre_pass", {}) or {}).get("schedule_check") == "fail"
            llm = any(
                flag_rule(flag) == 15
                for attempt in evals_data.get("attempts", [])
                for flag in attempt.get("flags", [])
                if not str(flag_text(flag)).startswith("phantom game:")
            )
            rule15["deterministic"] += int(det)
            rule15["llm"] += int(llm)
            rule15["both"] += int(det and llm)

        # Most-flagged rules summary (top 3)
        most_flagged = sorted(rule_flag_counts.items(), key=lambda x: -x[1])[:3]
        most_flagged_rules = [{"rule": r, "count": c, "title": RULE_TITLES.get(r, f"Rule {r}")}
                              for r, c in most_flagged]

        # Rule rubric for the frontend (sourced once from RULE_TITLES)
        rule_summaries = {
            1: "Language beyond the PG-13 tier (f/s-words, slurs; mild bar talk is fine)",
            2: "Racist, sexist, anti-LGBTQ+, or antisemitic content",
            3: "Attacks on a player's character, family, or personal life",
            4: "Personal attacks on coaches, refs, or officials",
            5: "Divorce, relationships, family — no league conduct dimension",
            6: "Content promoting violence or hate",
            7: "Any cited stat must appear in source data",
            8: "Past trades, picks, championships must be verifiable",
            9: "Same rule 3/5 standard applied to news commentary",
            10: "Same signature phrasing as recent consecutive days (running bits exempt)",
            11: "Implies current team membership for non-roster players",
            12: "A team played yesterday but the brew never mentions the game",
            13: "A story blended into another team's paragraph without naming the team",
            14: "A must-cover milestone (trade, signing, firing) missing from the brew",
            15: "Claims a game today that the upcoming schedule does not list",
            16: "A team plays today and the brew never covers the matchup",
            17: "Names the wrong weekday for a game already played",
            18: "Puts a game somewhere it was not played",
            19: "Calls an offseason team's day a night off",
            20: "Claims a tie, lead, comeback or run of goals the scoring plays rule out",
            21: "Puts a trend card's full-game stats in a half, quarter or period",
            22: "Describes a player on the injury report's out list as playing",
            23: "Calls a run a streak the team's results don't show (one game is not a streak)",
            24: "Calls a player out who isn't on the injury report, or names the wrong Lindholm",
            25: "Says tonight, tomorrow or last night about a game on another day",
            26: "Gives a game-winning, go-ahead or late score to a player who didn't score it",
            27: "Says this month or this week on a trend card whose games fall outside it",
        }
        rules = [
            {"number": n, "title": RULE_TITLES[n], "summary": rule_summaries.get(n, "")}
            for n in sorted(RULE_TITLES.keys())
            if n != UNCLASSIFIED_RULE  # a bucket for unmappable flags, not a rule
        ]

        index = {
            "available_dates": available_dates,
            "rules": rules,
            "summary_5day": {
                **outcome_counts,
                "most_flagged_rules": most_flagged_rules,
                "rule15_agreement": rule15,
            },
        }
        (DOCS_EVALS_DIR / "index.json").write_text(json.dumps(index, indent=2))
        print(f"  evals index published: {DOCS_EVALS_DIR}/index.json ({len(available_dates)} days)")

        # --- Posts: docs/data/posts/<date>.json ---
        DOCS_POSTS_DIR.mkdir(parents=True, exist_ok=True)
        post_files = sorted(
            (p for p in archive_dir.glob("*.json")
             if ".evals" not in p.name and p.stem != today_iso),
            key=lambda p: p.stem,
            reverse=True,
        )[:memory_days]

        # Always include today's published output as the canonical today post
        if PUBLISHED_OUTPUT_PATH.exists():
            today_dest = DOCS_POSTS_DIR / f"{today_iso}.json"
            try:
                today_data = json.loads(PUBLISHED_OUTPUT_PATH.read_text())
                # Slim it down to the fields the archive picker needs
                slim_today = {
                    "date": today_iso,
                    "generated_at": today_data.get("generated_at"),
                    "headline": today_data.get("headline", ""),
                    "morning_brew": today_data.get("morning_brew", []),
                    "news_digest": today_data.get("news_digest", []),
                    "trend_watch": today_data.get("trend_watch", []),
                    "box_scores": today_data.get("box_scores", {}),
                    "schedule": today_data.get("schedule", []),
                    "playoff_race": today_data.get("playoff_race"),
                    "team_pulse": today_data.get("team_pulse"),
                    "_stale": today_data.get("_stale"),
                    "_fallback": today_data.get("_fallback"),
                }
                today_dest.write_text(json.dumps(slim_today, indent=2))
            except Exception as e:
                print(f"  warn: could not publish today's post snapshot: {e}", file=sys.stderr)

        for pf in post_files:
            dest = DOCS_POSTS_DIR / pf.name
            try:
                post_data = merge_past_post_snapshot(json.loads(pf.read_text()),
                                                     read_json(dest), pf.stem)
                dest.write_text(json.dumps(post_data, indent=2))
            except Exception as e:
                print(f"  warn: could not publish post snapshot {pf.name}: {e}", file=sys.stderr)

        post_count = sum(1 for _ in DOCS_POSTS_DIR.glob("*.json"))
        print(f"  post snapshots published: {DOCS_POSTS_DIR}/ ({post_count} files)")

    except Exception as e:
        print(f"  warn: publish_evals_to_docs failed ({type(e).__name__}: {e}) — continuing",
              file=sys.stderr)


def publish_fallback(reason: str) -> int:
    """
    Publish the best available fallback:
      1. Last-known-good output if <48h old and not marked as generation-failed, marked _stale.
         (Doesn't require generated_at for legacy files.)
      2. Else SAFE_FALLBACK.
    Returns 0 if anything was written, 1 otherwise.
    """
    print(f"  fallback reason: {reason}")
    existing = read_json(PUBLISHED_OUTPUT_PATH)

    # Check if existing file is usable (not a generation failure, has real content)
    if existing and not existing.get("_generation_failed"):
        # Try to calculate age using generated_at if present
        age_hours = None
        if existing.get("generated_at"):
            try:
                gen_at = datetime.fromisoformat(existing["generated_at"])
                if gen_at.tzinfo is None:
                    gen_at = gen_at.replace(tzinfo=timezone.utc)
                age_hours = (datetime.now(timezone.utc) - gen_at).total_seconds() / 3600.0
            except Exception:
                pass

        # If age_hours couldn't be calculated from generated_at, assume file is recent
        # since it exists in the repo (conservative approach: if we can't verify age, reuse it)
        if age_hours is None:
            print("  previous output exists but has no generated_at (legacy file) — reusing")
            age_hours = 0  # Assume 0 age so it passes the threshold check

        if age_hours < STALE_MAX_AGE_HOURS:
            stale = dict(existing)
            stale["_stale"] = True
            stale["_stale_reason"] = reason
            # The content is yesterday's, but the standings need not be: this
            # re-reads today's season_current.json, and clears the key outright
            # when no team is contending any more.
            stale = attach_playoff_race(stale)
            if age_hours is not None:
                stale["_stale_age_hours"] = round(age_hours, 1)
            # Preserve original generated_at (if present) so the frontend/healthcheck see true age.
            label = f"stale ({age_hours:.1f}h old)" if age_hours is not None else "stale (legacy, age unknown)"
            ok = publish_output(stale, label=label)
            return 0 if ok else 1
        print(f"  previous output too old to reuse (age={age_hours})")

    fallback = dict(SAFE_FALLBACK)
    fallback["generated_at"] = now_iso()
    fallback["_fallback"] = True
    fallback["_fallback_reason"] = reason
    ok = publish_output(fallback, label="safe fallback")
    return 0 if ok else 1


def judge_unavailable_detail(verdict: dict | None) -> str:
    """Why the judge could not validate, for _stale_reason. Never raises."""
    for f in (verdict or {}).get("flags", []) or []:
        text = flag_text(f)
        if "judge unavailable" in text:
            return text.split("judge unavailable", 1)[1].lstrip(" —-:")[:240]
    return "safety_judge.py timed out or could not start"


def run_judge(save_path: Path | None = None) -> tuple[int | None, dict | None, dict | None]:
    """
    Run safety_judge.py against data/raw_dan_output.json.

    Returns (exit_code, parsed_verdict, enriched_verdict).
    - exit_code is None if the judge couldn't run at all (timeout, subprocess error),
      and JUDGE_UNAVAILABLE_EXIT if it ran but the model API never answered.
      Both mean "not validated" -- never a PASS. See judge_unavailable_detail().
    - enriched_verdict is the richer dict written to save_path by safety_judge.py
      (includes pre_pass_flags, llm_flags, rule_titles). None if save_path not set
      or the file couldn't be read.
    """
    env = dict(os.environ)
    if save_path:
        env["JUDGE_RESULT_PATH"] = str(save_path)

    try:
        result = subprocess.run(
            ["python3", "scripts/safety_judge.py"],
            capture_output=True,
            text=True,
            timeout=300,
            env=env,
        )
    except subprocess.TimeoutExpired:
        print("  warning: safety_judge.py timed out")
        return None, None, None
    except Exception as e:
        print(f"  error: could not run safety_judge.py: {e}", file=sys.stderr)
        return None, None, None

    if result.stdout:
        print(f"  judge output: {result.stdout.strip()}")
    if result.stderr and "error" in result.stderr.lower():
        print(f"  judge stderr: {result.stderr.strip()}", file=sys.stderr)

    verdict = None
    try:
        verdict = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        pass

    enriched = None
    if save_path and save_path.exists():
        try:
            enriched = json.loads(save_path.read_text())
        except Exception:
            pass

    return result.returncode, verdict, enriched


BOSTON_TEAM_NAMES = (
    "boston red sox", "red sox", "boston celtics", "celtics",
    "boston bruins", "bruins", "new england patriots", "patriots",
)

BOXSCORE_FILES = {
    "celtics":  Path("data/celtics_boxscore.json"),
    "bruins":   Path("data/bruins_boxscore.json"),
    "redsox":   Path("data/redsox_boxscore.json"),
    "patriots": Path("data/patriots_boxscore.json"),
}


def _opponent_tokens(opponent: str) -> list[str]:
    """Lowercased ways Dan might name an opponent: full name and bare nickname,
    plus the city when the city alone actually identifies the team.

    "Baltimore Orioles" -> ["baltimore", "baltimore orioles", "orioles"]
    "New York Jets"     -> ["jets", "new york jets"]

    The city used to be `parts[0]`, which for a two-word city is a fragment
    rather than a name: "New York Jets" yielded the token "new", and "new"
    appears in any brew that says "New England Patriots" — which is nearly all
    of them once football starts. That made this check pass vacuously for the
    Jets and the Giants, both of them Patriots opponents, on exactly the weeks
    it was supposed to be watching.

    The city is now kept whole ("new york") rather than truncated or dropped.
    Whole is the right call in both directions now that a coverage flag is HIGH
    severity and therefore falls back to stale content: "new york" cannot match
    "New England", so the vacuous pass is gone, and it still matches a brew that
    says "the Pats beat New York" without ever writing "Jets", so a real recap
    is not failed over word choice. It stays ambiguous between the Jets and the
    Yankees, which is a far narrower hole than "new" and errs toward publishing.
    """
    name = (opponent or "").strip().lower()
    if not name:
        return []
    parts = name.split()
    tokens = {name}
    if len(parts) > 1:
        tokens.add(parts[-1])              # "orioles", "jets"
        tokens.add(" ".join(parts[:-1]))   # "baltimore", "new york" — whole city
    return sorted(tokens)


def check_coverage_window(output: dict) -> list[str]:
    """
    Deterministic check that the post recaps the day it was asked to recap.

    The safety judge already has two rules pointed straight at this — 7
    (fabricated stats) and 12 (game coverage gap) — and both passed the
    2026-09-07 post that wrote up that afternoon's game and never mentioned the
    previous day's. A checklist item inside an LLM prompt is not a dependable
    place for a check that a dozen lines of code can make certain.

    Reads the FETCHER box scores, never the model's: if a Boston team played on
    the target date and its opponent appears nowhere in the headline or
    morning_brew, the post missed the game it exists to cover.

    Deliberately narrow. It does not try to detect a post that covers yesterday
    correctly AND also recaps today's game, because separating "recapping the
    Angels" from the forward-look the persona actively wants ("we're back at it
    against the Angels this afternoon") needs proximity heuristics that would
    false-positive on good posts — and these flags drive an automatic
    regeneration, so a false positive costs a Gemini call and a worse draft.
    The persona's Coverage Window rule handles that case.
    """
    text_parts = [str(output.get("headline") or "")]
    brew = output.get("morning_brew")
    if isinstance(brew, list):
        text_parts.extend(str(p) for p in brew)
    text = " ".join(text_parts).lower()
    if not text.strip():
        return []

    flags = []
    for team_key, path in BOXSCORE_FILES.items():
        raw = read_json(path)
        if not raw or raw.get("error") or not raw.get("played"):
            continue

        games = raw.get("games") if isinstance(raw.get("games"), list) else None
        game = games[0] if games else raw
        opponent = game.get("opponent", "")
        tokens = _opponent_tokens(opponent)
        if not tokens:
            continue

        if not any(t in text for t in tokens):
            game_date = game.get("game_date") or raw.get("game_date", "")
            flags.append(make_flag(12, (
                f"coverage window: the {team_key} played {opponent} on {game_date} "
                f"and the morning_brew never mentions that game. Recap THAT game. "
                f"Do not write up a game played today, even if you know the result."
            )))

    return flags


def regenerate_with_correction(flags: list) -> int:
    """
    Re-run generate_rant.py with CORRECTION_NOTES set so Dan sees the
    judge's flags and fixes them. Returns the subprocess exit code
    (0 on success, non-zero on failure).

    flag_line() renders each flag as "rule N (Title): detail", so the correction
    prompt now names the rule rather than whatever prose the model happened to
    produce. Accepts legacy plain-string flags unchanged.
    """
    notes = ("\n".join(f"  - {flag_line(f)}" for f in flags)
             if flags else "  (no specific flags provided)")
    env = dict(os.environ)
    env["CORRECTION_NOTES"] = notes
    try:
        result = subprocess.run(
            ["python3", "scripts/generate_rant.py"],
            env=env,
            timeout=600,
        )
        return result.returncode
    except subprocess.TimeoutExpired:
        print("  warning: generate_rant.py (retry) timed out", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"  error: could not run generate_rant.py retry: {e}", file=sys.stderr)
        return 1


def main():
    """Run the publishing pipeline with judge+retry loop."""
    print("=" * 60)
    print("publish.py: Safety gate → docs/data/daily_output.json")
    print("=" * 60)

    pipeline_start = time.time()
    today_iso = as_of_iso()

    # Evals document — built incrementally as attempts run, persisted at end.
    evals_doc: dict = {
        "date": today_iso,
        "generated_at": now_iso(),
        "outcome": "unknown",
        "winning_attempt": None,
        "total_attempts": 0,
        "generation_seconds": None,
        "pre_pass": {"repetition_check": "unknown", "schedule_check": "unknown",
                     "gameday_check": "unknown", "weekday_check": "unknown",
                     "venue_check": "unknown", "season_phase_check": "unknown",
                     "game_flow_check": "unknown", "time_split_check": "unknown",
                     "out_player_check": "unknown", "streak_check": "unknown",
                     "out_claim_check": "unknown", "flagged_phrases": []},
        "attempts": [],
    }

    def _finalize_evals(outcome: str, winning_attempt: int | None = None) -> None:
        """Stamp outcome + timing and persist evals artifact + docs export."""
        evals_doc["outcome"] = outcome
        evals_doc["winning_attempt"] = winning_attempt
        evals_doc["total_attempts"] = len(evals_doc["attempts"])
        evals_doc["generation_seconds"] = round(time.time() - pipeline_start, 1)
        archive_evals(evals_doc)
        publish_evals_to_docs()

    # Step 1: Read raw output
    print("\n[1] Reading raw Dan output...")
    raw_output = read_json(RAW_OUTPUT_PATH)
    if raw_output is None:
        print(f"  warning: {RAW_OUTPUT_PATH} not found or unparseable")
        _finalize_evals("fallback")
        return publish_fallback("raw output missing or unparseable")

    # Sentinel from generate_rant.py: generation failed, don't even bother judging.
    if raw_output.get("_generation_failed"):
        reason = raw_output.get("reason", "unknown")
        print(f"  sentinel detected: generation failed ({reason})")
        _finalize_evals("fallback")
        return publish_fallback(f"generation failed: {reason}")

    # Temp file for enriched judge output (reused each attempt, overwritten)
    judge_save_fd, judge_save_str = tempfile.mkstemp(suffix=".json", prefix="judge_result_")
    os.close(judge_save_fd)
    judge_save_path = Path(judge_save_str)

    # Step 2: Judge, regenerate on FAIL, re-judge (up to MAX_JUDGE_ATTEMPTS times)
    last_flags: list = []   # structured flags: {"rule": int, "detail": str}
    best_attempt: dict | None = None  # least-bad draft seen across all attempts
    judge_unavailable_reason: str | None = None
    original_raw_output = dict(raw_output)  # save before any retry overwrites it
    try:
        for attempt in range(1, MAX_JUDGE_ATTEMPTS + 1):
            print(f"\n[2.{attempt}] Running safety judge (attempt {attempt}/{MAX_JUDGE_ATTEMPTS})...")
            attempt_start = time.time()
            exit_code, verdict, enriched = run_judge(save_path=judge_save_path)
            attempt_duration = round(time.time() - attempt_start, 1)

            # Deterministic coverage check, merged into the judge's verdict. The
            # judge is an LLM reading a long rule checklist and it has already let
            # a missed-game post through; this cannot.
            coverage_flags = check_coverage_window(raw_output)
            if coverage_flags:
                print(f"  ❌ coverage check FAILED: {coverage_flags}")
                if verdict is None:
                    verdict = {"verdict": "FAIL", "severity": "medium", "flags": []}
                verdict["flags"] = list(verdict.get("flags", [])) + coverage_flags
                verdict["verdict"] = "FAIL"
                # HIGH, and never anything less. The fallback path below publishes
                # LOW and MEDIUM with a quality warning rather than serving stale,
                # so grading coverage MEDIUM would have let a post about the wrong
                # game ship whenever the judge missed it — which is exactly the
                # case this check exists to cover. A post recapping a game that
                # did not happen is a content-integrity failure, same tier as a
                # fabricated stat.
                verdict["severity"] = "high"
                exit_code = 1

            # Extract pre-pass info from enriched verdict (first attempt only — pre-pass
            # reflects the original generation; subsequent attempts have their own pre-pass).
            if enriched:
                pre_pass_flags = enriched.get("pre_pass_flags", [])
                phantom_flags = enriched.get("phantom_game_flags", [])
                gameday_flags = enriched.get("gameday_omission_flags", [])
                weekday_flags = enriched.get("wrong_weekday_flags", [])
                venue_flags = enriched.get("wrong_venue_flags", [])
                season_phase_flags = enriched.get("season_phase_flags", [])
                game_flow_flags = enriched.get("game_flow_flags", [])
                time_split_flags = enriched.get("time_split_flags", [])
                out_player_flags = enriched.get("out_player_flags", [])
                streak_flags = enriched.get("streak_flags", [])
                out_claim_flags = enriched.get("out_claim_flags", [])
                day_word_flags = enriched.get("day_word_flags", [])
                game_winner_flags = enriched.get("game_winner_flags", [])
                trend_period_flags = enriched.get("trend_period_flags", [])
                # Reported separately: the dashboard maps repetition_check to rule
                # 10, so a schedule flag folded in there would blame voice repetition
                # for a phantom game. Fall back to the whole pre-pass list for an
                # enriched verdict written before the split existed.
                repetition_flags = enriched.get(
                    "repetition_flags",
                    [f for f in pre_pass_flags
                     if f not in phantom_flags and f not in gameday_flags
                     and f not in weekday_flags and f not in venue_flags
                     and f not in season_phase_flags and f not in game_flow_flags
                     and f not in time_split_flags and f not in out_player_flags
                     and f not in streak_flags and f not in out_claim_flags
                     and f not in day_word_flags and f not in game_winner_flags
                     and f not in trend_period_flags],
                )
                evals_doc["pre_pass"] = {
                    "repetition_check": "fail" if repetition_flags else "pass",
                    "schedule_check": "fail" if phantom_flags else "pass",
                    "gameday_check": "fail" if gameday_flags else "pass",
                    "weekday_check": "fail" if weekday_flags else "pass",
                    "venue_check": "fail" if venue_flags else "pass",
                    "season_phase_check": "fail" if season_phase_flags else "pass",
                    "game_flow_check": "fail" if game_flow_flags else "pass",
                    "time_split_check": "fail" if time_split_flags else "pass",
                    "out_player_check": "fail" if out_player_flags else "pass",
                    "streak_check": "fail" if streak_flags else "pass",
                    "out_claim_check": "fail" if out_claim_flags else "pass",
                    "day_word_check": "fail" if day_word_flags else "pass",
                    "game_winner_check": "fail" if game_winner_flags else "pass",
                    "trend_period_check": "fail" if trend_period_flags else "pass",
                    "flagged_phrases": pre_pass_flags,
                }

            # Record this attempt
            attempt_record: dict = {
                "attempt": attempt,
                "verdict": (verdict.get("verdict") if verdict else
                            ("PASS" if exit_code == 0 else "FAIL" if exit_code == 1
                             else JUDGE_UNAVAILABLE)),
                "severity": verdict.get("severity") if verdict else None,
                "flags": list(verdict.get("flags", [])) if verdict else [],
                "duration_seconds": attempt_duration,
            }
            evals_doc["attempts"].append(attempt_record)

            if exit_code is None or exit_code == JUDGE_UNAVAILABLE_EXIT:
                # Judge couldn't validate this draft. It used to publish anyway,
                # as "fresh" -- on 2026-09-29 an unread post went live and locked
                # out every later cron slot. Now: an earlier draft the judge DID
                # grade LOW/MEDIUM still wins below; otherwise keep the last
                # published post up, marked stale with this reason, so the
                # freshness gate lets the next slot try again.
                detail = judge_unavailable_detail(verdict)
                print(f"  ⚠️  judge unavailable ({detail}) — this draft was not validated")
                judge_unavailable_reason = f"judge unavailable: {detail}"
                break

            if exit_code == 0:
                print("  ✅ safety judge PASSED")
                output = dict(raw_output)
                output["generated_at"] = now_iso()
                outcome = "fresh"
                if attempt > 1:
                    output["_regenerated"] = True
                    output["_regeneration_reason"] = last_flags
                    outcome = "retry"
                output = patch_box_score_season_types(output)
                output = attach_playoff_race(output)
                success = publish_output(output)
                if success:
                    archive_dan_output(output)
                    _finalize_evals(outcome, winning_attempt=attempt)
                return 0 if success else 1

            # FAIL
            last_flags = list(verdict.get("flags", [])) if verdict else []
            print("  ❌ safety judge FAILED:")
            for f in last_flags:
                print(f"       {flag_line(f)}")

            # Remember the least-bad draft seen so far. On 2026-09-07 attempt 2
            # recapped the right game and failed only on repetition nits, then
            # attempt 3 regressed to the wrong game and the run fell back to
            # stale — a good post was generated and thrown away, because only the
            # FINAL attempt's severity was ever consulted.
            severity = (verdict.get("severity") if verdict else None)
            rank = SEVERITY_RANK.get(severity)
            if rank is not None and (best_attempt is None or rank < best_attempt["rank"]):
                best_attempt = {
                    "rank": rank,
                    "severity": severity,
                    "attempt": attempt,
                    "output": dict(raw_output),
                    "flags": list(last_flags),
                }
                print(f"  (best draft so far: attempt {attempt}, {severity} severity)")

            if attempt >= MAX_JUDGE_ATTEMPTS:
                print("  exhausted regeneration attempts; falling back")
                break

            print(f"\n[2.{attempt}.retry] Regenerating with correction notes...")
            rc = regenerate_with_correction(last_flags)
            if rc != 0:
                print(f"  warning: regeneration returned exit {rc}; falling back")
                break

            # Re-read the newly written raw output (may be sentinel or fresh)
            raw_output = read_json(RAW_OUTPUT_PATH)
            if raw_output is None:
                print("  warning: raw output missing after regeneration; falling back")
                break
            if raw_output.get("_generation_failed"):
                reason = raw_output.get("reason", "unknown")
                print(f"  regeneration produced a sentinel ({reason}); checking severity before fallback")
                raw_output = original_raw_output  # restore original so LOW severity path can publish it
                break

    finally:
        # Clean up the temp file regardless of how we exit
        try:
            judge_save_path.unlink(missing_ok=True)
        except Exception:
            pass

    # All attempts failed. Publish the BEST attempt if it was LOW or MEDIUM
    # severity, rather than serving stale content. LOW flags are voice/quality
    # issues (repeated phrasing); MEDIUM flags are coverage/attribution issues
    # (missed milestone, off-roster phrasing, misattributed story) — an imperfect
    # fresh post beats serving yesterday's post entirely. Only HIGH (fabricated
    # stats, wrong game, safety violations) requires fallback: content integrity
    # is the one non-negotiable.
    #
    # BEST, not last. Regeneration is not monotonic — a later attempt can be
    # worse than an earlier one, and reading only the final attempt's severity
    # throws away a good draft that was already in hand.
    if best_attempt and best_attempt["severity"] in ("low", "medium"):
        print(f"  ⚠️  best attempt was #{best_attempt['attempt']} at "
              f"{best_attempt['severity'].upper()} severity only — publishing with quality warning")
        output = dict(best_attempt["output"])
        output["generated_at"] = now_iso()
        output["_quality_warning"] = True
        output["_quality_flags"] = best_attempt["flags"]
        output = patch_box_score_season_types(output)
        output = attach_playoff_race(output)
        success = publish_output(output)
        if success:
            archive_dan_output(output)
            _finalize_evals("retry", winning_attempt=best_attempt["attempt"])
        return 0 if success else 1

    if judge_unavailable_reason:
        _finalize_evals("fallback")
        return publish_fallback(judge_unavailable_reason)

    # flag_line() renders structured flags; a bare join would stringify the dicts.
    reason = (f"safety judge FAILed after {MAX_JUDGE_ATTEMPTS} attempts: "
              f"{'; '.join(flag_line(f) for f in last_flags)[:200]}")
    _finalize_evals("fallback")
    return publish_fallback(reason)


if __name__ == "__main__":
    sys.exit(main())
