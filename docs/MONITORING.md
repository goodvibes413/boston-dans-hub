# Monitoring — how we know Dan is actually up

Three layers, each covering what the one before it structurally cannot.
The important idea: **a monitor that shares fate with the thing it watches
cannot report that thing being dead.** Each layer exists to break one more
shared-fate link.

| Layer | Runs where | Catches | Blind to |
|---|---|---|---|
| 1. In-job alerting (`morning_brew.yml`) | inside the pipeline job | steps that fail while the job runs | anything that stops the job from running; stale/fallback publishes (they exit 0) |
| 2. Content watchdog (`content_watchdog.yml`) | separate Actions job, on its own schedule | stale/fallback content, missed days (and dispatches the brew itself), failed Pages deploy — regardless of what the pipeline reported | runner starvation (it needs a runner too); GitHub's scheduler firing nothing, unless something outside GitHub dispatches it |
| 3a. External trigger (`external/watchdog-trigger`, a Cloudflare Worker) | outside GitHub; starts layer 2 | GitHub's scheduler running late or not at all | runner starvation; its own token expiring |
| 3b. External uptime check | outside GitHub entirely | everything above, including runner starvation | nothing in this system — but it is third-party and needs its own account |

**What is live (2026-12-29):** layers 1 and 2. 3a is written and tested but **not
deployed**: it needs the [setup steps](#setup-once-about-15-minutes) done by hand.
3b is not set up.

Layer 3 must run outside GitHub, or it would share the fate of what it watches. The
source for 3a is kept in this repo; it runs at Cloudflare.

---

## Layer 2 is also the brew's backstop

On 2026-12-04 **none** of the brew's five scheduled runs fired, nothing was
dispatched, and the watchdog's single 19:00 UTC slot (3 PM ET) could not have
helped before the afternoon anyway. This was not runner starvation: a push, a
pull request, a Pages build and Dependabot all got runners at 03:30 UTC. The
scheduler simply created no `schedule` runs for the repo after 20:05 UTC on the
3rd. Nothing in the repo had changed to cause it (no workflow edits since
2026-11-24, every workflow `active`).

So the watchdog now:

- **Runs on its own slots**: 11:15, 13:15, 16:17, 19:17 and 23:17 UTC. None is
  one of the brew's slots (07:53, 09:23, 10:53, 12:53, 14:53 UTC), none is on
  :00 or :30 (the scheduler's busiest minutes), and all are after 06:00 ET.
  The 11:15 and 13:15 morning slots were asked for on 2026-12-06 and only
  applied on 2026-12-09; until then they were 11:47 and 13:47.
- **Judges the Boston day**: the post's `date` against
  `pipeline_dates.today_et()`, the same day the brew's freshness gate uses.
  Before 03:00 ET yesterday's post still counts, because a late West Coast
  game may not be final. (It was 06:00 ET until 2026-12-09; see below.)
- **Says what it decided**: every run writes `DISPATCH: …` or
  `NO DISPATCH: …` with the reason to its log and job summary, and the dispatch
  step adds whether `gh workflow run` succeeded.
- **Acts on a missed day**: when no post exists for today, it runs
  `gh workflow run morning_brew.yml --ref main` with the job's `GITHUB_TOKEN`
  (`actions: write`; `workflow_dispatch` is exempt from the rule that
  GITHUB_TOKEN events start no runs) and opens or comments on a
  **"Morning Brew missed: YYYY-MM-DD"** issue (label `brew-missed`) that lists
  the brew's latest runs. No `force`, so the dispatch is safe to repeat: the
  freshness gate skips in seconds once today is published. The issue closes on
  the next healthy check.
- A stale or fallback day is not "missed" (it published, under today's date);
  it still gets the `content-stale` alert, and the brew's own later slots retry.

### 2026-12-03 to 12-09: every scheduled slot fired 8 to 14 hours late

The brew's 08:00 UTC slot fired near 16:45 UTC; its 11:00–15:00 UTC slots landed
between 21:00 and 04:00 UTC, the previous evening in Boston, and skipped because
that day was published. The watchdog's slots were delayed just as much. On
2026-12-09 its four runs (00:20, 01:53, 04:06, 07:40 UTC) were Dec 8's slots:
three found Dec 8 published (it was still Dec 8 in Boston), and the fourth,
2:40 AM ET, fell inside the old 06:00 ET grace window. At 08:11 UTC on Dec 8
(3:11 AM ET) the same window kept it from dispatching on a day that was in fact
missed. Hence the 03:00 ET grace. No change to a cron line pulls a delayed slot
earlier; only a dispatch from outside the scheduler does.

The external 2:53 AM ET dispatch that used to cover this (a Claude scheduled
task, "Morning Brew 3 AM kickoff", running `gh api -X POST
…/morning_brew.yml/dispatches`) last started a run on 2026-12-01. From Dec 2 to
Dec 5 its session could not dispatch: the GitHub MCP tools it was written for
were retired, and the `gh api` replacement was refused by that session's
permission check because no allow rule exists for it. It was switched off on
2026-12-05 and has not fired since.

### 2026-12-28: ten hours late again

No brew run started between Dec 27 19:15 UTC and Dec 28 18:13 UTC; Monday's post
published at 18:17 UTC (1:17 PM ET). The watchdog's 02:50 UTC run was still Dec 27 in
Boston, and its next was at 21:30 UTC. It then ran five times by 04:38 UTC, one for each
of the day's five slots, which fits slots delivered about ten hours late rather than
dropped. This is what the external trigger in layer 3 is for.

More watchdog slots do not help when the scheduler fires nothing at all, which is
what happened on 2026-12-04. For that, the watchdog takes `workflow_dispatch`, and
the layer-3 trigger below can start it with one API call.

---

## Why layer 3 is necessary

On 2026-07-24 and 2026-08-06 the Morning Brew job was never assigned a
runner: `runner_id: 0`, empty `runner_name`, no `steps` array at all, and
cancelled after ~15 minutes queued. Because no step executed, the
`if: failure() || cancelled()` issue-filing step could not run either. The
run showed red in the UI and produced no alert.

On 2026-08-06 the content watchdog's own first run was stranded the same
way, alongside an `ensure-labels` dispatch. **Three separate workflows,
none of which got a runner.**

A note on reasoning that turned out to be wrong, recorded so it is not
repeated: the watchdog was originally justified partly on being "a checkout
plus one stdlib script, far likelier to get scheduled than the 25-minute
pipeline." That is false. Queue admission is about obtaining a runner at
all; it is indifferent to how long the job would then hold one. GitHub
cannot know a job is cheap before running it. A 10-second job waits in the
same line as a 25-minute one.

So: **no workflow in this repository can alert on this repository failing to
get runners.** That is the gap layer 3 closes, and the only way to close it
is from outside GitHub Actions.

---

## Layer 3: the external check

### What to poll

```
https://goodvibes413.github.io/boston-dans-hub/data/daily_output.json
```

This is the file the site actually fetches, so polling it verifies the whole
chain end to end — pipeline ran, content published, Pages deployed, CDN
serving. Nothing else needs to be reachable.

### What "healthy" means

The response is JSON. Dan is healthy when **all** hold:

| Condition | Meaning if violated |
|---|---|
| `generated_at` is less than ~28 hours old | no publish happened today |
| `_stale` is absent or false | serving a previous day's content as a fallback |
| `_fallback` is absent or false | serving the "Dan's takin' the mornin' off" placeholder |

The 28-hour threshold matters. Publish slots run 08:00–15:00 UTC nominal,
but observed queue delays reach ~115 minutes, so a good day can legitimately
publish as late as ~17:00 UTC. A 24-hour window would false-alarm on the
normal spread between an early publish one day and a late one the next.
28 hours absorbs that and still fires well within a day of a genuine miss.

### Option A — UptimeRobot (free tier, no code)

Free plan allows keyword monitors on a 5-minute interval, which is far more
often than needed; 30 or 60 minutes is plenty.

1. New monitor → type **Keyword**
2. URL: the `daily_output.json` URL above
3. Keyword: `"_fallback"` → alert **when keyword exists**
4. Add a second monitor, same URL, keyword `"_stale"` → alert when it exists

This catches degraded publishes but **not** a missed day, because a missing
key is not a keyword match and UptimeRobot cannot compare timestamps. Pair
it with Option B, or treat it as partial coverage.

### Option B — any scheduled runner you control (complete coverage)

Anywhere that is not GitHub Actions: a cron job on a always-on box, a free
Cloudflare Worker on a Cron Trigger, a Val Town scheduled val, a Deno Deploy
cron. The check is small enough to inline:

```python
#!/usr/bin/env python3
"""Alert if Boston Dan is not serving current content. Run once or twice
daily from anywhere that is NOT GitHub Actions."""
import json
import sys
import urllib.request
from datetime import datetime, timezone

URL = "https://goodvibes413.github.io/boston-dans-hub/data/daily_output.json"
MAX_AGE_HOURS = 28  # see rationale above

req = urllib.request.Request(URL, headers={"Cache-Control": "no-cache"})
with urllib.request.urlopen(req, timeout=30) as resp:
    data = json.loads(resp.read().decode())

problems = []
raw = data.get("generated_at")
if not raw:
    problems.append("no generated_at field")
else:
    gen = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if gen.tzinfo is None:
        gen = gen.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - gen).total_seconds() / 3600
    if age > MAX_AGE_HOURS:
        problems.append(f"content is {age:.1f}h old (limit {MAX_AGE_HOURS}h)")

if data.get("_stale"):
    problems.append(f"stale republish: {data.get('_stale_reason', 'unknown')}")
if data.get("_fallback"):
    problems.append("serving SAFE_FALLBACK")

if problems:
    print("DAN IS DOWN: " + "; ".join(problems))
    sys.exit(1)
print(f"ok — published {raw}")
```

Wire the non-zero exit to whatever notifies you (email, Pushover, a Slack
webhook). Stdlib only, no dependencies, same as the rest of this project.

### The external trigger: it restarts things, not just alerts

`external/watchdog-trigger/` is a Cloudflare Worker (free plan) that sends one API
call at **07:30, 09:00 and 11:00 ET**, all year:

```
POST /repos/goodvibes413/boston-dans-hub/actions/workflows/content_watchdog.yml/dispatches
{"ref":"main"}
```

That starts the watchdog, which dispatches the brew if today has not published. On a
healthy day it only confirms that. It is the one path that does not wait for GitHub's
scheduler. It still needs GitHub to hand out a runner, so it does not cover runner
starvation, and it does not alert anyone by itself.

**Status, 2026-12-29: code ready, NOT deployed.** It goes live once the steps below
are done by hand; change this line to the go-live date then.

#### Setup (once, about 15 minutes)

1. **Merge first.** The job-summary line that confirms the trigger only exists once
   this code is on `main`.
2. **Create the token.** GitHub → profile picture → Settings → Developer settings →
   Personal access tokens → Fine-grained tokens → Generate new token.
   - Name: `boston-dan-watchdog-trigger`. Resource owner: `goodvibes413`.
   - Expiration: the longest you are comfortable with. Put the date in your calendar:
     when it expires, the trigger stops.
   - Repository access: **Only select repositories** → `boston-dans-hub`.
   - Repository permissions: **Actions → Read and write**. Metadata: read-only is
     added automatically. Nothing else.
   - Generate, and copy the token. GitHub shows it once.
3. **Test the token** (optional; this starts a real watchdog run). In a terminal, paste
   the token at the prompt so it stays out of your shell history:

   ```
   read -rs GH_DISPATCH_TOKEN
   curl -fsS -X POST -w '%{http_code}\n' \
     -H "Authorization: Bearer $GH_DISPATCH_TOKEN" \
     -H "Accept: application/vnd.github+json" \
     https://api.github.com/repos/goodvibes413/boston-dans-hub/actions/workflows/content_watchdog.yml/dispatches \
     -d '{"ref":"main"}'
   ```

   A 2xx is success. 401 means a bad token; 403 or 404 means the wrong repository or
   permission.
4. **Create a free Cloudflare account** at dash.cloudflare.com if you have none. No
   domain and no card needed.
5. **Deploy the Worker** from a checkout of `main` (needs Node.js):

   ```
   cd external/watchdog-trigger
   npx wrangler login                          # opens the browser
   npx wrangler deploy                         # uploads worker.js and its cron times
   npx wrangler secret put GH_DISPATCH_TOKEN   # paste the token at the prompt
   ```

   The token lives only there, encrypted. Never put it in `wrangler.toml` or this repo.

   Without Node.js, use the dashboard: Workers & Pages → create a Worker named
   `boston-dan-watchdog-trigger`, replace its code with `worker.js` and deploy. In its
   Settings, add `GH_DISPATCH_TOKEN` under Variables and Secrets with type **Secret**,
   then add both cron lines from `wrangler.toml` under Triggers → Cron Triggers
   (`30 11,12 * * *` and `0 13-16 * * *`).

The Worker fires six times a day because Cloudflare crons are UTC only. It sends the
call on the three that are 07:30, 09:00 and 11:00 in Boston and drops the others, so
nothing changes at daylight saving.

#### Is it alive?

- **GitHub:** every watchdog job summary has a **Last external dispatch** line with the
  time and age. Past 24 hours it says the trigger looks dead. GitHub records a manual
  "Run workflow" the same way, so that counts as a dispatch too.
- **Cloudflare:** the Worker → Settings → Trigger Events → View events. A refused call
  is a failed event; its log has GitHub's status code. New Workers can take up to 30
  minutes to show events.

To rotate the token, generate a new one and run the `secret put` command again. To
switch the trigger off, delete the Worker and revoke the token.

### Recovery

Whatever fires, the fix is the same — re-run the pipeline once Gemini and
GitHub capacity are both healthy:

```
gh workflow run "Morning Brew — Daily Dan Commentary" --ref main -f force=true
```

---

## Deliberately not done

**Reducing the cron slots.** The 15:00 UTC slot is the one that keeps
getting stranded, and by that hour the day's content has published every
time in the observed sample — so it is tempting to drop it. Left alone for
now because it is genuinely the last safety net on a day when Gemini is
down all morning, and the cost of keeping it is cosmetic red X's rather than
anything readers see. Revisit if the noise becomes annoying enough to
outweigh that.

**Alerting on the red X itself.** GitHub notifies on failed runs already.
The problem was never missing notifications for runs that fail — it was runs
that fail *without running*, and content that degrades while every run stays
green. Layers 2 and 3 target those.
