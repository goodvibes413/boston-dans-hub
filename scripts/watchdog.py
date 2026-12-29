#!/usr/bin/env python3
"""
watchdog.py — answers the only question that actually matters: is Dan's
content live and current right now?

Exists because per-run failure alerting has a structural blind spot. The
Morning Brew workflow opens an issue from a step inside its own job, so it
can only report failures that happen *while that job is running*. A green
run history is no proof of health: a run that publishes stale or fallback
content exits 0 by design, and a run that leaves the file dated to an
earlier day passes just as quietly.

This check reads the published artifact instead of the pipeline that writes
it, so it holds regardless of how many runs fired or how delayed they were.

SCOPE LIMIT — this does not cover runner starvation. When GitHub never
assigns a job a runner (runner_id 0, empty runner_name, no steps array,
cancelled after ~15 min queued — 2026-07-24 and 2026-08-06) nothing in the
repo runs, including this script. Being a small job does not help: queue
admission is about obtaining a runner at all, not how long the job would
hold one, so this waits in the same line as the 25-minute pipeline. Its own
first production run was stranded that way. Closing that gap needs a
monitor outside GitHub Actions — see docs/MONITORING.md.

Checks (in order):
  1. docs/data/daily_output.json exists and parses
  2. required keys present
  3. the post is for today's Boston date (its `date` stamp, else generated_at
     read in ET) — pipeline_dates.today_et(), the same day the brew's own
     freshness gate uses. Before MISS_GRACE_ET_HOUR (03:00 ET), yesterday's
     post still counts: last night's games may not all be final.
  4. not a stale republish (_stale) or safe fallback (_fallback)
  5. the live site serves content of the same vintage (advisory — a fetch
     failure never fails the run, but serving an older day does)

A failure of check 3 is a MISSED day: no brew published for today at all.
That is the one the workflow acts on by dispatching morning_brew.yml itself
(2026-12-04: no scheduled run fired all morning, and the site served
Thursday's post until the afternoon). Stale and fallback days already have
the brew's own later slots retrying, so they only alert.

Exit codes:
  0  healthy
  1  unhealthy — the caller should open/refresh an alert

Env vars:
  OUTPUT_PATH   optional, defaults to docs/data/daily_output.json
  SITE_URL      optional, live daily_output.json URL. Empty string skips
                the live check entirely.
  GITHUB_OUTPUT optional, when set receives status=, missed=, summary=,
                details=, post_day=, today_et= and dispatch_reason= for the
                workflow to key its dispatch and issue text off.
  GITHUB_STEP_SUMMARY optional, receives the dispatch decision, so a run
                that dispatched nothing says why in its job summary, and
                when something outside GitHub last dispatched this check.
  GH_TOKEN, GH_REPO  optional, used only to look up that last dispatch.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from pipeline_dates import ET, today_et

DEFAULT_OUTPUT = Path("docs/data/daily_output.json")
DEFAULT_SITE_URL = (
    "https://goodvibes413.github.io/boston-dans-hub/data/daily_output.json"
)
REQUIRED_KEYS = {"morning_brew", "trend_watch", "news_digest", "box_scores", "schedule"}
SITE_TIMEOUT_SECONDS = 20

# "Today" is the Boston calendar day. Until 03:00 ET yesterday's post is still
# the right one to be serving: a late West Coast game can run past 1 AM ET, and
# 03:00 ET is the brew's designed start (its primary slot is 07:53 UTC). This
# also covers a watchdog run delayed past midnight ET, which must not call the
# day that just ended "missed".
#
# It was 06:00 until 2026-12-09. With GitHub delaying every scheduled run by 8
# to 11 hours, the watchdog's only runs in the small hours were delayed slots
# from the day before, and the grace window threw them away: at 08:11 UTC on
# 2026-12-08 (3:11 AM ET) it found Sunday's post on Monday, called it healthy
# and dispatched nothing. Monday's brew published at 3 PM ET.
MISS_GRACE_ET_HOUR = 3
MISSED_PREFIX = "No publish for today"

# The external trigger (external/watchdog-trigger) dispatches at 07:30, 09:00 and
# 11:00 ET, so its longest normal silence is 20.5 hours, overnight.
EXTERNAL_SILENCE_HOURS = 24


def _parse_iso(raw: str) -> datetime | None:
    """Parse an ISO timestamp to an aware UTC datetime; None if unparseable."""
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _acceptable_dates(now: datetime) -> list:
    """Boston dates a published post may be for and still count as current."""
    today = today_et(now)
    if now.astimezone(ET).hour < MISS_GRACE_ET_HOUR:
        return [today, today - timedelta(days=1)]
    return [today]


def post_day(data: dict) -> date | None:
    """The Boston day a post is for: its `date` stamp (publish.py writes the
    run's as_of_iso() there), else generated_at read in ET. Never the UTC day
    of generated_at: a post finished at 9 PM ET is stamped tomorrow in UTC."""
    raw = data.get("date")
    if raw:
        try:
            return date.fromisoformat(str(raw))
        except ValueError:
            pass
    gen_at = _parse_iso(data.get("generated_at")) if data.get("generated_at") else None
    return gen_at.astimezone(ET).date() if gen_at else None


def is_missed(problems: list) -> bool:
    """True when the problems include no publish for today's Boston date."""
    return any(p.startswith(MISSED_PREFIX) for p in problems)


def dispatch_reason(problems: list, day: date | None, now: datetime) -> str:
    """
    One line saying whether this check dispatches the brew, and why.

    2026-12-09: the watchdog ran four times between 00:20 and 07:40 UTC and
    dispatched nothing, and nothing in its log said that was the plan rather
    than a failure. Three were Dec 8 evening in Boston with Dec 8 published;
    the fourth was 2:40 AM ET, inside the grace window.
    """
    today = today_et(now)
    clock = now.astimezone(ET).strftime("%H:%M %Z")
    if is_missed(problems):
        return (f"DISPATCH: the post is for {day or 'an unknown day'}, older than "
                f"today's Boston date {today} ({clock})")
    if day == today:
        return f"NO DISPATCH: today's post ({today}) is published ({clock} in Boston)"
    if day is not None and day == today - timedelta(days=1):
        return (f"NO DISPATCH: it is {clock} in Boston, before {MISS_GRACE_ET_HOUR:02d}:00 ET, "
                f"so yesterday's post ({day}) still counts")
    return f"NO DISPATCH: not a missed day ({clock} in Boston); see the problems above"


def last_external_dispatch(now: datetime) -> str:
    """
    One line naming the last workflow_dispatch run of this watchdog, for the job
    summary. Advisory: a failed lookup is reported in the line, never raised, and
    nothing here changes the health verdict.

    The trigger uses its owner's token, so GitHub records a run started by hand
    exactly the same way; the line says so instead of claiming to know.
    """
    label = "Last external dispatch"
    token, repo = os.environ.get("GH_TOKEN"), os.environ.get("GH_REPO")
    if not token or not repo:
        return f"{label}: unknown (GH_TOKEN or GH_REPO not set)"
    url = (f"https://api.github.com/repos/{repo}/actions/workflows/"
           "content_watchdog.yml/runs?event=workflow_dispatch&per_page=1")
    try:
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=SITE_TIMEOUT_SECONDS) as resp:
            runs = json.loads(resp.read().decode("utf-8"))["workflow_runs"]
        if not runs:
            return f"{label}: **never**. The external trigger is not running"
        at = datetime.fromisoformat(runs[0]["created_at"].replace("Z", "+00:00"))
    except Exception as e:  # HTTP, network, unexpected payload: all advisory
        return f"{label}: unknown ({type(e).__name__}: {e})"
    hours = (now - at).total_seconds() / 3600
    line = (f"{label}: {at.strftime('%Y-%m-%d %H:%M UTC')} "
            f"({at.astimezone(ET).strftime('%H:%M %Z')}), {hours:.1f}h ago")
    if hours > EXTERNAL_SILENCE_HOURS:
        return (f"{line}. **The external trigger looks dead**: it should dispatch every "
                "morning (docs/MONITORING.md, layer 3)")
    return f"{line} (a run started by hand counts too)"


