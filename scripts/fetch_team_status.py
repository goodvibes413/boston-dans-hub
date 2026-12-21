#!/usr/bin/env python3
"""
fetch_team_status.py — who is OUT, who started, and the real current streak.

The 2026-12-04 brew said "Drake Maye is ready to step up" against the Bills and
asked Boston to "keep this winning streak alive". Maye had a fractured fibula
and Tommy DeVito had started the Nov 29 win at the Chargers; the Patriots (6-5)
had lost three of four before that win, so the "streak" was one game. Neither
fact was in front of Dan or the judge: the rolling store holds one Patriots
game a week, and nothing anywhere said who was injured. Per the DERIVATION
RULE in AGENTS.md, both are now computed here and stated, never inferred.

Per team this writes:
  injuries          every ESPN injury-report entry (name, position, status, detail)
  out               names whose status means they will not play (Out, IR, IL, PUP,
                    suspension). Questionable / Doubtful / Day-To-Day are NOT out.
  recent_results    the last completed games, most recent first
  streak            {"code": "W1", "type": "W", "length": 1, "previous": "L3",
                     "is_streak": false, "note": "..."}
  starter           Patriots: the QB who started the most recent game.
                    Bruins: the goalie who started the most recent game.

Endpoints (ESPN team ids match fetch_season_memory.TEAM_ENDPOINTS):
  Injuries  https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/teams/{id}/injuries
            falling back to the league-wide .../{sport}/{league}/injuries, filtered by team
  Results   https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/teams/{id}/schedule
            (Bruins: https://api-web.nhle.com/v1/club-schedule-season/BOS/now, which
            carries the OT/SO outcome ESPN's team schedule does not)
  QB        https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary?event={id}
  Goalie    https://api-web.nhle.com/v1/gamecenter/{id}/boxscore  (starter: true)

Output: data/team_status.json (gitignored, fetched daily).

Every section degrades on its own (AGENTS.md Rule #9). fetch_ok records which
sections actually came back, because "no injuries" and "the injury endpoint
403'd" are different facts and every downstream check must tell them apart.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from game_context import espn_game_context  # noqa: E402
from pipeline_dates import ET, as_of_date, parse_instant  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OUTPUT_PATH = Path(os.environ.get("TEAM_STATUS_PATH", str(REPO / "data" / "team_status.json")))

USER_AGENT = "boston-status-fanbot/1.0 (+https://github.com/goodvibes413/boston-dans-hub)"

ESPN_TEAMS = {
    "celtics":  ("basketball", "nba", "2",  "BOS"),
    "bruins":   ("hockey",     "nhl", "1",  "BOS"),
    "redsox":   ("baseball",   "mlb", "2",  "BOS"),
    "patriots": ("football",   "nfl", "17", "NE"),
}
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports"
NHL_SCHEDULE_URL = "https://api-web.nhle.com/v1/club-schedule-season/BOS/now"
NHL_BOXSCORE_URL = "https://api-web.nhle.com/v1/gamecenter/{game_id}/boxscore"
NHL_ROSTER_URL = "https://api-web.nhle.com/v1/roster/BOS/current"
NHL_BOSTON_ABBREV = "BOS"

RECENT_RESULTS_KEPT = 10

# The streak must be at least this long before anyone may call it a streak. One
# win after three losses is a win, not a "winning streak" (2026-12-04).
MIN_STREAK = 2


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def fetch_json(url: str) -> dict | None:
    """Parsed JSON, or None on any failure (logged)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError,
            TimeoutError, ValueError) as e:
        print(f"  warning: fetch failed for {url}: {e}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------------
# Injuries
# ---------------------------------------------------------------------------

# Statuses that mean the player will not play. Matched on whole words against
# ESPN's `status` and `type.name`/`type.description`, case-insensitive.
_OUT_STATUS = re.compile(
    r"\b(out|injured[ _-]reserve|ir|ltir|reserve|"
    r"\d{1,2}[ _-]day[ _-]il|il|injured[ _-]list|"
    r"pup|physically[ _-]unable|non[ _-]football|nfi|"
    r"suspen(?:sion|ded)|inactive)\b",
    re.IGNORECASE,
)
# Statuses that sound alarming but are not "out": a questionable player may well
# play, and saying he will is not an error this check can call.
_NOT_OUT_STATUS = re.compile(
    r"\b(questionable|doubtful|probable|day[ _-]to[ _-]day|game[ _-]time)\b",
    re.IGNORECASE,
)


def is_out_status(*labels) -> bool:
    """True when any of the status labels says the player will not play."""
    text = " ".join(str(x) for x in labels if x)
    if not text.strip():
        return False
    if _NOT_OUT_STATUS.search(text) and not re.search(
            r"\b(out|reserve|il|suspen)", text, re.IGNORECASE):
        return False
    return bool(_OUT_STATUS.search(text.replace("INJURY_STATUS_", "")))


def _injury_detail(entry: dict) -> str:
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    parts = [details.get("side"), details.get("location") or details.get("type"),
             details.get("detail")]
    text = " ".join(str(p) for p in parts if p and str(p).lower() != "not specified")
    if not text:
        text = str(entry.get("shortComment") or entry.get("description") or "")[:140]
    return text.strip()


def _injury_entry(entry: dict) -> dict | None:
    athlete = entry.get("athlete") if isinstance(entry.get("athlete"), dict) else {}
    name = (athlete.get("displayName") or athlete.get("fullName") or "").strip()
    if not name:
        return None
    pos = athlete.get("position")
    position = (pos.get("abbreviation") or "") if isinstance(pos, dict) else str(pos or "")
    typ = entry.get("type") if isinstance(entry.get("type"), dict) else {}
    status = (entry.get("status") or typ.get("description") or "").strip()
    out = is_out_status(entry.get("status"), typ.get("name"), typ.get("description"))
    return {
        "name": name,
        "position": position,
        "status": status,
        "detail": _injury_detail(entry),
        "out": out,
    }


def parse_espn_injuries(data, team_id: str | None = None) -> list[dict] | None:
    """
    Injury entries from either ESPN shape:
      team endpoint:   {"injuries": [ {athlete, status, type, details}, ... ]}
      league endpoint: {"injuries": [ {"id": "17", "displayName": ..., "injuries": [...]}, ... ]}
    With the league shape only the group whose id is `team_id` is read. None
    when the payload is not an injury report at all (so a 403 page or a schema
    change is never mistaken for "nobody is hurt").
    """
    if not isinstance(data, dict) or not isinstance(data.get("injuries"), list):
        return None
    out: list[dict] = []
    for item in data["injuries"]:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("injuries"), list):        # league-wide team group
            gid = str(item.get("id") or (item.get("team") or {}).get("id") or "")
            if team_id is not None and gid != str(team_id):
                continue
            for sub in item["injuries"]:
                if isinstance(sub, dict):
                    e = _injury_entry(sub)
                    if e:
                        out.append(e)
        else:
            e = _injury_entry(item)
            if e:
                out.append(e)
    return out


