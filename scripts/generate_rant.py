#!/usr/bin/env python3
"""generate_rant.py — call Gemini with the Boston Dan persona and structured data.

Loads the persona from prompts/boston_dan_system.txt, the rolling 7-day store,
the upcoming schedule, and the latest news. Sends them to Gemini, expects JSON
back, writes data/raw_dan_output.json.

Env vars:
  GEMINI_API_KEY        required
  GEMINI_MODEL          optional, default "gemini-3.1-flash-lite"
  THINKING_LEVEL        optional, default "minimal" — Gemini 3.x reasoning depth
  ROLLING_STORE_PATH    optional, lets eval_voice.py swap in a fixture
  SCHEDULE_PATH         optional
  NEWS_PATH             optional
  SEASON_STATIC_PATH    optional, past-seasons JSON (in git)
  SEASON_CURRENT_PATH   optional, daily-fetched current-season JSON
  DRAFT_PICKS_PATH      optional, draft picks JSON
  HISTORICAL_FACTS_PATH optional, curated Boston sports history JSON
  TEAM_STATUS_PATH      optional, injuries/starters/streaks (fetch_team_status.py)
  OUTPUT_PATH           optional, lets eval_voice.py write to evals/runs/...
"""

import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone

from game_context import neutral_matchup, special_reason
from pipeline_dates import (as_of_iso, date_span, day_word, et_date_iso, in_current_period,
                            is_upcoming_game)
from us_holidays import DEFAULT_TRADITIONS, compute_holiday_context, load_traditions
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PROMPT_PATH = REPO / "prompts" / "boston_dan_system.txt"
DEFAULT_STORE = REPO / "data" / "rolling_7day.json"
DEFAULT_SCHEDULE = REPO / "data" / "upcoming_schedule.json"
DEFAULT_NEWS = REPO / "data" / "latest_news.json"
DEFAULT_SEASON_STATIC = REPO / "data" / "season_static.json"
DEFAULT_SEASON_CURRENT = REPO / "data" / "season_current.json"
DEFAULT_DRAFT_PICKS = REPO / "data" / "boston_drafts.json"
DEFAULT_HISTORICAL_FACTS = REPO / "data" / "historical_facts.json"
DEFAULT_CALLERS = REPO / "data" / "callers_and_voices.json"
DEFAULT_GRUDGE_BOOK = REPO / "data" / "grudge_book.json"
DEFAULT_ROSTER = REPO / "data" / "boston_roster.json"
DEFAULT_ARCHIVE_DIR = REPO / "data" / "dan_archive"
DEFAULT_SEASON_OVERRIDES = REPO / "data" / "season_overrides.json"
DEFAULT_DAN_STORIES = REPO / "data" / "dan_stories.json"
DEFAULT_STORY_SEEDS = REPO / "data" / "story_seeds.json"
DEFAULT_TEAM_STATUS = REPO / "data" / "team_status.json"
DEFAULT_OUTPUT = REPO / "data" / "raw_dan_output.json"

# Caller flavor: how many archetypes to inject per day. 2-3 keeps the prompt
# focused without locking Dan into a single voice. Picked deterministically
# from today's date so a given day always sees the same archetypes.
CALLERS_PER_DAY = 3

# Story flavor: how many recurring characters + story seeds to inject per day.
STORIES_PER_DAY = 3
SEEDS_PER_DAY = 3

# Draft freshness windows (days since last_active_date — the date when
# fetch_draft.py last saw new picks arrive). Tunable; matches Boston sports
# talk-radio news cycles.
#   active     last_active_date == today (new picks arrived today)
#   fresh      1–DRAFT_FRESH_DAYS days post-active — full recap allowed
#   aging      DRAFT_FRESH_DAYS+1 to DRAFT_AGING_DAYS — slim block, aside only
#   stale      >DRAFT_AGING_DAYS — DRAFT_PICKS not injected at all
DRAFT_FRESH_DAYS = 2
DRAFT_AGING_DAYS = 7

# Caps how many picks get full per-pick detail in the "active"/"fresh" draft
# coverage. Picks beyond this count are collapsed into a one-sentence summary by
# the persona (see the Major Milestones draft rule in boston_dan_system.txt).
# Keyed on pick COUNT, not sport — so deep drafts (MLB, ~20 Red Sox picks) get
# capped while shallow ones (NBA ~1–2, NHL ~7, NFL ~7–11) name every pick. Set to
# 12 so a compensatory-heavy NFL draft (up to ~11 picks) still names every pick;
# only MLB's ~20 reliably trips the collapse tier. The value is injected into the
# DRAFT_PICKS block as "detail_pick_count" so the prompt and the data agree.
DRAFT_DETAIL_PICKS = 12

# Continuity memory: number of past Dan outputs to inject into the prompt.
# 5 days gives Dan a long enough memory to spot recurring crutches (e.g. "18
# banners" being reused every morning) without bloating tokens — each archive
# is ~1.5KB, so 5 days adds ~7.5KB to a ~30KB prompt. Was 3; bumped 2026-05-04
# after observing daily repetition of the same historical_facts citations.
DEFAULT_MEMORY_DAYS = 5

TEAM_KEYS = ("celtics", "bruins", "redsox", "patriots")

# 2026-07-01: switched off the "-latest" alias. Google had quietly promoted
# gemini-3.5-flash to "latest," and its free tier was persistently exhausted
# for hours (three widely-spaced pipeline runs all hit 429 RESOURCE_EXHAUSTED).
# gemini-3.1-flash-lite is pinned deliberately here for its documented 500
# RPD free-tier quota — plenty for this pipeline's ~2-6 calls/day including
# retries, and no longer subject to whatever quota "latest" resolves to on
# a given day. See AGENTS.md Model Strategy for the full rationale.
DEFAULT_MODEL = "gemini-3.1-flash-lite"

# 2026-09-04: pinned explicitly rather than inherited. Every Gemini 3.x model
# accepts thinking_level, but the DEFAULT differs per model — gemini-3.1-flash-lite
# defaults to "minimal" while the full Flash models default to high/dynamic
# thinking. That meant this pipeline's latency profile depended on an undocumented
# per-model default: swapping DEFAULT_MODEL to a full Flash model would silently
# jump to high thinking, whose measured p95 time-to-first-token (~50s) does not
# fit the 90s per-request timeout below once grounding and a ~30KB prompt are
# added. Same lesson as the model pin itself — a known constant beats whatever
# Google currently maps a default to. See AGENTS.md Model Strategy.
DEFAULT_THINKING_LEVEL = "minimal"

# Per-call latency + token accounting, written to the output JSON as `_timings`
# so cost/latency questions are answerable from our own history instead of
# third-party benchmarks. Appended to by call_gemini(); read by main().
CALL_TIMINGS = []


def thinking_level_for(model_name: str, level: str | None = None) -> str | None:
    """
    Which thinking_level applies to this model, or None if it must not be sent.

    thinking_level is a Gemini 3.x parameter: earlier Gemini models return an
    error for it, and the Gemma open models rejected it along with
    system_instruction/tools/response_mime_type. eval_models.py A/Bs Gemma and
    older ids through this same code path, so the guard is load-bearing, not
    defensive padding.

    Kept free of any SDK import so it stays unit-testable without google-genai.
    """
    if not model_name.lower().startswith("gemini-3"):
        return None
    return level or os.environ.get("THINKING_LEVEL", DEFAULT_THINKING_LEVEL)


def thinking_kwargs(model_name: str, level: str | None = None) -> dict:
    """
    The GenerateContentConfig kwargs that pin thinking depth, or {} if this
    model does not take them.

    Note the nesting: the SDK has no top-level `thinking_level` field — it is
    `thinking_config=types.ThinkingConfig(thinking_level=...)`. Passing it flat
    raises a pydantic validation error on every call.
    """
    lvl = thinking_level_for(model_name, level)
    if not lvl:
        return {}
    from google.genai import types
    return {"thinking_config": types.ThinkingConfig(thinking_level=lvl)}


def record_timing(label: str, model_name: str, seconds: float, resp,
                  level: str = None) -> None:
    """
    Append one call's wall-clock latency and token usage to CALL_TIMINGS.

    thoughts_token_count is the number worth having: thinking tokens bill as
    output and are the main latency driver on Gemini 3.x, so a latency
    regression after a model or thinking_level change is otherwise invisible.
    usage_metadata is read defensively — a blocked or truncated candidate can
    leave fields absent, and instrumentation must never be what breaks the run.
    """
    usage = getattr(resp, "usage_metadata", None)
    entry = {
        "label": label,
        "model": model_name,
        # Passed in, not re-derived: call_gemini drops the kwarg and retries if
        # the model rejects it, and a timing row that claims a level the call
        # did not actually use would poison the bake-off it exists to inform.
        "thinking_level": level,
        "seconds": round(seconds, 2),
        "prompt_tokens": getattr(usage, "prompt_token_count", None),
        "output_tokens": getattr(usage, "candidates_token_count", None),
        "thinking_tokens": getattr(usage, "thoughts_token_count", None),
    }
    CALL_TIMINGS.append(entry)
    print(f"  [timing] {label}: {entry['seconds']}s "
          f"prompt={entry['prompt_tokens']} out={entry['output_tokens']} "
          f"thinking={entry['thinking_tokens']}", file=sys.stderr)


def describe_api_error(e) -> str:
    """
    Pull structured fields out of a Gemini API error so logs show WHICH limit
    was hit — a grounding (Google Search) daily quota vs. a generation
    per-minute rate limit vs. transient overload — instead of an opaque
    'ClientError'. Reads the QuotaFailure violations (quotaMetric/quotaId) and
    RetryInfo (retryDelay) that Gemini returns on 429 RESOURCE_EXHAUSTED. Falls
    back to parsing str(e) when the SDK doesn't expose structured attributes.
    Never raises.
    """
    import re as _re
    import ast as _ast

    code = getattr(e, "code", None)
    status = getattr(e, "status", None)
    message = getattr(e, "message", None)
    details = getattr(e, "details", None)

    # google-genai stringifies the full error body; parse it as a fallback when
    # the structured attributes aren't populated (older/!= SDK versions).
    if details is None:
        match = _re.search(r"\{.*\}", str(e), _re.DOTALL)
        if match:
            try:
                details = _ast.literal_eval(match.group(0))
            except Exception:
                details = None

    err_obj = details.get("error", details) if isinstance(details, dict) else None
    detail_list = []
    if isinstance(err_obj, dict):
        code = code or err_obj.get("code")
        status = status or err_obj.get("status")
        message = message or err_obj.get("message")
        detail_list = err_obj.get("details", []) or []
    elif isinstance(details, list):
        detail_list = details

    quotas = []
    retry_delay = None
    for d in detail_list:
        if not isinstance(d, dict):
            continue
        dtype = d.get("@type", "")
        if "QuotaFailure" in dtype:
            for v in d.get("violations", []) or []:
                metric = v.get("quotaMetric") or v.get("quotaId") or ""
                dims = v.get("quotaDimensions") or {}
                model = dims.get("model") if isinstance(dims, dict) else None
                bit = metric + (f" (model={model})" if model else "")
                if bit:
                    quotas.append(bit)
        elif "RetryInfo" in dtype:
            retry_delay = d.get("retryDelay")

    # No structured QuotaFailure: the quota name is still in the message, past
    # the 160 chars the msg= slice below keeps. On 2026-09-29/30 every grounded
    # call logged only "You exceeded your current quota, please check your plan
    # and billing details. For more information..." — the part that says WHICH
    # quota ("Quota exceeded for metric: ..., limit: N") was cut off.
    full_text = str(message) if message else str(e)
    if not quotas:
        for m in _re.finditer(r"Quota exceeded for metric:\s*([^\s,]+)"
                              r"(?:,\s*limit:\s*(\d+))?(?:,\s*model:\s*([\w.\-]+))?",
                              full_text):
            bit = m.group(1)
            if m.group(2) is not None:
                bit += f" limit={m.group(2)}"
            if m.group(3):
                bit += f" (model={m.group(3)})"
            quotas.append(bit)
        if not retry_delay:
            m = _re.search(r"Please retry in ([\d.]+s)", full_text)
            if m:
                retry_delay = m.group(1)

    parts = []
    if code:
        parts.append(f"code={code}")
    if status:
        parts.append(f"status={status}")
    if quotas:
        parts.append("quota=[" + "; ".join(quotas) + "]")
    if retry_delay:
        parts.append(f"retryDelay={retry_delay}")
    if message and not quotas:
        parts.append(f"msg={message[:160]}")
    return " | ".join(parts) if parts else str(e)[:200]


# --- Retry/timeout budget -------------------------------------------------
# These four constants are the whole time model of the pipeline. They are named
# (not inlined) because the invariant they satisfy is asserted in
# tests/test_pipeline.py::TestRetryBudget, so changing one without rerunning the
# math fails CI rather than production.
#
# The failure this bounds is the 2026-07-01 incident: the job hit the workflow's
# 25-min timeout and GitHub force-cancelled it *before* publish.py ran, so no
# sentinel was written, no fallback chosen, no commit made — just a red X. Every
# in-process retry has to leave enough room for the sentinel path to still run.
#
# The dominant term is REQUEST_TIMEOUT_S × attempts, not the backoff sleeps, so
# the lever that matters is MAX_RETRIES. It was lowered from 4 to 2 on
# 2026-09-04 to make the budget provably fit. That is less of a cut than it
# looks: generate_rant already makes two independent call paths (grounded, then
# ungrounded+JSON), so a bad morning still gets 2 × (1 + MAX_RETRIES) = 6 API
# attempts before the sentinel, and per AGENTS.md the 1–2h spikes were never
# meant to be absorbed in-process anyway — that is what the five spaced cron
# slots in morning_brew.yml are for.
REQUEST_TIMEOUT_S = 90          # http_options timeout on every client below
MAX_RETRIES = 2
BACKOFF_DELAYS = [5, 15]
MAX_CALLS_PER_RUN = 3           # grounded → ungrounded fallback → punch-up


def worst_case_call_seconds(max_retries=MAX_RETRIES, backoff=BACKOFF_DELAYS,
                            timeout_s=REQUEST_TIMEOUT_S) -> int:
    """Upper bound on one call_with_retry(), every attempt hitting the timeout."""
    return (max_retries + 1) * timeout_s + sum(backoff[:max_retries])


def is_quota_exhausted(e) -> bool:
    """True for a 429 RESOURCE_EXHAUSTED — a quota answer, not an overload one."""
    s = str(e)
    return "429" in s or "RESOURCE_EXHAUSTED" in s


# A model id the API does not know (retired or renamed) answers 404 NOT_FOUND,
# "models/<id> is not found for API version v1beta, or is not supported for
# generateContent". Until 2026-12-09 that fell through both generation attempts
# into the _generation_failed sentinel, and publish.py quietly republished
# yesterday's post: a green run, every day, until somebody read the site. A
# wrong pin is not a bad morning that a later slot can ride out, so it stops the
# run with an error a person sees: an ::error:: annotation, a job-summary entry,
# and the workflow's red X and "Morning Brew failed" issue.
MODEL_NOT_FOUND_EXIT = 2


def is_model_not_found(e) -> bool:
    """True for a 404 NOT_FOUND about a model: the pinned id is retired or renamed."""
    s = str(e)
    code = getattr(e, "code", None)
    not_found = code == 404 or "NOT_FOUND" in s or re.search(r"\b404\b", s) is not None
    return not_found and "model" in s.lower()


