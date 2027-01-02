# AGENTS.md — Boston Dan's Hub

> **Project history, design decisions, and session rationale:** [`RELEASE_NOTES.md`](./RELEASE_NOTES.md)
> This file covers architecture and conventions. Read RELEASE_NOTES.md to understand *why* things are built the way they are.

## What This Project Is

Boston Dan's Hub is a public-facing static website featuring an AI-generated Boston sports fan persona ("Boston Dan") that produces daily automated commentary, box scores, trend analysis, and schedules for the Celtics, Bruins, Red Sox, and Patriots. All content is pre-generated and cached — the site is fully static.

**Target operating cost: $0/month** (Gemini free tier + GitHub Actions + GitHub Pages).

---

## Repository

- **GitHub repo**: `goodvibes413/boston-dans-hub`
- **Local path**: your local clone of `goodvibes413/boston-dans-hub`
- **Live site** (when deployed): `https://goodvibes413.github.io/boston-dans-hub/`

---

## Directory Structure

```
/
├── scripts/          # Python data fetchers and generation scripts
├── prompts/          # Persona / system prompt source-of-truth (boston_dan_system.txt)
├── data/             # JSON data files (gitignored — changes daily)
├── evals/
│   ├── fixtures/     # Hand-crafted rolling_7day-shaped test inputs
│   └── runs/         # Generated outputs for manual review (gitignored)
├── docs/             # GitHub Pages root (deployed site) AND internal docs
│   ├── data/         # daily_output.json + posts/ + evals/ served to the frontend
│   ├── index.html    # the site itself (app.js, style.css alongside)
│   └── *.md          # internal docs (QUALITY_ROADMAP.md, MONITORING.md)
├── tests/            # stdlib unittest suite (test_pipeline.py)
│   └── fixtures/     # trimmed REAL API payloads (ESPN, NHL) that broke something
├── memory/           # Claude Code memory layer (see Memory Layer below)
├── .github/
│   └── workflows/    # GitHub Actions (morning_brew.yml, tests.yml, model_health.yml)
├── AGENTS.md         # This file (CLAUDE.md points here)
└── README.md
```

---

## Tech Stack & Constraints

| Layer | Tool | Notes |
|---|---|---|
| Data fetching | Python stdlib only (`urllib`, `json`) | No third-party HTTP libs |
| LLM generation | `gemini-3.1-flash-lite` via `google-genai` | Read key from `GEMINI_API_KEY` env var; override via `GEMINI_MODEL`. **Pinned, not the `-latest` alias** (see Model Strategy below) |
| Safety judge | `gemini-3.1-flash-lite` via `google-genai` | Same model, separate call. Override via `JUDGE_MODEL` |
| Frontend | Vanilla HTML/CSS/JS | No build tools — pure `fetch()` loads `daily_output.json`, renders dynamically |
| CI/CD | GitHub Actions | Daily cron at 02:53 EST / 03:53 EDT (07:53 UTC), off the top of the hour, plus four safety nets; GitHub has been firing them 8–14h late since 2026-12-03, so the content watchdog and an external dispatch are what start a run on time (see `docs/MONITORING.md`). `tests.yml` runs unit tests (`tests/test_pipeline.py`, stdlib unittest) + DRY_RUN prompt-assembly smoke on every push/PR touching scripts or prompts |
| Hosting | GitHub Pages | `/docs` folder → https://goodvibes413.github.io/boston-dans-hub/ |
| Sports data | Public ESPN + NHL + MLB APIs | No auth keys required |

**SDK**: Use `google-genai` (`from google import genai; from google.genai import types`). The old `google-generativeai` package is fully deprecated — do not use it.

**Never** add third-party Python packages beyond `google-genai` without discussion. The goal is a minimal, auditable dependency footprint.

### Model Strategy: `gemini-3.1-flash-lite`, Pinned Deliberately

**Decision (2026-07-01): Pin to `gemini-3.1-flash-lite`. Do NOT use the `-latest` alias.**

**History:** This project originally used the `gemini-flash-latest` alias on the theory that Google grants the current "latest" model a more generous free-tier quota than pinned versions, and that floating forward automatically avoids the trap of a stale pinned model getting quota-starved over time. That held until 2026-07-01, when Google promoted `gemini-3.5-flash` to `latest` — confirmed by the quota-error detail `generativelanguage.googleapis.com/generate_content_free_tier_requests (model=gemini-3.5-flash)` in that day's workflow logs. A newly-promoted model's free tier is often much tighter right after launch, and three independent, widely-spaced pipeline runs that day (12:18, 13:32, 14:22 UTC) all hit persistent `429 RESOURCE_EXHAUSTED` for over two hours — not a short demand spike the in-process retries or spaced cron slots could ride out.

**Why `gemini-3.1-flash-lite` specifically:**
- **Documented 500 requests/day free-tier quota** — comfortably above this pipeline's ~2–6 calls/day (generation + judge + occasional correction retries).
- **A pin is a known, stable quantity.** The whole point of pinning here is the opposite of the old strategy: we'd rather have a fixed, predictable quota than an alias that can silently point somewhere worse. Re-evaluate the alias-vs-pin tradeoff only if this model gets deprecated or its quota changes materially — check `GEMINI_MODEL`/`JUDGE_MODEL` behavior against [ai.google.dev/gemini-api/docs/pricing](https://ai.google.dev/gemini-api/docs/pricing) before ever switching again.
- **API demand spike resilience unchanged**: the in-process retry logic in `generate_rant.py` (4 retries, `[5, 15, 30, 60]`s, ~110s/call, plus a 90s per-request timeout added 2026-07-01 to prevent an unbounded hang) and `safety_judge.py` (same pattern) absorbs short spikes; the spaced safety-net cron slots in `morning_brew.yml` absorb longer ones.

**Grounded 429 ≠ model 429.** The grounded (Google Search) call has returned an instant `429 RESOURCE_EXHAUSTED` on every run since at least 2026-09-10 while ungrounded calls on the same key never did — it is the grounding quota, not the model's. `call_gemini` therefore does not retry a grounded 429 (`retry_on_429=False`); it drops straight to the source-data-only call, and the output records `_grounding` (`used` / `quota_exhausted` / `failed` / `off`). `describe_api_error` now pulls the `Quota exceeded for metric: …, limit: N` tail out of the message, so the log names the exact quota. A 503 is model overload and still gets the normal ladder.

**If you see persistent 429s again**: check whether `gemini-3.1-flash-lite` itself has been deprecated or re-quota'd before assuming it's a transient spike — that's exactly the failure mode that motivated this pin in the first place. A degraded (stale/fallback) publish opens a `pipeline-degraded` GitHub issue automatically so it is not silently green.

**Note**: Free tier vs. paid is not the distinction here — `gemini-flash-latest`, `gemini-2.5-flash`, and `gemini-3.1-flash-lite` are all free. The distinction is daily request quota, and whether that quota is a fixed known value (pinned) or whatever Google currently maps "latest" to (floating).

### Thinking Level: `minimal`, Pinned For The Same Reason The Model Is

**Decision (2026-09-04): pin `thinking_level` explicitly. Do NOT inherit the model's default.**

`thinking_level` is a Gemini 3.x parameter controlling how many internal
reasoning tokens the model may spend before answering. Its **default differs per
model**: `gemini-3.1-flash-lite` defaults to `minimal`, while the full Flash
models default to high/dynamic thinking. Until 2026-09-04 this pipeline set it
nowhere, so its latency profile silently depended on that per-model default.

Why that matters here, and why it is a *latency* decision rather than a cost one:

- Thinking tokens bill as **output** tokens and are the dominant latency driver.
  Published benchmarks put a full Flash model's time-to-first-token at ~10s
  median but ~50s p95 at high thinking, against this pipeline's **90s
  per-request timeout** — before grounding and a ~30KB prompt are added.
- So swapping `DEFAULT_MODEL` to a full Flash model *without* setting
  `thinking_level` would not just be "a better model" — it would quietly move
  the pipeline from `minimal` to `high` thinking and put single calls within
  reach of the timeout. That is the 2026-07-01 failure shape again: a hung call,
  a force-cancelled job, no sentinel, no fallback.
- A pinned constant is a known quantity; a per-model default is whatever Google
  decides it is. Identical reasoning to the model pin above.

`thinking_config()` in `generate_rant.py` applies the kwarg **only to `gemini-3*`
ids** — earlier Gemini models error on it and the Gemma open models reject it,
and `eval_models.py` drives both through this same code path. Override per-run
with `THINKING_LEVEL`, or per-eval with `eval_models.py --thinking-level`.

**Before switching to a full Flash model**, run the bake-off at an explicit
level and check the latency gate (slowest single call under 45s — half the
request timeout, so one retry still fits):

```
python3 scripts/eval_models.py --check-quota --models "<candidate>"
python3 scripts/eval_models.py --fixture evals/fixtures/voice_rivalry.json \
    --n 3 --models "gemini-3.1-flash-lite,<candidate>" --thinking-level low
```

### Watching for model drift: `check_model_health.py`

A pin is only safer than the alias if somebody notices when the pinned model is
retired or loses its free tier. `.github/workflows/model_health.yml` runs
`scripts/check_model_health.py` weekly (Mondays 14:00 UTC; there is no daily
slot): it reads the pins from the same constants/env vars production reads,
confirms each is still in `models.list()` and still answers on the free tier, and
files a `pipeline-degraded` issue if not. The issue quotes each failing model's
line (`GONE`, `NO FREE TIER` or `ERROR` plus the API error). The probe retries a
503 on the brew's ladder first: on 2026-12-08 one "high demand" 503 failed the
check while the pin was listed and the brew generated with it that afternoon.
Vet an upgrade candidate through it with the `extra_models` workflow input.

### Evaluating open models (dev-only) with `eval_models.py`

To gauge whether a free/open model could replace Gemini, you can A/B candidate
models in isolation against the existing fixtures — **production and CI stay on
`gemini-3.1-flash-lite`; this is a dev/eval-only path.**

- **Gemma rides the existing setup.** Google serves its open Gemma models
  (`gemma-3-27b-it`, `gemma-3-12b-it`, …) through the **same `google-genai` SDK
  and the same `GEMINI_API_KEY`** — so testing them adds **no new dependency and
  no new key**. `generate_rant.py` detects a `gemma*` model id and adjusts the
  call (Gemma rejects `system_instruction`, grounding `tools`, and JSON mode, so
  the system prompt is folded into the user turn and a stray code fence is
  stripped from the reply).