def fetch_live(url: str) -> tuple:
    """
    Fetch the live site's daily_output.json.

    Returns (data, None) on success or (None, reason) on any failure. Never
    raises: the live check is advisory and must not turn a transient CDN
    hiccup into a false alarm about Dan being down.
    """
    try:
        req = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=SITE_TIMEOUT_SECONDS) as resp:
            return json.loads(resp.read().decode("utf-8")), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except urllib.error.URLError as e:
        return None, f"unreachable ({e.reason})"
    except json.JSONDecodeError as e:
        return None, f"invalid JSON ({e})"
    except Exception as e:  # timeouts, DNS, TLS — all advisory
        return None, f"{type(e).__name__}: {e}"


def check(output_path: Path, site_url: str, now: datetime) -> tuple:
    """
    Run every check and return (problems, notes).

    problems -> list of strings; non-empty means unhealthy (exit 1)
    notes    -> list of strings; advisory context for the alert body
    """
    problems: list[str] = []
    notes: list[str] = []

    if not output_path.exists():
        return [f"`{output_path}` does not exist — nothing has ever published."], notes

    try:
        data = json.loads(output_path.read_text())
    except json.JSONDecodeError as e:
        return [f"`{output_path}` is not valid JSON: {e}"], notes
    except OSError as e:
        return [f"`{output_path}` could not be read: {e}"], notes

    missing = REQUIRED_KEYS - set(data)
    if missing:
        problems.append(f"Missing required keys: {sorted(missing)}")

    gen_raw = data.get("generated_at")
    gen_at = _parse_iso(gen_raw) if gen_raw else None
    accepted = _acceptable_dates(now)
    day = post_day(data)

    if day is None:
        problems.append(
            f"Neither `date` nor `generated_at` is usable ({data.get('date')!r}, "
            f"{gen_raw!r}) — cannot confirm today's content published."
        )
    elif day not in accepted:
        age = f" (generated {(now - gen_at).total_seconds() / 3600.0:.1f}h ago)" if gen_at else ""
        problems.append(
            f"{MISSED_PREFIX} ({today_et(now)} in Boston). The newest post is "
            f"for **{day}**{age}; expected {' or '.join(str(d) for d in accepted)}."
        )
    else:
        notes.append(f"Post is for {day}"
                     + (f", published {gen_at.isoformat()}." if gen_at else "."))

    if data.get("_stale"):
        problems.append(
            f"Serving a **stale republish**: {data.get('_stale_reason', 'no reason recorded')}"
        )
    if data.get("_fallback"):
        problems.append(
            f"Serving **SAFE_FALLBACK**: {data.get('_fallback_reason', 'no reason recorded')}"
        )
    if data.get("_regenerated"):
        notes.append("Content passed only after a regeneration attempt.")

    # --- Live site (advisory) ---
    if not site_url:
        notes.append("Live-site check skipped (SITE_URL empty).")
        return problems, notes

    live, reason = fetch_live(site_url)
    if live is None:
        notes.append(f"Live-site check inconclusive: {reason}.")
        return problems, notes

    live_at = _parse_iso(live.get("generated_at", ""))
    if live_at is None:
        notes.append("Live site served content with no readable `generated_at`.")
    elif gen_at is not None and live_at < gen_at:
        behind = (gen_at - live_at).total_seconds() / 3600.0
        problems.append(
            f"Live site is serving older content than the repo: site "
            f"{live_at.isoformat()} vs repo {gen_at.isoformat()} ({behind:.1f}h "
            "behind). GitHub Pages may have failed to deploy."
        )
    else:
        notes.append(f"Live site is current ({live_at.isoformat()}).")

    return problems, notes