def out_players(injuries: list[dict] | None) -> list[str]:
    """Names of the players who will not play, in report order, de-duplicated."""
    names: list[str] = []
    for e in injuries or []:
        if e.get("out") and e.get("name") and e["name"] not in names:
            names.append(e["name"])
    return names


# ---------------------------------------------------------------------------
# Results and streaks
# ---------------------------------------------------------------------------

def _score(value) -> int | None:
    if isinstance(value, dict):
        value = value.get("value", value.get("displayValue"))
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _espn_event_completed(event: dict, comp: dict) -> bool:
    for src in (comp.get("status"), event.get("status")):
        typ = (src or {}).get("type") if isinstance(src, dict) else None
        if isinstance(typ, dict):
            if typ.get("completed") is True or str(typ.get("state", "")).lower() == "post":
                return True
            if typ.get("completed") is False:
                return False
    return False


def parse_espn_results(data, team_id: str, before: date) -> list[dict]:
    """
    Completed games from an ESPN team-schedule payload, played before `before`
    (the run's as-of day, so a replay never sees a later result), most recent
    first. Each: {date, opponent, home, our_score, their_score, result}.
    """
    results = []
    for event in (data or {}).get("events") or []:
        if not isinstance(event, dict):
            continue
        comps = event.get("competitions") or [{}]
        comp = comps[0] if isinstance(comps[0], dict) else {}
        if not _espn_event_completed(event, comp):
            continue
        instant = parse_instant(event.get("date") or comp.get("date"))
        if instant is None:
            continue
        game_day = instant.astimezone(ET).date()
        if game_day >= before:
            continue
        us = them = None
        for c in comp.get("competitors") or []:
            team = c.get("team") or {}
            if str(team.get("id") or c.get("id") or "") == str(team_id):
                us = c
            else:
                them = c
        if us is None or them is None:
            continue
        ours, theirs = _score(us.get("score")), _score(them.get("score"))
        if ours is None or theirs is None:
            continue
        result = "W" if ours > theirs else ("L" if ours < theirs else "T")
        if us.get("winner") is True:
            result = "W"
        elif them.get("winner") is True:
            result = "L"
        row = {
            "date": game_day.isoformat(),
            "opponent": (them.get("team") or {}).get("displayName", ""),
            "home": us.get("homeAway") == "home",
            "our_score": ours,
            "their_score": theirs,
            "result": result,
            "game_id": event.get("id"),
        }
        st = _ESPN_SEASON_TYPES.get((event.get("seasonType") or {}).get("type")
                                    if isinstance(event.get("seasonType"), dict) else None)
        if st:
            row["season_type"] = st
        # The NBA Cup final is marked counts_toward_record: False; see
        # build_team_status() and publish._without_uncounted().
        ctx = espn_game_context(event, comp)
        for key in ("label", "counts_toward_record"):
            if key in ctx:
                row[key] = ctx[key]
        results.append(row)
    results.sort(key=lambda r: r["date"], reverse=True)
    return results