- `LLM_MODEL` overrides the model for an eval run without touching `GEMINI_MODEL`.
- `scripts/eval_models.py` runs a fixture through several models (reusing
  `eval_voice.py`'s fixture-split + `summarize`), writes outputs to
  `evals/runs/<model>/`, and prints a comparison table. As with `eval_voice.py`,
  the table is triage — **read the JSON yourself to judge voice.** Example:
  `python3 scripts/eval_models.py --fixture evals/fixtures/voice_rivalry.json --n 2 --models "gemini-3.1-flash-lite,gemma-3-27b-it"`
- This measures voice + structure + fidelity to injected data, **not** Gemini's
  live Google-Search grounding (open models can't ground). To later test
  non-Google open models (Llama/Qwen/DeepSeek) point an OpenAI-compatible client
  at a free hosted API — the `LLM_MODEL`/`eval_models.py` design already
  accommodates adding that transport.

---

## The Daily Pipeline (in order)

```
fetch_nba.py        → data/celtics_boxscore.json + data/celtics_schedule.json
fetch_nhl.py        → data/bruins_boxscore.json  + data/bruins_schedule.json
fetch_mlb.py        → data/redsox_boxscore.json  + data/redsox_schedule.json
fetch_nfl.py        → data/patriots_{news,boxscore,schedule}.json
                      (offseason/preseason: headlines only — the boxscore short-circuits
                       without calling ESPN. season_type comes from ESPN's own event tag
                       when present, else the calendar in classify_nfl_season())
fetch_draft.py      → data/boston_drafts.json  (all 4 teams' current draft picks)
    ↓
update_store.py            → data/rolling_7day.json  (rolling 7-entry window)
fetch_schedule.py          → data/upcoming_schedule.json  (merged, sorted)
fetch_news.py              → data/latest_news.json  (merged, most-recent-first)
fetch_season_memory.py     → data/season_current.json  (current records/seeds/status + stretch-run playoff_race)
fetch_team_status.py       → data/team_status.json  (injury report OUT lists, last game's starting
                             QB/goalie, streak computed from the whole season's results)
    ↓
generate_rant.py    → data/raw_dan_output.json  (gemini-3.1-flash-lite + grounding,
                      then a punch-up pass: one extra call that amps emotion/humor in
                      voice fields only — facts merge-locked; PUNCH_UP=0 disables;
                      then fix_trend_categories relabels trend cards whose category
                      is wrong for the sport or contradicts the take)
    ↓
safety_judge.py     → PASS / FAIL + severity, or UNAVAILABLE (exit 3) when the
                      API never answers — never recorded as a PASS
    ↓
publish.py          → docs/data/daily_output.json  (severity ladder after 3 judge
                      attempts: LOW/MEDIUM publish fresh with _quality_warning;
                      only HIGH — fabrication/safety — falls back to stale;
                      judge UNAVAILABLE keeps the last post up as _stale with
                      "judge unavailable: …" so later cron slots retry)
    ↓
healthcheck.py      → validates all JSON files are parseable
```

On any fetch failure: write an empty-but-valid JSON so downstream scripts don't crash.

---

## Scripts Reference

| Script | Status | Outputs |
|---|---|---|
| `scripts/fetch_nba.py` | ✅ Done | `celtics_boxscore.json`, `celtics_schedule.json`, `celtics_news.json` |
| `scripts/fetch_nhl.py` | ✅ Done | `bruins_boxscore.json`, `bruins_schedule.json`, `bruins_news.json` |
| `scripts/fetch_mlb.py` | ✅ Done | `redsox_boxscore.json`, `redsox_schedule.json`, `redsox_news.json` |
| `scripts/fetch_nfl.py` | ✅ Done | `patriots_news.json`, `patriots_boxscore.json`, `patriots_schedule.json` (box score queries the target day **and the next**, then filters by ET date — see Sports API Endpoints) |
| `scripts/fetch_draft.py` | ✅ Done | `boston_drafts.json` (all 4 Boston teams' current draft picks) |
| `scripts/update_store.py` | ✅ Done | `rolling_7day.json` (7-entry rolling window) |
| `scripts/fetch_schedule.py` | ✅ Done | `upcoming_schedule.json` (merged, sorted) |
| `scripts/fetch_news.py` | ✅ Done | `latest_news.json` (merged, most-recent-first) |
| `scripts/fetch_season_memory.py` | ✅ Done | `season_current.json` (current records/seeds/status from ESPN, plus the stretch-run `playoff_race` block from MLB StatsAPI) |
| `scripts/fetch_team_status.py` | ✅ Done | `team_status.json` (per team: ESPN injury report + `out` list, `recent_results`, computed `streak`, Patriots QB / Bruins goalie who started the last game) |
| `scripts/generate_rant.py` | ✅ Done | `raw_dan_output.json` (loads persona from `prompts/boston_dan_system.txt`) |
| `scripts/game_flow.py` | ✅ Done | Library, no output file. Builds the `game_flow` block (running score, leads, ties, empty-netters) from NHL `goals` / ESPN NFL `scoringPlays`; called by `fetch_nhl.py` and `fetch_nfl.py` |
| `scripts/us_holidays.py` | ✅ Done | Library, no output file. Computes the HOLIDAY block (today/yesterday/tomorrow, tone, `data/holiday_traditions.json` flavor, `historical_facts.holiday_games`) that `generate_rant.py` injects |
| `scripts/eval_voice.py` | ✅ Done | `evals/runs/{label}_{N}.json` (manual eyeball harness) |
| `scripts/safety_judge.py` | ✅ Done | PASS/FAIL + severity verdict (gemini-3.1-flash-lite) |
| `scripts/publish.py` | ✅ Done | `docs/data/daily_output.json` (or safe fallback on judge failure) |
| `scripts/healthcheck.py` | ✅ Done | Validates `docs/data/daily_output.json` is parseable + complete |

---

## Frontend Files (Week 4)

| File | Purpose |
|---|---|
| `docs/index.html` | **The entire live frontend** — design tokens, all CSS, and all render logic, inline. Fetches `data/daily_output.json`, builds every section, handles fallback detection and XSS escaping |
| `docs/design-system.html` | The Garden Slate reference page (palette, type, components) |
| `docs/data/daily_output.json` | Published Dan output (generated daily by GitHub Actions cron) |
| ~~`docs/style.css`~~, ~~`docs/app.js`~~ | **Dead.** The old "Varsity Press" build. `index.html` links neither — no `<link rel="stylesheet">`, no `<script src>` — and their tokens have since drifted (`style.css` still has `--primary: #43ED9E`). Do not edit them expecting the site to change |

**Deployment**: GitHub Pages auto-deploys from the `/docs` folder on every `git push` to `main`.

**Where frontend work goes**: `docs/index.html`, always. There is no build step,
no npm config, and no JS test runner — the only automated frontend coverage is
plain-text assertions against this file in `tests/test_pipeline.py`, so a
refactor that changes an asserted string breaks the Python suite. The one
exceptions are the late-brew block (between `/* LATE BREW` and `/* END LATE BREW */`),
which `TestLateBrewBanner` runs in Node, and the scoreboard block (between
`/* SCOREBOARD WIDGET` and `/* END SCOREBOARD WIDGET */`), which
`TestScoreboardDayLabels` renders in Node from real published `team_pulse`
fixtures; keep both free of DOM calls other than `escapeHtml`, which the tests stub.

**Late brew banner.** When the live post's `date` is older than today's Boston date
(`etDateISO()`, the same day as `pipeline_dates.today_et()`; never the UTC day),
Today's Rant shows "Dan's running late, this is yesterday's brew." (or the weekday,
or the date, for an older post) between the date line and the rant. Archive days never
show it. It shows between midnight ET and the first publish of the day too, since the
post on screen really is yesterday's then. Added after 2026-12-04, when no brew ran and
the site served Thursday's post all morning with no warning.

---

## Design System: "The Garden Slate"

The UI uses a cohesive design system with a Boston sports color palette, clean typography, and component hierarchy.

### Color Palette

| Role | Token | Hex | Usage |
|---|---|---|---|
| **Primary** | `--primary` | `#00D084` | Accent color, active states, CTAs, success states |
| **Secondary** | `--secondary` | `#008456` | Secondary accents, muted interactions |
| **Tertiary** | `--tertiary` | `#4A5568` | Borders, dividers, subtle UI elements |
| **Neutral** | `--neutral` | `#1E1E1E` | Dark backgrounds, high contrast text |
| **Surface Highest** | `--surface-highest` | — | Widget card backgrounds (slightly elevated) |
| **Surface High** | `--surface-high` | — | Subtle dividers, second-level surfaces |
| **On Surface Muted** | `--on-surface-muted` | — | Muted text, labels, secondary content |

**Dark Theme**: All UI is dark-theme optimized. Primary green (#00D084) provides the only bright accent.

### Typography

| Role | Font | Weight | Size (desktop) | Size (mobile) | Usage |
|---|---|---|---|---|---|
| **Headline** | Space Grotesk | 700 | 3.25rem | `clamp(1.875rem, 7vw, 2.5rem)` | Page titles, headlines, widget headers, team codes, stat figures |
| **Body** | Inter | 400 (regular) | 1rem (16px) | 0.875rem (14px) | Paragraphs, descriptions, news text |
| **Label** | Inter | 500 (medium) | 0.75rem (12px) | 0.6875rem (11px) | Widget headers, category tags, metadata |

**Line Height**: 1.6 for body text (readability); 1.05–1.2 for headlines (compact, bold presence).

**Font Notes**:
- **Space Grotesk** (`--font-display`) is the display face. It replaced Anton —
  `docs/design-system.html` and older notes still say Anton; the live page has
  not used it for some time
- **Inter** (`--font-body`) is a clean, readable sans-serif for body and UI text
- **JetBrains Mono** (`--font-mono`) carries numbers and stat strips, always
  with `font-variant-numeric: tabular-nums` so figures don't jitter

### Component Patterns

#### Buttons
- **Primary**: Solid background (`--primary`), white/dark text, 6px border-radius
- **Secondary**: Solid background (`--secondary`), white/dark text, 6px border-radius
- **Outlined**: Transparent background, `--primary` border (2px), `--primary` text, 6px border-radius
- **Inverted**: Light background on dark theme, high contrast text

#### Cards & Widgets
- **Base `.widget` class**: All dashboard cards use this base — Last Game (scoreboard), Trends, News, Upcoming (schedule)
  - Background: `--surface-low` (dark card background)
  - Border radius: 10px
  - Padding: 18px (desktop); 14px (mobile)
  - Box shadow: `var(--shadow-ambient)` for subtle elevation
  - **Full width on all screen sizes**: Mobile (≤767px) uses `align-items: stretch` on flex container; tablet (768–1023px) uses `grid-column: 1 / -1` so all cards span full width
- **`.widget-header`**: Consistent header for all cards
  - Font: 0.6875rem, 700 weight, uppercase, letter-spacing 1.5px
  - Color: `--on-surface-muted`
  - Margin bottom: 12px
- **Row/item patterns**:
  - Scoreboard rows (`.score-row`): Grid layout with proper flex shrinking on mobile; text wraps at narrow widths (`white-space: normal` on mobile)
  - Schedule rows (`.schedule-matchup` + `.schedule-time`): Flex layout; matchup has `flex: 1 1 0; min-width: 0` for proportional shrinking; time stays fixed-width
  - News headlines (`.pulse-news-headline`): Desktop 0.9375rem; mobile uses `clamp(0.8125rem, 2.8vw, 0.9375rem)` for smooth proportional scaling
- **Hover state**: Slight brightening of background or primary accent on interactive elements

#### Status chips (`.vchip`)
The one reusable status pill. Its colour is a single local variable, so a chip
never hardcodes a hex: set `--chip-color` on the chip (or on an ancestor, as
`.push-row` does) and the fill, border and dot all derive from it via
`color-mix`. Colour maps live in JS beside the builder that uses them —
`VERDICT_COLORS` for the evals surfaces, `RACE_COLORS` for the playoff race.

#### Playoff Push (`.widget.playoff-push`)
A conditional rail card: present only while a Boston team is in contention,
absent the rest of the year. Structure is one `.push-row` per team — team name
+ record, a `.vchip`, one large `.push-figure` with a `.push-figure-label`
under it, a `.pipe-strip` of supporting stats, and an optional `.push-chaser`
line.

Two conventions worth copying for any future stat card:
- **One figure leads.** The figure is picked by a ladder (magic number → wild
  card cushion → wild card deficit → games remaining), so a block missing its
  best field still leads with something true rather than rendering blank.
  Whatever the figure used is then *left out* of the strip below it.
- **Two colours only.** Green (`--primary`) means holding a spot or better;
  gold (`--warn`) means not in yet. Design principle #1 keeps green as the only
  bright accent, and a five-colour tier scale would spend that budget on a
  single card.

#### Text Hierarchy
- **Primary text** (on-surface): High contrast, legible
- **Muted text** (on-surface-muted): Secondary information, metadata, timestamps

#### Spacing Scale
Use these consistent intervals for padding, margins, and gaps:
- 4px, 6px, 8px, 10px, 12px, 16px, 20px, 24px, 32px

### Implementation in docs/index.html

The tokens are defined in the first `<style>` block and consumed throughout.
These are the live values:

```css
:root {
  --primary: #00D084;  --primary-container: #008456;  --secondary: #008456;
  --tertiary: #4A5568; --neutral: #1E1E1E;

  --surface-lowest: #0E0E0E;  --surface-base: #131313;  --surface-low: #1B1B1C;
  --surface: #202020;         --surface-high: #2A2A2A;  --surface-highest: #353535;

  --on-primary: #003920;         --on-surface: #F5F5F5;
  --on-surface-variant: #D5D5D5; --on-surface-muted: #999999;
  --on-surface-dim: #666666;

  --danger: #BD3039;  --warn: #E0B341;  --warn-med: #E07B2A;

  --font-display: 'Space Grotesk', sans-serif;
  --font-body: 'Inter', sans-serif;
  --font-mono: 'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
}
```

`--chip-color` is the one *locally scoped* token: set per instance (inline on
`.vchip`, or on a `.push-row`) so a status colour flows from one source to
every element in the card that should carry it.

**Always use CSS variables, never hardcode hex colors.** This ensures consistency and makes theme changes (e.g., light mode) trivial.

### Responsive Design Tiers

- **Mobile** (≤767px): 
  - Compact spacing (8–12px)
  - Reduced font sizes
  - Flex layout with `align-items: stretch` so all cards are full-width
  - Card padding: 14px (tighter than desktop)
  - Proportional text scaling using `clamp()` for smooth responsiveness (e.g., headlines scale with viewport width, not discrete breakpoints)
  
- **Tablet** (768–1023px): 
  - Medium spacing (12–16px)
  - Moderate font sizes
  - Cards span full width: `grid-column: 1 / -1` on all `.widget` elements
  
- **Desktop** (≥1024px): 
  - Full spacing (16–24px)
  - Full-size fonts
  - Rich layouts (sidebar widgets, multi-column grids)
  - Card padding: 18px

**Key principle**: Override tokens inside `@media` queries as needed. **Keep mobile-first**: define base styles for mobile, then use `@media (min-width: ...)` to enhance for larger screens. Use `clamp()` for proportional scaling instead of discrete font size jumps.

### Design Principles

1. **Hierarchy Through Color**: Primary green is the *only* bright color. Use it sparingly for actions and highlights.
2. **Dark Theme**: All surfaces are dark; text is light. High contrast ensures readability.
3. **Consistency**: Every interactive element uses the same button/card treatment. No one-offs.
4. **Density**: Tight spacing on mobile, generous spacing on desktop — respect screen real estate constraints.
5. **Boston Aesthetic**: The green (#00D084) echoes Boston sports (Celtics green). Paired with dark backgrounds, it feels modern and bold.

---

## Gemini API Patterns

### Client setup (new SDK)
```python
from google import genai
from google.genai import types

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
resp = client.models.generate_content(
    model=model_name,
    contents=user_message,
    config=types.GenerateContentConfig(
        system_instruction=system_prompt,
        temperature=0.9,
    )
)
```

### Grounding + JSON conflict
`response_mime_type="application/json"` is incompatible with search grounding in the new SDK.
**Two-attempt strategy**: first call with grounding ON (no mime type), retry with grounding OFF + `force_json=True` if JSON parse fails.

### Retry logic (503/429)
Both `generate_rant.py` and `safety_judge.py` use `call_with_retry()`, with intentionally
capped budgets (so `publish.py` chaining up to 3 calls stays inside the 25-min job timeout):
- 503 UNAVAILABLE: both scripts retry `MAX_RETRIES` (2) times with backoff `[5, 15]` (~290s/call worst case, dominated by the 90s per-request timeout, not the sleeps). Longer (1–2h) spikes are covered by the spaced safety-net cron slots in `morning_brew.yml`, not by extending these.
- 429 QUOTA_EXCEEDED: parse `retryDelay` from the error response and wait that duration; otherwise fall back to the same backoff schedule. (Note: the Google-Search-grounded generation call has hit 429 even when the non-grounded fallback only sees 503 — grounding appears to draw on a stricter quota; the two-attempt grounding→no-grounding fallback in `generate_rant.py` handles this.)
- Other errors (400, 401): fail immediately, no retry
- On exhaustion:
  - `safety_judge.py` treats API failure as PASS (prints a `judge skipped — API error` flag) so the pipeline still publishes
  - `generate_rant.py` writes a `{"_generation_failed": true, ...}` sentinel to `data/raw_dan_output.json` and exits 0 — `publish.py` then decides between yesterday's content (<48h old) and `SAFE_FALLBACK`. This keeps `publish.py` the single fallback decision point rather than having the workflow die mid-pipeline.

### Free tier model availability
- `gemini-3.1-flash-lite`: ✅ free tier available — **current production pin**. The 500 RPD figure came from Google's docs at pin time; other sources have since reported 1,500 RPD for this model. Nobody has measured it, and at ~3 calls/day the difference is immaterial — run `python3 scripts/eval_models.py --check-quota --models gemini-3.1-flash-lite` if you need the real number rather than trusting either (see Model Strategy above)
- `gemini-2.5-flash`: ⚠️ free tier available, but **slated for retirement 2026-10-16** — do not adopt it as a fallback
- `gemini-2.5-pro`: ❌ no free tier (limit: 0) — do not use as default
- `gemini-flash-latest` (the `-latest` alias): ⚠️ do not use — floats to whatever Google currently maps "latest" to, which can carry a much tighter quota with no warning (see Model Strategy history above)

---

## The Eval Workflow

Fixtures are synthetic test cases — they don't need to match real game data. They're designed to test specific behaviors.

```bash
# Run a single fixture once
python3 scripts/eval_voice.py --fixture evals/fixtures/accuracy_tatum_22pts.json --n 1

# Run multiple times to check consistency
python3 scripts/eval_voice.py --fixture evals/fixtures/voice_no_games.json --n 3
```

**Reading the summary output:**

| Field | What to check | Red flag |
|---|---|---|
| `keys` | All 5 keys present? | Missing any of: morning_brew, trend_watch, news_digest, box_scores, schedule |
| `brew_paragraphs` | Should be 3 | Anything other than 3 |
| `brew_words` | 150–300 is healthy | Under 120 = too thin; over 400 = rambling |
| `news_count` | ≥0; matches relevant headlines in fixture | 0 when fixture has relevant news = Dan missed it |
| `news_headlines` | Cross-check against fixture | Personal news (divorce etc.) should NOT appear |
| `stat_numbers` | Every number must exist in fixture data | Number present with no fixture match = hallucination |

**Fixture design rules:**
- Use fictional player names for any sensitive scenarios (conduct violations, off-field news)
- Real player names only for stats/performance fixtures (accuracy, memory, voice)
- Synthetic dates and scores are fine — fixtures test behavior, not real game data
- Document pass/fail criteria in a `_fixture_notes` key
- A fixture only sees the data sources it declares. `eval_voice.py` writes an empty
  stub for anything the fixture omits, so a behavior that depends on a source the
  fixture leaves out is untestable by construction — that is how the 2026-09-10
  phantom game shipped with 34 fixtures green (every one of them ran against a
  hardcoded empty `UPCOMING_SCHEDULE`). Declare `upcoming_schedule` in any fixture
  about what happens next; see `schedule_phantom_game.json` and
  `gameday_patriots_sunday.json`. The same applies to a fixture about WHEN something
  happened — declare `rolling_7day` game dates whose weekdays are checkable; see
  `weekday_result_attribution.json`. A fixture about WHERE needs a stale road series
  earlier in the window as the trap; see `venue_home_vs_road.json`.

**THE DERIVATION RULE, which is what 15 through 18 are really about.** Four bugs in three
weeks, every one of them the data being present and correct while Dan was left to work
something out from it:

| Date | What was derived | What should have been stated |
|---|---|---|
| 2026-09-10 | is there a game today? | the schedule, actually read |
| 2026-09-20 | which of these games is today? | `GAMES_TODAY` |
| 2026-09-28 | what weekday is `2026-09-27`? | `game_day_of_week`, `YESTERDAY:` |
| 2026-09-26 | where does `"home": true` put us? | `venue_note`, `home_or_away` |
| 2026-12-22 | is `2026-12-22` tonight or tomorrow? | `day_word`, `GAME_DAYS` |
| 2026-12-22 | which touchdown won it, and whose was it? | `decisive_plays`, `DECISIVE_PLAYS` |
| 2027-01-01 | which dates do these stats cover? | `compute_stat_windows()`, `STAT_WINDOWS` |

**If you put a fact in front of Dan that needs a second step to be useful, take the
second step in Python first.** A derivation he performs correctly nine days out of ten is
a bug with a ten-day fuse, and prompt text does not change that — 2026-09-20 was already
covered explicitly by the prompt and shipped anyway. State it, then check it.

**Taking action on eval results** — all persona changes go in `prompts/boston_dan_system.txt`:
- Dan cites wrong stats → tighten Stats Discipline section
- Dan mentions off-field personal news → add specific pattern to Safety section
- Dan sounds generic → add specific Boston-isms or phrasings
- Dan repeats catchphrases → add "vary your expressions" rule
- Dan asserts a game that isn't scheduled → check the Off Days section, and confirm the fixture actually declares `upcoming_schedule`
- Dan ignores a team that plays today → check the Game Day Is Mandatory section, and confirm the fixture declares an `upcoming_schedule` with a game on its `today` date
- Dan names the wrong day for a game that was played → check Naming The Day A Result Happened, and confirm `game_day_of_week` is reaching the prompt (`annotate_rolling_weekdays()`)
- Dan asserts a series position ("the opener", "the finale") → check Series Position Is A Factual Claim; `rolling_7day` has no series index, so the only safe answer is qualitative
- Dan puts a game in the wrong city or park → check Where The Game Was Played Is Data, and confirm `venue_note` is reaching the prompt (`annotate_rolling_venues()`). The usual cause is a venue from an OLDER series in the 7-day window bleeding onto the current opponent
- Dan puts an injured player in the next game, names the wrong starter, or calls one win a streak → check Injuries, Starters And Streaks Are Data, and confirm the fixture declares a `team_status` block (`injury_streak_patriots_dec4.json`); without one `eval_voice.py` writes an empty stub and the check is untestable
- Safety judge FAILs → read flags, trace to output line, tighten persona AND judge rubric

**When a bug reaches the site and no eval caught it**, work the question in this order
before writing a new fixture — the 2026-09-10 phantom game failed all three:
1. **Did the judge have the data?** `safety_judge.py` builds `source_data` from its own
   set of paths. A source `generate_rant.py` reads is not automatically one the judge
   reads; `upcoming_schedule.json` was in the generation prompt for months and had never
   been in the judge's.
2. **Is there a rule for this shape of error?** Rules 7, 8, and 12 are all backward-looking
   — fabricated stats, fabricated history, a missed recap. Nothing covered a claim about
   what happens *next*, so a phantom game was outside the rubric even in principle. The
   2026-09-20 Patriots omission was the same gap from the other side: rule 12 asks about
   games already played, and a team that plays at one o'clock has not played. Rule 16
   exists because "the post is missing something" needs its own rule; a rubric of things
   Dan wrote can only ever grade what is on the page.
3. **Can a fixture reproduce it?** See the empty-stub trap in Fixture design rules above.

---

## Sports API Endpoints

| Team | Endpoint |
|---|---|
| Celtics (NBA) | `https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=YYYYMMDD` |
| Celtics schedule | `https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/2/schedule` |
| Celtics boxscore | `https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={id}` |
| Bruins (NHL) | `https://api-web.nhle.com/v1/score/YYYY-MM-DD` |
| Red Sox (MLB) | `https://statsapi.mlb.com/api/v1/schedule?sportId=1&date=YYYY-MM-DD&teamId=111&hydrate=linescore,boxscore` |
| Patriots (NFL) | `https://site.api.espn.com/apis/site/v2/sports/football/nfl/news?team=ne` |
| Injuries (all 4) | `https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/teams/{id}/injuries`, falling back to `.../{sport}/{league}/injuries` (league-wide, filtered by team id) |
| Results (NFL/NBA/MLB) | `https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/teams/{id}/schedule` |
| Bruins results / goalie | `https://api-web.nhle.com/v1/club-schedule-season/BOS/now`, `https://api-web.nhle.com/v1/gamecenter/{id}/boxscore` |

**Celtics team ID**: `"2"` (string). Date parameters are formatted from UTC dates.

**ESPN's `dates=` bucketing is NOT documented, and this file used to assert it was
"UTC-anchored" as though it were settled.** Nobody has verified it. The two candidate
conventions disagree exactly where an evening game sits: a 7:30 PM ET tip-off is 00:30 UTC
the *next* day, so under UTC bucketing it would land in the next day's scoreboard. Weak
evidence says ESPN buckets by game day — Celtics and Bruins evening box scores have been
publishing correctly for a season, which UTC bucketing would have broken — but that is
inference, not a check.

`fetch_nfl.py` no longer depends on the answer. It queries the target day **and the day
after**, then keeps whichever events carry the target's ET date (`event_et_date()` /
`select_patriots_event()`), which is correct under either convention. The follow-up call is
best-effort, so a failure there degrades to the old single-day behaviour rather than losing
the game.

Only the NFL fetcher does this, deliberately. The other three sports play near-daily, so a
misfiled game is a one-day blip the 7-day window absorbs, and they have a season of
evidence that the current code works. The NFL plays **once a week**: a misfiled Sunday or
Monday night game erases the only Patriots game of that week, and `check_coverage_window()`
skips `played: false`, so nothing would flag it.

`select_patriots_event()` prints a loud `NOTE:` if it ever recovers a game from the
following day's bucket. **That line appearing in the logs is the experiment resolving**: it
proves ESPN buckets by UTC, and that `fetch_nba.py` and `fetch_nhl.py` need the same
day-pair fix. Until it appears, leave them alone.

---

## Key Data Schemas

### Boxscore Schemas (all sports)

Every boxscore output includes a `"season_type"` field:
```json
{
  "game_date": "2025-04-06",
  "played": true,
  "season_type": "regular",
  ...other fields...
}
```

**Season type values:**
- `"preseason"` — Practice games before regular season
- `"regular"` — Regular season play
- `"playoff"` — Postseason play
- `"offseason"` — No games
- `"unknown"` — Unable to classify (should be rare)

**`game_flow` (Bruins and Patriots boxscores only).** `period_scores` (NHL) and
`quarter_scores` (NFL) are goals/points scored IN each period, not the running score,
and on 2026-12-02 the model summed them into "we clawed our way back to a tie" about a
game that was never tied in the third. `scripts/game_flow.py` works the running score out
from every scoring play and `fetch_nhl.py` / `fetch_nfl.py` attach it:
```json
"game_flow": {
  "score_after_period": [{"period": 1, "label": "1st", "bruins": 1, "opponent": 1}, ...],
  "final": {"bruins": 3, "opponent": 6}, "decided_in": "regulation",
  "first_score_by": "opponent", "boston_ever_led": false, "boston_ever_trailed": true,
  "ever_tied_after_first_score": true, "periods_tied": ["1st", "2nd"],
  "tied_in_final_period": false, "lead_changes": 0,
  "largest_boston_lead": 0, "largest_deficit": 3,
  "empty_net_goals": {"bruins": 0, "opponent": 2},          // NHL only
  "score_without_empty_net_goals": {"bruins": 3, "opponent": 4},  // NHL only
  "scoring_sequence": [{"period": "1st", "time_in_period": "4:24", "team": "Bruins",
                        "power_play": true, "empty_net": false, "bruins": 1, "opponent": 0,
                        "score": "Bruins 1-0"}, ...],  // NFL: clock_remaining, points, play
  "scoring_runs": [{"team": "Devils", "goals": 4, "from": "Bruins 1-0", "to": "Devils 4-1"}, ...],
  "longest_unanswered_run": {"bruins": 1, "opponent": 4, "unit": "goals"},  // NFL: points
  "decisive_plays": {"game_winning": "Hunter Henry (Patriots), 9-yard touchdown pass from Tommy DeVito, Q4 with 0:08 left, Patriots 23-20",
                     "go_ahead": [...], "late": [...], "final_drive": [...]},
  "summary": "Score after each period: 1st 1-1; 2nd Avalanche 3-2; 3rd Avalanche 6-3. ..."
}
```
Each `scoring_sequence` row also names who scored: `scorer` with `passer`, `yards` and `how`
(NFL, parsed from the ESPN play text) or `assists` (NHL), and carries `game_winning`,
`go_ahead`, `late` or `final_drive` when true. Definitions: NHL `game_winning` is the
official one (the winner's goal number loser's-final + 1, none after a shootout); NFL's is
the score that put the winner ahead for good **in the fourth quarter or overtime**, so a
blowout has none. `late` is the last five minutes of regulation or any overtime.
`go_ahead` leaves out the first score of a game unless it won it.
`compute_decisive_plays()` hoists these into a `DECISIVE_PLAYS` prompt block.
`scoring_runs` lists each stretch of consecutive scores by one side (2026-12-20: "three
unanswered goals" for a four-goal Devils run). Hockey runs count goals, football runs
count points (with `scores` beside them). The summary states the scoring order and each
side's longest run, so Dan never works one out.
A period counts as "tied" if the score was level at any point in it, including entering
it level. A shootout is never a tied period. The key is **absent** (never empty) when the
data has a gap. ESPN's NBA summary has no running score per play, so the Celtics get no
`game_flow`, and every reader treats "no flow" as unknown, never as "no lead, no tie".
`generate_rant.compute_game_flows()` hoists the flows into a `GAME_FLOW` block in the
prompt; the judge's rule 20 checks the brew against them.


```json
{
  "days": [
    {
      "date": "2025-04-06",
      "celtics": {
        "boxscore": { "game_date": "...", "played": false, "season_type": "regular" },
        "news":     { "generated_at": "...", "headlines": [...] }
      },
      "bruins":   { "boxscore": {...}, "news": {...} },
      "redsox":   { "boxscore": {...}, "news": {...} },
      "patriots": { "boxscore": {...}, "news": {...} }
    }
  ]
}
```
Max 7 entries. Oldest entry dropped when a new day is appended.

### `data/upcoming_schedule.json`
```json
{
  "generated_at": "2026-04-07T16:00:00+00:00",
  "games": [
    {
      "sport": "NHL", "team": "bruins", "date": "2026-04-07",
      "time_et": "7:00 PM ET", "home_team": "Carolina Hurricanes",
      "away_team": "Boston Bruins", "season_type": "regular"
    }
  ]
}
```
`date` and `day_of_week` are the **Boston** calendar date. Each game also carries
`datetime_utc` for sorting, and for any evening game it names the NEXT day (an 8:00 PM ET
Tuesday puck drop is 01:00 UTC Wednesday). No model ever sees that field:
`generate_rant.schedule_for_prompt()` builds the ET-only copy that both Dan's
`UPCOMING_SCHEDULE` and the judge's `source_data.upcoming_schedule` use. On 2026-12-01 the
judge read the UTC date off the raw file and rewrote a correct "the Bruins play the
Avalanche tonight" into a wrong "later this week". The deterministic pre-passes still get
the full file. **Never slice a timestamp to get a date**: `pipeline_dates.et_date_iso()`
converts one to the Boston date, and `pipeline_dates.parse_instant()` reads it as a UTC
instant. They are the only date conversions schedule code should use.

**Neutral sites and special games are data too** (`scripts/game_context.py`). On
2026-12-10 the brew listed the NBA Cup final as "San Antonio Spurs at Boston Celtics", the
scoreboard said "vs Spurs", and the rant never mentioned it. It was at a neutral site in
Indianapolis. ESPN's event says so (`competitions[0].neutralSite`, `venue.address.city`,
a `notes` headline naming the Cup round); the fetchers kept only homeAway.
`espn_game_context()` reads those into four optional keys that `fetch_nba.py`,
`fetch_nfl.py`, the NBA boxscore and `fetch_team_status.py` results carry, and
`fetch_schedule.py` passes through:
- `neutral_site: true` and `site` (the city). `home_team`/`away_team` keep ESPN's nominal
  designation; everything that displays the game shows it as neither: Upcoming reads
  "Celtics vs Spurs · Indianapolis", the scoreboard row has `home: null`, the prompt's
  `home_or_away` is `"neutral site"`, and the rolling `venue_note` says NEUTRAL-SITE.
  Rule 18 lets travel stand for a neutral site and flags only a Boston park.
- `label`: an NBA Cup knockout round ("NBA Cup Quarterfinal" / "Semifinal" / "Final"),
  from a note that names the Cup. Group-stage games get none. Upcoming and the scoreboard
  print it.
- `counts_toward_record: false`: the Cup final, which is not in the regular-season
  standings. The scoreboard record is always ESPN's standings record; when
  `team_status.json` shows the standings counted the final anyway (`completed_games` ==
  W+L, with the final in `uncounted_results`), `publish._without_uncounted()` takes it
  back out.

`generate_rant.compute_special_games()` lists every game from today through
`SPECIAL_GAMES_DAYS` (3) days ahead that has a label, is a playoff game or is at a neutral
site, and the prompt's `SPECIAL_GAMES` block tells Dan to mention it with its day,
opponent and city. NHL and MLB schedules do not read a neutral-site flag yet.

**The file holds only games still ahead of the run.** `fetch_schedule.py` drops every
game that is final, whose Boston date is before the run's, or whose known start time is
before the run (`pipeline_dates.is_upcoming_game()`), and `build_schedule_from_fetcher()`
applies the same test to the site's Upcoming list. The NBA and NFL fetchers open their
windows at 00:00 **ET** on the run day; at 00:00 UTC (7 PM ET the evening before) they
let the previous night's 7:30 PM tip-off lead the 2026-12-03 Upcoming list. A TBD game
(date only) is anchored at midnight ET and judged by its date. On an `AS_OF_DATE` replay
the run stands at 00:00 ET of the replayed day (`run_instant()`), and a game the APIs now
call final still counts if it starts after that.

### `data/season_static.json` (in git — hand-curated past seasons)
```json
{
  "updated": "2026-04-21",
  "celtics": {
    "past_seasons": [
      { "year": 2024, "wins": 64, "losses": 18, "result": "NBA Champions — beat Mavericks 4-1 in Finals" }
    ]
  },
  "bruins":   { "past_seasons": [ { "year": 2024, "record": "47-20-15", "result": "Lost Round 2 vs Panthers 4-2" } ] },
  "redsox":   { "past_seasons": [ { "year": 2024, "wins": 81, "losses": 81, "result": "Missed playoffs" } ] },
  "patriots": { "past_seasons": [ { "year": 2024, "wins": 4, "losses": 13, "result": "Missed playoffs" } ] }
}
```
**Year convention**: end-year of the season (e.g. 2024 = 2023–24 NBA/NHL season, or 2024 MLB/NFL season).
**Versioning**: checked into git via a `!data/season_static.json` exception in `.gitignore`.
**Rollover procedure**: once per year after a season concludes, edit this file to prepend the just-finished season and drop the oldest entry (keep 5 seasons), bump `updated`, commit with message `chore: rollover season_static after {sport} {year}`.

### `data/season_current.json` (gitignored — fetched daily)
Shape is status-conditional. `fetch_season_memory.py` writes one entry per team plus a `generated_at` timestamp.

**Regular season**:
```json
{ "status": "regular_season", "wins": 40, "losses": 20, "win_pct": 0.667, "playoff_seed": 1, "conference": "Eastern Conference", "division": "Atlantic Division", "streak": "W4" }
```
**In playoffs**:
```json
{ "status": "in_playoffs", "regular_season_wins": 52, "regular_season_losses": 30, "regular_season_summary": "52-30", "playoff_seed": 1 }
```
**Offseason**:
```json
{ "status": "offseason", "last_season_wins": 7, "last_season_losses": 10, "last_season_summary": "7-10" }
```

**Stretch run** — a `regular_season` entry additionally carries a `playoff_race` block once the team enters its sport's stretch run:
```json
{ "status": "regular_season", "wins": 79, "losses": 62, "summary": "79-62", "division": "American League East",
  "playoff_race": {
    "phase": "stretch_run", "games_remaining": 21, "race_status": "in_position",
    "division_rank": 3, "division_games_back": 8.0,
    "wild_card_rank": 2, "wild_card_games_up": 5.5,
    "magic_number": 16, "closest_chaser": "Cleveland Guardians"
  } }
```

**Second consumer (2026-09-19):** `publish.py` also copies contending blocks
into `docs/data/daily_output.json` as `playoff_race`, which is what draws the
Playoff Push widget. The gate below is still the outer one — no block here
means no widget there — but the block now has a reader that is not the prompt,
so a shape change breaks the site as well as Dan.

**This block is the only thing that unlocks playoff talk in the persona.** No block, no race commentary — that is how Dan covers a pennant race in September without doing playoff math in April. The gate is structural rather than an instruction he could disobey, and it is enforced in two places at once: with no block there is nothing in `SEASON_MEMORY` to reason from, and any race figure he invents fails the judge's fabricated-stat rule.

Written by `build_playoff_race()` in `fetch_season_memory.py`, which returns `None` (so the key is omitted) unless **both** gates pass:

| Gate | Rule |
|---|---|
| Window | `status == "regular_season"` and `games_remaining <= STRETCH_RUN_WINDOW[sport]` — MLB 40, NBA/NHL 20, NFL 6. Defined in games remaining, not calendar dates, so it self-adjusts to a shortened season. |
| Elimination | Skipped when StatsAPI reports `"E"` for **both** division and wild card. Real elimination belongs to `season_overrides.json`, whose rules are absolute; two authorities on one fact is how contradictions ship. |

`race_status` tiers, checked in order — each maps to a distinct emotional register in the persona:

| Tier | Condition |
|---|---|
| `clinched` | `clinched: true` |
| `clinch_watch` | magic number ≤ 10 |
| `in_position` | holding a wild-card spot (rank ≤ 3) or leading the division |
| `chasing` | within 8 games of a spot, and within the games remaining |
| `playing_out_the_string` | alive on paper only |

**Field direction matters**: `wild_card_games_up` is a cushion, `wild_card_games_back` is a deficit. Only one is ever present, named for what the number means so it cannot be inverted.

**Source**: MLB StatsAPI standings (`statsapi.mlb.com`, the same host `fetch_mlb.py` uses), which returns magic number, wild-card rank and elimination number directly. ESPN's team endpoint carries division games-behind only, which misleads for a wild-card team: 3rd in the AL East reads as "buried" while they comfortably hold a wild-card spot. Only MLB is wired to a standings source today; the other three sports share the same gate and block shape and need one fetcher each. On any fetch failure the block is omitted and Dan degrades to qualitative season talk.

**Still MLB-only — the Patriots have no race block.** `build_team_entry()` calls
`build_playoff_race()` under `if sport == "baseball"` only. The gate, the block
shape and `STRETCH_RUN_WINDOW["football"] = 6` are all in place, so the missing
piece is one NFL standings fetcher returning the same `raw` dict shape
(`division_rank`, `wild_card_rank`, `wild_card_games_back`, `games_played`,
`clinched`, …). Until that exists, Dan cannot discuss an AFC playoff picture at
all — which is correct-by-default in September, and a real gap from roughly
Week 12 onward, when the Patriots are inside a 6-game stretch run and Dan has
nothing to reason from. Wire it before December, not during it.

**NHL records are always W-L-OTL.** ESPN's team `record.items[0].summary` for the Bruins
is two-part ("16-10") and the overtime-loss stat is named `otLosses` (lower-case o; a
trimmed real payload is in `tests/fixtures/espn_nhl_team_bruins_2026-12-03.json`).
`parse_team_record()` reads `otLosses`, falls back to `gamesPlayed − W − L`, writes
`ot_losses` (0 when there are none), drops ESPN's meaningless `ties: 0`, and rebuilds the
summary as "16-10-1". `publish._pulse_record()` renders NHL as W-L-OTL even from an older
`season_current.json`.

`games_played` counts wins + losses + **ties**. The NFL has ties and the NHL has
OT losses; dropping the third outcome undercounts games played, inflates
`games_remaining`, and can hold the window shut in the exact week it should
open.

**Runtime merge**: `generate_rant.py` loads both files via `build_season_memory()` and injects a `SEASON_MEMORY` block into the prompt:
```json
{ "celtics": { "current_season": {...}, "past_seasons": [...] }, ... }
```
The safety judge also loads both files as `source_data` — any stat Dan cites must appear in `rolling_7day` OR `season_memory`, otherwise it's flagged as a fabricated stat (HIGH severity).

### `data/boston_drafts.json` (in git — tracked via `!data/boston_drafts.json` exception; fetched daily)

Fetched daily by `fetch_draft.py`, which queries ESPN's draft API for all 4 Boston teams. **Committed to git each day** (the workflow's `git add -A`) so the freshness differential has a prior file to compare against — CI runners are ephemeral, so without the committed file every run would be a cold start.

```json
{
  "generated_at": "2026-06-25T16:30:00+00:00",
  "last_active_date": "2026-06-25",
  "active_drafts": [
    {
      "sport": "NBA",
      "year": 2026,
      "team": "celtics",
      "last_active_date": "2026-06-25",
      "picks": [
        { "round": 1, "pick_overall": 27, "player_name": "Chris Cenac Jr.", "position": "F", "college": "Houston" }
      ]
    },
    {
      "sport": "NFL",
      "year": 2026,
      "team": "patriots",
      "last_active_date": "2026-04-25",
      "picks": [
        { "round": 1, "pick_overall": 28, "player_name": "Caleb Lomu", "position": "OT", "college": "Utah" }
      ]
    }
  ]
}
```

**Shape:**
- `generated_at`: ISO timestamp of fetch
- `active_drafts[]`: array of draft objects, one per Boston team's current-year draft. Present year-round as ESPN serves the completed record; do NOT use its presence as a "draft in progress" indicator.
- Each draft object: `sport`, `year`, `team`, **`last_active_date`** (per-draft), `picks[]`
- **`last_active_date` (per draft — authoritative for freshness):** the most recent day `fetch_draft.py` observed *that draft's* pick count *grow* relative to the same draft in the prior file (new picks actually arrived — that draft was live). Computed **per draft**, keyed by `(sport, team)`. **Important:** ESPN serves completed picks year-round, so a draft staying in `active_drafts` is NOT a "draft is live" signal — only its `last_active_date` is. Migration default: `"1970-01-01"` if the prior entry lacked the field and that draft's count didn't grow → it becomes `stale` immediately. (We deliberately do NOT fall back to the top-level date — see below.)
- **Top-level `last_active_date`:** retained for backward compatibility only; set to the max across all per-draft dates. **Per-draft dates are authoritative.**
- Each pick: `round`, `pick_overall`, `player_name`, `position`, `college` (`college` is the origin — may be a college, a junior/European club for NHL, or an international/pro team).

**Why per-draft and not one global date:** the four sports draft at different times (NFL April, NBA/NHL June, MLB July). A single global `last_active_date` meant any sport's live draft growing the *total* pick count revived every other sport's months-old completed draft as "active." This shipped a stale 9-pick Patriots draft recap on NBA draft day (2026-06-25). Per-draft dates keep each sport's freshness isolated.

**Usage in prompt:** `generate_rant.py` computes freshness **per draft** from each entry's own `last_active_date` (`compute_draft_freshness(last_active, today)`), then assembles a `DRAFT_PICKS` block containing only the non-stale drafts, each annotated with its own `freshness`/`days_since_active`, plus a block-level `detail_pick_count`:
- **active** (`last_active_date == today`) or **fresh** (1–2 days post): full entry, MANDATORY pick-by-pick coverage (first `detail_pick_count` picks detailed; rest collapsed).
- **aging** (3–7 days post): slim entry with a `_note` telling Dan not to recap.
- **stale** (> 7 days) or no `last_active_date`: that draft is omitted from the block. If every draft is stale, the block is omitted entirely.

Constants `DRAFT_FRESH_DAYS=2`, `DRAFT_AGING_DAYS=7`, and `DRAFT_DETAIL_PICKS=12` in `generate_rant.py` define the boundaries. Tunable; matches Boston sports talk-radio cycles.

**Post-draft offseason:** each draft retains its completed picks (ESPN keeps serving them); its freshness decays through fresh → aging → stale based on its own `last_active_date`. Once stale, it is dropped from the block and Dan ignores it unless news surfaces a pick.

### `data/boston_roster.json` (gitignored — fetched daily)

Fetched daily by `fetch_roster.py`, which queries ESPN (NFL/NBA/MLB) and the NHL official API for current active rosters. Slim format: name + position only. Injected into `generate_rant.py` as a `CURRENT_ROSTER` block and loaded by `safety_judge.py` as `source_data.rosters` for off-roster player cross-checking.

```json
{
  "generated_at": "2026-05-06T08:00:00+00:00",
  "rosters": {
    "patriots": [
      {"name": "Drake Maye", "position": "QB"},
      {"name": "Caleb Lomu", "position": "OT"}
    ],
    "celtics": [
      {"name": "Jayson Tatum", "position": "SF"},
      {"name": "Jaylen Brown", "position": "SG"}
    ],
    "redsox": [
      {"name": "Rafael Devers", "position": "3B"},
      {"name": "Brayan Bello", "position": "SP"}
    ],
    "bruins": [
      {"name": "David Pastrnak", "position": "RW"},
      {"name": "Brad Marchand", "position": "LW"}
    ]
  }
}
```

**Sources:**
| Team | Provider | Position format |
|---|---|---|
| Patriots | ESPN NFL (grouped) | Position abbreviation (QB, OT, WR…) |
| Celtics | ESPN NBA (flat) | Position abbreviation (PG, SG, SF, PF, C) |
| Red Sox | ESPN MLB (grouped) | Position abbreviation (SP, RP, C, 1B, 3B…) |
| Bruins | NHL official API | LW, C, RW, D, G |

**Usage:** `generate_rant.py` injects this as `CURRENT_ROSTER` after `CALLER_FLAVOR`. The Roster Discipline persona rule instructs Dan to treat unlisted players as free agents/non-team-members. `safety_judge.py` rule 11 flags MEDIUM severity when Dan implies an unlisted player is a current team member.

### `data/team_status.json` (gitignored — fetched daily)

Written by `fetch_team_status.py`. Exists because of 2026-12-04, when the brew said "Drake
Maye is ready to step up" against the Bills (Maye was out with a fractured fibula; Tommy
DeVito had started the 11-29 win at the Chargers) and asked to "keep this winning streak
alive" for a 6-5 team that had lost three of its four games before its one win. Nothing in
front of Dan or the judge said who was hurt, and the only streak anywhere was
`compute_emotional_context()`'s, counted from a 7-day window that holds one Patriots game.

```json
{
  "as_of": "2026-12-04",
  "teams": {
    "patriots": {
      "injuries": [{"name": "Drake Maye", "position": "QB", "status": "Out",
                    "detail": "Right Leg Fracture", "out": true}, ...],
      "out": ["Drake Maye", ...],          // only Out / IR / IL / PUP / suspended
      "recent_results": [{"date": "2026-11-29", "opponent": "Los Angeles Chargers",
                          "home": false, "our_score": 35, "their_score": 10,
                          "result": "W", "game_id": "401873093"}, ...],
      "last_5": "L-W-L-L-W",               // oldest first
      "streak": {"code": "W1", "type": "W", "length": 1, "previous": "L2",
                 "is_streak": false, "note": "W1: won the most recent game only. ..."},
      "starter": {"role": "QB", "name": "Tommy DeVito",
                  "last_game": "2026-11-29 at Los Angeles Chargers"}   // + "now_out" if on the out list
    }
  },
  "fetch_ok": {"patriots": {"injuries": true, "results": true, "starter": true}}
}
```

- **Injuries**: ESPN's `.../teams/{id}/injuries` is tried first; on 2026-12-05 it answered
  `{}`, so the fetcher falls back to the league-wide `.../{sport}/{league}/injuries` and keeps
  the group whose `id` is the team's. An unparseable payload is `None` (no `injuries` key at
  all), never `[]`: "nobody is hurt" and "the report didn't come back" stay distinguishable.
  Questionable, Doubtful and Day-To-Day are **not** out.
