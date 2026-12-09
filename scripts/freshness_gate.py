#!/usr/bin/env python3
"""freshness_gate.py: should this Morning Brew run do any work?

The first step of morning_brew.yml. It compares the Boston (ET) day this run is
for with the day the published post is for, and tells the workflow to skip
when today is already published. Lifted out of a heredoc in the workflow so it
can be tested against a fixed clock, and so every run, a no-op included, says
in its job summary which dates it compared and why it did what it did.

Why that matters (2026-12-08): every scheduled run that day fired between
00:00 and 03:52 UTC, the evening of Dec 7 in Boston, and quit in ten seconds.
They were Dec 7's 11:00-15:00 UTC slots, delayed 9 to 14 hours by GitHub's
scheduler, and Dec 7 was already published, so skipping was right. Nothing in
the job summary said so, and they read as Dec 8 runs that had failed to brew.

Env vars:
  FORCE             "true" bypasses the gate (workflow_dispatch input)
  AS_OF_DATE        pins the run to a day (YYYY-MM-DD); blank = today in Boston
  OUTPUT_PATH       defaults to docs/data/daily_output.json
  GITHUB_OUTPUT     receives skip=true (only when skipping), run_day= and reason=
  GITHUB_STEP_SUMMARY  receives a short table of the decision
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from pipeline_dates import ET, today_et

DEFAULT_OUTPUT = Path("docs/data/daily_output.json")


def decide(data: dict | None, now: datetime, as_of: str = "", force: bool = False) -> dict:
    """
    The gate's decision for a run at `now` against the published payload `data`
    (None when the file is missing or unreadable).

    Returns {"skip", "reason", "run_day", "published_day", "now_et"}. run_day is
    the Boston date this run is for; published_day is the Boston date the post
    is for (None when it cannot be read).
    """
    as_of = (as_of or "").strip()
    now_et = now.astimezone(ET)
    # The day this run is FOR, so a pinned replay is judged against the day it
    # replays rather than against the wall clock. Unpinned, that is the Boston
    # calendar day (pipeline_dates.today_et), not the UTC one.
    run_day = as_of or today_et(now).isoformat()
    result = {"skip": False, "reason": "", "run_day": run_day,
              "published_day": None, "now_et": now_et.strftime("%Y-%m-%d %H:%M %Z")}

    if force:
        result["reason"] = "force=true, bypassing the freshness check"
        return result
    if data is None:
        result["reason"] = "no readable published output, proceeding"
        return result

    # Which day is the published post ABOUT? publish.py stamps `date` from
    # as_of_iso(). generated_at is the wall clock when the run FINISHED, and
    # the two part company on any replay or any run that crosses midnight
    # UTC. Reading generated_at cost the whole of 2026-09-11: run #615
    # replayed 09-10 at 03:34 UTC on the 11th, this gate read that timestamp
    # as "the 11th is already published", and runs #616-#620 each skipped in
    # nine seconds. The day never ran, and the site served Thursday's brew
    # under a Friday date line until someone noticed the archive pill missing.
    published_day = data.get("date")
    if not published_day:
        gen_at = data.get("generated_at")
        if not gen_at:
            result["reason"] = "no date or generated_at on the published output, proceeding"
            return result
        try:
            dt = datetime.fromisoformat(str(gen_at).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError as e:
            result["reason"] = f"bad generated_at ({e}), proceeding"
            return result
        # The Boston day of the timestamp, never its UTC day: a post finished
        # at 9 PM ET is already tomorrow in UTC.
        published_day = dt.astimezone(ET).date().isoformat()
    result["published_day"] = published_day

    # A post filed for a day before that day had begun in Boston is premature:
    # it recapped a slate that was still being played. On 2026-11-23 a
    # 15:00 UTC slot delayed to 01:56 UTC filed "2026-11-24" at 8:56 PM ET
    # Monday, mid-Bruins/Celtics. Matching on `date` alone would have let it
    # block every real Tuesday run, so treat it as not-yet-published.
    premature = False
    gen_at = data.get("generated_at")
    if gen_at and not as_of:
        try:
            gdt = datetime.fromisoformat(str(gen_at).replace("Z", "+00:00"))
            if gdt.tzinfo is None:
                gdt = gdt.replace(tzinfo=timezone.utc)
            premature = gdt.astimezone(ET).date().isoformat() < published_day
        except ValueError:
            pass

    # A post for a LATER day than this run's (only an unpinned run can meet
    # one: a premature post, before its day starts in ET) must not be
    # overwritten by a re-run of the day before it.
    if published_day > run_day and not as_of:
        result["skip"] = True
        result["reason"] = (f"the published post is for {published_day}, ahead of this run's "
                            f"{run_day}; not re-running an earlier day")
    elif published_day == run_day and not premature:
        if data.get("_stale") or data.get("_fallback"):
            kind = "stale republish" if data.get("_stale") else "safe fallback"
            result["reason"] = f"{run_day} is published but as a {kind}, retrying"
        else:
            result["skip"] = True
            result["reason"] = (f"{run_day} is already published, so there is nothing to do "
                                f"(it is {result['now_et']} in Boston)")
    elif premature and published_day == run_day:
        result["reason"] = (f"the {published_day} post was generated {gen_at}, before that day "
                            "began in Boston, regenerating")
    else:
        result["reason"] = (f"the published post is for {published_day} and this run is for "
                            f"{run_day}, proceeding")
    return result


def _load(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        print(f"  published output not usable ({e})")
        return None
    return data if isinstance(data, dict) else None


def write_outputs(result: dict, now: datetime) -> None:
    """GITHUB_OUTPUT for the later steps; GITHUB_STEP_SUMMARY for a person."""
    gh_output = os.environ.get("GITHUB_OUTPUT")
    if gh_output:
        # Must be an explicit close/flush: the old `.open("a").write(...)` left
        # the handle to interpreter-shutdown GC, so a dropped write made skip
        # empty and the run regenerated the whole day instead of exiting in ~9s
        # (2026-07-24 16:14 UTC ran the full pipeline for 15 minutes).
        with Path(gh_output).open("a") as fh:
            if result["skip"]:
                fh.write("skip=true\n")
            fh.write(f"run_day={result['run_day']}\n")
            fh.write(f"reason={result['reason']}\n")
            fh.flush()
            os.fsync(fh.fileno())

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        verdict = "Skipped (no-op run)" if result["skip"] else "Brewing"
        lines = [
            f"### Freshness gate: {verdict}",
            "",
            "| | |",
            "|---|---|",
            f"| Run time | {now.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} "
            f"= {result['now_et']} |",
            f"| This run is for (Boston date) | {result['run_day']} |",
            f"| Published post is for | {result['published_day'] or 'unknown'} |",
            f"| Reason | {result['reason']} |",
            "",
        ]
        with Path(summary).open("a") as fh:
            fh.write("\n".join(lines) + "\n")


def main() -> int:
    now = datetime.now(timezone.utc)
    force = os.environ.get("FORCE", "").lower() == "true"
    as_of = os.environ.get("AS_OF_DATE", "")
    path = Path(os.environ.get("OUTPUT_PATH", DEFAULT_OUTPUT))
    data = None if force or not path.exists() else _load(path)
    result = decide(data, now, as_of=as_of, force=force)
    print(f"freshness gate at {now.isoformat()} ({result['now_et']} in Boston)")
    print(f"  this run is for {result['run_day']}; published post is for "
          f"{result['published_day'] or 'unknown'}")
    print(f"  {'SKIP' if result['skip'] else 'PROCEED'}: {result['reason']}")
    write_outputs(result, now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