# ESPN event seasonType.type -> the season_type a result row carries.
_ESPN_SEASON_TYPES = {1: "preseason", 2: "regular", 3: "postseason", 5: "play-in"}


def streak_results(results: list[dict]) -> list[dict]:
    """
    The games the official streak is counted over: those that count toward the
    record, of one season type. That is the regular season (no preseason,
    play-in or NBA Cup final), unless the most recent counted game is a
    postseason game, when it is the postseason run. A row with no season_type
    is regular season.
    """
    counted = [r for r in results or [] if r.get("counts_toward_record") is not False]
    counted = [r for r in counted if r.get("season_type", "regular") in ("regular", "postseason")]
    if not counted:
        return []
    phase = "postseason" if counted[0].get("season_type") == "postseason" else "regular"
    return [r for r in counted if r.get("season_type", "regular") == phase]


def parse_nhl_results(data, before: date) -> list[dict]:
    """
    Completed Bruins games from api-web.nhle.com club-schedule-season, most
    recent first. A loss in OT or a shootout is "OTL": it ends a winning streak
    and extends a losing one, the way the radio counts "four straight without a
    win", but it is reported as its own letter so nobody writes it up as a
    regulation loss.
    """
    results = []
    for g in (data or {}).get("games") or []:
        if not isinstance(g, dict) or g.get("gameState") not in ("OFF", "FINAL"):
            continue
        if g.get("gameType") not in (2, 3):     # no preseason
            continue
        try:
            game_day = date.fromisoformat(str(g.get("gameDate")))
        except ValueError:
            continue
        if game_day >= before:
            continue
        home, away = g.get("homeTeam") or {}, g.get("awayTeam") or {}
        boston_home = home.get("abbrev") == NHL_BOSTON_ABBREV
        us, them = (home, away) if boston_home else (away, home)
        ours, theirs = _score(us.get("score")), _score(them.get("score"))
        if ours is None or theirs is None:
            continue
        last = ((g.get("gameOutcome") or {}).get("lastPeriodType")
                or (g.get("periodDescriptor") or {}).get("periodType") or "REG")
        if ours > theirs:
            result = "W"
        elif last in ("OT", "SO"):
            result = "OTL"
        else:
            result = "L"
        place = (them.get("placeName") or {}).get("default", "")
        nick = (them.get("commonName") or {}).get("default", "")
        results.append({
            "date": game_day.isoformat(),
            "opponent": f"{place} {nick}".strip(),
            "home": boston_home,
            "our_score": ours,
            "their_score": theirs,
            "result": result,
            "game_id": g.get("id"),
            "season_type": "postseason" if g.get("gameType") == 3 else "regular",
        })
    results.sort(key=lambda r: r["date"], reverse=True)
    return results