def _published_day(output_path: Path) -> date | None:
    try:
        return post_day(json.loads(output_path.read_text()))
    except Exception:
        return None


def main() -> int:
    output_path = Path(os.environ.get("OUTPUT_PATH", DEFAULT_OUTPUT))
    site_url = os.environ.get("SITE_URL", DEFAULT_SITE_URL)
    now = datetime.now(timezone.utc)

    print("=" * 60)
    print(f"watchdog.py — content health at {now.isoformat()}")
    print("=" * 60)

    problems, notes = check(output_path, site_url, now)
    missed = is_missed(problems)

    for n in notes:
        print(f"  note: {n}")
    for p in problems:
        print(f"  PROBLEM: {p}")

    status = "unhealthy" if problems else "healthy"
    summary = (
        "; ".join(problems)
        if problems
        else (notes[0] if notes else "Content is current.")
    )
    print(f"\n  => {status.upper()}" + (" (MISSED: no publish for today)" if missed else ""))
    decision = dispatch_reason(problems, _published_day(output_path), now)
    print(f"  {decision}")

    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        external = last_external_dispatch(now)
        print(f"  {external}")
        with Path(step_summary).open("a") as fh:
            fh.write(f"### Content watchdog: {status}\n\n"
                     f"- Checked at {now.strftime('%Y-%m-%d %H:%M UTC')}; Boston date "
                     f"{today_et(now)}; post is for {_published_day(output_path) or 'unknown'}\n"
                     f"- {decision}\n"
                     f"- {external}\n\n")

    gh_output = os.environ.get("GITHUB_OUTPUT")
    if gh_output:
        # Newlines would break the key=value protocol; the issue body is
        # rebuilt from these single-line fields.
        one_line = summary.replace("\n", " ").replace("\r", " ")
        with Path(gh_output).open("a") as fh:
            fh.write(f"status={status}\n")
            fh.write(f"missed={'true' if missed else 'false'}\n")
            fh.write(f"today_et={today_et(now)}\n")
            fh.write(f"post_day={_published_day(output_path) or ''}\n")
            fh.write(f"summary={one_line}\n")
            fh.write(f"dispatch_reason={decision}\n")
            fh.write(f"details={' | '.join(problems + notes).replace(chr(10), ' ')}\n")
            fh.flush()
            os.fsync(fh.fileno())

    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