def fail_model_not_found(model_name: str, e) -> None:
    """Report a missing model loudly and exit MODEL_NOT_FOUND_EXIT. Never returns."""
    detail = describe_api_error(e)
    message = (f"Gemini model '{model_name}' was not found ({detail}). The pinned id has "
               "been retired or renamed. Nothing was published; the site keeps the last "
               "post under its late banner.")
    fix = ("Pin a current Flash model in DEFAULT_MODEL (scripts/generate_rant.py and "
           "scripts/safety_judge.py), or set GEMINI_MODEL / JUDGE_MODEL, after the checks "
           "in AGENTS.md Model Strategy: eval_models.py --check-quota, then the voice bake-off.")
    print(f"::error title=Gemini model not found::{message} {fix}")
    print(f"error: {message}", file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a") as fh:
            fh.write(f"### ❌ Generation stopped: Gemini model not found\n\n"
                     f"- **Model:** `{model_name}`\n- **Error:** `{detail}`\n"
                     f"- {message}\n- **Fix:** {fix}\n\n")
    sys.exit(MODEL_NOT_FOUND_EXIT)


def call_with_retry(fn, max_retries=MAX_RETRIES, retry_on_429=True):
    """
    Call fn() with exponential backoff retry on 503/429 errors.

    On 503 UNAVAILABLE: wait BACKOFF_DELAYS in order
    On 429 QUOTA_EXCEEDED: parse retryDelay from error, wait that duration —
      unless retry_on_429=False, which raises on the first 429. The grounded
      call passes that: its 429 is the grounding quota, which has refused every
      grounded call since at least 2026-09-10, so retrying it only spends ~20s
      and two requests before the same source-data-only fallback runs anyway.
    On other errors: fail immediately

    See the budget block above for why the ladder is this short. If Gemini is
    down longer than the budget, the existing fallbacks (sentinel in
    generate_rant, treat-as-PASS in safety_judge) take over.
    """
    backoff_delays = BACKOFF_DELAYS

    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception as e:
            error_str = str(e)
            status_code = None

            # Extract status code from error
            if "503" in error_str:
                status_code = 503
            elif "429" in error_str:
                status_code = 429

            # Don't retry permanent errors
            if status_code not in [503, 429]:
                print(f"  non-retryable API error: {describe_api_error(e)}", file=sys.stderr)
                raise

            if status_code == 429 and not retry_on_429:
                print(f"  quota exhausted (429), not retrying: {describe_api_error(e)}", file=sys.stderr)
                raise

            if attempt >= max_retries:
                print(f"  retries exhausted after {attempt} attempt(s): {describe_api_error(e)}", file=sys.stderr)
                raise  # Exhausted retries

            # Calculate wait time
            if status_code == 429 and "retryDelay" in error_str:
                try:
                    delay_str = error_str.split("retryDelay")[1].split("'")[1]
                    wait_sec = float(delay_str.replace("s", ""))
                except:
                    wait_sec = backoff_delays[attempt]
            else:
                wait_sec = backoff_delays[attempt]

            print(f"  retry: {status_code}, waiting {wait_sec}s... [{describe_api_error(e)}]", file=sys.stderr)
            time.sleep(wait_sec)


def load_json(path: Path):
    if not path.exists():
        print(f"  warn: {path.name} missing — sending empty object", file=sys.stderr)
        return {}
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as e:
        print(f"  warn: {path.name} invalid JSON ({e}) — sending empty object", file=sys.stderr)
        return {}


def normalize_box_scores(data: dict) -> dict:
    """
    Normalize box_scores to a consistent schema across all sports.

    Input formats (from fetchers):
    - Celtics/Bruins/Red Sox may have nested games arrays or simple score objects
    - Patriots may have different structure during offseason

    Output format (for frontend):
    {
      "sport": "NBA|NHL|MLB|NFL",
      "home_team": "...",
      "away_team": "...",
      "home_score": int,
      "away_score": int,
      "game_date": "YYYY-MM-DD",
      "played": bool,
      "season_type": "regular|playoff|preseason|offseason"
    }
    """
    if "box_scores" not in data or not data["box_scores"]:
        return data

    normalized = {}
    sport_map = {
        "celtics": "NBA",
        "bruins": "NHL",
        "redsox": "MLB",
        "patriots": "NFL",
    }

    for team_key, team_data in data["box_scores"].items():
        if not team_data:
            continue

        sport = sport_map.get(team_key, "Unknown")

        # If the team has a nested games array (Red Sox format), normalize every
        # game — a doubleheader has two entries and dropping games[1] loses half
        # the day (the 2026-07-17 Rays sweep shipped with only game 1 visible).
        if isinstance(team_data.get("games"), list) and len(team_data["games"]) > 0:
            norm_games = []
            for i, game in enumerate(team_data["games"]):
                norm_games.append({
                    "game_number": game.get("game_number", i + 1),
                    "home_team": "Boston Red Sox" if game.get("home") else game.get("opponent", "Unknown"),
                    "away_team": game.get("opponent", "Unknown") if game.get("home") else "Boston Red Sox",
                    "home_score": game.get("redsox_score") if game.get("home") else game.get("opponent_score"),
                    "away_score": game.get("opponent_score") if game.get("home") else game.get("redsox_score"),
                })
            entry = {
                "sport": sport,
                "home_team": norm_games[0]["home_team"],
                "away_team": norm_games[0]["away_team"],
                "home_score": norm_games[0]["home_score"],
                "away_score": norm_games[0]["away_score"],
                "game_date": team_data.get("game_date", ""),
                "played": team_data.get("played", False),
                "season_type": team_data.get("season_type", "unknown"),
            }
            if len(norm_games) > 1:
                entry["doubleheader"] = True
                entry["games"] = norm_games
            normalized[team_key] = entry
        else:
            # Fetcher-format (Celtics/Bruins): uses team-specific score fields and
            # a boolean "home" flag rather than home_team/away_team strings.
            # Boston score field varies by team; fall back to generic "score".
            boston_score_key = {
                "celtics": "celtics_score",
                "bruins": "bruins_score",
                "patriots": "patriots_score",
            }.get(team_key, "score")
            boston_full_name = {
                "celtics": "Boston Celtics",
                "bruins": "Boston Bruins",
                "patriots": "New England Patriots",
            }.get(team_key, "Boston")

            boston_score = team_data.get(boston_score_key)
            opp_score = team_data.get("opponent_score")
            opponent = team_data.get("opponent", "")
            is_home = team_data.get("home")  # None if not present

            if is_home is not None:
                # Real fetcher format — we know home/away
                home_team = boston_full_name if is_home else opponent
                away_team = opponent if is_home else boston_full_name
                home_score = boston_score if is_home else opp_score
                away_score = opp_score if is_home else boston_score
            else:
                # Gemini may have used home_team/away_team directly, or omitted scores
                home_team = team_data.get("home_team", "")
                away_team = team_data.get("away_team", "")
                home_score = team_data.get("home_score")
                away_score = team_data.get("away_score")

            normalized[team_key] = {
                "sport": sport,
                "home_team": home_team,
                "away_team": away_team,
                "home_score": home_score,
                "away_score": away_score,
                "game_date": team_data.get("game_date", ""),
                "played": team_data.get("played", False),
                "season_type": team_data.get("season_type", "unknown"),
            }

    data["box_scores"] = normalized
    return data


BOX_SCORE_TEAMS = {
    # team_key: (sport, Boston's full name, the fetcher's Boston-score field)
    "celtics":  ("NBA", "Boston Celtics",      "celtics_score"),
    "bruins":   ("NHL", "Boston Bruins",       "bruins_score"),
    "redsox":   ("MLB", "Boston Red Sox",      "redsox_score"),
    "patriots": ("NFL", "New England Patriots", "patriots_score"),
}


def _entry_from_fetcher(team_key: str, raw: dict | None) -> dict | None:
    """
    Build one normalized box_scores entry from a fetcher file.

    Returns None when the fetcher has nothing usable (missing file, or an error
    sentinel) — only then may the caller fall back to what Gemini wrote.

    Fetcher schemas:
      celtics/bruins/patriots: { played, home (bool), <team>_score, opponent,
                                 opponent_score, game_date, season_type }
      redsox:                  same, or { played, games: [ {...}, ... ] }
    """
    if not raw or raw.get("error"):
        return None

    sport, boston_full_name, boston_score_key = BOX_SCORE_TEAMS[team_key]
    season_type = raw.get("season_type", "unknown")

    if not raw.get("played"):
        # No game happened. Emit an explicit blank rather than leaving Gemini's
        # guess in place: asked for a box score on an offseason day it invents
        # plausible matchups ("Philadelphia 76ers", "Buffalo Sabres", and an
        # away_team of "Unknown" for the Patriots on 2026-09-07).
        return {
            "sport":       sport,
            "home_team":   None,
            "away_team":   None,
            "home_score":  None,
            "away_score":  None,
            "game_date":   raw.get("game_date", ""),
            "played":      False,
            "season_type": season_type,
        }

    raw_games = raw.get("games") if isinstance(raw.get("games"), list) else None
    game = raw_games[0] if raw_games else raw

    is_home      = game.get("home")
    boston_score = game.get(boston_score_key)
    opp_score    = game.get("opponent_score")
    opponent     = game.get("opponent", "")
    # Per-game date first: fetch_mlb's parse_game now records each game's own
    # officialDate, which is more trustworthy than the file-level queried date.
    game_date    = game.get("game_date") or raw.get("game_date", "")

    if is_home is not None:
        home_team,  away_team  = (boston_full_name, opponent) if is_home else (opponent, boston_full_name)
        home_score, away_score = (boston_score, opp_score)    if is_home else (opp_score, boston_score)
    else:
        home_team,  away_team  = boston_full_name, opponent
        home_score, away_score = boston_score, opp_score

    entry = {
        "sport":       sport,
        "home_team":   home_team,
        "away_team":   away_team,
        "home_score":  home_score,
        "away_score":  away_score,
        "game_date":   game_date,
        "played":      True,
        "season_type": season_type,
    }

    if raw_games and len(raw_games) > 1:
        entry["doubleheader"] = True
        entry["games"] = [
            {
                "game_number": g.get("game_number", i + 1),
                "home_team":  boston_full_name if g.get("home") else g.get("opponent", "Unknown"),
                "away_team":  g.get("opponent", "Unknown") if g.get("home") else boston_full_name,
                "home_score": g.get(boston_score_key) if g.get("home") else g.get("opponent_score"),
                "away_score": g.get("opponent_score") if g.get("home") else g.get(boston_score_key),
            }
            for i, g in enumerate(raw_games)
        ]
    return entry


def build_box_scores_from_fetchers(model_box_scores: dict | None) -> dict:
    """
    Build box_scores from the fetcher files, exactly as build_schedule_from_fetcher
    does for the schedule. The fetcher wins outright wherever it has an answer.

    This replaces repair_box_scores_from_fetchers(), which only patched entries
    Gemini had left blank and skipped any team where it had already written
    scores ("Gemini got it right — leave it alone"). That gate meant a score the
    model produced was published without ever being compared to the fetcher. On
    2026-09-07 a forced re-run at 20:42 UTC — after that afternoon's game had
    finished and reached the news feed and the grounding search — published that
    game as the previous day's recap, opponent, score and all, while the
    fetcher's actual result sat unread on disk.

    Gemini's own block is used ONLY for a team whose fetcher file is missing or
    carries an error, so a fetcher outage still degrades to something rather than
    a blank scoreboard.
    """
    model_box_scores = model_box_scores if isinstance(model_box_scores, dict) else {}
    fetcher_files = {
        team_key: REPO / "data" / f"{team_key}_boxscore.json"
        for team_key in BOX_SCORE_TEAMS
    }

    box_scores = {}
    for team_key, fetcher_path in fetcher_files.items():
        entry = _entry_from_fetcher(team_key, load_json(fetcher_path))
        if entry is not None:
            box_scores[team_key] = entry
            continue

        fallback = model_box_scores.get(team_key)
        if isinstance(fallback, dict) and fallback:
            print(f"  warn: no fetcher data for {team_key} — falling back to model's box score",
                  file=sys.stderr)
            box_scores[team_key] = fallback

    return box_scores


def build_season_memory(static_data: dict, current_data: dict) -> dict:
    """
    Merge hand-curated past seasons (season_static.json) with daily-fetched
    current-season snapshot (season_current.json) into a single lean dict
    keyed by team. Missing pieces → empty fields; downstream gracefully
    degrades.
    """
    merged = {}
    for team in TEAM_KEYS:
        static_entry = (static_data or {}).get(team, {}) or {}
        current_entry = (current_data or {}).get(team, {}) or {}
        merged[team] = {
            "current_season": current_entry,
            "past_seasons": static_entry.get("past_seasons", []),
        }
    return merged


def load_recent_dan_output(archive_dir: Path, days: int = DEFAULT_MEMORY_DAYS) -> list[dict]:
    """
    Load the last N days of Dan's published output for continuity memory.

    Reads `data/dan_archive/YYYY-MM-DD.json` files (written by publish.py),
    returns the most recent `days` entries newest-first from days BEFORE the
    run day (avoids self-reference on re-runs, and future days on replays).

    Each archived entry is a slim copy: {date, headline, morning_brew,
    news_digest, generated_at}. Box scores, schedule, trend_watch are
    excluded (those are date-specific facts, not Dan's voice).

    Returns [] on missing dir, no archives, or any read error — graceful
    degradation. The continuity feature should never block generation.
    """
    if not archive_dir.exists() or not archive_dir.is_dir():
        return []

    today_iso = as_of_iso()

    try:
        archive_files = sorted(
            # Strictly earlier days only. `!= today` let a replay read a LATER
            # day's archive as "recent" — replaying 2026-11-23 would have fed Dan
            # the premature 2026-11-24 post as if he had already written it.
            (p for p in archive_dir.glob("*.json") if p.stem[:10] < today_iso),
            key=lambda p: p.stem,
            reverse=True,
        )
    except Exception as e:
        print(f"  warn: could not list archive dir ({e})", file=sys.stderr)
        return []

    entries: list[dict] = []
    for path in archive_files[:days]:
        try:
            data = json.loads(path.read_text())
            entries.append({
                "date": path.stem,
                "headline": data.get("headline", ""),
                "morning_brew": data.get("morning_brew", []),
                "news_digest": data.get("news_digest", []),
            })
        except Exception as e:
            print(f"  warn: skipping unreadable archive {path.name} ({e})", file=sys.stderr)
            continue

    return entries


def compute_draft_freshness(last_active: str | None, today: date) -> tuple[str | None, int | None]:
    """
    Classify how fresh a SINGLE draft's news cycle is from its own
    last_active_date, so generate_rant.py can decide how much context to hand
    Dan for that sport's draft.

    Each draft in active_drafts carries its own last_active_date (stamped by
    fetch_draft.py only when THAT draft's pick count grows). Freshness is
    computed per draft so one sport's live draft never revives another sport's
    months-old completed draft — that global-date bug made Dan recap the stale
    NFL draft on NBA draft day.

    Returns (freshness, days_since_active):
      ("active",  0)        last_active_date == today (new picks added today)
      ("fresh",   N)        1–DRAFT_FRESH_DAYS days post-active
      ("aging",   N)        DRAFT_FRESH_DAYS+1 to DRAFT_AGING_DAYS
      ("stale",   N)        >DRAFT_AGING_DAYS — this draft omitted entirely
      (None,      None)     no/unparseable date — caller omits this draft.

    NOTE: a draft's presence in active_drafts is intentionally NOT the "active"
    signal. ESPN serves completed draft picks year-round, so a draft stays in
    active_drafts after it concludes. last_active_date is the sole source of
    truth.
    """
    if not last_active:
        return None, None

    try:
        last_dt = (
            datetime.fromisoformat(last_active).date()
            if "T" in last_active
            else date.fromisoformat(last_active)
        )
    except (ValueError, TypeError):
        return None, None

    days = max(0, (today - last_dt).days)
    if days == 0:
        return "active", 0
    if days <= DRAFT_FRESH_DAYS:
        return "fresh", days
    if days <= DRAFT_AGING_DAYS:
        return "aging", days
    return "stale", days


def select_daily_callers(callers_data: dict, today_iso: str, n: int = CALLERS_PER_DAY) -> list[dict]:
    """
    Deterministically pick N caller archetypes for today, seeded by date.
    Same day always picks the same archetypes (so re-runs / corrections match);
    different days rotate.

    Returns [] if callers_data is missing/malformed.
    """
    if not callers_data or not isinstance(callers_data, dict):
        return []
    archetypes = callers_data.get("archetypes", []) or []
    if not archetypes:
        return []

    import hashlib
    seed = int(hashlib.sha256(today_iso.encode()).hexdigest()[:8], 16)
    pool = list(archetypes)
    # Fisher-Yates with seeded indices, deterministic across runs
    for i in range(len(pool) - 1, 0, -1):
        j = (seed + i * 2654435761) % (i + 1)
        pool[i], pool[j] = pool[j], pool[i]
    return pool[:n]


def select_daily_stories(stories_data: dict, today_iso: str, n: int = STORIES_PER_DAY) -> list[dict]:
    """
    Deterministically pick N recurring characters for today, seeded by date.
    Same pattern as select_daily_callers.
    """
    if not stories_data or not isinstance(stories_data, dict):
        return []
    characters = stories_data.get("recurring_characters", []) or []
    if not characters:
        return []

    import hashlib
    # Use a different seed offset than callers so they don't correlate
    seed = int(hashlib.sha256(("stories:" + today_iso).encode()).hexdigest()[:8], 16)
    pool = list(characters)
    for i in range(len(pool) - 1, 0, -1):
        j = (seed + i * 2654435761) % (i + 1)
        pool[i], pool[j] = pool[j], pool[i]
    return pool[:n]


def select_daily_seeds(seeds_data: dict, today_iso: str, n: int = SEEDS_PER_DAY) -> list[dict]:
    """
    Deterministically pick N story seeds for today, seeded by date.
    Only used on slow news days.
    """
    if not seeds_data or not isinstance(seeds_data, dict):
        return []
    seeds = seeds_data.get("seeds", []) or []
    if not seeds:
        return []

    import hashlib
    seed = int(hashlib.sha256(("seeds:" + today_iso).encode()).hexdigest()[:8], 16)
    pool = list(seeds)
    for i in range(len(pool) - 1, 0, -1):
        j = (seed + i * 2654435761) % (i + 1)
        pool[i], pool[j] = pool[j], pool[i]
    return pool[:n]


def _extract_team_games(rolling: dict | None, team_key: str) -> list[dict]:
    """
    Extract boxscore game entries for a team from rolling_7day.

    rolling_7day structure: {"days": [{"date": "...", "redsox": {"boxscore": {"played": true, "games": [...]}}, ...}]}
    Each day's team entry is: {team_key: {"boxscore": {"game_date": "...", "played": bool, "games": [...]}}}

    Returns a flat list of game dicts across all days, each annotated with
    "played" and "game_date" from the parent boxscore entry if not already present.
    """
    if not rolling or not isinstance(rolling, dict):
        return []
    days = rolling.get("days", [])
    if not isinstance(days, list):
        return []

    all_games = []
    for day_entry in days:
        if not isinstance(day_entry, dict):
            continue
        team_data = day_entry.get(team_key)
        if not team_data or not isinstance(team_data, dict):
            continue
        boxscore = team_data.get("boxscore")
        if not boxscore or not isinstance(boxscore, dict):
            continue
        played = boxscore.get("played", False)
        game_date = boxscore.get("game_date", day_entry.get("date", ""))
        games = boxscore.get("games", [])
        if played and isinstance(games, list) and games:
            for g in games:
                enriched = dict(g)
                enriched.setdefault("played", played)
                enriched.setdefault("game_date", game_date)
                all_games.append(enriched)
        elif played:
            # Flat single-game format (Celtics/Bruins/Patriots): the score
            # fields live directly on the boxscore, so carry them along —
            # appending only {played, game_date} strips the result and
            # downstream consumers (emotional context) see a 0-0 game.
            flat = {k: v for k, v in boxscore.items() if k != "games"}
            flat.setdefault("played", True)
            flat.setdefault("game_date", game_date)
            all_games.append(flat)
    return all_games


_BOSTON_NAMES = {
    "celtics": ["celtics", "boston celtics"],
    "bruins": ["bruins", "boston bruins"],
    "redsox": ["red sox", "boston red sox"],
    "patriots": ["patriots", "new england patriots"],
}
_BOSTON_SCORE_KEYS = {
    "celtics": "celtics_score",
    "bruins": "bruins_score",
    "redsox": "redsox_score",
    "patriots": "patriots_score",
}


# ---------------------------------------------------------------------------
# Which team a trend card is about
# ---------------------------------------------------------------------------
# A card carries a player name and no team. Checks that depend on the sport (is
# "in the fourth" a quarter or an inning? is "Bullpen Watch" allowed?) resolve
# it from the data the model was given: a Boston team named in the card's
# player field, the rosters, then the box scores in the rolling window. No
# match means unknown, and an unknown sport is never guessed.
TEAM_SPORT = {"redsox": "MLB", "celtics": "NBA", "bruins": "NHL", "patriots": "NFL"}
_CARD_TEAM_WORDS = {
    "redsox": ("red sox", "sox"),
    "celtics": ("celtics", "c's"),
    "bruins": ("bruins", "b's"),
    "patriots": ("patriots", "pats"),
}


def _norm_name(name) -> str:
    import unicodedata
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^a-z' ]+", " ", text.lower().replace(".", "")).split())


def _boxscore_players(game: dict) -> dict:
    """{normalized name: name as written} for the BOSTON players a flattened boxscore mentions."""
    raw = []
    raw += [p.get("name") for p in game.get("players") or [] if isinstance(p, dict)]  # NBA
    leaders = game.get("leaders") if isinstance(game.get("leaders"), dict) else {}
    raw += [v.get("name") for v in leaders.values() if isinstance(v, dict)]           # NFL
    if isinstance(game.get("starting_pitcher"), dict):                                 # MLB
        raw.append(game["starting_pitcher"].get("name"))
    for key in ("bullpen", "top_hitters"):
        raw += [p.get("name") for p in game.get(key) or [] if isinstance(p, dict)]
    for g in game.get("goal_scorers") or []:                                          # NHL
        if isinstance(g, dict) and g.get("team") in ("BOS", "", None):
            raw += [g.get("scorer")] + list(g.get("assists") or [])
    raw += [p.get("name") for p in game.get("goalies") or [] if isinstance(p, dict)]
    return {_norm_name(n): str(n) for n in raw if n}


def _boxscore_names(game: dict) -> set:
    """Normalized names of the BOSTON players a flattened boxscore mentions."""
    return set(_boxscore_players(game))


def trend_card_team(card, rolling=None, rosters=None) -> str | None:
    """
    The Boston team a trend_watch card is about, or None when the data does
    not say. Order: a team named in the card's `player` field (unit cards such
    as "Red Sox bullpen"), the roster map (team -> [{"name": ...}]), then the
    rolling box scores; a bare last name only counts when one team has it.
    """
    if not isinstance(card, dict):
        return None
    player = _norm_name(card.get("player"))
    if not player:
        return None
    for team, words in _CARD_TEAM_WORDS.items():
        if any(re.search(rf"(?<![a-z']){re.escape(w)}(?![a-z'])", player) for w in words):
            return team
    if isinstance(rosters, dict):
        for team, players in rosters.items():
            names = {_norm_name(p.get("name") if isinstance(p, dict) else p) for p in players or []}
            if player in names and team in TEAM_SPORT:
                return team
    by_team = {team: set() for team in TEAM_SPORT}
    for team in TEAM_SPORT:
        for game in _extract_team_games(rolling, team):
            by_team[team] |= _boxscore_names(game)
    full = [t for t, names in by_team.items() if player in names]
    if len(full) == 1:
        return full[0]
    last = player.split()[-1]
    by_last = [t for t, names in by_team.items() if any(n.split()[-1] == last for n in names if n)]
    return by_last[0] if len(by_last) == 1 else None



# ---------------------------------------------------------------------------
# Trend card categories (2026-12-03)
# ---------------------------------------------------------------------------
# The 2026-12-03 post labelled Sam Hauser's card "Bullpen Watch" (a basketball
# player has no bullpen), and on 2026-12-02 Swayman's card said "Cold Snap"
# above a take calling him "the only guy on the ice who showed up". The persona
# prompt now gives each sport its own set; fix_trend_categories() checks every
# card after generation and relabels the ones that still disagree.
#   Heater    = a multi-game hot streak or a standout night.
#   Cold Snap = poor play (one bad night or a run of them). Slump = a longer one.
#   Streak    = a run of games with something going (a hitting streak, points in N).
#   Depth label (Bullpen Watch / Bench Spark / Depth Watch) = the role players.
TREND_CATEGORIES = {
    "MLB": ("Heater", "Cold Snap", "Streak", "Slump", "Bullpen Watch"),
    "NBA": ("Heater", "Cold Snap", "Streak", "Slump", "Bench Spark"),
    "NHL": ("Heater", "Cold Snap", "Streak", "Slump", "Depth Watch"),
    "NFL": ("Heater", "Cold Snap", "Streak", "Slump", "Trench Report", "Ground Game", "Depth Watch"),
}
TREND_DEPTH_CATEGORY = {"MLB": "Bullpen Watch", "NBA": "Bench Spark", "NHL": "Depth Watch", "NFL": "Depth Watch"}
_DEPTH_CATEGORIES = {c.lower() for c in TREND_DEPTH_CATEGORY.values()}
TREND_POSITIVE_CATEGORIES = {"heater"}
TREND_NEGATIVE_CATEGORIES = {"cold snap", "slump"}

# Deliberately one-sided: a take counts as praise (or criticism) only when
# nothing in it pulls the other way. A mixed take ("nice goal, but one man
# can't carry us") is never relabelled.
TREND_PRAISE = [
    r"\bshowed up\b", r"\bonly (?:guy|one|player|reason)\b", r"\bstood on his head\b",
    r"\bkept (?:us|the team|it|the boys) in (?:it|the game)\b", r"\bcarried (?:us|the team|the load)\b",
    r"\b(?:brilliant|dominant|outstanding|phenomenal|fantastic|spectacular|electric|incredible|"
    r"superb|terrific|sensational|amazing|great|unreal)\b",
    r"\blights[- ]out\b", r"\bclutch\b", r"\bhero(?:ic|ics)?\b", r"\bbright spot\b",
    r"\bsilver lining\b", r"\btip (?:of )?(?:the|my|your) cap\b", r"\bcan't say enough\b",
    r"\bdeserve[sd]? better\b", r"\bheld up his end\b", r"\bon fire\b", r"\bred[- ]hot\b",
    r"\bbrick wall\b", r"\bstud\b", r"\ba rock\b", r"\bsaved (?:us|me|my|our|the)\b",
    r"\b(?:keeps?|kept) finding ways\b",
]
TREND_CRITICISM = [
    r"\binvisible\b", r"\bno[- ]show\b", r"\bghost(?:ed)?\b",
    r"\b(?:brutal|awful|terrible|pathetic|embarrassing|ugly|horrible|atrocious|dreadful|sloppy|"
    r"shaky|leaky)\b",
    r"\bsieve\b", r"\bliability\b", r"\b(?:needs|has|have|gotta|got) to (?:be|play) better\b",
    r"\bnot good enough\b", r"\bdisappeared\b", r"\bstruggl\w*\b", r"\bslump\w*\b",
    r"\bice[- ]cold\b(?! (?:veteran|presence|composure|nerves?|demeanou?r|killer|closer))",
    r"\bbench (?:him|her)\b", r"\bwhere (?:was|is|has) he\b",
    r"\bcan't (?:hit|stop|buy|find|throw|catch|score)\b", r"\bdisaster\b", r"\bpassenger\b",
]
_NEGATORS = {"not", "never", "no", "hardly", "barely", "nothing"}
# Earlier in the same clause, these aim the words at someone other than the
# card's player ("even when everyone else is struggling", "unlike my neighbor
# Rick who can't find his keys") or make them hypothetical ("had the chance to
# be the hero").
_TREND_OTHER_TARGET = re.compile(
    r"\b(?:everyone|everybody|anyone|anybody) else\b|\bthe rest of\b|\bunlike\b|\bneighbou?r\b|"
    r"\bteammates\b|\bin front of (?:him|her)\b|\bothers\b|"
    r"\bchance to\b|\b(?:could|should|would)(?: have|'ve)\b|\b(?:wanted|trying|tried) to\b|\bif only\b",
    re.IGNORECASE,
)
_CLAUSE_BREAK = re.compile(r"[.;,!?:—]|\s-\s|\bbut\b|\bwhile\b|\bwhereas\b", re.IGNORECASE)


def sentiment_hits(patterns, text: str) -> list[str]:
    """
    Matches in text that are about the card's player: not negated in the three
    words before, and not inside a clause aimed at someone else or at what
    might have been.
    """
    hits = []
    for p in patterns:
        for m in re.finditer(p, text, re.IGNORECASE):
            before = re.findall(r"[\w']+", text[:m.start()].lower())[-3:]
            if any(w in _NEGATORS or w.endswith("n't") for w in before):
                continue
            breaks = [b.end() for b in _CLAUSE_BREAK.finditer(text, 0, m.start())]
            clause = text[(breaks[-1] if breaks else 0):m.start()]
            if _TREND_OTHER_TARGET.search(clause):
                continue
            hits.append(m.group(0))
    return hits


def take_sentiment(take: str) -> str | None:
    """'praise' or 'criticism' when the take is only that; None when it is
    mixed or neutral."""
    praise = sentiment_hits(TREND_PRAISE, take or "")
    criticism = sentiment_hits(TREND_CRITICISM, take or "")
    if praise and not criticism:
        return "praise"
    if criticism and not praise:
        return "criticism"
    return None


def check_trend_category(card, rolling=None, rosters=None) -> tuple[str, str] | None:
    """
    (new_category, reason) when a trend card's category is wrong for its sport
    or contradicts its own dans_take; None when it stands.

    - Sport: a category outside the card's sport set becomes that sport's depth
      label when it was another sport's depth label ("Bullpen Watch" on a
      Celtic is "Bench Spark"), otherwise Heater/Cold Snap by the take, else
      the depth label. Unknown team: the sport is not checked.
    - Sentiment: Cold Snap or Slump over a praise-only take becomes Heater; a
      Heater over a criticism-only take becomes Cold Snap.
    """
    if not isinstance(card, dict):
        return None
    category = str(card.get("category") or "").strip()
    key = category.lower()
    mood = take_sentiment(str(card.get("dans_take") or ""))
    sport = TEAM_SPORT.get(trend_card_team(card, rolling, rosters))
    if sport and category and key not in {c.lower() for c in TREND_CATEGORIES[sport]}:
        if key in _DEPTH_CATEGORIES:
            new = TREND_DEPTH_CATEGORY[sport]
        elif mood == "praise":
            new = "Heater"
        elif mood == "criticism":
            new = "Cold Snap"
        else:
            new = TREND_DEPTH_CATEGORY[sport]
        return new, f"\"{category}\" is not one of the {sport} categories"
    if key in TREND_NEGATIVE_CATEGORIES and mood == "praise":
        return "Heater", f"\"{category}\" over a take that only praises him"
    if key in TREND_POSITIVE_CATEGORIES and mood == "criticism":
        return "Cold Snap", f"\"{category}\" over a take that only criticizes him"
    return None


def fix_trend_categories(parsed: dict, rolling=None, rosters=None) -> list[str]:
    """
    Relabel every trend_watch card check_trend_category() rejects, in place.
    Returns one log line per change. The category is a label the frontend
    prints above the card, so swapping it never touches a fact, and a
    deterministic relabel is cheaper and surer than another model call.
    """
    cards = parsed.get("trend_watch") if isinstance(parsed, dict) else None
    if not isinstance(cards, list):
        return []
    changes = []
    for card in cards:
        verdict = check_trend_category(card, rolling, rosters)
        if not verdict:
            continue
        new, reason = verdict
        changes.append(f"{card.get('player') or 'a card'}: {card.get('category')} -> {new} ({reason})")
        card["category"] = new
    return changes


def _score_int(value) -> int:
    """
    Coerce a score to int, defaulting to 0 for anything unreadable.

    Scores arrive here in two types depending on which fetcher wrote them:
    ESPN's scoreboard/summary reports them as strings ("20"), so fetch_nba.py
    and fetch_nfl.py used to store strings, while the NHL API and fetch_mlb's
    safe_int store ints. The fetchers now coerce at the source, but this stays
    as the belt to that suspenders: the rolling store also carries entries the
    model wrote and the eval fixtures, and a string score reaching the
    arithmetic below crashes the whole run (2026-09-10, the Patriots opener —
    the first non-MLB game to reach this function since it was written).

    Comparing scores as strings is the quieter half of the same bug: "9" > "10"
    is True, so a 10-9 loss would read as a win even where nothing crashed.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _game_outcome(game: dict, team_key: str) -> dict | None:
    """
    Resolve a single game dict to Boston's perspective:
    {"our_score", "their_score", "opponent", "won", "margin"}.

    Supports BOTH schemas that reach the rolling store:
      - fetcher format:  {home (bool), <team>_score, opponent, opponent_score}
        (this is what fetch_*.py actually writes — the production path)
      - normalized/fixture format: {home_team, away_team, home_score, away_score}

    Returns None if neither schema's score fields are present, so callers can
    skip entries that carry no result rather than fabricate a 0-0 game.
    """
    score_key = _BOSTON_SCORE_KEYS.get(team_key, "score")
    if score_key in game or "opponent_score" in game:
        our = _score_int(game.get(score_key))
        their = _score_int(game.get("opponent_score"))
        opponent = (game.get("opponent") or "").lower()
    elif "home_score" in game or "away_score" in game:
        home = _score_int(game.get("home_score"))
        away = _score_int(game.get("away_score"))
        home_team = (game.get("home_team") or "").lower()
        away_team = (game.get("away_team") or "").lower()
        is_home = any(name in home_team for name in _BOSTON_NAMES.get(team_key, []))
        our = home if is_home else away
        their = away if is_home else home
        opponent = away_team if is_home else home_team
    else:
        return None
    return {
        "our_score": our,
        "their_score": their,
        "opponent": opponent,
        "won": our > their,
        "margin": abs(our - their),
    }


def compute_emotional_context(rolling: dict, grudges: dict | None) -> dict:
    """
    Pre-compute emotional signals from rolling_7day data so the prompt gets
    explicit mood direction instead of relying on Gemini to infer it.

    Returns a dict keyed by team with: last_result, margin, streak, rival_game,
    rival, emotional_register (plus doubleheader/doubleheader_result when the
    most recent day had two games — MLB twin bills must never be summarized
    from just one of the games).
    """
    context = {}
    # Build a lookup of rivals from grudge_book
    rival_lookup = {}
    if grudges and isinstance(grudges, dict):
        for team_key, entries in grudges.items():
            if isinstance(entries, list):
                for entry in entries:
                    rival_name = entry.get("rival", "")
                    if rival_name:
                        rival_lookup.setdefault(team_key.lower(), []).append(rival_name.lower())

    for team_key in TEAM_KEYS:
        games = _extract_team_games(rolling, team_key)
        if not games:
            continue

        # Keep only played games that carry a resolvable result.
        outcomes = []
        for g in games:
            if not g.get("played"):
                continue
            o = _game_outcome(g, team_key)
            if o is not None:
                o["game_date"] = g.get("game_date", "")
                o["game_number"] = g.get("game_number", 1)
                outcomes.append(o)
        if not outcomes:
            continue

        # Most recent first; game 2 of a doubleheader is the later game.
        outcomes.sort(key=lambda o: (o["game_date"], o["game_number"]), reverse=True)
        latest = outcomes[0]
        latest_day = [o for o in outcomes if o["game_date"] == latest["game_date"]]
        is_doubleheader = len(latest_day) > 1

        if is_doubleheader:
            day_wins = sum(1 for o in latest_day if o["won"])
            if day_wins == len(latest_day):
                last_result = "doubleheader sweep (won both games)"
            elif day_wins == 0:
                last_result = "swept in doubleheader (lost both games)"
            else:
                last_result = "doubleheader split (won one, lost one)"
            # The day's mood rides on the pair; use the most lopsided game for
            # blowout/nail-biter checks so a 10-0 opener isn't muted by a close
            # nightcap (and vice versa on a swept day).
            margin = max(o["margin"] for o in latest_day)
            won = day_wins > len(latest_day) / 2
        else:
            last_result = "win" if latest["won"] else "loss"
            margin = latest["margin"]
            won = latest["won"]

        # Count streak game-by-game (each doubleheader game counts).
        streak_count = 0
        streak_type = "W" if outcomes[0]["won"] else "L"
        for o in outcomes:
            if (o["won"] and streak_type == "W") or (not o["won"] and streak_type == "L"):
                streak_count += 1
            else:
                break

        # Check if rival game
        rival_game = False
        rival_name = ""
        for r in rival_lookup.get(team_key, []):
            if r in latest["opponent"]:
                rival_game = True
                rival_name = r
                break

        # Determine emotional register
        sport = {"celtics": "NBA", "bruins": "NHL", "redsox": "MLB", "patriots": "NFL"}.get(team_key, "")
        blowout_thresholds = {"NBA": 15, "NHL": 3, "MLB": 5, "NFL": 14}
        nail_biter_thresholds = {"NBA": 3, "NHL": 1, "MLB": 1, "NFL": 3}
        is_blowout = margin >= blowout_thresholds.get(sport, 5)
        is_nail_biter = margin <= nail_biter_thresholds.get(sport, 1)

        register_parts = []
        if won:
            register_parts.append("euphoric" if is_blowout else ("agonized relief" if is_nail_biter else "satisfied"))
        else:
            register_parts.append("disgusted" if is_blowout else ("heartbroken" if is_nail_biter else "frustrated"))
        if streak_count >= 3:
            register_parts.append(f"{'momentum' if streak_type == 'W' else 'despair'} ({streak_type}{streak_count})")
        if rival_game:
            register_parts.append(f"rival game vs {rival_name}")

        entry = {
            "last_result": last_result,
            "margin": margin,
            "streak": f"{streak_type}{streak_count}",
            "rival_game": rival_game,
            "rival": rival_name,
            "emotional_register": ", ".join(register_parts),
        }
        if is_doubleheader:
            entry["doubleheader"] = True
            entry["doubleheader_result"] = [
                {"game_number": o["game_number"],
                 "result": "W" if o["won"] else "L",
                 "score": f"{o['our_score']}-{o['their_score']}"}
                for o in sorted(latest_day, key=lambda o: o["game_number"])
            ]
        context[team_key] = entry

    return context


# ---------------------------------------------------------------------------
# Injuries, starters and streaks (data/team_status.json)
# ---------------------------------------------------------------------------
# 2026-12-04: "Drake Maye is ready to step up" against the Bills, with Maye out
# with a fractured fibula and Tommy DeVito the starter, and "keep this winning
# streak alive" about a 6-5 team that had lost three of four before its last
# win. The rolling store holds one Patriots game a week, so compute_emotional_
# context() can only ever see a one-game "streak" for them, and nothing at all
# said who was hurt. fetch_team_status.py computes both from the full season;
# this turns that file into the block Dan and the judge read.

_NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def player_surname(name) -> str:
    """'Elias Lindholm' -> 'Lindholm'; 'Marvin Harrison Jr.' -> 'Harrison'; '' for one word."""
    parts = [p for p in str(name or "").split() if p.rstrip(".").lower() not in _NAME_SUFFIXES]
    return parts[-1] if len(parts) > 1 else ""


def shared_surnames(names) -> dict:
    """
    {surname: [full names]} for every last name two or more of these players
    share. The Bruins carry Elias Lindholm and Hampus Lindholm, and on
    2026-12-05 the brew said the team was "without ... Hampus Lindholm" when the
    one on injured reserve was Elias. A bare or half-remembered first name is
    how that happens, so these players are listed for Dan by full name.
    """
    groups: dict[str, list[str]] = {}
    for n in names or []:
        full = " ".join(str(n or "").split())
        last = player_surname(full)
        if not last:
            continue
        group = groups.setdefault(last.lower(), [])
        if full not in group:
            group.append(full)
    return {player_surname(g[0]): sorted(g) for g in groups.values() if len(g) >= 2}


def team_status_for_prompt(team_status, season_current=None, rosters=None) -> dict:
    """
    {team: {out, starter, streak, streak_note, last_5, last_game, shared_surnames}}
    for teams whose data actually came back. An offseason team gets nothing: an
    IL list in December and an October streak are not things Dan should be
    writing about, and the checks built on this block must not fire on them
    either. A team with no `out` key had no injury report fetched (unknown, NOT
    "nobody hurt"); `"out": []` means the report came back clean.

    `rosters` is the team -> [{"name": ...}] map from fetch_roster.py. With it,
    `shared_surnames` lists teammates (roster plus out list) who share a last
    name, so the writer is told to use their full names and the judge can tell
    which Lindholm is hurt.
    """
    teams = (team_status or {}).get("teams") if isinstance(team_status, dict) else None
    if not isinstance(teams, dict):
        return {}
    block = {}
    for key in TEAM_KEYS:
        t = teams.get(key)
        if not isinstance(t, dict):
            continue
        phase = ((season_current or {}).get(key) or {}).get("status") \
            if isinstance(season_current, dict) else None
        if phase == "offseason":
            continue
        # Phase unknown (season_current missing) and no game played: the
        # results feed is the next-best season signal. A December Red Sox
        # injured list is not news for tonight.
        if phase is None and not t.get("recent_results"):
            continue
        entry = {}
        if isinstance(t.get("injuries"), list):
            entry["out"] = [
                {k: i.get(k) for k in ("name", "position", "status", "detail") if i.get(k)}
                for i in t["injuries"] if isinstance(i, dict) and i.get("out")
            ]
        starter = t.get("starter")
        if isinstance(starter, dict) and starter.get("name"):
            entry["starter"] = dict(starter)
        streak = t.get("streak")
        if isinstance(streak, dict) and streak.get("code"):
            entry["streak"] = streak["code"]
            fact = official_streak_fact(streak["code"])
            if fact:
                entry["official_streak"] = fact
            entry["streak_note"] = streak.get("note", "")
            if streak.get("previous"):
                entry["previous_streak"] = streak["previous"]
            if t.get("last_5"):
                entry["last_5"] = t["last_5"]
            recent = t.get("recent_results") or []
            if recent and isinstance(recent[0], dict):
                r = recent[0]
                entry["last_game"] = (
                    f"{r.get('date')} {r.get('result')} {r.get('our_score')}-"
                    f"{r.get('their_score')} {'vs' if r.get('home') else 'at'} "
                    f"{r.get('opponent', '')}"
                ).strip()
        if entry and isinstance(rosters, dict):
            names = [p.get("name") for p in (rosters.get(key) or []) if isinstance(p, dict)]
            names += [p.get("name") for p in entry.get("out") or []]
            shared = shared_surnames(names)
            if shared:
                entry["shared_surnames"] = shared
        if entry:
            block[key] = entry
    return block


BOSTON_TEAM_DISPLAY_NAMES = {"celtics": "Celtics", "bruins": "Bruins",
                             "patriots": "Patriots", "redsox": "Red Sox"}
_STREAK_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
                 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen",
                 14: "fourteen", 15: "fifteen", 16: "sixteen", 17: "seventeen",
                 18: "eighteen", 19: "nineteen", 20: "twenty"}


def official_streak_fact(code) -> str | None:
    """
    'W9' -> 'nine straight wins (W9). A win in the next game would make it ten.'
    The standings' streak in words, so no number is left to derive. On
    2026-12-21 the brew, a trend card and a news take all said "ten" for the
    Celtics' official nine (the NBA Cup final is not in it).
    """
    m = re.fullmatch(r"([WLT])(\d+)", str(code or ""))
    if not m:
        return None
    kind, n = m.group(1), int(m.group(2))
    word = _STREAK_WORDS.get(n, str(n))
    nxt = _STREAK_WORDS.get(n + 1, str(n + 1))
    if n < 2:
        what = {"W": "won the last game", "L": "lost the last game", "T": "tied the last game"}[kind]
        return f"No streak: {what} only ({code})."
    noun = {"W": "wins", "L": "losses", "T": "ties"}[kind]
    out = f"{word.capitalize()} straight {noun} ({code})."
    if kind in ("W", "L"):
        out += f" A {'win' if kind == 'W' else 'loss'} in the next game would make it {nxt}."
    return out


def apply_team_status_streaks(emotional_context: dict, status_block: dict) -> dict:
    """
    Replace EMOTIONAL_CONTEXT's 7-day-window streak with the full-season one,
    so the two blocks Dan reads can never disagree. The register is rebuilt
    to match: momentum/despair only from three straight.
    """
    for key, blk in (status_block or {}).items():
        code = blk.get("streak") if isinstance(blk, dict) else None
        entry = (emotional_context or {}).get(key)
        if not code or not isinstance(entry, dict):
            continue
        entry["streak"] = code
        parts = [p for p in str(entry.get("emotional_register", "")).split(", ")
                 if p and not p.startswith(("momentum (", "despair ("))]
        kind, length = code[0], int(code[1:] or 0)
        if length >= 3 and kind in ("W", "L"):
            parts.insert(min(1, len(parts)),
                         f"{'momentum' if kind == 'W' else 'despair'} ({code})")
        entry["emotional_register"] = ", ".join(parts)
    return emotional_context


# Where each Boston team plays its home games. Used to turn the boxscores' bare
# `"home": true` boolean into something Dan can copy instead of infer. There is
# deliberately no entry for anybody else's park: a road game's venue is only
# named when UPCOMING_SCHEDULE supplies it, never guessed from the opponent.
# fetch_schedule.py writes these exact strings as home_team/away_team, so which
# side is Boston is a lookup rather than a guess.
BOSTON_FULL_NAMES = {
    "redsox":   "Boston Red Sox",
    "celtics":  "Boston Celtics",
    "bruins":   "Boston Bruins",
    "patriots": "New England Patriots",
}

HOME_VENUES = {
    "redsox":   "Fenway Park (Boston)",
    "celtics":  "TD Garden (Boston)",
    "bruins":   "TD Garden (Boston)",
    "patriots": "Gillette Stadium (Foxborough)",
}


def annotate_rolling_venues(rolling):
    """
    Turn each boxscore's `"home"` boolean into a plain-English `venue_note`.

    Every fetcher writes `"home": true/false` on its boxscore and NONE of them
    writes a venue. So "we were at Fenway" was a two-step inference — read the
    boolean, remember which park this team plays in — and "we were on the road"
    named no place at all.

    2026-09-26 is the bill: the brew opened "What a hell of a day at Fenway. We
    took both ends of the doubleheader from the Cubs" and closed, three
    paragraphs later, with "We close out the series against the Cubs on Sunday in
    Florida... Let us hope the flight down to St. Petersburg is smooth." Both
    about the same home series. The Rays series that really was in St. Petersburg
    had ended a week earlier and was still sitting in the rolling window.

    A home game gets its actual park. A road game says "on the road at <opponent>"
    and NOTHING about the venue, because the boxscore does not carry one and the
    opponent's park is not ours to invent — that is the mistake this exists to
    stop, not a gap to paper over.
    """
    if not isinstance(rolling, dict):
        return rolling

    def _note(team_key, box):
        if "home" not in box:
            return None
        opponent = str(box.get("opponent") or "").strip()
        if box.get("neutral_site"):
            # ESPN still names a nominal home team for a neutral site: the
            # 2026-12-11 NBA Cup final in Indianapolis came back "home": true.
            site = str(box.get("site") or "").strip()
            label = f"{box['label']}, " if box.get("label") else ""
            return (f"{label}NEUTRAL-SITE game{f' in {site}' if site else ''}"
                    f"{f' vs the {opponent}' if opponent else ''} — neither home nor away")
        if box.get("home"):
            venue = HOME_VENUES.get(team_key)
            where = f"HOME game at {venue}" if venue else "HOME game"
            return f"{where}{f' vs the {opponent}' if opponent else ''}"
        at_whom = f" at the {opponent}" if opponent else ""
        return (f"ROAD game{at_whom} — the data does not name the venue, "
                f"so do not name one")

    days = rolling.get("days")
    if not isinstance(days, list):
        return rolling
    out = dict(rolling)
    new_days = []
    for day_entry in days:
        if not isinstance(day_entry, dict):
            new_days.append(day_entry)
            continue
        day_out = dict(day_entry)
        for team_key in TEAM_KEYS:
            team_data = day_out.get(team_key)
            if not isinstance(team_data, dict):
                continue
            box = team_data.get("boxscore")
            if not isinstance(box, dict) or "venue_note" in box:
                continue
            note = _note(team_key, box)
            if note:
                team_out = dict(team_data)
                team_out["boxscore"] = {**box, "venue_note": note}
                day_out[team_key] = team_out
        new_days.append(day_out)
    out["days"] = new_days
    return out


def annotate_rolling_weekdays(rolling, today_iso: str | None = None):
    """
    Add a "game_day_of_week" beside every "game_date" in the rolling store, and,
    when `today_iso` is given, the `day_word` a reader would use for it today.

    The Off Days rule already tells Dan to NAME THE DAY FROM THE DATA AND NEVER
    FROM HIS OWN ARITHMETIC — and then points him at UPCOMING_SCHEDULE's
    `day_of_week`, which only exists for games that have not happened yet. For a
    game already played there was no field to copy, so the prompt silently
    required the exact calendar arithmetic it forbids one paragraph earlier.

    2026-09-28 is the bill for that: both Sunday games (Cubs at Fenway, Patriots
    in Jacksonville) were written up as "Saturday was a tough day for Boston
    sports fans". The box scores said 2026-09-27 and nothing said Sunday.

    fetch_schedule.py fixed this on the schedule side by spelling the weekday out
    (run #613, the "back to the Fens on Thursday night" miss). This is the same
    fix on the results side, applied at prompt-assembly time rather than in the
    store so it covers the six days already sitting in rolling_7day.json.

    Returns a deep-ish copy; the caller's dict is never mutated. An unparseable
    date is left exactly as it is — a date we cannot read is not a weekday we
    can assert.
    """
    if not isinstance(rolling, dict):
        return rolling

    def _weekday(iso):
        try:
            return date.fromisoformat(str(iso)[:10]).strftime("%A")
        except (ValueError, TypeError):
            return None

    def _walk(node):
        if isinstance(node, list):
            return [_walk(item) for item in node]
        if not isinstance(node, dict):
            return node
        out = {k: _walk(v) for k, v in node.items()}
        if "game_date" in out and "game_day_of_week" not in out:
            day_name = _weekday(out["game_date"])
            if day_name:
                out["game_day_of_week"] = day_name
        if today_iso and out.get("game_date") and "day_word" not in out:
            word = day_word(out["game_date"], today_iso)
            if word:
                out["day_word"] = word
        return out

    return _walk(rolling)


def compute_games_today(schedule, today_iso: str | None = None) -> list[dict]:
    """
    The games UPCOMING_SCHEDULE lists for TODAY, one entry per Boston team.

    UPCOMING_SCHEDULE already carries them, but it carries the next several days
    too, and "which of these is today" is a lookup the model has to perform
    inside a ~30KB payload before it can even decide who leads the brew. On
    2026-09-20 it did not: Steelers-Patriots kicked off at 1:00 and the brew was
    three Red Sox paragraphs that never mentioned football. The data was there.
    The prominence was not.

    Returns [{team, sport, matchup, time_et, day_of_week, date}], schedule order.
    """
    if today_iso is None:
        today_iso = as_of_iso()

    if isinstance(schedule, list):
        games = schedule
    elif isinstance(schedule, dict):
        games = schedule.get("games", []) or []
    else:
        return []

    today_games = []
    for game in games:
        if not isinstance(game, dict):
            continue
        if not str(game.get("date", "")).startswith(today_iso):
            continue
        home = game.get("home_team", "")
        away = game.get("away_team", "")
        matchup = f"{away} at {home}" if away and home else (home or away)
        team_key = game.get("team", "")
        boston = BOSTON_FULL_NAMES.get(team_key)
        is_home = bool(boston) and str(home).strip() == boston
        today_games.append({
            "team":        team_key,
            "sport":       game.get("sport", ""),
            "matchup":     matchup,
            "time_et":     game.get("time_et", "TBD"),
            "day_of_week": game.get("day_of_week", ""),
            "date":        str(game.get("date", ""))[:10],
            "day_word":    day_word(game.get("date"), today_iso, game.get("time_et")) or "today",
            # Spelled out for the same reason day_of_week is: home_team/away_team
            # are both here and which one is us is an inference. On 2026-09-26 a
            # home series against the Cubs was written up as a trip to Florida.
            "home_or_away": "home" if is_home else "away",
            "venue":        game.get("venue", "") or "not in the data",
        })
        _add_game_context(today_games[-1], game)
    return today_games


GAME_FLOW_TEAMS = ("bruins", "patriots")


def compute_game_flows(rolling, today_iso: str | None = None) -> list[dict]:
    """
    Every played game in the rolling window that carries a `game_flow`, newest
    first, hoisted into one block with the team, date, weekday and opponent.

    The flow itself is built by fetch_nhl.py / fetch_nfl.py (see game_flow.py).
    It already sits inside ROLLING_7DAY, beside `period_scores`, which are
    per-period goal COUNTS that read like a running score. On 2026-12-02 the
    model summed them wrong and wrote "clawed our way back to a tie" about a
    game that was never tied in the third. Pulling the flow out under its own
    heading is the same move as GAMES_TODAY: the fact was present, the
    prominence was not.
    """
    if today_iso is None:
        today_iso = as_of_iso()
    flows = []
    for team_key in GAME_FLOW_TEAMS:
        for game in _extract_team_games(rolling, team_key):
            flow = game.get("game_flow")
            gdate = str(game.get("game_date", ""))[:10]
            if not isinstance(flow, dict) or not game.get("played") or gdate >= today_iso:
                continue
            entry = {"team": team_key, "game_date": gdate,
                     "opponent": game.get("opponent", "")}
            try:
                entry["game_day_of_week"] = date.fromisoformat(gdate).strftime("%A")
            except ValueError:
                pass
            entry["game_flow"] = flow
            flows.append(entry)
    flows.sort(key=lambda e: e["game_date"], reverse=True)
    return flows


def compute_game_days(rolling, schedule, today_iso: str) -> list[str]:
    """
    One line per Boston game in the window with its day word already worked out:
    "Boston Bruins at New York Islanders: tonight, 7:00 PM ET (Tuesday, 2026-12-22)".

    2026-12-22: that game was in UPCOMING_SCHEDULE and in GAMES_TODAY, and the
    brew still said "tomorrow". Every date was right; the word was the model's own.
    """
    lines = []
    for game in schedule_for_prompt(schedule, today_iso)["games"]:
        if not game.get("day_word"):
            continue
        start = game.get("time_et") or "TBD"
        lines.append(f"{game['matchup']}: {game['day_word']}, "
                     f"{start if start != 'TBD' else 'time not announced'} "
                     f"({game.get('day_of_week') or 'day unknown'}, {game['date']})")
    played = []
    for team_key in TEAM_KEYS:
        for game in _extract_team_games(rolling, team_key):
            gdate = str(game.get("game_date", ""))[:10]
            word = day_word(gdate, today_iso)
            if not game.get("played") or not word or gdate >= today_iso:
                continue
            opponent = (game.get("opponent") or _opponent_of({"team": team_key, **game})
                        or "opponent not in the data")
            line = (f"{BOSTON_TEAM_DISPLAY_NAMES.get(team_key, team_key)} vs {opponent}: {word} "
                    f"({date.fromisoformat(gdate).strftime('%A')}, {gdate}, already played)")
            if (gdate, line) not in played:
                played.append((gdate, line))
    return lines + [line for _, line in sorted(played, key=lambda p: p[0], reverse=True)]


def compute_stat_windows(rolling, today_iso: str) -> dict:
    """
    The real dates behind each team's stats, in Boston calendar days:
    {"celtics": {"label": "last 3 games (Dec 26-30)", "start": ..., "end": ...,
                 "this_month": False, "this_week": False,
                 "players": {"Jayson Tatum": {"label": "2 of the last 3 games (Dec 26-28)", ...}}}}

    `players` lists only those whose numbers come from fewer games than the team's.
    `this_month` / `this_week` say whether the whole window is inside the calendar
    month or week of `today_iso`. A team with no played game has no entry.

    The rolling store holds seven days, so no window is ever a full month. Labels
    name the games there are and never a month the data does not cover.
    """
    try:
        today = date.fromisoformat(today_iso)
    except (TypeError, ValueError):
        return {}

    def window(days: list, label: str) -> dict:
        first, last = min(days), max(days)
        return {"label": f"{label} ({date_span(first, last)})",
                "start": first.isoformat(), "end": last.isoformat(),
                "this_month": in_current_period(first, last, today, "month"),
                "this_week": in_current_period(first, last, today, "week")}

    windows = {}
    for team_key in TEAM_KEYS:
        team_days, player_days, names = [], {}, {}
        for game in _extract_team_games(rolling, team_key):
            try:
                day = date.fromisoformat(str(game.get("game_date", ""))[:10])
            except ValueError:
                continue
            if not game.get("played") or day >= today:
                continue
            team_days.append(day)
            for key, name in _boxscore_players(game).items():
                names[key] = name
                player_days.setdefault(key, []).append(day)
        if not team_days:
            continue
        total = len(team_days)
        last_n = "last game" if total == 1 else f"last {total} games"
        entry = window(team_days, last_n)
        entry["players"] = {
            names[key]: window(days, f"{len(days)} of the {last_n}")
            for key, days in sorted(player_days.items()) if len(days) < total}
        windows[team_key] = entry
    return windows


def stat_window_for(windows: dict, team_key: str | None, player) -> dict | None:
    """The window behind a trend card: the player's own if he has one, else his team's."""
    entry = (windows or {}).get(team_key)
    if not entry:
        return None
    wanted = _norm_name(player)
    return next((w for name, w in entry["players"].items() if _norm_name(name) == wanted), entry)


def stat_window_lines(windows: dict) -> list[str]:
    """compute_stat_windows() as prompt lines, with a yes or no for each period word."""
    def line(name, w):
        month, week = ("yes" if w[k] else "NO" for k in ("this_month", "this_week"))
        return f"{name}: {w['label']}; \"this month\" {month}, \"this week\" {week}"
    lines = []
    for team_key, entry in windows.items():
        lines.append("- " + line(BOSTON_TEAM_DISPLAY_NAMES.get(team_key, team_key), entry))
        lines += ["  - " + line(name, w) for name, w in entry["players"].items()]
    return lines


def compute_decisive_plays(rolling, today_iso: str | None = None) -> list[str]:
    """
    The scores that may be called game-winning, go-ahead, late or final-drive, in
    plain lines, from each game_flow's `decisive_plays`. A flow built before that
    key existed is left out: it is unknown, not "nothing was decisive".
    """
    lines = []
    for entry in compute_game_flows(rolling, today_iso):
        plays = entry["game_flow"].get("decisive_plays")
        if not isinstance(plays, dict):
            continue
        name = BOSTON_TEAM_DISPLAY_NAMES.get(entry["team"], entry["team"])
        lines.append(f"{name} vs {entry['opponent']} ({entry.get('game_day_of_week', '')}, "
                     f"{entry['game_date']}):")
        lines.append(f"  Game-winning score: {plays.get('game_winning') or 'NONE. Nobody had one.'}")
        for key, label in (("go_ahead", "Go-ahead scores"), ("late", "Late scores"),
                           ("final_drive", "Scores on a team's final drive")):
            lines.append(f"  {label}: {'; '.join(plays.get(key) or []) or 'NONE.'}")
    return lines


def _add_game_context(entry: dict, game: dict) -> dict:
    """
    Copy a schedule game's neutral site, city, Cup label and record flag onto a
    prompt entry. A neutral-site game is neither home nor away, so its
    `home_or_away` says so and its matchup drops the "at": on 2026-12-10 the
    NBA Cup final in Indianapolis reached the writer as "San Antonio Spurs at
    Boston Celtics", home.
    """
    if game.get("neutral_site"):
        entry["home_or_away"] = "neutral site"
        entry["neutral_site"] = True
        boston = BOSTON_FULL_NAMES.get(game.get("team", ""), "")
        opponent = _opponent_of(game)
        if boston and opponent:
            entry["matchup"] = f"{boston} vs {opponent}"
        if game.get("site"):
            entry["site"] = game["site"]
    if game.get("label"):
        entry["label"] = game["label"]
    if game.get("counts_toward_record") is False:
        entry["counts_toward_record"] = False
    return entry


SPECIAL_GAMES_DAYS = 3


def compute_special_games(schedule, today_iso: str | None = None,
                          days: int = SPECIAL_GAMES_DAYS) -> list[dict]:
    """
    Boston games from today through `days` days ahead that are bigger than a
    regular-season game: an NBA Cup knockout round or final, a playoff game, a
    neutral-site game. Each is the schedule_for_prompt() entry plus `why`.

    2026-12-10: the brew previewed the Patriots and the Bruins and never said
    the Celtics were playing for the NBA Cup the next night. The final sat in
    UPCOMING_SCHEDULE as one more line, "San Antonio Spurs at Boston Celtics".
    """
    if today_iso is None:
        today_iso = as_of_iso()
    try:
        first = date.fromisoformat(today_iso)
    except ValueError:
        return []
    last = (first + timedelta(days=days)).isoformat()
    raw = schedule.get("games", []) if isinstance(schedule, dict) else (schedule or [])
    games = [g for g in raw if isinstance(g, dict)] if isinstance(raw, list) else []
    special = []
    for game, entry in zip(games, schedule_for_prompt(games, today_iso)["games"]):
        why = special_reason(game)
        if not why or not (today_iso <= entry.get("date", "") <= last):
            continue
        special.append({**entry, "why": why})
    return special


def schedule_for_prompt(schedule, today_iso: str | None = None) -> dict:
    """
    The copy of upcoming_schedule.json that a MODEL reads: Boston-time fields only.

    fetch_schedule.py writes `datetime_utc` beside `date` so the file can sort
    by start time. For any evening game the two name different days: an
    8:00 PM ET puck drop on Tuesday 2026-12-01 is 01:00 UTC on Wednesday the
    2nd. On 2026-12-01 the judge read the UTC one, flagged a correct "the
    Bruins play the Avalanche tonight" under rule 15 as a game "listed for
    Tuesday, 2026-12-02", and the retry that cleared it published "later this
    week" on Bergeron's jersey night. A timestamp the model must not read has
    no business in front of it, so it is dropped here rather than warned about.

    Every game keeps `date` (the ET calendar date; a timestamp is converted with
    pipeline_dates.et_date_iso(), never sliced), `day_of_week`,
    `time_et`, `team`, `sport`, `matchup`, `home_or_away`, `venue` and
    `season_type`, plus the doubleheader marker when there is one and `day_word`
    ("tonight", "tomorrow", "Friday"), worked out against `today_iso`. The
    deterministic checks keep reading the full file; this view is only for
    prompts. Accepts the dict or a bare games list, like _schedule_games().
    """
    if today_iso is None:
        today_iso = as_of_iso()
    if isinstance(schedule, list):
        games, header = schedule, {}
    elif isinstance(schedule, dict):
        games, header = schedule.get("games", []) or [], schedule
    else:
        return {"games": []}

    view: dict = {}
    for key in ("from_date", "to_date"):
        if header.get(key):
            view[key] = header[key]
    out = []
    for game in games:
        if not isinstance(game, dict):
            continue
        home = game.get("home_team", "")
        away = game.get("away_team", "")
        team_key = game.get("team", "")
        boston = BOSTON_FULL_NAMES.get(team_key)
        entry = {
            "date":        (et_date_iso(game.get("date"))
                            or et_date_iso(game.get("datetime_utc")) or ""),
            "day_of_week": game.get("day_of_week", ""),
            "time_et":     game.get("time_et", "TBD"),
            "team":        team_key,
            "sport":       game.get("sport", ""),
            "matchup":     f"{away} at {home}" if away and home else (home or away),
        }
        word = day_word(entry["date"], today_iso, entry["time_et"])
        if word:
            entry["day_word"] = word
        if boston and (home or away):
            entry["home_or_away"] = "home" if str(home).strip() == boston else "away"
        if game.get("venue"):
            entry["venue"] = game["venue"]
        _add_game_context(entry, game)
        if game.get("season_type"):
            entry["season_type"] = game["season_type"]
        notes = game.get("notes") if isinstance(game.get("notes"), dict) else {}
        if notes.get("doubleheader"):
            entry["doubleheader"] = True
            entry["game_number"] = notes.get("game_number", 1)
        out.append(entry)
    view["games"] = out
    return view


def compute_coverage_allocation(
    season_overrides: dict | None,
    season_current: dict | None,
    rolling: dict | None,
    games_today: list[dict] | None = None,
) -> dict:
    """
    Classify each Boston team as PRIMARY, SECONDARY, or MINIMAL based on
    season status, recent game activity, and news relevance.

    A team playing TODAY is PRIMARY, whatever the rest of its signals say. An
    NFL team plays once a week and will have nothing in rolling_7day on six of
    those seven days, so "played recently" is the wrong question to ask about
    the Patriots on a Sunday — the question is whether there is a game, and on
    game day there is.

    Elimination still wins: a team that has been eliminated is MINIMAL even on a
    day it plays, because SEASON_OVERRIDES is authoritative by design.

    Returns {"primary": [...], "secondary": [...], "minimal": [...],
             "playing_today": [...]}.
    """
    primary = []
    secondary = []
    minimal = []

    eliminations = (season_overrides or {}).get("eliminations", {})
    # dict.fromkeys, not a set: a doubleheader puts a team in GAMES_TODAY twice
    # and it is still one team to cover, in schedule order.
    playing_today = list(dict.fromkeys(
        g.get("team") for g in (games_today or []) if g.get("team")))

    for team_key in TEAM_KEYS:
        is_eliminated = team_key in eliminations

        # Check if team played recently (within rolling_7day)
        games = _extract_team_games(rolling, team_key)
        played_recently = len(games) > 0

        # Check season_current status
        status = "offseason"
        if season_current and isinstance(season_current, dict):
            team_season = season_current.get(team_key)
            if team_season and isinstance(team_season, dict):
                status = team_season.get("status", "offseason")

        if is_eliminated:
            minimal.append(team_key)
        elif team_key in playing_today:
            primary.append(team_key)
        elif status == "offseason" and not played_recently:
            secondary.append(team_key)
        else:
            primary.append(team_key)

    return {
        "primary": primary,
        "secondary": secondary,
        "minimal": minimal,
        # Only the teams that are actually Dan's to cover today. An eliminated
        # team playing out the string does not get promoted by its own schedule.
        "playing_today": [t for t in playing_today
                          if t in primary and t not in eliminations],
    }


def detect_slow_day(rolling: dict | None, news: dict | list | None, schedule: dict | list | None, today_iso: str | None = None) -> bool:
    """
    Detect a slow news day: no Boston team played YESTERDAY AND fewer than 2
    relevant news headlines AND no games today.

    Uses _extract_team_games() to correctly navigate the rolling_7day structure.
    """
    if today_iso is None:
        today_iso = as_of_iso()
    yesterday = (date.fromisoformat(today_iso) - timedelta(days=1)).isoformat()

    # Check if any team played yesterday
    for team_key in TEAM_KEYS:
        games = _extract_team_games(rolling, team_key)
        for g in games:
            if g.get("game_date", "").startswith(yesterday) and g.get("played"):
                return False

    # Check news count
    news_items = []
    if isinstance(news, list):
        news_items = news
    elif isinstance(news, dict):
        news_items = news.get("stories", []) or news.get("headlines", []) or []
    if len(news_items) >= 2:
        return False

    # Check if any games today
    games_today = []
    if isinstance(schedule, list):
        games_today = schedule
    elif isinstance(schedule, dict):
        games_today = schedule.get("games", []) or []
    today_games = [g for g in games_today if g.get("date", "").startswith(today_iso)]
    if today_games:
        return False

    return True


def _build_overrides_block(season_overrides: dict, today_iso: str | None = None) -> str:
    """
    Render season_overrides.json into plain-prose override text for the prompt.

    Converts each elimination entry into direct, imperative language that
    counteracts the playoff framing Dan might infer from news stories.
    Returns empty string if no eliminations are active.

    Entries may carry an "expires" ISO date. Past-expiry entries are skipped
    with a loud warning — this file is hand-maintained, and an elimination
    notice left over from LAST season becomes actively wrong the moment the
    new season starts (the trap: nobody remembers to clear it in October).
    """
    eliminations = season_overrides.get("eliminations") or {}
    if not eliminations:
        return ""
    if today_iso is None:
        today_iso = as_of_iso()

    lines = []
    for team_key, info in eliminations.items():
        expires = info.get("expires")
        if expires and expires < today_iso:
            print(f"  warn: season_overrides entry '{team_key}' expired {expires} — skipping "
                  f"(clear it from data/season_overrides.json)", file=sys.stderr)
            continue
        team_label = f"{team_key.upper()} ({info.get('sport', '')})"
        elim_from = info.get("eliminated_from", "playoffs")
        elim_date = info.get("eliminated_date", "recently")
        elim_by = info.get("eliminated_by", "")
        series = info.get("series_result", "")
        note = info.get("season_over_note", "")

        line = (
            f"{team_label}: ELIMINATED from {elim_from} on {elim_date}."
        )
        if elim_by:
            line += f" Lost to {elim_by}"
            if series:
                line += f" ({series})"
            line += "."
        lines.append(line)
        if note:
            lines.append(note)
        lines.append("")  # blank line between teams

    return "\n".join(lines).strip()


def build_user_message(rolling, schedule, news, season_memory, draft_picks=None, historical_facts=None, recent_output=None, callers=None, grudges=None, roster=None, season_overrides=None, today_iso: str | None = None, emotional_context=None, coverage_allocation=None, slow_day=False, stories=None, story_seeds=None, games_today=None, holiday=None, team_status=None, special_games=None) -> str:
    if today_iso is None:
        today_iso = as_of_iso()

    # The weekday is spelled out for the same reason UPCOMING_SCHEDULE carries
    # day_of_week: "Thursday night" written on a Thursday is a today-claim, and
    # the model should never have to work out which day an ISO date falls on.
    try:
        today_date_obj = date.fromisoformat(today_iso)
        today_name = today_date_obj.strftime("%A")
        today_label = f"{today_iso} ({today_name})"
    except ValueError:
        today_date_obj = None
        today_label = today_iso
    message = (
        f"TODAY: {today_label}\n"
    )
    # Yesterday is the coverage window's anchor — the game Dan is here to write
    # up — so its weekday is spelled out rather than left to be counted back to.
    # On 2026-09-28 both Sunday games were recapped as "Saturday was a tough
    # day": the box scores said 2026-09-27 and no line said which day that was.
    if today_date_obj is not None:
        yesterday = today_date_obj - timedelta(days=1)
        message += (
            f"YESTERDAY: {yesterday.isoformat()} ({yesterday.strftime('%A')}) "
            f"— the day whose games you are writing up. When you name the day a "
            f"result happened, this is the day and this is its name.\n"
        )
    message += "\n"
    game_days = compute_game_days(rolling, schedule, today_iso)
    if game_days:
        message += (
            "GAME_DAYS (the day word for every game, already worked out from TODAY. When you "
            "say WHEN a game is or was, use the word on its line and no other: 'tonight', "
            "'today', 'tomorrow', 'last night', 'yesterday' and weekday names are facts, not "
            "style. A 'today' game that starts in the afternoon can be 'this afternoon'. For a "
            "game marked 'last night or yesterday', either word is right):\n- "
            + "\n- ".join(game_days) + "\n\n"
        )
    # Holidays are computed, never left for the model to notice. On Thanksgiving
    # 2026 TODAY said "2026-11-26 (Thursday)" and nothing else, and Dan wrote a
    # straight Bruins recap. See scripts/us_holidays.py and Holiday Mode in the
    # system prompt for what each tone allows.
    if holiday:
        message += (
            "HOLIDAY (computed from the calendar — see Holiday Mode in the system "
            "prompt; `tone` decides how much room the holiday gets):\n"
            f"{json.dumps(holiday, indent=2)}\n\n"
        )
    if slow_day:
        message += (
            "SLOW_DAY_MODE: TRUE\n"
            "No Boston team played yesterday and there is minimal news. This is a slow news day.\n"
            "Instead of stretching thin material, tell a SHORT FICTIONAL STORY woven around REAL stats.\n"
            "See the Slow Day Storytelling section in the system prompt for rules.\n\n"
        )
    message += (
        "Here is the structured data for the last 7 days of Boston sports.\n"
        "Use ONLY the numbers and facts in this data — never invent stats.\n"
        "Every game carries `game_date` AND `game_day_of_week`. If you name the "
        "day a result happened, copy that field. Never count back from a date.\n\n"
        "ROLLING_7DAY:\n"
        f"{json.dumps(rolling, indent=2)}\n\n"
    )
    stat_windows = compute_stat_windows(rolling, today_iso)
    if stat_windows:
        message += (
            "STAT_WINDOWS (the real dates behind every stat in ROLLING_7DAY. In trend_watch, "
            "name the period a trend covers with its label here, in words: 'over the last "
            "three games', 'in the last three games of December'. A player listed under his "
            "team has numbers from fewer games: use his own line. Write 'this month', 'all "
            "month', 'this week' or 'all week' about a trend ONLY where the line says yes. "
            "You have no stats older than these dates, so never claim a longer stretch):\n"
            + "\n".join(stat_window_lines(stat_windows)) + "\n\n"
        )
    game_flows = compute_game_flows(rolling, today_iso)
    if game_flows:
        message += (
            "GAME_FLOW (worked out from every score in the game — the ONLY source "
            "for comebacks, ties, leads, 'pulled away', 'never trailed' and similar. "
            "Describe how a game unfolded ONLY as its `summary` states it. "
            "`scoring_sequence` lists every goal or score in order; `scoring_runs` "
            "and `longest_unanswered_run` are the only runs that happened. Never "
            "state a run of goals or points ('three unanswered goals', '21 straight "
            "points', 'four in a row') unless that exact number is in scoring_runs "
            "for that side, and never work one out yourself. "
            "`period_scores` / `quarter_scores` in ROLLING_7DAY are goals or points "
            "scored IN each period, not the score; never add them up yourself. A team "
            "with no entry here (the Celtics always) has no flow data: say who won "
            "and by how much, and make no tie, lead, comeback or scoring-run claim):\n"
            f"{json.dumps(game_flows, indent=2)}\n\n"
        )
    decisive = compute_decisive_plays(rolling, today_iso)
    if decisive:
        message += (
            "DECISIVE_PLAYS (who scored when it counted, from the play-by-play. These lines are "
            "the ONLY license for 'game-winning', 'the winner', 'go-ahead', 'late touchdown', "
            "'final drive', 'last-second', 'at the end', 'when it mattered' and 'clutch'. Give "
            "each one to the player named on that line. A touchdown in a player's box score "
            "line says nothing about WHEN he scored: look him up in `scoring_sequence`. A game "
            "with no lines here gets none of these words):\n"
            + "\n".join(decisive) + "\n\n"
        )
    if emotional_context:
        message += (
            "EMOTIONAL_CONTEXT (pre-computed mood signals — use these to calibrate "
            "emotional intensity per team; see Emotional Range in the system prompt):\n"
            f"{json.dumps(emotional_context, indent=2)}\n\n"
        )
    if team_status:
        streak_lines = [f"- {BOSTON_TEAM_DISPLAY_NAMES.get(k, k)}: {v['official_streak']}"
                        for k, v in team_status.items()
                        if isinstance(v, dict) and v.get("official_streak")]
        if streak_lines:
            message += (
                "OFFICIAL_STREAKS (the standings' streaks: regular-season games only, so "
                "never the NBA Cup final or a preseason game. Every 'N straight', 'N in a "
                "row', 'N-game streak', 'N-game heater' you write, in the rant, a trend "
                "card or a news take, uses THESE numbers, never one from a headline):\n"
                + "\n".join(streak_lines) + "\n\n"
            )
        message += (
            "TEAM_STATUS (computed from each team's injury report and its full "
            "season of results — authoritative; see Injuries, Starters And Streaks "
            "in the system prompt):\n"
            "- `out`: these players WILL NOT PLAY, each listed by full name. Never "
            "describe any of them as playing, starting, stepping up, suiting up, "
            "leading the team or being ready for the next game. You may say they "
            "are out, hurt, or when they are expected back. The reverse holds too: "
            "a player who is NOT on a team's `out` list is not out. Never write that "
            "the team is without him, missing him, or that he is sidelined.\n"
            "- `shared_surnames`: teammates who share a last name. Always write "
            "these players' first AND last names, and copy the first name from "
            "`out` before saying which one is hurt (2026-12-05: the injured Bruin "
            "was Elias Lindholm, and the brew said Hampus Lindholm was out).\n"
            "- `starter`: who started the most recent game at QB (Patriots) or in "
            "goal (Bruins). Name THIS player as the starter. If `now_out` is true, "
            "he is on the out list and you do not know who starts next.\n"
            "- `streak`: the ONLY source for any streak claim. W1 or L1 is a single "
            "result and is NOT a streak: never write \"winning streak\", \"losing "
            "streak\", \"skid\", \"keep the streak alive\" or \"N in a row\" for "
            "it. A number on a streak must equal the number in this code; about the "
            "next game, use the next number and no other. A headline in LATEST_NEWS "
            "that counts differently (\"10th straight\") is not the streak: this "
            "applies to your news_digest takes too. A team with no `streak` here "
            "gets no streak claim at all. Read `streak_note`.\n"
            f"{json.dumps(team_status, indent=2)}\n\n"
        )
    # Boston-time fields only: see schedule_for_prompt() for the UTC timestamp
    # that turned an 8 PM Tuesday game into a Wednesday one on 2026-12-01.
    message += (
        "UPCOMING_SCHEDULE (every `date` is the Boston calendar date):\n"
        f"{json.dumps(schedule_for_prompt(schedule, today_iso), indent=2)}\n\n"
    )
    # Hoisted out of UPCOMING_SCHEDULE rather than left for the model to find.
    # See compute_games_today() for the Patriots game that got buried there.
    if games_today:
        message += (
            "GAMES_TODAY (Boston teams playing TODAY — every one of these MUST get "
            "real estate in morning_brew, as a LOOK FORWARD with NO result. The game "
            "has not been played when this posts. `home_or_away` and `venue` say "
            "WHERE: copy them, never infer the city from the matchup):\n"
            f"{json.dumps(games_today, indent=2)}\n\n"
        )
    else:
        message += (
            "GAMES_TODAY: none. No Boston team plays today — do not write "
            "\"tonight\", \"today\", or \"first pitch\" about any of them.\n\n"
        )
    if special_games:
        message += (
            "SPECIAL_GAMES (Boston games from today through the next three days that "
            "are bigger than a regular-season game; `why` says what each one is):\n"
            "- If one is coming up, morning_brew MUST mention it by what it is (\"the "
            "NBA Cup final\", \"Game 3\"), with its day and its opponent, even when it "
            "is not today. It is the biggest game on the board: do not bury it.\n"
            "- `home_or_away: \"neutral site\"` means NEITHER team is home. Name the "
            "`site` city; never say \"at the Garden\", \"at home\", \"on the road\" "
            "or \"in San Antonio\" for it.\n"
            "- `counts_toward_record: false` (the NBA Cup final) means the game is not "
            "in the regular-season standings: never add it to the record.\n"
            f"{json.dumps(special_games, indent=2)}\n\n"
        )
    message += (
        "LATEST_NEWS:\n"
        f"{json.dumps(news, indent=2)}\n\n"
    )
    if recent_output:
        message += (
            "RECENT_DAN_OUTPUT (last few days of YOUR OWN writing — DO NOT REPEAT phrasing or "
            "re-introduce stories you already covered. See the Continuity rule in the system "
            "prompt for what counts as acceptable callbacks vs. forbidden self-repetition):\n"
            f"{json.dumps(recent_output, indent=2)}\n\n"
        )

    # Freshness-aware DRAFT_PICKS injection, computed PER DRAFT from each draft's
    # own last_active_date. One sport's live draft must never revive another
    # sport's stale completed draft (the global-date bug that made Dan recap the
    # months-old NFL draft on NBA draft day). See compute_draft_freshness() and
    # the Major Milestones section of boston_dan_system.txt for the per-state rules.
    today_date = date.fromisoformat(today_iso)
    included_drafts = []
    for draft in (draft_picks or {}).get("active_drafts", []):
        if not isinstance(draft, dict):
            continue
        freshness, days_since = compute_draft_freshness(
            draft.get("last_active_date"), today_date
        )
        if freshness in ("active", "fresh"):
            entry = dict(draft)
            entry["freshness"] = freshness
            entry["days_since_active"] = days_since
            included_drafts.append(entry)
        elif freshness == "aging":
            # Keep this draft's player names available for the safety judge's
            # source-data check, but tell Dan explicitly NOT to recap it.
            entry = dict(draft)
            entry["freshness"] = "aging"
            entry["days_since_active"] = days_since
            entry["_note"] = (
                "Draft is OVER and the news cycle has moved on. Do NOT "
                "proactively recap these picks. Reference a specific draftee "
                "only if LATEST_NEWS surfaces them by name."
            )
            included_drafts.append(entry)
        # freshness in ("stale", None): omit THIS draft entirely.

    if included_drafts:
        block = {
            "generated_at": (draft_picks or {}).get("generated_at"),
            "detail_pick_count": DRAFT_DETAIL_PICKS,
            "active_drafts": included_drafts,
        }
        message += (
            "DRAFT_PICKS:\n"
            f"{json.dumps(block, indent=2)}\n\n"
        )
    # No non-stale drafts: omit DRAFT_PICKS entirely.
    if season_overrides:
        overrides_text = _build_overrides_block(season_overrides, today_iso=today_iso)
        if overrides_text:
            message += (
                "SEASON_OVERRIDES (authoritative — takes precedence over any playoff "
                "framing you might infer from news stories or LATEST_NEWS):\n"
                f"{overrides_text}\n\n"
            )
    if coverage_allocation:
        primary = ", ".join(coverage_allocation.get("primary", [])) or "none"
        secondary = ", ".join(coverage_allocation.get("secondary", [])) or "none"
        minimal = ", ".join(coverage_allocation.get("minimal", [])) or "none"
        playing = ", ".join(coverage_allocation.get("playing_today", [])) or "none"
        message += (
            "COVERAGE_ALLOCATION (follow these priorities for morning_brew airtime):\n"
            f"- PRIMARY (bulk of morning_brew): {primary}\n"
            f"- SECONDARY (1-2 sentences if news warrants): {secondary}\n"
            f"- MINIMAL (skip unless breaking news in LATEST_NEWS): {minimal}\n"
            f"- PLAYING TODAY (each one needs its own beat in morning_brew — a "
            f"forward look, never a result): {playing}\n\n"
        )
    message += (
        "SEASON_MEMORY:\n"
        f"{json.dumps(season_memory, indent=2)}\n\n"
    )
    if historical_facts:
        message += (
            "HISTORICAL_FACTS:\n"
            f"{json.dumps(historical_facts, indent=2)}\n\n"
        )
    if grudges:
        message += (
            "GRUDGE_BOOK:\n"
            f"{json.dumps(grudges, indent=2)}\n\n"
        )
    if callers:
        message += (
            "CALLER_FLAVOR (today's archetypes — use AT MOST one phrasing per "
            "morning_brew, only if it fits the moment; do not stack):\n"
            f"{json.dumps(callers, indent=2)}\n\n"
        )
    if stories:
        message += (
            "DAN_STORIES (today's recurring characters — use AT MOST one character "
            "reference per morning_brew. Adapt to the actual story, don't force it):\n"
            f"{json.dumps(stories, indent=2)}\n\n"
        )
    if slow_day and story_seeds:
        message += (
            "STORY_SEEDS (historical anchors for today's slow-day story — pick one "
            "as your starting point, weave a fictional personal story around it):\n"
            f"{json.dumps(story_seeds, indent=2)}\n\n"
        )
    if roster and roster.get("rosters"):
        message += (
            "CURRENT_ROSTER (active players only as of today — do NOT imply any "
            "unlisted player is currently on the team):\n"
            f"{json.dumps(roster['rosters'], indent=2)}\n\n"
        )
    message += (
        "Generate Boston Dan's Hub JSON output. Return ONLY the JSON object, "
        "no prose, no markdown fences. Keys: headline (punchy newspaper-style headline in Dan's voice — complete thought, no cut-off phrases, 10–16 words max), "
        "morning_brew (3 paragraphs), "
        "trend_watch (array of objects with category, player — the trend_watch "
        "player field is a card label so it is ALWAYS the FULL first and last name, "
        "never initials or abbreviations, trend — ONE COMPLETE SENTENCE carrying the "
        "stats, never a bare comma-separated stat line; the stats are FULL-GAME totals, "
        "so never put them in a half, quarter or period ('in the second half', 'in the "
        "fourth', 'a third-period surge') unless the input itself splits them, and only "
        "NHL goal_scorers do (each goal's period), dans_take; category comes from the "
        "player's own sport: Red Sox Heater/Cold Snap/Streak/Slump/Bullpen Watch, Celtics "
        "Heater/Cold Snap/Streak/Slump/Bench Spark, Bruins Heater/Cold Snap/Streak/Slump/"
        "Depth Watch, Patriots Heater/Cold Snap/Streak/Slump/Trench Report/Ground Game/"
        "Depth Watch, and it must agree with dans_take: never Cold Snap or Slump over a "
        "take that praises the player, never Heater over one that rips him), "
        "box_scores, schedule (next 3 days)."
    )
    return message


def _strip_json_fence(text: str) -> str:
    """Strip a leading/trailing markdown code fence that some models emit even
    when asked for raw JSON (Gemma does this). Already-clean JSON is untouched."""
    s = (text or "").strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s[3:]
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    return s.strip()


def call_gemini(system_prompt: str, user_message: str, model_name: str,
                use_grounding: bool = True, force_json: bool = False) -> str:
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        sys.exit("error: google-genai not installed. Run: python3 -m pip install google-genai")

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        sys.exit("error: GEMINI_API_KEY not set")

    # Without an explicit request timeout, an HTTP call that never returns (as
    # opposed to one that returns a 503/429) blocks forever — call_with_retry's
    # backoff budget never even starts because fn() itself hasn't raised. This
    # bit the pipeline on 2026-07-01: a single hung generate_content() call ate
    # ~21 minutes with zero output until GitHub Actions force-cancelled the whole
    # job at the 25-min mark, skipping publish.py's sentinel/fallback path
    # entirely (no commit, no _generation_failed marker — just a red X). A
    # bounded per-request timeout turns that hang into a normal exception, which
    # the existing try/except around call_gemini() already handles by writing
    # the sentinel and letting publish.py's fallback take over.
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_S * 1000))

    # Gemma open models are served through the same Gemini API + GEMINI_API_KEY,
    # but unlike the Gemini models they reject system_instruction, tools (Google
    # Search grounding), and response_mime_type JSON mode. So fold the system
    # prompt into the user turn, call plain, and strip any stray markdown fence.
    # This lets eval_models.py A/B a free open model against Gemini with no extra
    # dependency. use_grounding/force_json are intentionally ignored for Gemma.
    if model_name.lower().startswith("gemma"):
        _t0 = time.perf_counter()
        resp = call_with_retry(
            lambda: client.models.generate_content(
                model=model_name,
                contents=f"{system_prompt}\n\n{user_message}",
                config=types.GenerateContentConfig(
                    temperature=0.9,
                    max_output_tokens=8192,
                ),
            )
        )
        record_timing("generate[gemma]", model_name, time.perf_counter() - _t0, resp)
        # resp.text can be empty/None when a candidate is blocked or truncated;
        # accessing .text may even raise. Capture defensively and, under
        # LLM_DEBUG_RAW, log finish_reason + a snippet so eval failures are
        # diagnosable (the model returning prose vs being cut off vs blocked).
        try:
            text = resp.text or ""
        except Exception as e:
            text = ""
            if os.environ.get("LLM_DEBUG_RAW"):
                print(f"  [gemma-debug] resp.text raised: {e}", file=sys.stderr)
        if os.environ.get("LLM_DEBUG_RAW"):
            finish = prompt_fb = None
            try:
                finish = resp.candidates[0].finish_reason
            except Exception:
                pass
            try:
                prompt_fb = resp.prompt_feedback
            except Exception:
                pass
            print(f"  [gemma-debug] finish_reason={finish} prompt_feedback={prompt_fb} "
                  f"text_len={len(text)}", file=sys.stderr)
            print(f"  [gemma-debug] raw head: {text[:600]!r}", file=sys.stderr)
        return _strip_json_fence(text)

    config_kwargs = dict(system_instruction=system_prompt, temperature=0.9)
    if use_grounding:
        # response_mime_type is incompatible with grounding — rely on prompt instruction
        config_kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]
    if force_json:
        config_kwargs["response_mime_type"] = "application/json"
    config_kwargs.update(thinking_kwargs(model_name))

    label = f"generate[{'grounded' if use_grounding else 'nogrounding'}]"

    def _call(kwargs):
        return call_with_retry(
            lambda: client.models.generate_content(
                model=model_name,
                contents=user_message,
                config=types.GenerateContentConfig(**kwargs),
            ),
            retry_on_429=not use_grounding,
        )

    _t0 = time.perf_counter()
    try:
        resp = _call(config_kwargs)
    except Exception as e:
        # thinking_level is newer than some SDK/model combinations and, at
        # "minimal", can 400 on a model that wants thought signatures. That is a
        # config problem, not a content problem, so drop the kwarg and try once
        # more rather than failing the day's generation over an optional knob.
        if "thinking" not in str(e).lower() or "thinking_config" not in config_kwargs:
            raise
        print(f"  warn: thinking_level rejected ({describe_api_error(e)}); "
              f"retrying without it", file=sys.stderr)
        config_kwargs.pop("thinking_config")
        _t0 = time.perf_counter()
        resp = _call(config_kwargs)

    record_timing(label, model_name, time.perf_counter() - _t0, resp,
                  thinking_level_for(model_name) if "thinking_config" in config_kwargs else None)
    return resp.text


PUNCH_UP_INSTRUCTION = """PUNCH-UP MODE. Below is today's complete, fact-checked draft of Dan's daily post as JSON.
This is a rewrite pass for VOICE ONLY: crank up the emotional swings (see Emotional Range) and land
funnier lines (see Humor and Running Bits) while keeping every fact identical. The draft is competent
but flat — your job is to make it sound like Dan actually FELT the game: euphoric, devastated,
exasperated, superstitious, whatever last night earned. Big swings. Make the reader laugh at least once.

HARD CONSTRAINTS:
- Do NOT change, add, or remove any stat, score, record, player name, team name, or event.
  Every number and every name stays exactly as written in the draft.
- Keep the SAME number of morning_brew paragraphs, covering the same stories in the same order.
- Keep the same trend_watch and news_digest entries (same players, same headlines, same URLs);
  you may rewrite only their dans_take text — and those SHOULD get funnier too. A trend card's
  dans_take keeps the draft's verdict on the player: a Heater take still praises him, a Cold Snap
  or Slump take still rips him.
- Keep every day word (tonight, tomorrow, last night, a weekday) exactly as the draft has it.
- Do not call a play or player game-winning, go-ahead, late, last-second, final-drive or clutch
  unless the draft already does, about that same player.
- Do not add "this month", "all month", "this week" or "all week" to a trend card's dans_take.
- Do not touch box_scores or schedule.
- All voice rules still apply: PG-13 tier, no em dashes, never start a sentence with a digit.

Return ONLY the complete JSON object with the same keys. No markdown fences, no prose."""


def punch_up_draft(parsed: dict, system_prompt: str, model_name: str) -> dict:
    """
    One extra Gemini call that amplifies emotion/humor in the voice fields only.

    Fact safety is structural, not instructional: the punched output is MERGED
    into the original draft — only headline, morning_brew (same paragraph count
    required), and per-entry dans_take fields are taken from the punch-up.
    box_scores, schedule, trend_watch stats, and news_digest headlines/URLs
    always come from the original draft, so a misbehaving punch-up can't alter
    facts the frontend renders. The safety judge runs on the merged result, so
    any prose-level stat drift still gets caught by rule 7.

    Raises on API/parse failure — caller keeps the original draft.
    """
    user_message = PUNCH_UP_INSTRUCTION + "\n\nDRAFT:\n" + json.dumps(parsed, indent=2)
    raw = call_gemini(system_prompt, user_message, model_name, use_grounding=False, force_json=True)
    punched = json.loads(raw)

    merged = dict(parsed)
    if isinstance(punched.get("headline"), str) and punched["headline"].strip():
        merged["headline"] = punched["headline"]

    pb, ob = punched.get("morning_brew"), parsed.get("morning_brew")
    if (isinstance(pb, list) and isinstance(ob, list) and len(pb) == len(ob)
            and all(isinstance(p, str) and p.strip() for p in pb)):
        merged["morning_brew"] = pb

    # dans_take-only merges: entry identity (player/trend/headline/url) stays original.
    for key in ("trend_watch", "news_digest"):
        pl, ol = punched.get(key), parsed.get(key)
        if isinstance(pl, list) and isinstance(ol, list) and len(pl) == len(ol):
            new_list = []
            for orig, pun in zip(ol, pl):
                entry = dict(orig) if isinstance(orig, dict) else orig
                if (isinstance(entry, dict) and isinstance(pun, dict)
                        and isinstance(pun.get("dans_take"), str) and pun["dans_take"].strip()):
                    entry["dans_take"] = pun["dans_take"]
                new_list.append(entry)
            merged[key] = new_list

    return merged


def _opponent_of(game: dict) -> str:
    """The non-Boston side of an upcoming_schedule.json game."""
    boston = BOSTON_FULL_NAMES.get(game.get("team", ""))
    home, away = game.get("home_team", ""), game.get("away_team", "")
    return away if str(home).strip() == boston else home


def build_schedule_from_fetcher(schedule_path: Path, run_at=None) -> list:
    """
    Build the schedule list directly from upcoming_schedule.json instead of
    relying on Gemini, which selectively omits teams (e.g. Celtics in playoffs).

    Returns a list of {date, day_of_week, matchup, time_et} dicts for the next 5 days,
    sorted chronologically. Falls back to [] if the file is missing/broken.

    This is the site's "Upcoming" list, so a game that is final or already
    started is dropped here too (pipeline_dates.is_upcoming_game, Boston time),
    whatever the schedule file says: on 2026-12-03 the list led with the
    previous night's Celtics game.
    """
    try:
        data = json.loads(schedule_path.read_text()) if schedule_path.exists() else {}
        games = data.get("games", [])
        if not games:
            return []

        result = []
        for g in games:
            if not is_upcoming_game(g, run_at):
                continue
            home = g.get("home_team", "")
            away = g.get("away_team", "")
            if not home and not away:
                continue
            matchup = f"{away} at {home}" if away and home else (home or away)
            if g.get("neutral_site"):
                # Neither team is home: "Celtics vs Spurs · Indianapolis", not
                # "San Antonio Spurs at Boston Celtics" (the 2026-12-11 Cup final).
                matchup = neutral_matchup(g.get("team", ""), _opponent_of(g), g.get("site", ""))
            row = {
                "date":     g.get("date", ""),
                "matchup":  matchup,
                # Carried through from fetch_schedule so Dan names the day from
                # the data instead of deriving it from the ISO date.
                "day_of_week": g.get("day_of_week", ""),
                "time_et":  g.get("time_et", "TBD"),
            }
            if g.get("neutral_site"):
                row["neutral_site"] = True
            if g.get("label"):
                row["label"] = g["label"]
            result.append(row)

        # Already sorted by upcoming_schedule.json; just return all games
        return result
    except Exception as e:
        print(f"  warn: could not build schedule from fetcher ({e})", file=sys.stderr)
        return []


def main():
    store_path = Path(os.environ.get("ROLLING_STORE_PATH", DEFAULT_STORE))
    schedule_path = Path(os.environ.get("SCHEDULE_PATH", DEFAULT_SCHEDULE))
    news_path = Path(os.environ.get("NEWS_PATH", DEFAULT_NEWS))
    season_static_path = Path(os.environ.get("SEASON_STATIC_PATH", DEFAULT_SEASON_STATIC))
    season_current_path = Path(os.environ.get("SEASON_CURRENT_PATH", DEFAULT_SEASON_CURRENT))
    output_path = Path(os.environ.get("OUTPUT_PATH", DEFAULT_OUTPUT))
    # LLM_MODEL overrides GEMINI_MODEL for isolated model evals (e.g. testing a
    # Gemma open model) without clobbering the production GEMINI_MODEL knob.
    model_name = os.environ.get("LLM_MODEL") or os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)

    print(f"generate_rant: model={model_name}")
    print(f"  store:          {store_path}")
    print(f"  season_static:  {season_static_path}")
    print(f"  season_current: {season_current_path}")
    print(f"  output:         {output_path}")

    if not PROMPT_PATH.exists():
        sys.exit(f"error: persona file missing: {PROMPT_PATH}")
    system_prompt = PROMPT_PATH.read_text()

    rolling = load_json(store_path)
    schedule = load_json(schedule_path)
    news = load_json(news_path)
    season_static = load_json(season_static_path)
    season_current = load_json(season_current_path)
    draft_picks_path = Path(os.environ.get("DRAFT_PICKS_PATH", DEFAULT_DRAFT_PICKS))
    draft_picks = load_json(draft_picks_path)
    historical_facts_path = Path(os.environ.get("HISTORICAL_FACTS_PATH", DEFAULT_HISTORICAL_FACTS))
    historical_facts = load_json(historical_facts_path)
    callers_path = Path(os.environ.get("CALLERS_PATH", DEFAULT_CALLERS))
    callers_data = load_json(callers_path)
    grudge_path = Path(os.environ.get("GRUDGE_BOOK_PATH", DEFAULT_GRUDGE_BOOK))
    grudges = load_json(grudge_path)
    roster_path = Path(os.environ.get("ROSTER_PATH", DEFAULT_ROSTER))
    roster = load_json(roster_path)
    season_overrides_path = Path(os.environ.get("SEASON_OVERRIDES_PATH", DEFAULT_SEASON_OVERRIDES))
    season_overrides = load_json(season_overrides_path)
    stories_path = Path(os.environ.get("DAN_STORIES_PATH", DEFAULT_DAN_STORIES))
    stories_data = load_json(stories_path)
    seeds_path = Path(os.environ.get("STORY_SEEDS_PATH", DEFAULT_STORY_SEEDS))
    seeds_data = load_json(seeds_path)
    season_memory = build_season_memory(season_static, season_current)
    team_status_path = Path(os.environ.get("TEAM_STATUS_PATH", DEFAULT_TEAM_STATUS))
    team_status = team_status_for_prompt(
        load_json(team_status_path), season_current,
        roster.get("rosters") if isinstance(roster, dict) else None)

    archive_dir = Path(os.environ.get("DAN_ARCHIVE_PATH", DEFAULT_ARCHIVE_DIR))
    memory_days = int(os.environ.get("DAN_MEMORY_DAYS", DEFAULT_MEMORY_DAYS))
    recent_output = load_recent_dan_output(archive_dir, memory_days)
    print(f"  archive_dir:    {archive_dir} ({len(recent_output)} prior day(s) loaded)")

    # TODAY_OVERRIDE lets eval fixtures pin "today" to a specific date so
    # freshness-sensitive scenarios (e.g. 5 days post-draft) stay reproducible
    # as the real calendar moves forward. Production leaves this unset.
    # TODAY_OVERRIDE keeps precedence (eval fixtures pin it); AS_OF_DATE is the
    # pipeline-wide pin the fetchers and update_store read, so a forced re-run
    # reproduces one day end to end instead of each stage re-deriving "today".
    today_iso = os.environ.get("TODAY_OVERRIDE") or as_of_iso()
    todays_callers = select_daily_callers(callers_data, today_iso)
    todays_stories = select_daily_stories(stories_data, today_iso)
    print(f"  today:          {today_iso}")
    print(f"  callers:        {len(todays_callers)} archetype(s) picked")
    print(f"  stories:        {len(todays_stories)} character(s) picked")

    # Pre-compute emotional context, coverage allocation, and slow-day detection
    emotional_context = apply_team_status_streaks(
        compute_emotional_context(rolling, grudges), team_status)
    # Weekday names attached to results BEFORE the store reaches the prompt, so
    # Dan copies the day rather than deriving it. See annotate_rolling_weekdays().
    rolling = annotate_rolling_venues(annotate_rolling_weekdays(rolling, today_iso))
    games_today = compute_games_today(schedule, today_iso)
    special_games = compute_special_games(schedule, today_iso)
    for g in special_games:
        print(f"  special game: {g['date']} {g['matchup']} ({g['why']})")
    coverage_allocation = compute_coverage_allocation(
        season_overrides, season_current, rolling, games_today=games_today
    )
    slow_day = detect_slow_day(rolling, news, schedule, today_iso=today_iso)
    todays_seeds = select_daily_seeds(seeds_data, today_iso) if slow_day else []
    print(f"  emotional:      {len(emotional_context)} team(s) with context")
    print(f"  coverage:       primary={coverage_allocation['primary']}, minimal={coverage_allocation['minimal']}")
    print(f"  games today:    {[g['team'] for g in games_today] or 'none'}")
    print(f"  slow_day:       {slow_day}")
    print(f"  team_status:    "
          f"{ {k: (v.get('streak'), len(v.get('out', []))) for k, v in team_status.items()} or 'none' }")
    holiday = compute_holiday_context(
        today_iso, historical_facts=historical_facts,
        traditions=load_traditions(Path(os.environ.get(
            "HOLIDAY_TRADITIONS_PATH", DEFAULT_TRADITIONS))),
    )
    print(f"  holiday:        "
          f"{ {k: v['key'] for k, v in holiday.items()} if holiday else 'none' }")

    user_message = build_user_message(
        rolling, schedule, news, season_memory,
        draft_picks=draft_picks,
        historical_facts=historical_facts,
        recent_output=recent_output,
        callers=todays_callers,
        grudges=grudges,
        roster=roster,
        season_overrides=season_overrides,
        today_iso=today_iso,
        emotional_context=emotional_context,
        coverage_allocation=coverage_allocation,
        slow_day=slow_day,
        stories=todays_stories,
        story_seeds=todays_seeds,
        games_today=games_today,
        special_games=special_games,
        holiday=holiday,
        team_status=team_status,
    )

    # DRY_RUN=1 prints the assembled prompt and exits before any LLM call.
    # Used for the look-before-leap pass during risky deploys. Costs nothing,
    # gives a chance to eyeball changes against real production data before
    # generation runs.
    if os.environ.get("DRY_RUN") == "1":
        print("=" * 60, file=sys.stderr)
        print("DRY_RUN=1 — assembled user_message follows on stdout.", file=sys.stderr)
        print("Exiting before Gemini call. No raw_dan_output.json written.", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        print(f"--- SYSTEM PROMPT ({len(system_prompt)} chars) ---")
        print(system_prompt)
        print(f"--- USER MESSAGE ({len(user_message)} chars) ---")
        print(user_message)
        return

    # If the safety judge rejected a previous attempt this run, publish.py
    # re-invokes us with CORRECTION_NOTES set. Append the judge's flags to
    # the user message so Dan sees exactly what to fix.
    correction_notes = os.environ.get("CORRECTION_NOTES", "").strip()
    if correction_notes:
        print(f"  correction mode: regenerating with judge feedback")
        # Extract any numbers from the flags so Dan can't re-use them
        import re as _re
        # Rules 25-27 quote the correct time, score or dates in the flag itself;
        # listing those as unverifiable would ban the fix.
        checkable = "\n".join(line for line in correction_notes.splitlines()
                              if not _re.search(r"\brule (?:25|26|27) \(", line))
        flagged_numbers = sorted(set(_re.findall(r"\b\d+(?:\.\d+)?\b", checkable)))
        numbers_warning = ""
        if flagged_numbers:
            numbers_warning = (
                f"- The following specific numbers appeared in your rejected output and "
                f"could NOT be verified in SOURCE_DATA — do NOT use them: "
                f"{', '.join(flagged_numbers)}. If you cannot find an exact number in "
                f"SOURCE_DATA, use qualitative language instead "
                f"('solid outing', 'tough stretch', 'working innings').\n"
            )
        user_message += (
            "\n\n---\n"
            "IMPORTANT — YOUR PREVIOUS RESPONSE WAS REJECTED BY THE SAFETY JUDGE.\n\n"
            "Flags from the judge:\n"
            f"{correction_notes}\n\n"
            "Regenerate your response and fix ALL of the above issues. Hard rules:\n"
            "- Every stat, score, game number, record, and date you cite MUST appear "
            "verbatim in the rolling_7day OR season_memory data provided above. "
            "No exceptions. Search the data before writing any number.\n"
            f"{numbers_warning}"
            "- Do NOT reference games that haven't happened yet, or speculate on "
            "upcoming game numbers/series scores. Use 'tonight' for a game on "
            "today's date and 'later this week' or 'coming up' only for a later "
            "one — never 'Game 3' or 'down 2-1' unless those exact figures "
            "are in the data.\n"
            "- Do NOT repeat phrasing, sentences, or player references that appear in "
            "RECENT_DAN_OUTPUT. Read those past outputs and avoid any phrases you used "
            "in the last 5 days.\n"
            "- If you're unsure whether a stat is in the source data, leave it out "
            "and stick to qualitative commentary ('solid night', 'tough stretch').\n"
            "- Keep Dan's voice and the rest of the structure (headline, 3 paragraphs, "
            "trend_watch, etc.) — just fix the flagged issues.\n"
            "---\n"
        )

    # Attempt 1: grounding ON so Dan can pull live storylines.
    # If grounding fails (503 exhausted) or returns bad JSON → fall back to attempt 2.
    #
    # EXCEPT on a correction retry. A correction is the judge saying Dan cited
    # something the source data does not support, and a live Google Search is the
    # most likely place he got it: on 2026-09-07 the retries kept re-reaching for
    # that afternoon's result, which was all over the web but absent from
    # rolling_7day. Regenerating with search still on invites the same answer
    # back. The retry's job is to write what the structured data says, so it runs
    # against the data alone.
    use_grounding = not correction_notes
    # Recorded on the output as _grounding so git history shows whether Dan
    # actually had live search: used | quota_exhausted | failed | off.
    grounding_status = "used" if use_grounding else "off"
    if correction_notes:
        print("  correction retry: grounding OFF (source data only)")
    parsed = None
    try:
        raw = call_gemini(system_prompt, user_message, model_name, use_grounding=use_grounding)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            grounding_status = "failed"
            print("  warn: grounding response was not valid JSON, retrying without grounding", file=sys.stderr)
    except Exception as e:
        if is_model_not_found(e):
            fail_model_not_found(model_name, e)
        if use_grounding and is_quota_exhausted(e):
            grounding_status = "quota_exhausted"
            print(f"  warn: grounding quota exhausted ({describe_api_error(e)}); "
                  f"generating from source data only", file=sys.stderr)
        else:
            grounding_status = "failed"
            print(f"  warn: grounding call failed ({type(e).__name__}: {describe_api_error(e)}), retrying without grounding", file=sys.stderr)

    # Attempt 2: grounding OFF, force JSON mime type
    if parsed is None:
        try:
            raw = call_gemini(
                system_prompt,
                user_message + "\n\nReturn ONLY a valid JSON object. No markdown, no prose.",
                model_name,
                use_grounding=False,
                force_json=True,
            )
            parsed = json.loads(raw)
        except (json.JSONDecodeError, Exception) as e:
            # The one exception to the rule below: a model the API does not know
            # is not something tomorrow's fallback can fix.
            if is_model_not_found(e):
                fail_model_not_found(model_name, e)
            # Do NOT exit 1 — that short-circuits the workflow and prevents
            # publish.py from running its fallback logic. Instead, write a
            # sentinel so publish.py becomes the single decision point.
            reason = f"{type(e).__name__}: {str(e)[:200]}"
            print(f"error: attempt 2 failed ({reason})", file=sys.stderr)
            print("error: writing _generation_failed sentinel; publish.py will decide fallback", file=sys.stderr)
            sentinel = {
                "_generation_failed": True,
                "reason": reason,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                # Keep timings even on the failure path — a day that burned the
                # full retry budget is exactly the day the latency numbers matter.
                "_timings": CALL_TIMINGS,
                "_grounding": grounding_status,
            }
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(sentinel, indent=2))
            print(f"  wrote sentinel: {output_path}")
            return

    # Punch-up pass (PUNCH_UP=0 disables): one extra call that amps emotion and
    # humor in voice fields only — see punch_up_draft() for the fact-safety merge.
    # On any failure the original draft ships as-is; the judge gates either way.
    if os.environ.get("PUNCH_UP", "1") != "0":
        try:
            parsed = punch_up_draft(parsed, system_prompt, model_name)
            print("  punch-up pass applied")
        except Exception as e:
            print(f"  warn: punch-up pass failed ({type(e).__name__}: {str(e)[:120]}); keeping original draft", file=sys.stderr)

    # Trend labels: a sport's own set, and never Cold Snap over a take that only
    # praises the player. Runs after the punch-up, which rewrites dans_take.
    trend_changes = fix_trend_categories(
        parsed, rolling, roster.get("rosters") if isinstance(roster, dict) else None)
    for line in trend_changes:
        print(f"  trend label: {line}", file=sys.stderr)
    if trend_changes:
        parsed["_trend_relabels"] = trend_changes

    # Normalize Gemini's box_scores into the frontend schema. This is now only
    # the FALLBACK source — build_box_scores_from_fetchers reads it solely for a
    # team whose fetcher file is missing or errored.
    parsed = normalize_box_scores(parsed)
    # The fetcher owns box_scores, same as it owns schedule below. Gemini writing
    # a plausible score is not evidence the score is real: on 2026-09-07 it wrote
    # up that afternoon's game as the previous day's recap.
    parsed["box_scores"] = build_box_scores_from_fetchers(parsed.get("box_scores"))
    # Always overwrite Gemini's schedule with data directly from upcoming_schedule.json.
    # Gemini selectively drops teams (e.g. Celtics during playoffs) — the fetcher data
    # is authoritative and complete, so we never let Gemini own this field.
    parsed["schedule"] = build_schedule_from_fetcher(schedule_path)

    # Per-call latency/token record. Underscore-prefixed like _quality_warning
    # and _stale, so publish.py's existing marker handling and the frontend both
    # ignore it, but it lands in git history where it can be read back later.
    parsed["_timings"] = CALL_TIMINGS
    parsed["_grounding"] = grounding_status

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(parsed, indent=2))
    print(f"  wrote: {output_path}")
    print(f"  keys:  {list(parsed.keys())}")
    total = sum(t["seconds"] for t in CALL_TIMINGS)
    print(f"  model calls: {len(CALL_TIMINGS)}, {total:.1f}s total")


if __name__ == "__main__":
    main()