def _streak_letter(result: str) -> str:
    return "L" if result == "OTL" else result


_COUNT_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
                7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def compute_streak(results: list[dict]) -> dict | None:
    """
    The current streak from results ordered most recent first, plus the run
    before it (so "snapped a three-game skid" is checkable too). None when
    there are no results. `is_streak` is False for a run of one: that is a
    single result, and calling it a streak is the 2026-12-04 error.
    """
    letters = [_streak_letter(r.get("result", "")) for r in results or []]
    letters = [x for x in letters if x in ("W", "L", "T")]
    if not letters:
        return None

    def run(start: int) -> tuple[str, int]:
        kind, n = letters[start], 0
        for x in letters[start:]:
            if x != kind:
                break
            n += 1
        return kind, n

    kind, length = run(0)
    prev = None
    if length < len(letters):
        pk, pn = run(length)
        prev = f"{pk}{pn}"
    word = {"W": "won", "L": "lost", "T": "tied"}[kind]
    count = _COUNT_WORDS.get(length, str(length))
    if length < MIN_STREAK:
        note = (f"{kind}1: {word} the most recent game only. That is NOT a "
                f"{'winning' if kind == 'W' else 'losing'} streak and must never be "
                f"called one, or kept 'alive'.")
        if prev and prev[0] != kind and int(prev[1:]) >= MIN_STREAK:
            pn = int(prev[1:])
            pword = "losing" if prev[0] == "L" else "winning"
            note += (f" Before it: {prev} ({_COUNT_WORDS.get(pn, pn)} straight). "
                     f"'Snapped a {_COUNT_WORDS.get(pn, pn)}-game {pword} streak' is accurate.")
    else:
        streak_word = {"W": "winning", "L": "losing", "T": "unbeaten"}[kind]
        article = "an" if count[:1] in "ae8" or count in ("11", "18") else "a"
        note = (f"{kind}{length}: {article} {count}-game {streak_word} streak. Any number "
                f"put on it must be {count}.")
        if kind in ("W", "L"):
            nxt = _COUNT_WORDS.get(length + 1, str(length + 1))
            note += (f" A {'win' if kind == 'W' else 'loss'} in the next game would make "
                     f"it {nxt}, never more.")
    return {
        "code": f"{kind}{length}",
        "type": kind,
        "length": length,
        "previous": prev,
        "is_streak": length >= MIN_STREAK,
        "note": note,
    }


def last_n_summary(results: list[dict], n: int = 5) -> str:
    """'L-W-L-L-W' style, OLDEST first so it reads like a season does."""
    return "-".join(r["result"] for r in reversed((results or [])[:n]))


# ---------------------------------------------------------------------------
# Starters
# ---------------------------------------------------------------------------

def _attempts(stat_line, labels) -> int:
    """Pass attempts from an ESPN passing line ('C/ATT' == '18/27')."""
    try:
        idx = [str(x).upper() for x in labels].index("C/ATT")
        return int(str(stat_line[idx]).split("/")[1])
    except (ValueError, IndexError, TypeError):
        return -1


def parse_nfl_starting_qb(summary: dict, team_abbrev: str = "NE",
                          team_id: str = "17") -> str | None:
    """
    The QB who threw the most passes for the team in an ESPN NFL summary —
    which, outside a mid-game benching, is the one who started. Falls back to
    the team's passing-yards leader when the boxscore block is missing.
    """
    best, best_att = None, -1
    for block in ((summary or {}).get("boxscore") or {}).get("players") or []:
        team = block.get("team") or {}
        if team.get("abbreviation") != team_abbrev and str(team.get("id")) != str(team_id):
            continue
        for stat in block.get("statistics") or []:
            if stat.get("name") != "passing":
                continue
            labels = stat.get("labels") or []
            for a in stat.get("athletes") or []:
                name = (a.get("athlete") or {}).get("displayName")
                att = _attempts(a.get("stats") or [], labels)
                if name and att > best_att:
                    best, best_att = name, att
    if best:
        return best
    for block in (summary or {}).get("leaders") or []:
        team = block.get("team") or {}
        if team.get("abbreviation") != team_abbrev and str(team.get("id")) != str(team_id):
            continue
        for cat in block.get("leaders") or []:
            if cat.get("name") == "passingYards" and cat.get("leaders"):
                return (cat["leaders"][0].get("athlete") or {}).get("displayName")
    return None