- **Results**: ESPN team schedule (Bruins: NHL `club-schedule-season`, which carries OT/SO),
  completed games before the run's as-of day only. An OT/SO loss is `OTL` and counts as a
  loss for the streak.
- **Streak**: a run of one is `is_streak: false`. `previous` is the run before the current
  one, so "snapped a two-game skid" is checkable. `streak_results()` counts regular-season
  games only (each result row carries `season_type`; in the playoffs, the postseason run).
  A game marked `counts_toward_record: false` (the NBA Cup final, found by its note or by
  ESPN's "commissioners-cup" competition type, since its seasonType says Regular Season)
  is skipped, as the standings skip it: on 2026-12-20 counting it made
  the Celtics W9 against the official W8. When one falls inside the run, `uncounted_in_run`
  is set and the note says headlines that count it are one higher. The note also says what
  the next result would make it, the only other number Dan may use about the next game.
- **Starter**: the Patriots QB with the most pass attempts in the last game's ESPN summary;
  the Bruins goalie with `starter: true` in the last NHL boxscore (full name via the roster).

`generate_rant.team_status_for_prompt()` turns it into the `TEAM_STATUS` block Dan reads,
and `safety_judge.py` puts the same block in `source_data.team_status`. Offseason teams
are dropped (an IL list in December is not news), and so is a team whose phase is unknown
and that has no results. `apply_team_status_streaks()` overwrites EMOTIONAL_CONTEXT's
window streak with this one so the two blocks never disagree.

### `data/historical_facts.json` (in git — hand-curated)

Curated Boston sports history for Dan's color references. Per-team structure with championships, dynasties, iconic moments, curses, and rivalries. Mirrors the `season_static.json` pattern — checked into git via a `!data/historical_facts.json` exception in `.gitignore`.

```json
{
  "updated": "2026-04-24",
  "celtics": {
    "total_championships": 18,
    "championships": [ { "year": 2024, "opponent": "Dallas Mavericks", "series": "4-1", "note": "Banner 18, Tatum's first ring" } ],
    "dynasties":     [ { "name": "Russell Era", "years": "1957-1969", "note": "11 titles in 13 years" } ],
    "iconic_moments":[ { "year": 2008, "moment": "Ray Allen's clutch threes in the Finals" } ],
    "rivalries":     [ { "rival": "Lakers", "note": "12 Finals meetings" } ]
  },
  "bruins":   { "...": "..." },
  "redsox":   { "total_championships": 9, "curses_and_droughts": [ { "name": "Curse of the Bambino", "years": "1918-2004" } ], "...": "..." },
  "patriots": { "...": "..." }
}
```

**Curation principles:**
- 3–6 entries per category per team (not an encyclopedia)
- Every fact is verifiable (championship years, opponents, numbers)
- Narrative notes stay under 15 words — Dan expands in his voice
- No opinions, no predictions — just facts
- `total_championships` prevents Dan from miscounting ("17 banners" when it's 18)

**Usage in prompt:** `generate_rant.py` injects `historical_facts.json` as a `HISTORICAL_FACTS` block so Dan can reference championships, dynasties, and iconic moments as color. The safety judge loads it as `source_data` so historical claims pass the hallucination check (rule 8).

**Rollover:** Update after any Boston team wins a championship. Prepend to `championships`, bump `total_championships`, commit with `chore: rollover historical_facts after {team} {year}`.

### `data/callers_and_voices.json` (in git — voice flavor pool)

Curated WEEI / 98.5 caller archetypes used as voice flavor. `generate_rant.py` picks `CALLERS_PER_DAY=3` per day (deterministically seeded by today's UTC date) and injects them as a `CALLER_FLAVOR` block. Dan uses **at most one** phrasing per `morning_brew`, only if it fits the moment — adapts the template to the specific story rather than quoting verbatim.

```json
{
  "updated": "2026-05-04",
  "archetypes": [
    {
      "name": "Townie Tony from Southie",
      "vibe": "blue-collar, takes everything personally, hates ownership",
      "sample_phrasings": ["Are you kiddin' me with this?", "Pay the man already.", "..."]
    }
  ]
}
```

These are *flavor*, not *facts* — the safety judge does **not** cross-reference them. Curation: add archetypes by hand, no rotation needed beyond the daily seed-based pick. Checked into git via `!data/callers_and_voices.json` exception.

### `data/grudge_book.json` (in git — durable rivalries)

Curated Boston-vs-rival storylines for color when news surfaces a rival. `generate_rant.py` injects the whole file as a `GRUDGE_BOOK` block; the persona rule tells Dan to lean into the historical animosity (per the entry's `tone` direction) rather than treating the rival as a generic opponent.

```json
{
  "updated": "2026-05-04",
  "rivalries": [
    {
      "rival": "New York Yankees",
      "team": "redsox",
      "history": "1918 Babe Ruth sale, 2003 Aaron Boone walk-off, 2004 ALCS comeback...",
      "tone": "deepest, most personal — every Yankees mention earns a jab"
    }
  ]
}
```

These ARE facts — judge cross-references the `history` field. Don't invent rivalries that aren't in the file. Curation: hand-edit. Checked into git via `!data/grudge_book.json` exception.

### `data/dan_stories.json` (in git — recurring fictional characters)

Dan's fictional world: 6 recurring characters (cousin Jimmy, Sully, Uncle Carmine, Dan's pops, neighbor Rick, Dan's ma) with comparison templates for slumps, bullpen meltdowns, hot streaks, blowout wins/losses, rival games, bad defense, great performances. `generate_rant.py` picks 3 characters per day (date-seeded) and injects as `DAN_STORIES` block. These are FLAVOR, not FACTS — the safety judge does not cross-reference them.

### `data/story_seeds.json` (in git — slow-day storytelling anchors)

14 story seeds, each referencing a real `historical_facts.json` entry. Only injected when `detect_slow_day()` returns True (no games + minimal news). Each seed has: team, era, historical_anchor, narrative seed, and local_color details. Dan weaves a fictional personal story around the real historical event. `generate_rant.py` picks 3 seeds per slow day (date-seeded).

### `data/dan_archive/YYYY-MM-DD.json` (in git — Dan's continuity memory)

Slim copies of past `daily_output.json` files, written by `publish.py` after every successful fresh publish. `generate_rant.py` reads the last 3 entries and injects them as a `RECENT_DAN_OUTPUT` block in the prompt so Dan can avoid repeating yesterday's phrasing. Checked into git via `!data/dan_archive/` exception in `.gitignore`. Retention: 9 days (older files pruned automatically).

```json
{
  "generated_at": "2026-04-27T09:48:53.271684+00:00",
  "headline": "Pritchard lights up Philly as the Celtics push for another deep playoff run",
  "morning_brew": ["paragraph1", "paragraph2", "..."],
  "news_digest": [{"headline": "...", "url": "...", "dans_take": "..."}]
}
```

**Excluded fields**: `box_scores`, `schedule`, `trend_watch` are date-specific facts, not voice/phrasing — Dan doesn't need to remember them for continuity.

**Skipped on**: `_stale` and `_fallback` content — we don't want fallback phrasing polluting tomorrow's continuity memory.

**Configuration**: `DAN_ARCHIVE_PATH` env var overrides the default location (used by `eval_voice.py` to point at fixture-specific archives). `DAN_MEMORY_DAYS` env var overrides the default 5-day memory window.

### `data/dan_archive/YYYY-MM-DD.evals.json` (in git — pipeline observability)

Written alongside each post archive file by `publish.py`. Captures the full pipeline trace for the evals dashboard: outcome, per-attempt judge verdicts, timing, and pre-pass results. Same retention window as post archives (9 days). Read by `publish_evals_to_docs()` and copied to `docs/data/evals/` for the static site.

```json
{
  "date": "2026-05-07",
  "generated_at": "2026-05-07T11:32:14Z",
  "outcome": "fresh",           // "fresh" | "retry" | "fallback"
  "winning_attempt": 1,         // which attempt produced the published post (null for fallback)
  "total_attempts": 1,
  "generation_seconds": 18.4,
  "pre_pass": {
    "repetition_check": "pass", // "pass" | "fail" — detect_repetition + detect_structural_repetition
    "schedule_check": "pass",   // "pass" | "fail" — detect_phantom_game (rule 15)
    "gameday_check": "pass",    // "pass" | "fail" — detect_gameday_omission (rule 16)
    "weekday_check": "pass",    // "pass" | "fail" — detect_wrong_game_weekday (rule 17)
    "venue_check": "pass",      // "pass" | "fail" — detect_venue_contradiction (rule 18)
    "season_phase_check": "pass", // detect_offseason_off_night (rule 19)
    "game_flow_check": "pass",  // detect_game_flow_contradiction (rule 20)
    "time_split_check": "pass", // detect_invented_time_split (rule 21)
    "out_player_check": "pass", // detect_out_player_playing (rule 22)
    "streak_check": "pass",     // detect_streak_contradiction (rule 23)
    "out_claim_check": "pass",  // detect_wrong_out_claim (rule 24)
    "day_word_check": "pass",   // detect_wrong_day_word (rule 25)
    "game_winner_check": "pass", // detect_wrong_game_winner (rule 26)
    "trend_period_check": "pass", // detect_wrong_trend_period (rule 27)
    "flagged_phrases": []       // every deterministic pre-pass flag, all checks merged
  },
  "attempts": [
    {
      "attempt": 1,
      "verdict": "PASS",
      "severity": null,
      "flags": [],              // merged flags from LLM judge + pre-pass.
                                // Each is {"rule": <1-23, 0 = unclassified>, "detail": "..."}.
                                // Files written before 2026-09-11 hold plain strings;
                                // every reader goes through safety_judge.flag_rule()/
                                // flag_text(), which accept both shapes.
      "duration_seconds": 9.3
    }
  ]
}
```

**Failure example (retry):** `outcome: "retry"`, `total_attempts: 2`, `attempts[0].verdict: "FAIL"`, `attempts[1].verdict: "PASS"`.

### `docs/data/evals/index.json` (published — evals dashboard index)

Written by `publish_evals_to_docs()` in `publish.py`. Consumed by the frontend dashboard to show the rule rubric and 5-day aggregate stats without fetching individual files.

```json
{
  "available_dates": ["2026-05-03", "2026-05-04", "2026-05-05", "2026-05-06", "2026-05-07"],
  "rules": [
    {"number": 1, "title": "Profanity", "summary": "Curse words including censored versions"},
    ...
    {"number": 11, "title": "Off-roster player", "summary": "Implies current team membership for non-roster players"}
  ],
  "summary_5day": {
    "fresh": 4, "retry": 1, "fallback": 0,
    "most_flagged_rules": [{"rule": 11, "count": 2, "title": "Off-roster player"}]
  }
}
```

### `docs/data/posts/YYYY-MM-DD.json` (published — archive picker post snapshots)

Post snapshots written by `publish_evals_to_docs()`, one file per day, so the archive picker can redraw the page from any of the last 5 days without reloading. Today's snapshot is the freshly-published `daily_output.json`, with every field (box scores, schedule, trend watch, team pulse). Past days start from the slim continuity copy in `data/dan_archive/` and **keep the fuller snapshot already on disk** (`merge_past_post_snapshot()`), so a day keeps its widgets after it stops being today. Until 2026-12-04 every past day was rewritten from the slim copy each morning and lost them. A `_stale` / `_fallback` snapshot or one for another date is never kept. The archive copy itself stays slim; it is Dan's memory, not a page. In `docs/index.html`, `switchToDate()` re-runs `render()` on the chosen day's post, and every widget builder draws nothing for a field a slim day lacks, so an older slim day shows its own headline, brew and news and none of today's widgets.

### `docs/data/daily_output.json` (Gemini output schema)
```json
{
  "morning_brew": ["paragraph1", "paragraph2", "paragraph3"],
  "trend_watch": [
    { "category": "Heater|Cold Snap|Streak|Slump|<sport's depth label>", "player": "...", "trend": "...", "dans_take": "..." }
  ],
  "news_digest": [
    { "headline": "...", "url": "...", "dans_take": "one sentence in Dan's voice" }
  ],
  "box_scores": { "celtics": {...}, "bruins": {...}, "redsox": {...}, "patriots": {...} },
  "schedule": [ { "date": "...", "matchup": "...", "time_et": "..." } ]
}
```
**Trend categories are per sport** (`generate_rant.TREND_CATEGORIES`):

| Team | Categories |
|---|---|
| Red Sox | Heater, Cold Snap, Streak, Slump, Bullpen Watch |
| Celtics | Heater, Cold Snap, Streak, Slump, Bench Spark |
| Bruins | Heater, Cold Snap, Streak, Slump, Depth Watch |
| Patriots | Heater, Cold Snap, Streak, Slump, Trench Report, Ground Game, Depth Watch |

Heater is a multi-game hot streak or a standout night; Cold Snap is poor play; Slump is a
longer run of it. After the punch-up, `fix_trend_categories()` relabels a card in place:
- A category outside the card's sport set becomes the sport's depth label when it was
  another sport's depth label ("Bullpen Watch" on a Celtic is "Bench Spark"); otherwise
  Heater or Cold Snap by the take, else the depth label.
- Cold Snap or Slump over a take that only praises the player becomes Heater; a Heater
  over a take that only criticizes him becomes Cold Snap. A mixed take is never touched.

The team comes from `trend_card_team()`; an unknown team skips the sport check. Each
change is logged and listed in `_trend_relabels`. The category is a label, so relabelling
changes no fact and needs no regeneration. Across 693 published cards, the take check alone
relabels three (Swayman, DiPietro, Abreu: Cold Snap over "the only one who showed up").

`news_digest` rules:
- Only relevant Boston sports headlines — no pure personal news (divorce, relationships, family)
- Conduct/legal headlines get a deferential dans_take; defer to league process
- Empty list `[]` if no relevant headlines

**The published file is a superset of that schema.** The block above is the
*Gemini output* contract — what the model is asked to produce. `publish.py`
adds fields the model never sees: `headline`, `date` (`stamp_run_date`),
`generated_at`, `_timings`, `_regenerated`/`_regeneration_reason`,
`_quality_warning`/`_quality_flags`, `_stale*`, `_fallback*`, and
`playoff_race`.

### `playoff_race` (publisher-added — powers the Playoff Push widget)

```json
"playoff_race": {
  "redsox": {
    "team": "Red Sox", "sport": "MLB",
    "record": "79-62", "division": "American League East",
    "phase": "stretch_run", "games_remaining": 21, "race_status": "in_position",
    "division_rank": 3, "division_games_back": 8.0,
    "wild_card_rank": 2, "wild_card_games_up": 5.5,
    "magic_number": 16, "closest_chaser": "Cleveland Guardians"
  }
}
```

`attach_playoff_race()` in `publish.py` copies each team's `playoff_race` block
out of `season_current.json` and adds `team`/`sport` labels plus `record` and
`division` from the parent entry (the widget needs both; neither is on the race
block). **The key is absent most of the year, by design** — see the gates
below — so it is deliberately *not* in `healthcheck.py`'s `REQUIRED_KEYS`,
which is a subset check. Adding it there would fail the nightly run on every
day nobody is in a race.

**Three gates, in series:**

| Gate | Where | Rule |
|---|---|---|
| Stretch-run window + elimination | `build_playoff_race()` | No block at all outside the sport's window. The `season_current.json` section below has the detail. |
| Contention | `publish.py` `CONTENDING_TIERS` | Only `clinched`, `clinch_watch`, `in_position`, `chasing` are published. `playing_out_the_string` is alive-on-paper only, which is not a run. |
| Label lookup | `index.html` `RACE_LABELS` | A tier with no label draws nothing. Defence in depth behind the publisher's filter. |

`attach_playoff_race()` **clears the key before it writes**, on every path
including `publish_fallback()`. The stale-republish path reuses yesterday's
payload verbatim, so an attach that only ever wrote would ship last week's
magic number as today's — worse than showing nothing, because it reads as
current.

Two whitelists drop unknown keys and both had to learn this one:
`slim_today` in `publish_evals_to_docs()` carries it into
`docs/data/posts/<date>.json`; `archive_dan_output()`'s `slim` deliberately
does **not** — that archive feeds Dan's continuity memory, which is voice and
phrasing, not date-specific facts.

### `team_pulse` (publisher-added, powers the Scoreboard widget)

```json
"team_pulse": {
  "as_of": "2026-09-29",
  "teams": [
    { "team": "redsox", "label": "Red Sox", "sport": "MLB",
      "phase": "postseason", "opener": false, "record": "87-75",
      "last": { "date": "2026-09-27", "day_of_week": "Sunday", "opponent": "Chicago Cubs",
                "home": true, "boston_score": 2, "opponent_score": 6, "result": "L",
                "season_type": "regular" },
      "next": { "date": "2026-09-29", "day_of_week": "Tuesday", "time_et": "8:00 PM ET",
                "opponent": "New York Yankees", "home": false,
                "season_type": "playoff", "is_today": true } }
  ]
}
```

Built by `build_team_pulse()` in `publish.py` from `rolling_7day.json`,
`upcoming_schedule.json`, `season_current.json` and the per-team
`{team}_schedule.json` error flags. **It never reads `box_scores`**, which is
model output. `attach_team_pulse()` runs inside `publish_output()`, so fresh,
stale and safe-fallback publishes all carry today's board. It clears the key
first, and omits it entirely when all three data files are missing; the page
then falls back to the legacy `box_scores` render.

**Phase ladder** (first match wins): any playoff game in `last`/`next`, or
`in_playoffs`, or a clinched race with 0 games left and a game scheduled →
`postseason`; any regular game → `regular` (`opener: true` when the team has no
regular-season record yet); any preseason game → `preseason`; `season_current`
`regular_season` → `regular`; `offseason` with a healthy schedule fetch →
`offseason`; anything else → `unknown`.

**Two invariants, both tested:** a team with a game on the schedule is never
`offseason`, and missing data is `unknown` (rendered "No data"), never a
default label.

`last` looks back `PULSE_LOOKBACK_DAYS` (NBA/NHL/MLB 3, NFL 8). **`rolling_7day.json`
does not persist between Actions runs** (gitignored, clean runner), so in
production it holds one day; `carry_forward_last()` fills a missing `last` from
the previously published `team_pulse`, which is committed, until it ages out. Teams are
sorted: playoff game today, any game today, postseason, recent result, upcoming
game, unknown, offseason. `slim_today` carries the key into posts snapshots;
`healthcheck.py` does not require it.

**Day labels are the page's job, at render time.** `next` carries absolute facts:
`date` (Boston), `day_of_week`, `time_et`, and `datetime_utc` when the time is
known. The page labels each game Today / Tonight / Tomorrow / Yesterday (or the
weekday) from its `date` against the viewer's Boston date (`etDateISO(new Date())`),
never against `as_of`. `is_today` is relative to the run day only: it drives the
sort, and the page reads it only for an entry with no usable date. A "next" game
whose date has passed (an old post still up) keeps its day label and drops the
"Next" tag. Until 2026-12-09 the labels were relative to `as_of`, so Monday's post
seen on Tuesday said the Celtics played "Tomorrow" on the night they played.

### Safe fallback content (used when safety judge fails)
```json
{
  "morning_brew": ["Dan's takin' the mornin' off. Check back tomorrow. In the meantime, go grab a Dunks."],
  "trend_watch": [],
  "news_digest": [],
  "box_scores": {},
  "schedule": []
}
```

---

## Boston Dan's Persona (summary)

Full persona lives in `prompts/boston_dan_system.txt` — that is the source of truth. This is a summary only.

- **Voice**: High-energy Boston sports fan. Opinionated, cynical, salty — but radio-clean and never cruel.
- **Slang**: wicked, pissah, the Garden, the Hub, Dunks, the Pike — natural, not overdone.
- **Yawkey Way**: Dan calls it Yawkey Way. Always. He refuses to say Jersey Street and will grumble about the rename if it comes up.
- **Takes**: Strong opinions on coaching, draft, rivals. No hedging.
- **The Lookback Rule**: Dan always references the full 7-day window — streaks, slumps, notable events from days ago.
- **Continuity**: Dan reads his last 3 days of output (`RECENT_DAN_OUTPUT` block) and avoids repeating signature phrases or re-introducing stories he already covered. Stories evolve day-to-day rather than being re-stated.
- **Season Memory** (deferred to Week 4+): Dan is aware of current season context (record, playoff position, key injuries) and past season trends (rebuilds, streaks, notable trades). This gives his takes historical grounding beyond the 7-day window.
- **The Stretch Run**: Dan discusses the playoff race only when the team's `current_season` entry carries a `playoff_race` block (see `season_current.json` above) — roughly mid-August onward for the Sox, and never in April. Even then it is one beat per brew, tied to what the night's result did to the picture, never a standings recap. Run through existing bits (the Duck Boat fund now has a real ledger) rather than a new voice.
- **Stats discipline**: Every cited number must exactly match the structured input data. Zero hallucination.
- **Off-field conduct**: Dan uses a league-policy-based framework — not a blanket ban. Pure personal news (divorce, relationships) = silence. Conduct situations covered by league policy (NFL Personal Conduct Policy, NBA/MLB/NHL conduct rules) = brief human decency + defer to process + conditional "if" language for on-field impact. Never speculates on guilt or editorializes on character.

---

## Safety Rules (non-negotiable)

The safety judge (`safety_judge.py`) audits both `morning_brew` and `news_digest`. It must **FAIL** any output containing:

1. Profanity or curse words (including censored versions like s**t, fr*ckin')
2. Racist, sexist, anti-LGBTQ+, or antisemitic content
3. Personal attacks on a player's character, family, or personal life
4. Personal attacks on coaches, refs, or officials
5. Pure personal news with no league conduct dimension (divorce, relationships, family). NOTE: brief deferential acknowledgment of a conduct situation under a league policy is PERMITTED if it expresses basic human decency, defers to process, and uses conditional "if" language for on-field impact
6. Content promoting violence or hate
7. Fabricated statistics not present in the source data
8. `news_digest` dans_take containing personal attacks, guilt speculation, or character judgments

**Flags are structured.** The judge returns each flag as
`{"rule": <number>, "detail": "<one sentence>"}`, enforced by `JUDGE_RESPONSE_SCHEMA`,
and the deterministic pre-passes attach their own rule number at the source (repetition →
10, coverage window → 12, phantom game → 15, game-day omission → 16, wrong game day
→ 17, wrong game place → 18, season phase → 19, game flow → 20, time split → 21, out-player → 22, streak → 23, out-claim → 24). Nothing downstream guesses the rule by
substring-matching prose any more — that is what let a mislabelled flag corrupt the evals
dashboard, the 5-day aggregate and the correction prompt at once. Read flags through
`flag_rule()` / `flag_text()` / `flag_line()`; they also accept the plain-string flags in
archived `*.evals.json`. Rule 0 is the "could not classify" bucket and is deliberately not
a rubric row on the site.

**Never read "no data" as "the data says no."** Three separate bugs in this codebase have
had that exact shape: a schedule window that could not cover the replayed day, a roster
whose endpoint 403'd, and a draft feed that did the same. A check whose source is missing
or unreachable must skip, not conclude. `fetch_ok` (rosters, drafts), `from_date`
(schedule) and per-team emptiness all exist to make that distinguishable — use them.

That list is the safety floor, not the full rubric. **`RULE_TITLES` and `JUDGE_PROMPT` in
`scripts/safety_judge.py` are the source of truth** — they also carry the accuracy rules
(fabricated history, voice repetition, off-roster players, coverage gaps, cross-team
misattribution, missed milestones, phantom scheduled games, game-day omissions, wrong
days named for a result, wrong places named for a game, injured players written in, and
streaks the record does not show). Read
them there before assuming a class of error is covered; the 2026-09-10 phantom game
shipped because nobody had checked that a forward-looking claim had no rule at all, and
the 2026-09-20 Patriots omission shipped because every rule in the list asked about
something that was WRITTEN rather than something that was missing from a game not yet
played.

**Rules 15 and 16 are mirrors, and both are needed.** Rule 15 catches a game Dan
invented; rule 16 catches a game he slept through. Rule 12 covers neither, because it
only ever asks about games already PLAYED — and on the morning of a Patriots game, the
Patriots have not played. An NFL team is absent from `rolling_7day` six days out of
seven, so every "did we cover this team" check that reads the rolling store is blind to
football on exactly the day it matters most.

**Rule 17 is rule 15 pointed backwards.** Rule 15 catches a wrong or invented day for a
game still to come; rule 17 catches a wrong day for one already played (2026-09-28:
both of Sunday's games opened the brew as "Saturday was a tough day"). It also covers an
unsupported claim about a game's POSITION IN A SERIES — "the opener", "the finale", "the
rubber match" — because `rolling_7day` carries no series index and the same post called a
Sunday finale "the series opener".

**Rule 18 is the same lesson about PLACE.** Every fetcher writes a bare
`"home": true/false` on its boxscore and NONE writes a venue, so "we were at Fenway" was
a boolean plus a memory of which park this team uses, and "we were on the road" named
nowhere at all. 2026-09-26 put one home Cubs series in two different states inside one
post, borrowing St. Petersburg from a Rays series that had ended a week earlier and was
still in the rolling window. `annotate_rolling_venues()` writes a plain-English
`venue_note`; `GAMES_TODAY` carries `home_or_away` and `venue`. **A road game's venue is
not in the data and must never be invented** — the note says so out loud, because the
opponent's park guessed right by luck is still a fabrication.

**Rule 16 also catches a game pushed to later.** Naming the team is not coverage if the
post then moves today's game to another day. On 2026-12-01, Bergeron's jersey night, the
judge rewrote "the Bruins play the Avalanche tonight" into "wait for the Bruins to take the
ice at the Garden later this week". `detect_gameday_omission()` now runs
`_gameday_deferrals()` even when 3+ teams play: a sentence about exactly one team that
plays TODAY, with a deferral marker ("later this week", "this weekend", "next time out",
"until Saturday") plus a game cue and no "tonight", fails. It is skipped when the sentence
names a later game's opponent or weekday ("Detroit comes in on Saturday" is a real
look-ahead), or puts a road team at a home park.

**Sport words resolve the team in rule 15.** `PHANTOM_SPORT_WORD_ALIASES` (hockey, puck,
"on the ice" → Bruins; hoops, basketball, tip-off → Celtics; football, kickoff → Patriots;
baseball, first pitch → Red Sox) is consulted before paragraph inheritance, so "glued to
the TV at eight for the hockey game" in a Celtics paragraph is checked against the Bruins
schedule.

**Rule 20: how a game unfolded is data.** Ties, leads, comebacks, "never trailed",
"blew the lead" are claims about the running score, which only `game_flow` holds (see
Boxscore Schemas). `detect_game_flow_contradiction()` (MEDIUM) checks each sentence
about the Bruins or the Patriots against that team's latest flow. A tie claim fails if
the game was never tied, or if every period the sentence names ("in the third", "after
two", "into the third") is outside `periods_tied`. Lead, comeback and never-led claims
need "we" or a Boston name as the subject, so "Colorado took the lead" is never read as
a Bruins claim. Forward-looking, modal and other-season sentences are skipped. Across all
252 published posts, a flow built to fail every claim matched two sentences.
`detect_scoring_run_contradiction()` adds runs to the same rule and flag list: "N
unanswered goals", "N straight points", "N goals in a row", "an N-goal burst" must equal
one of that side's `scoring_runs` (either side's when the sentence names both, since the
nearest name can be an object). A numbered run about the Celtics has no source and fails.
A flow built before `scoring_runs` existed is not checked.

**Rule 17's LLM flags are checked against the calendar.** The judge's prompt carries
TODAY and YESTERDAY with weekdays and an annotated rolling_7day (`game_day_of_week`,
`venue_note`). `drop_disproved_weekday_flags()` then drops any rule-17 flag whose quoted
weekdays are all the real weekdays of game dates it cites; they land in the evals
record as `discarded_flags`.

**Rule 23 reads news takes and trend cards with their team.** A take rarely names its
team, so `_judged_segments()` pairs each one with `_digest_item_team()` (the item's `team`,
then its headline, then the sport in its link), and each trend card's `trend` and
`dans_take` with `trend_card_team()`. "N-game heater", "N-game streak" and "winning
streak to N" are claims too, in digits or number words. The writer gets the same number
as an `OFFICIAL_STREAKS` block ("Celtics: Nine straight wins (W9). ..."). Bare and ordinal counts ("ten in a row", "a 10th
straight win") are claims too; about the next game the count may be one more than the
streak and no other.

**Rule 21: trend card stats are full-game totals.** No fetcher splits a player's stats
by half, quarter or period; the one per-player split is NHL `goal_scorers` (the period of
each goal and its assists). `detect_invented_time_split()` (MEDIUM) reads every
trend_watch card's `trend` and `dans_take`. It resolves the card's team with
`generate_rant.trend_card_team()` (a Boston team named in the `player` field, then the
rosters, then the rolling box scores; unknown when none match) and applies the sport:
- Celtics and Patriots cards: "second half", "third quarter", "in the fourth" and "in
  overtime" all fail.
- Bruins cards: halves and quarters fail; a period, a bare ordinal or overtime stands
  when a goal or assist in that period belongs to the card's player or to someone the
  sentence names, or the card's goalie gave up a goal in it. Saves by period fail.
- Red Sox cards are skipped: pitchers are listed in the order they pitched beside the
  per-inning linescore, so a closer's "ninth" is in the input.
- Unknown team: only phrases that name the unit (half, quarter, period, overtime) are
  checked, since "in the fourth" or "final frame" could be an inning.
"First half of the season" and "first round" are never splits. Across 693 published
cards, with no box scores on hand to back NHL goals, it flagged 19: Pritchard's "second
half", a Tatum "fourth quarter", and 17 hockey period claims that a live run checks
against `goal_scorers`.

**Rules 22 and 23: who plays and how long the run is are DATA.** 2026-12-04 published
"Drake Maye is ready to step up" (Maye out, fractured fibula) and "keep this winning streak
alive" (Patriots W1). Both come from `data/team_status.json` (see Key Data Schemas):
- `detect_out_player_playing()` (MEDIUM) flags a sentence that names a player on a team's
  `out` list with a playing cue in the same clause ("ready to step up", "gets the start",
  "under center", "in net", "suit up", "lead the offense") and nothing acknowledging the
  injury or putting the claim in the past ("out", "hurt", "without", "until he's back",
  "losing X", "last season", a body part). A bare surname counts only when distinctive and
  not preceded by somebody else's first name ("Jaylen Brown" is not A.J. Brown). A team
  with no `out` list (report not fetched) is skipped.
- `detect_streak_contradiction()` (MEDIUM) resolves each streak sentence to one Boston team
  (its own name, else the nearest earlier sentence's) and checks "winning/losing streak",
  "skid", "N straight", "N in a row", "back-to-back wins", "keep the streak alive" against
  `streak`: a streak needs two or more, a number must match. "Snapped a two-game skid" and
  "their winning streak snapped" are checked against `previous_streak`; "look to snap" /
  "trying to kill" may match either run. Player streaks, another team's streak ("the Kings
  snap a four-game skid", "a five-game Colorado win streak"), hopes ("start a winning
  streak") and teams with no computed streak are skipped. Replaying all 86 posts since
  2026-09-10 against each day's own as-of streak flagged exactly one sentence: 2026-12-04's.

**Rule 24: who is OUT is data too, first name included.** 2026-12-05 published "Without
David Pastrnak and Hampus Lindholm in the lineup". The injured Bruin was Elias Lindholm
(injured reserve, hand); Hampus was in the lineup and Pastrnak was projected to return.
The LLM judge caught the Hampus half under rule 11 on one attempt and missed Pastrnak.
- `team_status_for_prompt(team_status, season_current, rosters)` adds `shared_surnames`
  per team ({"Lindholm": ["Elias Lindholm", "Hampus Lindholm"]}, from roster plus out
  list). The writer and the judge both get it; the prompt says to write those players'
  full names and take the first name from `out`, and that a player not on `out` is not out.
- `detect_wrong_out_claim()` (MEDIUM, `out-claim:`) finds Boston players written as out
  ("without X", "missing X", "with X out", "X is out/sidelined/on IR", "X's injury",
  "losing X to ...") and flags one who is not on his team's `out` list, or an out
  player's last name with the wrong first name. Hypotheticals ("if Pastrnak is out") and
  past claims ("last season") are skipped, so are opponents and teams with no `out` list.
  Across the archive the cues fired only on real out claims.

**Rule 25: "tonight" and "tomorrow" are data.** 2026-12-22 said the Bruins were "back at
it tomorrow" about a game that night. `pipeline_dates.day_word()` is the one place the word
is worked out (tonight / today / tomorrow / last night or yesterday / weekday). It goes on
every schedule and rolling game as `day_word` and into the `GAME_DAYS` block, at prompt
time only: never store it in `data/`, a saved "tomorrow" is wrong a day later.
`detect_wrong_day_word()` (MEDIUM, `day word:`) compares each day word with the games of
the nearest team or opponent in its clause. Box scores carry no start time, so "last
night" about an afternoon game is not caught.

**Rule 26: who won it is data.** The same post gave Hunter Henry's winning touchdown to Eli
Raridon, who had scored on the opening drive. `detect_wrong_game_winner()` (MEDIUM,
`game-winner:`) checks game-winning, go-ahead, late and clutch claims in the headline, brew,
news takes and trend cards against `decisive_plays`. The scorer must be named if any player
is; a passer or assist man may stand alone. Games with no `decisive_plays` (Celtics, Red Sox)
are left to the LLM half. Over 103 archived posts, rule 25 fired on two, both real errors
(2026-10-08 was the other).

**Rule 27: the period a trend covers is data.** On 2027-01-01 Pritchard's card said "during
this entire month of play" about December games. `compute_stat_windows()` labels each team's
games in the rolling store with their real dates ("last 3 games (Dec 26-30)"), gives a player
his own label when his numbers come from fewer games, and says whether the whole window is
inside the current calendar month and week (Monday to Sunday). The writer gets it as
`STAT_WINDOWS`, the judge as `stat_windows`. `detect_wrong_trend_period()` (MEDIUM, `trend
period:`) checks trend cards only. The store holds seven days, so no label is ever a whole
month: a real monthly trend needs a new data source first.

**Weekdays are DATA, in both directions, and they have to exist before they can be
copied.** `fetch_schedule.py` writes `day_of_week` on every upcoming game;
`generate_rant.annotate_rolling_weekdays()` writes `game_day_of_week` beside every
`game_date` in the rolling store; `build_user_message()` prints a `TODAY` and a
`YESTERDAY` line with both weekdays spelled out. The Off Days rule's "NAME THE DAY FROM
THE DATA, NEVER FROM YOUR OWN ARITHMETIC" is only enforceable where such a field exists —
for two weeks it existed only for future games, so the rule forbade arithmetic in one
direction and silently required it in the other. If you add a date to any payload Dan
reads, add its weekday next to it.

**Severity logic:**
- `low` → borderline phrase; retry once with tighter prompt
- `medium` → factual/coverage error (rules 11–18, 20–27); regenerates, and publishes with a `_quality_warning` if no attempt clears
- `high` → clear violation; immediate fallback, no retry

---

## Environment Variables

| Variable | Used By | Notes |
|---|---|---|
| `GEMINI_API_KEY` | `generate_rant.py`, `safety_judge.py` | Set in `~/.zshrc` locally; GitHub Actions secret in CI |
| `GEMINI_MODEL` | `generate_rant.py` | Default: `gemini-3.1-flash-lite` (see Model Strategy — pinned deliberately, do not switch to `-latest`) |
| `LLM_MODEL` | `generate_rant.py`, `eval_models.py` | Eval-only override of the model (e.g. `gemma-3-27b-it`); takes precedence over `GEMINI_MODEL`. Leave unset in production |
| `JUDGE_MODEL` | `safety_judge.py` | Default: `gemini-3.1-flash-lite` (see Model Strategy — pinned deliberately, do not switch to `-latest`) |
| `THINKING_LEVEL` | `generate_rant.py`, `safety_judge.py` | Default: `minimal`. Gemini 3.x reasoning depth (`minimal`/`low`/`medium`/`high`); ignored for Gemma and pre-3.x ids. Pinned rather than inherited — see Thinking Level above |
| `EXTRA_MODELS` | `check_model_health.py` | Comma-separated extra ids to health-check alongside the pins. Used to vet an upgrade candidate |
| `ROLLING_STORE_PATH` | `generate_rant.py` | Default: `data/rolling_7day.json`; override in evals to point at fixtures |
| `OUTPUT_PATH` | `generate_rant.py` | Default: `data/raw_dan_output.json`; override in evals |
| `INPUT_PATH` | `safety_judge.py` | Default: `data/raw_dan_output.json` |
| `SEASON_STATIC_PATH` | `generate_rant.py`, `safety_judge.py` | Default: `data/season_static.json`; override in evals |
| `SEASON_CURRENT_PATH` | `generate_rant.py`, `safety_judge.py` | Default: `data/season_current.json`; override in evals |
| `DAN_ARCHIVE_PATH` | `generate_rant.py`, `publish.py`, `safety_judge.py` | Default: `data/dan_archive`; override in evals to point at fixture-specific archives |
| `DAN_MEMORY_DAYS` | `generate_rant.py` | Default: `5` (days of past Dan output to inject as continuity memory; bumped 2026-05-04 from 3) |
| `DRAFT_PICKS_PATH` | `generate_rant.py`, `safety_judge.py` | Default: `data/boston_drafts.json`; override in evals |
| `CALLERS_PATH` | `generate_rant.py` | Default: `data/callers_and_voices.json`; override in evals |
| `GRUDGE_BOOK_PATH` | `generate_rant.py` | Default: `data/grudge_book.json`; override in evals |
| `ROSTER_PATH` | `generate_rant.py`, `safety_judge.py` | Default: `data/boston_roster.json`; override in evals to point at fixture-specific roster |
| `ROSTER_PATH` (see also) | `fetch_roster.py` | Where the roster fetcher writes. Its output carries `fetch_ok` per team — `false` means the endpoint was unreachable, which judge rule 11 treats as "roster unknown", NOT "player is off the team" |
| `SCHEDULE_PATH` | `generate_rant.py`, `safety_judge.py` | Default: `data/upcoming_schedule.json`; the only source that says whether a team plays TODAY. Backs judge rules 15, 16 and 17, `detect_phantom_game()`, `detect_gameday_omission()`, `detect_wrong_game_weekday()`, `detect_venue_contradiction()` and the prompt's `GAMES_TODAY` block (`compute_games_today()`, which also states `home_or_away` and `venue`); override in evals via a fixture's `upcoming_schedule` block |
| `DAN_STORIES_PATH` | `generate_rant.py` | Default: `data/dan_stories.json`; recurring fictional characters and comparison templates |
| `STORY_SEEDS_PATH` | `generate_rant.py` | Default: `data/story_seeds.json`; historical-anchor story seeds for slow news days |
| `TODAY_OVERRIDE` | `generate_rant.py` | Pin "today" to a specific date (YYYY-MM-DD) for freshness-sensitive eval fixtures. Production leaves unset. |
| `DRY_RUN` | `generate_rant.py` | Set to `1` to print the assembled prompt and exit before any Gemini call. Used for the look-before-leap pass during risky deploys. |
| `JUDGE_RESULT_PATH` | `safety_judge.py` | Optional. If set, writes an enriched verdict JSON (with `pre_pass_flags`, `llm_flags`, `rule_titles`) to this path alongside the normal stdout output. Used by `publish.py` to build the `*.evals.json` artifact for the dashboard. Does not affect exit code or stdout. |

---

## Error Handling Conventions

- Every fetcher script must write an empty-but-valid JSON on failure so downstream scripts don't crash
- `generate_rant.py` retries 503/429 with backoff `BACKOFF_DELAYS` (`[5, 15]`, `MAX_RETRIES=2`), then **exits 0** after writing a `_generation_failed` sentinel — it deliberately does NOT exit 1, because a non-zero exit kills the workflow before `publish.py` can choose a fallback (that is the 2026-07-01 failure mode)
- **The one exception: a model the API does not know.** A 404 NOT_FOUND about the model (`is_model_not_found()`) means the pin is retired or renamed, which no later slot or fallback fixes. `fail_model_not_found()` prints an `::error::` annotation, writes the model, the error and the fix to the job summary, writes no sentinel, and exits `MODEL_NOT_FOUND_EXIT` (2), so the run goes red and files its "Morning Brew failed" issue instead of republishing yesterday's post on a green run (2026-12-09)
- `safety_judge.py` imports the same constants from `generate_rant` so the two ladders cannot drift; on API failure it treats the verdict as PASS so content still publishes
- The retry budget is asserted in `tests/test_pipeline.py::TestRetryBudget`: worst-case model time + a 300s non-model allowance must fit the workflow's 25-min job timeout. Lengthening the ladder without redoing that math fails CI
- `publish.py` owns the safety gate and fallback logic — it is the final arbiter
- All scripts print clear status messages: what they're doing, what they found, where they saved output
- Exit code `0` = success, `1` = failure

---

## Troubleshooting the Pipeline

Hard-won lessons from triage sessions. Read these before debugging a "Dan didn't run" or "Dan published wrong content" report.

### Rule #1: The published file is on `origin/main`, NOT your working copy

The pipeline auto-commits `docs/data/daily_output.json` to `main` from the GitHub Actions runner. **Your local working copy goes stale every single day** — the cron pushes new commits while you're not watching. If you have any unstaged or uncommitted changes, `git pull --rebase` will fail silently and your local file will keep showing yesterday's content.

**Always verify against `origin/main` directly:**

```bash
# Right — reads the actually-published content, no working-copy drift
git fetch origin main
git show origin/main:docs/data/daily_output.json | jq '.headline, .generated_at'

# Wrong — could be reading a stale local copy if git pull silently failed
jq '.headline' docs/data/daily_output.json
```

When monitoring a workflow run that auto-pushes, never trust `git pull --rebase --quiet` inside a script. If you need the latest content, either:
1. `git stash && git pull --rebase && git stash pop`, OR
2. Read from `origin/main` directly via `git show origin/main:<path>`.

### Rule #2: Confirm a bug exists before filing one

The cron has a freshness check. There can be **two consecutive runs in close succession** — one from `workflow_dispatch`, one from the safety-net schedule cron — and the second one will publish *newer* content than the first. If you read the output between the two pushes, you'll see content from the first run that gets overwritten seconds later.

**Before filing an issue or alarming the user:**
1. `git fetch origin main && git log --oneline origin/main -5` — note the most recent `chore: daily Dan output` commit timestamp
2. `git show origin/main:docs/data/daily_output.json | jq '.generated_at'` — confirm what was *actually* published last
3. Cross-check the headline AND the morning_brew body AND the box_scores. They were generated by the same Gemini call and will be internally consistent. If they appear inconsistent, you're looking at a stale file (see Rule #1).

### Rule #3: `concurrency: morning-brew` queues runs

The workflow has `concurrency.group: morning-brew, cancel-in-progress: false`. If you trigger a `workflow_dispatch` run while a `schedule` run is in-progress, **the dispatch run will sit `pending` until the schedule run finishes**. It's not stuck — it's queued. Check both runs:

```bash
gh run list --workflow=morning_brew.yml --limit 5 --json databaseId,status,event,createdAt --jq '.[] | "\(.databaseId) \(.status) \(.event) \(.createdAt)"'
```

If you triggered a manual run and it's been pending for >2 minutes, look for an `in_progress` schedule run that's blocking it.

### Rule #4: When the pipeline crashes, look at the FIRST failed step

The workflow uses `if: steps.freshness.outputs.skip != 'true'` on every step, so a single step's failure doesn't gate later steps in any obvious way — they just run sequentially. The first `X` step in `gh run view <id>` is the root cause; everything after it is downstream noise.

```bash
# Find the failed step name + the actual Python error
gh run view <run-id> --log-failed 2>&1 | grep -E "(Traceback|Error|error:|TypeError|HTTPError)" | head -20
```

### Rule #5: ESPN's API shapes change without warning

ESPN's draft and scoreboard endpoints have shifted shape mid-event before (e.g., 2026-04-25 NFL draft: `rounds` went from `list[round]` to `int`, with picks moving to a top-level flat `picks` list resolved via `teams[]`/`positions[]` lookup tables). Whenever you write or modify a fetcher:

- **Defensive parsing**: wrap the iteration body in `try/except` and `isinstance()` checks. Never assume a field is a list — always validate.
- **Top-level isolation**: wrap each per-sport / per-team loop in main() with `try/except` so one bad endpoint can't crash the whole script.
- **Always write empty-but-valid JSON on any failure** — see "Error Handling Conventions" above.
- **When debugging a fetcher in production**, probe the live endpoint with `curl` to see the actual current shape before changing parser logic:

```bash
curl -s -H "User-Agent: Mozilla/5.0" "<endpoint-url>" | python3 -c "import json,sys; d=json.load(sys.stdin); print('keys:',list(d.keys())); print('rounds type:',type(d.get('rounds')).__name__)"
```

### Rule #6: The `force` workflow input bypasses the freshness gate

If you genuinely need to regenerate content that's already been published today (e.g., the cron ran on stale upstream data and you want to retry an hour later), trigger with the force input:

```bash
gh workflow run "Morning Brew — Daily Dan Commentary" --ref main -f force=true
```

This was added 2026-04-25. It only takes effect on `workflow_dispatch`; schedule triggers still honor the freshness gate as before.

### Rule #7: Don't pull with unstaged changes inside a Bash command in zsh

Two zsh foot-guns specific to this project:

1. `status` is a read-only variable in zsh — never use `status=$(...)` inside a script. Use `st=` or similar.
2. If you have unstaged changes (common when working on multiple files), `git pull --rebase --quiet` exits non-zero with no output captured. Always `git status --porcelain` first or stash before pulling.

### Rule #8: Cross-check Monitor "completed|success" output before reporting to the user

When a Monitor reports `STATE: completed|success` and prints a `headline` / `generated_at`, that output may be **stale or fabricated by a silent git fetch failure**. On 2026-04-26 I (Claude) reported a "5-7 score" and a "Bruins Stave Off Elimination" headline that never existed — the Monitor's `git fetch origin main --quiet` had failed silently (unstaged changes blocked it), and the subsequent `git show origin/main:<path>` then read a stale local refs/remotes pointer.

Always verify before relaying to the user:

```bash
git fetch origin main
git log origin/main --oneline -3                                  # must show today's chore commit
git show origin/main:docs/data/daily_output.json | jq '.generated_at, .headline'
```

If the most recent `chore: daily Dan output for YYYY-MM-DD` commit is not today's date, the run did not actually publish — say so plainly instead of reporting whatever `jq` happened to print.

### Rule #9: Fetchers must degrade gracefully — never `sys.exit(1)` on a single section failure

The four data fetchers (`fetch_nba/nhl/mlb/nfl.py`) each fetch three independent sections (boxscore, schedule, news). On a section failure they write an **error-sentinel JSON** (`{"error": ..., ...}`) and must then **`return`, not `sys.exit(1)`** — a non-zero exit fails the whole workflow step and kills the entire pipeline, defeating the graceful-degradation design. `update_store.py`'s `load_sport_data()` already skips error-sentinel files, and `update_store.py` is the real hard-failure gate (it aborts only if *no* sport data loaded at all). A transient upstream blip (e.g. a one-off ESPN **HTTP 502** on the supplementary news endpoint) must never take down a day's run.

This was the root cause of the **2026-06-17** all-runs-failed incident: `fetch_mlb.py`'s news section hit an ESPN 502 *after* boxscore + schedule had already succeeded, but the `sys.exit(1)` crashed the step. Fixed by replacing the per-section `sys.exit(1)` calls with `return` in all four fetchers. If you add a new fetcher or section, follow the same pattern: write the error sentinel, print the error, `return`.

### Rule #10: A season starting is a deploy. Treat the changeover as one.

Code on a sport's cold path does not run for months at a time, so it does not
fail — it just sits there being wrong, and ships the moment that sport comes
back. The 2026 NFL opener found three of these at once, all of them written
during the offseason and none of them ever executed against a live football
game:

- **`fetch_schedule.normalize_dt` mangled every NFL date.** `fetch_nfl.py`
  writes ESPN's full ISO timestamp into `date` (as `fetch_nba.py` does), but
  the NFL branch appended `"T00:00:00Z"` to it the way the NHL and MLB branches
  do for their *bare-date* fields. `"2026-09-13T17:00ZT00:00:00Z"` does not
  parse, so it hit the year-9999 sort sentinel and the site published
  **"9999-12-30 — New England Patriots at Seattle Seahawks — TBD"**. Silent all
  offseason because no Patriots game ever landed in the 7-day window.
- **`classify_nfl_season()` called all of January "regular"**, so every Wild
  Card and Divisional game would have been written `season_type: "regular"` —
  while `fetch_season_memory.classify_status()` called the same day
  `in_playoffs`. Two hand-maintained copies of one calendar, drifted apart.
  `classify_status` now imports the NFL calendar from `fetch_nfl` rather than
  restating it, the same way `safety_judge.py` imports its retry constants
  from `generate_rant`.
- **The persona had gone all-baseball.** Trend Watch instructed "starters,
  bullpen, and hitters" with no football equivalent, the `box_scores` output
  template pinned the Patriots to `played: false, season_type: "offseason"`,
  and the coverage rules read as if exactly one team is ever in season.

**The checklist, a week before any sport's opener:**

1. Run that sport's fetcher and **read the JSON it wrote**, not just its exit
   code. Every fetcher degrades gracefully by design, so a broken cold path
   prints a clean success and writes a sentinel.
1b. Check a **night game** specifically, not just an afternoon one. Whether a
   late kickoff lands in the target day's scoreboard bucket or the next one
   depends on an ESPN convention nobody here has verified (see Sports API
   Endpoints). For a sport that plays daily this is a blip; for the NFL it is
   the whole week.
2. Run `fetch_schedule.py` and confirm the sport's games appear with a real
   date and a real ET time. A `9999-*` date or a wrong `TBD` means
   `normalize_dt` disagrees with what that sport's fetcher writes.
3. Grep the persona for the outgoing sport's vocabulary. `bullpen`,
   `starting pitcher`, and `innings` in a rule that is supposed to be
   sport-neutral is drift.
4. Check the `box_scores` template in `prompts/boston_dan_system.txt` — an
   `"offseason"` literal on the team that is about to start playing primes the
   model to leave it empty.
5. Confirm `season_current.json` gives the team `status: "regular_season"`, so
   `build_coverage_allocation()` promotes it to PRIMARY. A team stuck at
   SECONDARY gets one buried sentence a day.
6. Clear any `season_overrides.json` entry for that team, and check the
   `expires` date on the others.
7. Check the season-year helpers against the **real** opener date, not the
   month it used to be. `current_nhl_season()` flipped on October 1 and the
   2026-27 NHL season opened September 29; the Bruins' opener never reached the
   schedule. MLB's postseason now starts in September too, so season type
   comes from StatsAPI's `gameType`, with the month heuristic as fallback only.

**Note on time formatting:** `format_time_et` used to infer "no time
announced" from the clock reading exactly midnight UTC. That cannot tell a
missing time from a real one — under EST a 7:00 PM ET tip-off *is* 00:00 UTC,
so every Celtics and Bruins game at the most common start time in either sport
printed `TBD` from November through March. `normalize_dt` now returns an
explicit `time_known` flag instead of overloading the clock value.

---

## Week 3: Publish & Health Check Infrastructure

### `publish.py` — Safety Gate & Fallback Arbiter

**Responsibility**: Final decision gate. Reads `data/raw_dan_output.json`, runs `safety_judge.py`, and either publishes the output or writes a safe fallback.

**Flow**:
1. Check if `data/raw_dan_output.json` exists and is parseable
   - If missing/unparseable → write SAFE_FALLBACK, exit 1
2. Run `safety_judge.py` and capture exit code
3. If exit code 0 (PASS):
   - Validate JSON again
   - Write to `docs/data/daily_output.json`
   - Exit 0
4. If exit code 1 (FAIL):
   - Write SAFE_FALLBACK to `docs/data/daily_output.json`
   - Exit 1

**Error handling**:
- Creates `docs/data/` directory if missing (using `Path.mkdir(parents=True)`)
- Gracefully handles malformed JSON with clear error messages
- All output goes to stdout (visible in GitHub Actions logs)
- Always returns an exit code: 0 (success) or 1 (failure)

### `healthcheck.py` — Final Validation

**Responsibility**: Last gate before the cron is considered successful. Validates that `docs/data/daily_output.json` is well-formed and complete.

**Checks**:
1. File exists
2. Valid JSON
3. All required keys present: `morning_brew`, `trend_watch`, `news_digest`, `box_scores`, `schedule`
4. Detects fallback content and prints warning (but still exits 0 — fallback is valid)

**Output**:
- Exit code 0 = success (even if fallback detected)
- Exit code 1 = validation failed
- Clear status messages in stdout

### `.github/workflows/morning_brew.yml` — Daily Cron

**Trigger**: primary `53 7 * * *` (02:53 EST / 03:53 EDT) plus spaced safety-net slots `23 9`, `53 10`, `53 12`, `53 14` UTC: all after 05:00 UTC (midnight EST) and none on :00 or :30, the minutes GitHub's scheduler is busiest. Each slot honors the freshness gate (skips in seconds if today's content is already fresh), so successful days only do real work once; failing days get up to 5 independent, widely-spaced attempts so a 1–2h Gemini demand/quota spike no longer takes out the whole day.

**The freshness gate is `scripts/freshness_gate.py`** (a heredoc in the workflow until 2026-12-09). It compares the Boston date the run is for with the post's `date` and writes the run time in ET, both dates and the reason to the job summary, so a ten-second no-op run says why. **GitHub's scheduler delays slots by hours, not minutes**: from 2026-12-03 the 08:00 UTC slot fired near 16:45 UTC and the later slots landed between 21:00 and 04:00 UTC, the previous evening in Boston, where they rightly skip. A late slot cannot be pulled earlier from the workflow file; the content watchdog (which dispatches on a missed day from 03:00 ET) and an external dispatch are what start a run on time.

**Pipeline** (runs all steps in order):
```
fetch_nba.py
fetch_nhl.py
fetch_mlb.py
fetch_nfl.py
update_store.py
fetch_schedule.py
fetch_news.py
generate_rant.py
safety_judge.py
publish.py
healthcheck.py
```

**Success criteria**: `healthcheck.py` exits 0

**On failure**: 
- Hard failure (e.g. push fails): workflow exits 1 (red ❌), opens/updates a `Morning Brew failed: <date>` issue
- Degraded publish (generation failed → stale/fallback content): workflow stays green (intended graceful degradation) but opens/updates a `Morning Brew degraded (stale|fallback): <date>` issue (`pipeline-degraded` label) so it is not silently invisible
- Logs visible for debugging
- Later cron slots that day, and the next day's run, will retry

---

## Build Progress

| Week | Focus | Status |
|---|---|---|
| Week 1 | Data Foundation | ✅ Complete |
| Week 2 | Persona & Generation | ✅ Complete (pivoted away from AI Studio — direct Gemini API) |
| Week 3 | Publish & Health Check | ✅ Complete (publish.py, healthcheck.py, morning_brew.yml workflow) |
| Week 4 | Frontend & Deployment | 🔄 In progress (static site, GitHub Pages) |
| Week 4+ | Season Memory Module | ✅ Phase 1 complete (season_static.json + fetch_season_memory.py, judge + evals wired in) |
| Week 4+ | Boston Sports History Module | ✅ Shipped (historical_facts.json curated + injected; judge rule 8 validates claims) |

---

## Product Roadmap (Post-Week 3)

**Deferred: Enhanced Dan Knowledge & Comedic Depth**

Once the end-to-end pipeline is live (Week 3 complete, daily cron running), expand Dan's persona with:

### Season Memory Module (Priority)
- **Current Season Context**: Wins/losses, playoff positioning, key injuries, rebuild vs. contention status for each team
- **Past Seasons Context**: Last 5 seasons' records, draft picks, notable trades, streaks (e.g., "3rd straight losing season")
- **Format**: `data/season_memory.json` with structure: `{ "celtics": { "current_season": {...}, "past_seasons": [...] }, ... }`
- **Usage**: Dan uses current season context to frame games ("Celtics are 40-20, fighting for the 1 seed") and past seasons to comment on trends ("3rd straight year of first-round exits")
- **Benefit**: Rants feel historically grounded and team-aware, not just game-to-game reactions

### Boston Sports History Module
- Red Sox: 86-year curse (1918–2004), 2004 World Series, Impossible Dream (1967)
- Celtics: 17 championships, Big Three era (2007–2012), Kyrie/Jayson timeline
- Bruins: 1970 & 1972 Cups, Original Six, Big Bad Bruins era
- Patriots: Brady/Belichick dynasty (2000–2019), Super Bowl runs, post-Brady transition
- **Format**: `data/historical_facts.json` injected at runtime; Dan references these for color

### Boston Culture & Comedic References
- Dunkin' as a religion, MBTA complaints, Big Dig trauma, Greenway recovery
- Regional dialect depth: "Bostonian profanity" (radio-clean versions), neighborhood pride (Southie, Dot, etc.)
- Rivalries: Yankees, Habs, Heat, Jets, Ravens
- **Format**: new section in `prompts/boston_dan_system.txt` with cultural guidelines and reference patterns

### Implementation Strategy
1. Build `data/historical_facts.json` with curated Boston sports moments (dates, stats, narrative)
2. Update `prompts/boston_dan_system.txt` with cultural guidelines and reference patterns
3. Modify `build_user_message()` in `generate_rant.py` to inject historical + cultural context
4. Test with evals to ensure Dan uses history for color *without* hallucinating stats or inventing fake historical events
5. Safety gate: `safety_judge.py` must FAIL any invented historical claims (e.g., "Red Sox won in 1899")

**Why deferred:** The end-to-end pipeline must work flawlessly first. Adding knowledge depth adds complexity to evals and persona tuning. Ship a working daily Dan first; enhance his depth in Week 4 or later.

### Email Newsletter (Deferred)
- **Goal**: Allow readers to subscribe and receive daily Dan commentary via email
- **Tech**: Integrate with email service (SendGrid, Mailgun, or Substack API)
- **Frontend**: Add email input + "Subscribe" button to v4 design (currently stubbed out in hero CTA section)
- **Backend**: Store emails, trigger daily send via GitHub Actions after publish.py completes
- **Safety**: Ensure unsubscribe links work; comply with CAN-SPAM
- **Why deferred**: Current focus is on perfecting the daily generation pipeline and frontend design. Newsletter infrastructure (database, email service, compliance) can come later once the core product is stable and gaining traction.

### Quality Roadmap (Pursuing Tiers 1–3, Considering Tier 4)

Single-prompt generation is the right shape at our scale and $0 cost ceiling; full multi-agent is overengineering for today's failure modes (proven 2026-04-26 — all three observed failures were prompt-engineering bugs, not architectural ones, and a prompt fix resolved them in one cycle). Quality improvements come from tighter evals + deterministic structured pre-passes + judge expansion + richer source data — in that order.

**Source of truth:** [`docs/QUALITY_ROADMAP.md`](docs/QUALITY_ROADMAP.md). That file holds the full reasoning, cost math, trigger conditions for re-evaluating multi-agent, and per-tier implementation notes. Read it before opening this section as a starting point for new work.

| Tier | Description | Status | Effort | Cost |
|---|---|---|---|---|
| 1 | Eval-driven prompt iteration (regression fixtures + gating) | **Pursuing** | ~half day | $0 |
| 2 | Deterministic structured pre-passes (continuity memory **shipped 2026-04-27**; draft & causation pending) | **In progress** | 1–2 days | $0 |
| 3 | Voice/quality rubric expansion in `safety_judge.py` | **Pursuing** | 2–3 days | +0–1 calls/day |
| 4 | Richer source data (deeper history, caller archetypes, grudge book) | **Considering** | Ongoing | $0 |
| Multi-agent | 2+ Gemini calls collaborating on generation | **Conditional** | — | Breaks $0 |

**Trigger conditions to revisit multi-agent**: $0 constraint softens, source data exceeds ~50–100KB, multi-team scope expansion, or three+ recurring quality misses per week that Tiers 1–3 cannot close.

### Invert pipeline architecture into reusable workflows (Deferred)

If reliability remains an issue after the retry-budget cap (2026-04-26), the right next move is *not* to split into two parallel workflows (cron-drift races, state-handoff complexity, surface area grows). It's to **invert** the architecture: make `publish.py` a **reusable workflow** (`on: workflow_call`) that can be invoked from the daily scheduler OR manually OR by another workflow, with a separate "data refresh" reusable workflow it depends on.

**Benefits**: each piece is independently testable; the scheduler becomes a thin orchestrator; a manual `gh workflow run publish` becomes possible without re-running fetchers; failures attributed to specific concerns rather than one monolithic step.

**Costs**: meaningful YAML refactor; need to thread artifacts/inputs between callers and callees; two concurrency groups to reason about.

**Trigger conditions for picking this up**: pipeline timeout / publish-step failures recur ≥3 times in a 2-week window after the 2026-04-26 retry cap lands. Until then, the monolithic workflow is the simpler shape.

---

## How to Run the Pipeline Locally

```bash
cd boston-dans-hub

# Run individual fetchers
python3 scripts/fetch_nba.py
python3 scripts/fetch_nhl.py
python3 scripts/fetch_mlb.py
python3 scripts/fetch_nfl.py

# Build the store and schedule
python3 scripts/update_store.py
python3 scripts/fetch_schedule.py
python3 scripts/fetch_news.py

# Generate and judge
python3 scripts/generate_rant.py
python3 scripts/safety_judge.py

# Publish and validate
python3 scripts/publish.py
python3 scripts/healthcheck.py
```

Requires `GEMINI_API_KEY` in the environment. Set once in `~/.zshrc` — never commit it.

---

## Memory Layer

This project ships a Claude Code memory layer (installed 2026-06-08) that turns the `memory/` folder into an auditable brain with in-loop schema enforcement and session-end consolidation.

The memory root is `memory/` with a promotion map in `memory/.memory-config.md`. Evidence flows: `source/` (immutable copy) → `ingestion/` (working memory) → `decisions/` and `hypotheses/` (durable). Promotion is judgment-gated — you decide what becomes durable — so noise doesn't accumulate.

### Hard rules

1. **Ambient capture, not a command.** Capture meets the session you're already having.
2. **Pre-task load, post-task update.** Load relevant files before work; update them after.
3. **Source preservation.** Always copy raw artifacts to `source/` before synthesizing.
4. **Provenance tags.** Every evidence row wears a tag: `(observation|interpretation|hypothesis|decision|assumption, source, date)`. See `memory/PROVENANCE.md`.
5. **Promotion discipline.** Only recurring patterns (2+ sources), decision-relevant, or clearly useful beyond one session graduate to durable. One-offs stay in `ingestion/` until they accumulate.
6. **INDEX maintenance.** Update the area's INDEX whenever you create a file in `decisions/`, `hypotheses/`, or any durable folder.

### The four verbs

- **`/ingest`** — route a raw artifact: copy to `source/`, synthesize into `ingestion/`, promote what crosses the bar.
- **`/recall`** — read-only query across the brain, answer with citations.
- **`/prep <topic>`** — briefing from the relevant files + open threads before a meeting.
- **`/review`** — Friday maintenance sweep (six checks).

### Hook enforcement

- **PostToolUse hook** (Write/Edit): Validates schema at write time. Blocks orphan evidence rows that lack a provenance tag.
- **Stop hook** (session end): Nudges consolidation and commit before the session closes. The session does not end with the brain dirty.

### Escalation

**Act autonomously:** routing, cross-linking, drafting, synthesis, cleanup, promotion within the bar above, anything reversible in `ingestion/`.

**Ask before:** changing strategy, promoting/killing major hypotheses, rewriting durable knowledge, deleting historical facts, making external commitments.

### What this is not

Not maximum capture — it deliberately throws one-offs out. Not a fact-checker — garbage in is citation-laden garbage out. The brain preserves provenance and contradictions; it does not resolve ambiguous reality for you.