def parse_nhl_starting_goalie(boxscore: dict, id_to_name: dict | None = None) -> str | None:
    """The Bruins goalie flagged `starter: true` in an NHL gamecenter boxscore."""
    box = boxscore or {}
    side = None
    for key in ("homeTeam", "awayTeam"):
        if (box.get(key) or {}).get("abbrev") == NHL_BOSTON_ABBREV:
            side = key
    if side is None:
        return None
    goalies = ((box.get("playerByGameStats") or {}).get(side) or {}).get("goalies") or []
    for gl in goalies:
        if gl.get("starter"):
            full = (id_to_name or {}).get(gl.get("playerId"))
            return full or (gl.get("name") or {}).get("default")
    return None


def nhl_roster_names(roster: dict) -> dict:
    """playerId -> 'First Last' from api-web.nhle.com/v1/roster/BOS/current."""
    names = {}
    for group in (roster or {}).values():
        if not isinstance(group, list):
            continue
        for p in group:
            if not isinstance(p, dict):
                continue
            first = (p.get("firstName") or {}).get("default", "")
            last = (p.get("lastName") or {}).get("default", "")
            if p.get("id") and (first or last):
                names[p["id"]] = f"{first} {last}".strip()
    return names


def starter_entry(role: str, name: str | None, game: dict | None,
                  out_names: list[str]) -> dict | None:
    if not name or not game:
        return None
    where = "vs" if game.get("home") else "at"
    entry = {
        "role": role,
        "name": name,
        "last_game": f"{game['date']} {where} {game.get('opponent', '')}".strip(),
    }
    if name in out_names:
        # He started the last one and is on the report now. Saying he starts
        # the next one is exactly the error this file exists to stop.
        entry["now_out"] = True
    return entry


def _note_uncounted_in_run(streak: dict, counted: list[dict], results: list[dict]) -> None:
    """
    Say so in the note when a game that does not count toward the record was
    played during the current run: outlets that count it (ESPN's 2026-12-20
    preview: "aims for 10th straight win") are one or more higher than the
    official streak, and Dan must not copy their number.
    """
    length = streak.get("length") or 0
    if length < 1 or length > len(counted):
        return
    run_start = counted[length - 1].get("date", "")
    kept = {id(r) for r in counted}
    inside = [r for r in results if id(r) not in kept
              and str(r.get("date", "")) >= str(run_start)]
    if not inside:
        return
    games = "; ".join(
        f"{r.get('label') or (r.get('season_type') or 'a') + ' game'} {r.get('result', '')} "
        f"vs {r.get('opponent', '')} on {r.get('date', '')}" for r in inside)
    streak["uncounted_in_run"] = len(inside)
    k = len(inside)
    streak["note"] += (f" Not counted: {games}. It is not a regular-season game in the "
                       f"standings, so it is not part of this streak. Headlines and previews that "
                       f"count it are {k} higher (they call this run {length + k} and the "
                       f"next game number {length + k + 1}); the official numbers are "
                       f"{length} and {length + 1}. Never repeat theirs.")


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

def build_team_status(team_key: str, injuries: list[dict] | None,
                      results: list[dict] | None, starter: dict | None = None) -> dict:
    """One team's block. Pure, so tests can build it from fixtures."""
    entry: dict = {}
    if injuries is not None:
        entry["injuries"] = injuries
        entry["out"] = out_players(injuries)
    if results:
        entry["recent_results"] = results[:RECENT_RESULTS_KEPT]
        # Over the whole season, not the kept slice: lets publish.py tell whether
        # the standings' W-L counted a game that is not in them (the NBA Cup
        # final, 2026-12-11). Only written when there is such a game.
        uncounted = [{k: r.get(k) for k in ("date", "opponent", "result", "label")}
                     for r in results if r.get("counts_toward_record") is False]
        if uncounted:
            entry["uncounted_results"] = uncounted
            entry["completed_games"] = len(results)
        entry["last_5"] = last_n_summary(results, 5)
        # The official streak is the standings' streak, so a game that does not
        # count toward the record is skipped, neither extending nor ending it.
        # 2026-12-20: counting the NBA Cup final made the Celtics W9 while the
        # standings said W8, and Dan wrote "ten in a row" for that night's game.
        counted = streak_results(results)
        streak = compute_streak(counted)
        if streak:
            _note_uncounted_in_run(streak, counted, results)
            entry["streak"] = streak
    if starter:
        entry["starter"] = starter
    return entry


def fetch_injuries(sport: str, league: str, team_id: str) -> list[dict] | None:
    data = fetch_json(f"{ESPN_BASE}/{sport}/{league}/teams/{team_id}/injuries")
    parsed = parse_espn_injuries(data, team_id)
    if parsed is None:
        data = fetch_json(f"{ESPN_BASE}/{sport}/{league}/injuries")
        parsed = parse_espn_injuries(data, team_id)
    return parsed


def main() -> int:
    print("=" * 60)
    print("fetch_team_status.py: injuries, starters, streaks")
    print("=" * 60)
    before = as_of_date()
    teams: dict[str, dict] = {}
    fetch_ok: dict[str, dict] = {}

    for team_key, (sport, league, team_id, abbrev) in ESPN_TEAMS.items():
        print(f"\n[{team_key}]")
        ok = {"injuries": False, "results": False, "starter": None}
        injuries = results = None
        starter = None
        try:
            injuries = fetch_injuries(sport, league, team_id)
            ok["injuries"] = injuries is not None
            print(f"  injuries: {'unavailable' if injuries is None else len(injuries)}; "
                  f"out: {out_players(injuries)}")
        except Exception as e:
            print(f"  [error] injuries: {type(e).__name__}: {e}", file=sys.stderr)
        try:
            if team_key == "bruins":
                results = parse_nhl_results(fetch_json(NHL_SCHEDULE_URL), before)
            else:
                results = parse_espn_results(
                    fetch_json(f"{ESPN_BASE}/{sport}/{league}/teams/{team_id}/schedule"),
                    team_id, before)
            ok["results"] = bool(results)
            print(f"  results: {len(results or [])}; last 5: {last_n_summary(results or [])}")
        except Exception as e:
            print(f"  [error] results: {type(e).__name__}: {e}", file=sys.stderr)
        try:
            last = (results or [None])[0]
            if team_key == "patriots" and last and last.get("game_id"):
                ok["starter"] = False
                summ = fetch_json(f"{ESPN_BASE}/football/nfl/summary?event={last['game_id']}")
                if summ:
                    qb = parse_nfl_starting_qb(summ, abbrev, team_id)
                    starter = starter_entry("QB", qb, last, out_players(injuries))
                    ok["starter"] = starter is not None
            elif team_key == "bruins" and last and last.get("game_id"):
                ok["starter"] = False
                box = fetch_json(NHL_BOXSCORE_URL.format(game_id=last["game_id"]))
                names = nhl_roster_names(fetch_json(NHL_ROSTER_URL))
                g = parse_nhl_starting_goalie(box, names)
                starter = starter_entry("G", g, last, out_players(injuries))
                ok["starter"] = starter is not None
            if starter:
                print(f"  starter: {starter}")
        except Exception as e:
            print(f"  [error] starter: {type(e).__name__}: {e}", file=sys.stderr)
        teams[team_key] = build_team_status(team_key, injuries, results, starter)
        fetch_ok[team_key] = ok

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": before.isoformat(),
        "teams": teams,
        "fetch_ok": fetch_ok,
    }
    try:
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT_PATH.write_text(json.dumps(out, indent=2))
        print(f"\nWrote {OUTPUT_PATH}")
    except OSError as e:
        print(f"[ERROR] could not write {OUTPUT_PATH}: {e}", file=sys.stderr)
    # Never fail the pipeline over this file: every consumer treats a missing
    # or partial team_status as "unknown" and skips.
    return 0


if __name__ == "__main__":
    sys.exit(main())
