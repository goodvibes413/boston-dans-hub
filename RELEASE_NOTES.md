# Release Notes — Boston Dan's Hub

Running log of what shipped and why. Reverse-chronological. Updated after each session.
`CLAUDE.md` holds architecture and conventions; this file holds decisions, rationale, and context.

---

## 2027-01-02 — "This entire month", on January 1

Pritchard's Jan 1 trend card said he "has been lights out from beyond the arc during this
entire month of play". The month was one day old. No prompt block said which dates the stats
covered. There was also no monthly stat behind it: the writer gets a 7-day rolling store and
nothing longer, so "entire month" was the model's own stretch.
- `compute_stat_windows()` labels each team's and player's games with their Boston dates
  ("last 3 games (Dec 26-30)") and says whether they all fall in the current calendar month
  and week. The writer gets it as `STAT_WINDOWS` and names the period from the label. There is
  no "December 2026" label, because seven days of games cannot support one.
- New judge rule 27, with `detect_wrong_trend_period()` ahead of the LLM call, on trend cards
  only. In the brew "all week" is usually about Rick or the news. MEDIUM, like rules 25 and 26.
- Weeks run Monday to Sunday. "This past week" is fine, and so is a look ahead.
- The punch-up pass may not add "this month" or "this week" to a card's take.
- Tests: `TestTrendPeriodsComeFromTheData`.

## 2026-12-22 — The wrong night and the wrong hero

Two errors in the Dec 22 post. "The Bruins are back at it tomorrow on the road against the
Islanders" was about a game that night at 7:00 PM ET. And DeVito found "Eli Raridon in the
end zone to steal a win": Raridon's touchdown was the opening drive's, and Hunter Henry
caught the winner with 0:08 left. In both cases every fact in the prompt was right and the
last step was left to the model.
- `day_word()` works out tonight / today / tomorrow / last night or yesterday / weekday from
  the ET run date. Every game in the prompt carries it, and `GAME_DAYS` lists them all.
- New judge rule 25, with `detect_wrong_day_word()` ahead of the LLM call. No check had ever
  read the word "tomorrow". Replayed over the 103 posts in git history it fires twice, on this
  post and on Oct 8 ("at the Garden tomorrow against the Utah Mammoth", played that night).
- `scoring_sequence` names the scorer, passer and yards (NFL) or scorer and assists (NHL), and
  `decisive_plays` marks the game-winning, go-ahead, late and final-drive scores. The writer
  gets them as `DECISIVE_PLAYS` and may use those words only for the players named there.
- New judge rule 26, with `detect_wrong_game_winner()`. It catches the brew sentence and both
  halves of Raridon's trend card.
- Both are MEDIUM: they force a rewrite, and after three failed attempts the post still
  publishes with a `_quality_warning`, like the other factual rules.
- The punch-up pass may no longer change a day word or add a "clutch" or a "game-winning".
- A rule 25 or 26 flag quotes the right time and score, so the retry no longer lists those
  numbers as unverifiable.
- The "Wrong day named for a result" count on the archive was a different bug, the judge's own
  weekday arithmetic, fixed on Dec 21 (next entry but one).
- Tests: `TestDayWordsAreComputed`, `TestDecisivePlaysNameTheScorer` and
  `TestRules25And26AreWired`, on ESPN's real scoring plays for the game.

## 2026-12-21 — "Ten" three times for an official nine

The Dec 21 post (generated on `main`, before this branch's earlier streak fix) said the
Celtics pushed "their winning streak to ten", Tatum's Heater card said "this ten-game
heater", and a news take said "Make that ten straight now" right under ESPN's "9th
straight win". The streak counted the Dec 11 NBA Cup final. Of what was asked, this
branch already skipped the Cup final in the streak and read news takes; this adds:
- The streak counts regular-season games only (`streak_results()`; the postseason run
  in the playoffs). Result rows carry `season_type`. ESPN types the Cup final's
  competition "Commissioner's Cup" while calling it Regular Season, so that type now
  marks it too, beside the note.
- The writer gets `OFFICIAL_STREAKS`, each streak in words ("Nine straight wins (W9). A
  win in the next game would make it ten."), and is told to use it in the rant, trend
  cards and news takes.
- Rule 23 now reads trend cards and catches "N-game heater", "N-game streak", "winning
  streak to N", ordinals and number words to twenty. It catches all three Dec 21 lines.
  An archive scan led to vetoes for a player's own heater, head-to-head runs ("a
  seven-game streak to them"), and per-game counts ("third straight game"). "C's" no
  longer reads as a possessive, and an opponent in object position ("survive Wizards
  for eighth straight") no longer takes the streak.
- Test: `TestOfficialStreakIsTheStandingsStreak` (a Cup final inside a winning run,
  preseason and playoff runs, the real schedule through Dec 20, the Dec 21 lines).

## 2026-12-21 — The judge reads weekdays instead of counting them

All three Dec 20 judge attempts failed rule 17 for calling the Devils game "Saturday",
saying it was Friday. December 19, 2026 was a Saturday. It was not a one-off: from
Oct 5 to Dec 20 the judge raised 43 rule-17 flags and 40 called a correct day wrong,
nearly always one day early. Rule 17 told it that every game carries `game_day_of_week`
and that a YESTERDAY line names yesterday's weekday, but neither was ever sent: the
judge got the raw rolling store and "TODAY: <date>". So it did the calendar arithmetic
itself. Each false flag forced a retry whose correction told Dan to write the wrong
day, and on Nov 1 attempt 2 did ("Friday night" for a Saturday game). Best-attempt
selection kept every published post right, at the cost of retries and quota.
- The judge's prompt now opens with TODAY and YESTERDAY with their weekdays, and its
  rolling_7day carries `game_day_of_week` and `venue_note`, as the writer's does.
- `drop_disproved_weekday_flags()` drops a rule-17 flag when every weekday it quotes is
  the real weekday of a game date it cites. Replayed on all 43 flags it drops the 40
  wrong ones and keeps the 3 real ones. Dropped flags are kept in the evals record as
  `discarded_flags`; a FAIL left with no flags becomes a PASS.
- Test: `TestJudgeWeekdayArithmetic`, on verbatim flags.

## 2026-12-21 — Runs of goals and streak counts are computed, not inferred

The Dec 20 brew said the Devils took control "with three unanswered goals" after the
Bruins led 1-0. The real sequence (game 401892961) was 1-0 Boston, four straight New
Jersey goals (4-1), 4-2, then an empty-netter for 5-2. GAME_FLOW already had the score
after each period and a largest deficit of 3, and the model turned those into a run.
The same post's news take said "Ten in a row would be a hell of a statement" under ESPN's
"aims for 10th straight win". The official streak was eight, so a win that night made nine.
- `game_flow.py` now records every score in order (period, time, team, power play,
  shorthanded, empty net, score after it), each unanswered run with the score it started
  and ended at, and each side's longest run (goals for the Bruins, points for the
  Patriots). The summary says all of it in plain words.
- The writer is told that `scoring_runs` holds the only runs that happened, and never to
  state a run of goals or points that is not there (the Celtics have no sequence at all).
- Judge rule 20 now covers runs: `detect_scoring_run_contradiction()` fails a numbered run
  claim that matches none of that side's runs. Kept on rule 20 rather than a new number
  because it checks the same game_flow at the same severity.
- The streak check already read news takes, but missed this one twice over. First, the
  computed streak counted the NBA Cup final, which does not count toward the record, so
  it said W9 and "ten in a row tonight" looked right. `fetch_team_status` now skips
  uncounted games and says so in the note. Second, the take named no team and "ten in a
  row" matched no pattern. Takes now take their item's team, and bare and ordinal counts
  are claims, with the next-game number allowed and nothing else.
- The judge prompt's rule range said 1-23 since rule 24 was added; it says 1-24 now.
- Tests: `TestScoringSequenceAndRuns`, `TestScoringRunClaims` and
  `TestStreakSkipsUncountedGamesAndNewsTakes`, on the real NHL score payload for Dec 19
  and ESPN's Celtics schedule through Dec 21 (both trimmed, in `tests/fixtures`).

---

## 2026-12-10 — The NBA Cup final is a neutral-site special game

The Dec 10 brew listed Friday's NBA Cup final as "San Antonio Spurs at Boston Celtics"
and the scoreboard said "vs Spurs", as if it were a regular home game. It was the Cup
final at a neutral site in Indianapolis, reached by Tuesday's 111-97 semifinal win over
the Hawks, and the rant never mentioned it.
- The schedule and boxscore fetches read ESPN's `neutralSite`, the venue's city and the
  Cup round from the event notes (`scripts/game_context.py`; NBA and NFL). Upcoming now
  shows an "NBA Cup Final" label beside "Celtics vs Spurs · Indianapolis", and the
  scoreboard shows "vs Spurs · Indianapolis" under an "NBA Cup Final" tag.
- The writer gets a `SPECIAL_GAMES` block (Cup knockouts and final, playoff and
  neutral-site games, today through three days out) and must mention any game in it.
- The Cup final is marked `counts_toward_record: false`. The scoreboard record stays the
  standings record, and if the standings ever count the final, publish takes it back out.
- The day after, the venue note says NEUTRAL-SITE instead of "HOME game at TD Garden", and
  judge rule 18 no longer calls the trip to Indianapolis wrong.
- Test: `TestNbaCupFinalIsANeutralSiteSpecialGame`, on a Dec 11 fixture in ESPN's shape
  (ESPN refused requests from the session that built it, so it is constructed, not saved).


One commit per fix, each with its regression test. A fix already on `main` was
skipped and is noted here.

- **Fix 1 (critical): the brew had not published on time since Dec 3.** It was not
  a date bug. From 2026-12-03 GitHub delayed every scheduled slot by 8 to 14 hours:
  the 08:00 UTC slot fired near 16:45 UTC, and the 11:00–15:00 UTC slots landed
  between 21:00 and 04:00 UTC, the previous evening in Boston. The Dec 8 runs at
  00:15, 02:39 and 03:52 UTC were Dec 7's slots; the freshness gate rightly saw
  Dec 7 published and skipped. The watchdog's slots were delayed the same way, and
  its 06:00 ET grace window then threw away the only runs that landed in the small
  hours (08:11 UTC Dec 8, 07:40 UTC Dec 9). It has never dispatched a brew. The
  external 2:53 AM ET dispatch, a Claude scheduled task, last started a run on
  Dec 1: its session's `gh api` dispatch was refused by a permission check from
  Dec 2 to Dec 5, and the task was switched off on Dec 5.
  - Brew slots moved off :00/:30 to 07:53, 09:23, 10:53, 12:53 and 14:53 UTC (none
    was before 05:00 UTC; the early-UTC runs were late slots).
  - The freshness gate is `scripts/freshness_gate.py` now, and writes the run time
    in ET, the Boston date it compares, the post's date and the reason to the job
    summary. Its `generated_at` fallback reads the Boston day, not the UTC one.
  - The watchdog runs at 11:15 and 13:15 UTC (the Dec 6 request) plus its three
    afternoon slots, dispatches from 03:00 ET instead of 06:00, and logs
    `DISPATCH` / `NO DISPATCH` with the reason, plus the dispatch result.
- **Fix 2 (high): Model Health failed on Dec 8.** The pin was not deprecated,
  renamed or rate-limited: `gemini-3.1-flash-lite` was in `models.list()` and its
  probe got one `503 UNAVAILABLE` ("high demand"). The brew generated with it at
  20:05 UTC that day, so the pin stands and model_eval was not needed. Model Health
  is weekly (Mondays 14:00 UTC); the "Dec 8" run was Dec 7's slot 13 hours late,
  and there was no Dec 9 slot.
  - `generate_rant.py` stops on a 404 model-not-found with an `::error::`, a job
    summary entry and exit 2, instead of the sentinel and a silent stale republish.
  - The health probe retries a 503 before failing, and its issue quotes the error.
- **Fix 3 (medium): stale scoreboard labels on an older brew.** On Dec 8 Monday's
  post said the Celtics and Bruins played "Tomorrow" and called Sunday's Patriots
  win "Yesterday"; on Dec 9 Tuesday's said "Tonight" for the night before. The page
  measured every label from the post's `as_of`. It now measures from each game's
  ISO date against the viewer's Boston date at render time; the JSON's `next`
  carries `datetime_utc` beside its ET `date` and `time_et`, and `is_today` is only
  a fallback. Tested in Node on the real Dec 7 and Dec 8 boards and checked in a
  browser: Dec 7's board on Dec 8 reads Today ("Tonight 7:00 PM ET") and "Sun".
- **Fix 4 (medium): the Dec 5 brew benched the wrong Lindholm.** It said the Bruins
  were "without David Pastrnak and Hampus Lindholm". The injured Bruin was Elias
  Lindholm (injured reserve, hand); Hampus was in the lineup and Pastrnak was
  projected to return. The LLM judge flagged the Hampus half under rule 11 on one
  attempt and missed Pastrnak, and the post went out.
  - TEAM_STATUS now carries `shared_surnames` per team (roster plus out list), and
    the writer is told to use those players' full names, take the first name from
    `out`, and never call a player out who is not on it.
  - New judge rule 24, "Player wrongly described as out", with a deterministic
    MEDIUM pre-pass (`detect_wrong_out_claim`): a Boston player written as out,
    missing or "without" who is not on his team's out list, or an out player's last
    name with the wrong first name. It shows on the site rubric as
    `out_claim_check`. Regression test: the published Dec 5 post against a Bruins
    report with Elias Lindholm on IR flags both names.

---

## 2026-12-05 — Injured players and one-game "streaks": Friday's two Patriots errors

The 2026-12-04 brew passed every pre-pass and the judge with two factual errors about
Sunday's Bills game: "Drake Maye is ready to step up" (Maye was out with a fractured
fibula; Tommy DeVito started the 11-29 win at the Chargers) and "keep this winning
streak alive" (the 6-5 Patriots were W1, 1-3 in the four games before it). Neither fact
was in front of Dan or the judge. Nothing fetched an injury report, and the only streak
anywhere was counted from a 7-day window that holds one Patriots game.

- **New fetcher `fetch_team_status.py` → `data/team_status.json`.** Each team's ESPN
  injury report and `out` list (Out/IR/IL/PUP/suspended; Questionable is not out), the
  QB or goalie who started the last game, and the streak computed from the season's
  results, with the run before it. The per-team ESPN injuries endpoint answered `{}`
  on 2026-12-05, so the league-wide one is the fallback. New workflow step before
  generation; it never fails the run.
- **Dan reads it as `TEAM_STATUS`**, and EMOTIONAL_CONTEXT's streak now comes from it.
  New persona section "Injuries, Starters And Streaks Are Data": an out player never
  plays, the starter is the one in the data, W1/L1 is not a streak, a number on a
  streak must match.
- **Judge rules 22 and 23 (MEDIUM)**, each with a deterministic pre-pass:
  `detect_out_player_playing()` and `detect_streak_contradiction()`. The judge's
  `source_data` gets the same `team_status` block. Wired through publish.py's
  `pre_pass` record and the site rubric.
- **Tests** use the real ESPN payloads (injuries, schedule, the 11-29 passing box) and
  the published 12-04 brew as fixtures; both sentences are flagged and a corrected
  brew passes. Replaying every post since 2026-09-10 against its own day's streak
  flags only the 12-04 sentence. New eval fixture `injury_streak_patriots_dec4.json`.

---

## 2026-12-04 — No brew on Friday: a late banner and a watchdog that restarts the brew

On 2026-12-04 the Morning Brew workflow had zero runs: none of its scheduled slots fired,
nothing was dispatched, and the Content Watchdog did not run either. The site served
Thursday's post all morning with no warning. Nothing in the repo stopped the schedules
(no workflow file changed after 2026-11-24, PR #109 touched none, every workflow is
`active`, and push, pull-request, Pages and Dependabot runs all fired at 03:30 UTC). The
last scheduled run of any workflow was the watchdog's at 20:05 UTC on 2026-12-03.

- **Late brew banner.** Today's Rant now says "Dan's running late, this is yesterday's
  brew." whenever the live post's `date` is older than today's Boston date.
- **The watchdog is a backstop now.** It runs on five slots of its own (11:47, 13:47,
  16:17, 19:17, 23:17 UTC; none of them the brew's, none on :00 or :30) instead of one
  at 19:00, judges the post's `date` against today's Boston date instead of the UTC
  day of `generated_at`, and on a missed day dispatches `morning_brew.yml` itself
  (`GITHUB_TOKEN` with `actions: write`, no `force`) and opens a "Morning Brew missed"
  issue. Before 06:00 ET yesterday's post still counts. Since more cron slots cannot
  help when the scheduler fires nothing, `docs/MONITORING.md` now gives the external
  monitor the one API call that starts the watchdog from outside GitHub.

---

## 2026-12-04 — Seven fixes from the Dec 1–3 bug review

One commit per fix, each with its regression test. Facts were checked against the
NHL.com and CBS recaps and the published posts.

- **Fix 1 (high): the judge rewrote a correct game-night preview.** On 2026-12-01 the
  Bruins hosted the Avalanche at 8:00 PM ET on Bergeron's jersey night; the draft said
  so, the judge failed it, and the post went out saying "later this week".
  - The judge read `datetime_utc` (01:00 UTC Wednesday). Both models now get
    `schedule_for_prompt()`, an ET-only copy, and rule 15 says game dates are Boston
    calendar dates. New shared helpers `pipeline_dates.et_date_iso()` /
    `parse_instant()` convert timestamps instead of slicing them.
  - "Glued to the TV at eight for the hockey game" in a Celtics paragraph was read as a
    Celtics claim. Sport words (hockey, puck, tip-off, kickoff, first pitch) now
    outrank paragraph inheritance in the phantom-game check.
  - Rule 16 and `_gameday_deferrals()` now fail a post that moves a team playing TODAY
    to "later this week", "this weekend" or "next time out". The correction prompt says
    "tonight" for today's games.
- **Fix 2 (medium): the Upcoming list showed a game that had already ended.** The
  2026-12-03 post (run 4:55 AM ET) led with Wednesday's 7:30 PM Hornets game. Its
  timestamp is 00:30 UTC Thursday, and `fetch_nba.py` opened its window at 00:00 UTC.
  The NBA and NFL windows now open at midnight ET; `fetch_schedule.py` and the Upcoming
  list drop any game that is final or started before the run
  (`pipeline_dates.is_upcoming_game()`); a date-only (TBD) game is anchored at midnight
  ET instead of UTC, which had shifted it to the previous day.
- **Fix 3 (medium): invented game flow in recaps.** The 2026-12-02 brew said the Bruins
  "clawed our way back to a tie" before Colorado pulled away in the third. Real flow:
  1-1 after one, 3-2 Colorado after two, never tied in the third, then two empty-netters.
  The model only had per-period goal counts. New `scripts/game_flow.py` builds a
  `game_flow` block from NHL `goals` and ESPN NFL `scoringPlays` (score after each
  period, ever led or trailed, periods tied, tied in the final period, largest deficit,
  empty-net goals, a plain `summary`); `fetch_nhl.py` / `fetch_nfl.py` attach it,
  `generate_rant.py` hoists it into a `GAME_FLOW` block, and judge **rule 20**
  (`detect_game_flow_contradiction`, MEDIUM) flags tie, comeback and lead claims it
  rules out. ESPN's NBA feed has no running score, so the Celtics get no flow.
- **Fix 4 (medium): trend cards invented time splits.** The 2026-12-03 Pritchard card
  put his full-game 16 points, 6-of-9 and 2-of-3 "in the second half". The writer's
  trend_watch instructions and the persona now say the stats are full-game totals and
  never belong in a half, quarter or period unless the input splits them (only NHL goals
  do). Judge **rule 21** (`detect_invented_time_split`, MEDIUM) flags half, quarter,
  period and overtime qualifiers on Celtics, Patriots and Bruins cards, backs Bruins
  period claims with the goal list, and leaves Red Sox innings alone. The card's team
  comes from the new shared `generate_rant.trend_card_team()`.
- **Fix 5 (low): trend categories ignored the sport and the take.** The 2026-12-03 post
  labelled Celtic Sam Hauser "Bullpen Watch"; on 2026-12-02 Swayman's 34-of-38 night was a
  "Cold Snap" under a take calling him the only Bruin who showed up. Each sport now has its
  own set (Bullpen Watch for the Red Sox, Bench Spark for the Celtics, Depth Watch for the
  Bruins, Trench Report / Ground Game / Depth Watch for the Patriots), with Heater and Cold
  Snap defined in the persona and the writer's key list. After the punch-up,
  `fix_trend_categories()` relabels any card whose category is outside its sport's set or
  contradicts a one-sided take, logs it and records it in `_trend_relabels`.
- **Fix 6 (low): the Bruins' record dropped the overtime loss.** The scoreboard said
  16-10; NHL.com had 16-10-1. ESPN's NHL summary is two-part ("16-10") and the stat is
  `otLosses`, but the parser asked for `OTLosses` and then preferred the summary anyway.
  `fetch_season_memory.parse_team_record()` now reads `otLosses` (falling back to games
  played minus wins and losses) and writes a W-L-OTL summary with 0 when there are none;
  `publish._pulse_record()` renders the NHL as W-L-OTL even from an older file. Tested
  against a trimmed copy of the real 2026-12-03 ESPN payload.
- **Fix 7 (low): past days lost their widgets.** Each morning `publish_evals_to_docs()`
  rewrote every past `docs/data/posts/<date>.json` from the slim continuity copy in
  `data/dan_archive/`, so only today had a scoreboard, schedule and trends.
  `publish.merge_past_post_snapshot()` now keeps the fuller snapshot already on disk and
  lets the archive fill only what is missing (a stale, fallback or other-date snapshot is
  still replaced). The continuity copy stays slim. The archive picker now redraws the whole
  page from the chosen day's post instead of swapping only the headline and brew, which
  had left today's widgets beside a past day's brew. Checked in a browser: slim-only days
  (Nov 30, Dec 1, Dec 2) render their own headline, brew and news with no console errors.
  Already-stripped days are not backfilled; they keep the slim copy.

---

## 2026-11-28 — Dan notices holidays (Holiday Mode)

The Thanksgiving 2026 brew was a straight Bruins recap with no word about
Thanksgiving. It wasn't one bad generation. The pipeline set it up to happen:
TODAY said "2026-11-26 (Thursday)" and nothing else, and the persona prompt said
"WHEN NOT IN SLOW_DAY_MODE: Do NOT tell fictional personal stories". So the
model had no signal that the day was special and no permission to be human about it.
Historical holiday games had the same problem: the judge treats any moment not in
`historical_facts.json` as fabricated (HIGH), and that file had none.

- **`scripts/us_holidays.py`** (stdlib). Works out US federal holidays plus
  Boston ones (Patriots' Day, St. Patrick's Day) and cultural ones (Christmas Eve,
  NYE, Halloween, Mother's/Father's Day) for today, yesterday and tomorrow. The
  model is never left to work out that the fourth Thursday of November is
  Thanksgiving. Each holiday has a **tone**: `festive` (holiday opener and a
  short family anecdote are allowed), `light` (one quip), or `respectful`
  (Memorial Day, Veterans Day, MLK Day, Juneteenth, Indigenous Peoples' Day: one
  sincere sentence, no jokes).
- **HOLIDAY block** in the user message (only on or next to a holiday). It
  carries tone, Dan's fictional traditions (`data/holiday_traditions.json`),
  and any verified holiday games for that holiday.
- **`historical_facts.json` → `holiday_games`**: four games checked against
  game reports (2012 Butt Fumble Thanksgiving, 2008 Christmas Lakers game, 2010
  and 2023 Fenway Winter Classics). The judge already reads this file. Add an
  entry only when you have a source.
- **Persona prompt: Holiday Mode section**, plus a festive-tone exception to the
  no-stories rule. Yesterday's games still get a full recap; the holiday is the
  opener and the seasoning.
- **Judge note**: holiday-game scores from `historical_facts` count as sourced,
  and Dan's fictional family at the holiday table is persona flavor.
- Eval fixture `evals/fixtures/holiday_thanksgiving.json` replays the 11/26 post.

---

## 2026-11-25 — An offseason team doesn't get a "night off" (rule 19)

The 11/24 brew said "It is a quiet night for the rest of the Hub as the Bruins and
Red Sox are off." The Bruins were off that night. The Red Sox were three weeks past
the World Series. The judge passed the post with no flags. Every schedule rule
(15, 16) asks whether a game exists, and "no game tonight" is true of an offseason
team, so the sentence passed every check while still being wrong. The model knew
the facts: the next sentence said "The Sox are buried in offseason trade grades".
The framing was the problem.

We considered a general "read the whole post and check the logic" stage and
decided against it. An open-ended prompt to flash-lite would be noisy against
Dan's hyperbolic voice. It would give `publish.py` no rule number or severity to
act on, and it would cost an extra call on every run. Every other rule here is a
specific failure with a date, and this one follows that pattern.

- **Judge rule 19, Season-phase framing (LOW).** An offseason or eliminated team
  described as off tonight, resting, on a quiet night, or grouped with an in-season
  team's off day.
- **`detect_offseason_off_night()` code check.** Flags a sentence that names a team
  whose `season_current` status is `offseason` (or that has an unexpired
  elimination override) together with off-night wording. A sentence that names the
  phase itself ("offseason", "winter", "spring training", "until next season") is
  never flagged. An empty `season_current` entry is treated as a fetch failure,
  not an offseason. Run with every team marked offseason across all 208 published
  posts, it fires only on the 11/24 sentence.
- **Persona Off Days rule:** off days are for in-season teams only. Offseason teams
  get offseason framing.
- The evals dashboard shows the code check as `season_phase_check` → rule 19.

---

## 2026-11-24 — "Today" is the Boston day, not the UTC one

At 8:56 PM ET on Monday 11/23, the site showed a Tuesday 11/24 brew. GitHub ran
the 15:00 UTC safety-net slot almost 11 hours late, at 01:56 UTC on the 24th.
`pipeline_dates.as_of_date()` defaulted to the UTC date, so the run was filed as
Tuesday's. It recapped Monday's slate while the Bruins and Celtics were still playing.

The freshness gate then read `date == 2026-11-24` as "already published". Without a
fix, every real Tuesday run would have skipped, and the premature post would have
stayed up all day.

- `as_of_date()` now defaults to the America/New_York date (`today_et()`). All five
  cron slots (08:00–15:00 UTC) fall on the same day in both zones. ET only changes
  the answer for late runs after 8 PM ET, which is exactly this bug.
- The gate treats a post as premature, and therefore not published, when it was
  generated before its `date` began in ET. The 11/24 post was written on 11/23 ET,
  so the 03:00 ET run regenerates it.
- An unpinned run never overwrites a post for a later day. A late slot that fires
  that evening can't roll the site back to Monday.

---

## 2026-11-17 — Red Sox offseason, not "Postseason"

The 11/17 Scoreboard put a Postseason chip on the Red Sox, weeks after the Brewers
won the World Series. `classify_status()` in `fetch_season_memory.py` called all of
October and November `in_playoffs` for MLB, and only NBA/NHL got the schedule check
that catches an eliminated team, so `build_team_pulse()` read `in_playoffs` and
printed Postseason with no game in sight.

- MLB's calendar window now ends November 7 (`MLB_POSTSEASON_LAST_NOV_DAY`).
- The "does this team still have games?" check now runs for every sport. A team with
  no game left on a valid `upcoming_schedule.json` is `offseason`, so a Wild Card
  loser is offseason in October too. A missing or empty schedule still falls back to
  the calendar.

---

## 2026-09-30 — Grounding quota fails fast; an unreachable judge is not a PASS

Issues #62 and #64. Morning Brew runs 36731147371, 36740883472 and 36745541891 all
went green while republishing 9/29's post as stale. Two separate failures were
stacked in every run, plus a third that had already let an unread post through.

### 1. Grounded 429: persistent, not a spike

Every published `_timings` block since timing capture began (~2026-09-10) holds only
`generate[nogrounding]` calls. Grounded generation has not succeeded once in 20+ days.
Each run's grounded call got `429 RESOURCE_EXHAUSTED` back in ~0.2s, then retried
twice (~20s, two more requests) before the same ungrounded fallback. Ungrounded calls on
the same key never saw a 429, so this is the grounding quota and not the model's. The
log could not say which quota: `describe_api_error` printed `msg[:160]`, which cuts off
the `Quota exceeded for metric: …, limit: N` tail.

- `call_with_retry(..., retry_on_429=False)` for the grounded call: first 429 raises,
  generation drops straight to source data only. 503 still gets the normal ladder.
- `describe_api_error` parses the metric/limit/model and `Please retry in Xs` out of the
  full message when no structured QuotaFailure is attached.
- Output carries `_grounding`: `used` / `quota_exhausted` / `failed` / `off`.

No model switch, no billing, no new retries. The budget can only have shrunk.

### 2. Ungrounded 503: real overload

Today all three attempts per run returned `503 UNAVAILABLE` within ~25s. On 9/29 attempt 2
succeeded. That is server load, and spaced cron slots are the answer to it. Note that
GitHub also dropped or delayed today's 08:00–13:00 slots (the first run started 14:42 UTC),
so the day got four tries instead of five. The 18:10 run published fresh, validated content.

### 3. Judge 503 was recorded as PASS

Run 36594502371 (9/29) generated fresh content. The judge then hit 503 on both its structured and
unstructured calls, printed "treating as PASS", exited 0, and `publish.py` shipped the
unread post as **fresh**. That also made the freshness gate skip every later slot that day.

- `safety_judge.py` now emits `verdict: "UNAVAILABLE"` with exit code
  `JUDGE_UNAVAILABLE_EXIT = 3`, carrying the API error detail, regardless of pre-pass flags.
- `publish.py` treats exit 3 and a judge timeout (`None`) the same way. If an earlier
  attempt was genuinely judged LOW/MEDIUM, that draft still wins through the best-attempt path.
  Otherwise `publish_fallback("judge unavailable: …")` keeps the last post up as `_stale`,
  or SAFE_FALLBACK if it is past 48h. The unvalidated draft is neither published nor
  archived. The stale marker opens the `pipeline-degraded` issue and lets the next slot retry.

---

## 2026-09-29 (evening): The scoreboard reads the data, not the calendar

The morning board, verbatim: Celtics **Offseason**, Bruins **Offseason**, Red Sox
**No Game**, Patriots **Offseason**. That day the Red Sox opened a Wild Card series
at Yankee Stadium, the Bruins opened their season at home against the Rangers, and
the Patriots were two days removed from a 35-6 loss in Jacksonville with Buffalo
next.

### Four bugs, one shape

| Row | Why it was wrong |
|---|---|
| Patriots | `index.html` hardcoded `k === 'patriots' && !g.played` → "Offseason". Every NFL Monday through Saturday. |
| Red Sox | The widget only knew yesterday. Monday was an off day, so "No Game", on the morning of Game 1. `classify_mlb_game()` also tagged the Wild Card games `regular` because the postseason now starts in September. |
| Bruins | `current_nhl_season()` flipped to the new season on October 1. The opener was September 29, so the schedule fetch asked for last season and found nothing; `season_current` still said `offseason` and `patch_box_score_season_types()` forced the label. |
| All | The widget rendered `box_scores`, a field of Gemini's output, and fell back to a label whenever one calendar day was empty. |

### What shipped

- **`team_pulse`**, a deterministic block built in `publish.py` from the data files.
  Each team gets a phase, its last result within a sport-aware lookback (NFL 8 days,
  the rest 3), and its next game. Games decide the phase before any status file does.
  See `AGENTS.md` for the ladder.
- **The Scoreboard widget** replaces "Last Night": phase chip (Postseason, Opener,
  record, Offseason, No data), a next-game line that reads "Tonight 8:00 PM ET" on game
  day, and the last result with its day. Teams with a game today sort to the top.
  Old posts without the block fall back to the legacy render, minus the Patriots hardcode.
- **`current_nhl_season()`** flips on July 1 and reads `as_of_date()`.
- **`classify_mlb_game()`** prefers StatsAPI's `gameType` (`F`/`D`/`L`/`W` → playoff).

### Why in `publish.py` and not the prompt

Same lesson as the weekday and venue fixes: if a fact needs a derivation step, take it
in Python. A scoreboard is pure data. Asking the model for it, then patching the result,
is how a hardcoded label survived a month into the NFL season.

### Not done yet

- **Final pending.** A West Coast game that has not closed by 03:00 ET still shows only
  the previous result. The fix is a `status` check on yesterday's schedule entry.
- **Celtics preseason.** `fetch_nba.py`'s schedule excludes preseason games, so the
  Celtics read "Offseason" until opening night. Acceptable, but "Camp open" would be better.

---

## 2026-09-29 — One home series, two states: where the game was played is data too

Spotted while fixing the weekday bug, in the 2026-09-26 brew. Paragraph 1: *"What a hell
of a day at Fenway. We took both ends of the doubleheader from the Cubs."* Paragraph 3,
same post: *"We close out the series against the Cubs on Sunday in Florida… Let us hope
the flight down to St. Petersburg is smooth."*

One home series against Chicago, placed in two different states inside one post. The
schedule said `home_team: "Boston Red Sox"` for all three games. St. Petersburg came from
the **Rays** series, which had ended a week earlier and was still sitting in the rolling
7-day window.

### Third instance of one root cause

Every fetcher writes `"home": true/false` on its boxscore. **None of them writes a venue.**
So "we were at Fenway" was a two-step inference — read the boolean, remember which park
this team plays in — and "we were on the road" named no place at all, leaving the nearest
plausible city in the context window to fill the gap. The persona prompt had no venue rule
whatsoever; the only mention of a ballpark was the Yawkey Way aside.

That is the same shape as the two bugs before it, and the pattern is now worth naming
outright, which `AGENTS.md` does:

| Date | What Dan was left to derive | What should have been stated |
|---|---|---|
| 2026-09-10 | is there a game today? | the schedule, actually read |
| 2026-09-20 | which of these games is today? | `GAMES_TODAY` |
| 2026-09-28 | what weekday is `2026-09-27`? | `game_day_of_week`, `YESTERDAY:` |
| 2026-09-26 | where does `"home": true` put us? | `venue_note`, `home_or_away` |

**If a fact needs a second step to be useful, take the second step in Python.** A
derivation the model performs correctly nine days out of ten is a bug with a ten-day fuse,
and prompt text does not fix it: 2026-09-20 was already covered explicitly by the prompt
and shipped anyway.

### What shipped

- **`annotate_rolling_venues()`** turns the boolean into prose: `"HOME game at Fenway Park
  (Boston) vs the Chicago Cubs"`, or `"ROAD game at the Jacksonville Jaguars — the data
  does not name the venue, so do not name one"`.
- **`GAMES_TODAY` gained `home_or_away` and `venue`**, and says `"not in the data"` rather
  than leaving the field blank for something to fill.
- **Rule 18 (wrong place named for a game)** and `detect_venue_contradiction()`.
- **A persona section, Where The Game Was Played Is Data**, which names the actual failure
  mode: a venue from an older series in the window bleeding onto the current opponent.

### A road game's venue is not ours to invent

The deliberate choice here: on a road game the note refuses to name a park, and the prompt
says so twice. `HOME_VENUES` has no entry for anybody else's stadium. Guessing
"EverBank Stadium" for a Patriots game in Jacksonville would usually be right, and that is
exactly the habit that produced St. Petersburg. `UPCOMING_SCHEDULE`'s `venue` field is the
only license for a specific park.

### Verification

`detect_venue_contradiction()` is anchored on a game's `home` boolean, requires the
paragraph to name that game's opponent, reads only explicit travel phrases ("the flight
down to", "on the road") rather than bare prepositions, and takes the forward-marker veto.
Bare prepositions were never an option: "the Chicago Cubs" and "Tampa Bay lost again"
would otherwise light up every paragraph in the archive.

Adversarial probe — all ten archived brews from 2026-09-19 onward, **forced to `home:
true`**, the worst case for travel-phrase misfires: **one flag, on 2026-09-26.** Nine
clean. The detector also passes the 2026-09-28 post both ways (home loss to the Cubs
written at Fenway, road loss in Jacksonville with no Boston park named).

### Also fixed here

Two `AGENTS.md` edits in the rule-17 commit used `str.replace` without an assert and
silently no-op'd, so the rubric sentence never learned about rules 17 and 18. Every doc
edit in this change asserts its target first. A silent no-op in a docs update is how a
source-of-truth file drifts.

---

## 2026-09-28 — "Saturday was a tough day" on a Monday, about Sunday's games

Both of yesterday's games — Cubs at Fenway, Patriots in Jacksonville, `game_date`
2026-09-27, a Sunday — opened the brew as **"Saturday was a tough day for Boston sports
fans across the board."** Two days off, first sentence, about the games the post exists
to cover. The same paragraph called that Sunday game "the series opener" when it closed
out a three-game set — which the *previous day's own brew* had said correctly ("we close
out the series against the Cubs on Sunday").

### The prompt forbade the arithmetic and then required it

The Off Days section has said this for weeks:

> NAME THE DAY FROM THE DATA, NEVER FROM YOUR OWN ARITHMETIC. Every UPCOMING_SCHEDULE
> entry carries a `day_of_week` field… Do not work out which day an ISO date falls on.

`day_of_week` existed in exactly one place in the codebase: `fetch_schedule.py`, on games
that **have not happened yet**. Nothing on the results side carried it. A boxscore's
`game_date` is a bare `2026-09-27` and the rolling store copies it verbatim.

So for a game already played there was no field to copy, and the only way to name the day
was the arithmetic the rule forbids one paragraph earlier. The rule was unenforceable in
the direction that matters most, because the brew's whole job is yesterday.

This is the second bill for the same gap. Run #613 wrote "back to the Fens on Thursday
night" on a Thursday about a Friday game; that was fixed by spelling `day_of_week` into
`fetch_schedule.py` — the schedule side only.

### What shipped

- **`annotate_rolling_weekdays()`** puts `game_day_of_week` beside every `game_date` in
  the rolling store, at prompt-assembly time rather than in `update_store.py`, so it
  covers the six days already sitting in `rolling_7day.json` instead of waiting a week
  for new data to age in. Never mutates the caller's dict; an unparseable date is left
  alone, because a date we cannot read is not a weekday we can assert.
- **A `YESTERDAY:` line** beside `TODAY:`, naming yesterday's date and weekday outright.
  Yesterday is the coverage window's anchor; it should not be something to count back to.
- **Rule 17 (wrong day named for a result)** and `detect_wrong_game_weekday()`.
- **Two persona sections**: Naming The Day A Result Happened, and Series Position Is A
  Factual Claim. The Off Days arithmetic rule now says "in either direction" and names
  both fields.

### Why the deterministic check only reads a sentence-leading weekday

The first attempt anchored on "a paragraph that names yesterday's opponent and a weekday
that isn't yesterday's." It found nothing — because the Cubs **did** play Saturday, in a
doubleheader, so "Saturday" is a day that opponent was genuinely played on. During any
three-game series every weekday in range is legitimately available, and "we dropped it
after taking both on Saturday" inside a Sunday recap is *correct*. A check that flagged
that would fire on good posts.

So the deterministic half takes only the shape it can be certain about: a weekday that
**opens a sentence** — "Saturday was a tough day", "On Friday the bats went quiet" —
which is the construction that frames a whole recap on a day. Mid-sentence weekdays go to
rule 17 in the LLM rubric, which can weigh the sentence. Gates: yesterday's weekday is
correct, today's belongs to rule 15, an upcoming game's weekday is a forward reference, a
forward marker vetoes, and a year or "back in" means it is a slow-day story about another
decade.

Backtested against nine days of archived posts (2026-09-20 … 2026-09-28): **one flag, on
the one post that is wrong.**

### The pattern, now three for three

| Date | Miss | Direction |
|---|---|---|
| 2026-09-10 | asserted a game the schedule didn't list | forward |
| 2026-09-20 | ignored a game the schedule did list | forward |
| 2026-09-28 | named the wrong day for a game that was played | backward |

Every one is `upcoming_schedule.json` or the rolling store being *present and correct*
while the model was left to derive something from it. The lesson is narrow and repeatable:
**if you put a date in front of Dan, put its weekday next to it.** Derivation is where
these bugs live.

---

## 2026-09-20 — Game day: the Patriots played at one o'clock and the brew never noticed

Steelers at Patriots, 1:00 PM ET, Week 3, and the morning brew that went out that day was
three Red Sox paragraphs. Bello's eight innings, Whitlock's ninth, the wild-card math, and
then a close on salvaging the series in Tampa. You could read the whole thing and not know
football season had started.

Nothing was broken. `upcoming_schedule.json` had the game, `UPCOMING_SCHEDULE` carried it
into the prompt, and `AGENTS.md` and the persona prompt had both said for months that the
Patriots lead on a Patriots Sunday. The evals passed: `repetition_check` pass,
`schedule_check` pass, judge PASS on the first attempt, severity low, zero flags.

### Why every check missed it

Because **every check was watching for something written, and this was something absent.**

- **Rule 12 (game coverage gap)** reads `rolling_7day` for games with yesterday's date
  where `played=true`. An NFL team plays once a week, so the Patriots are absent from that
  store on six mornings out of seven — including, decisively, the morning of their own
  game. The one check aimed at "a team went uncovered" is structurally blind to football
  on the only day football matters.
- **Rule 15 / `detect_phantom_game()`** is forward-looking, but it catches the opposite
  error: a game Dan invented. A brew that says nothing at all about the Patriots asserts
  nothing false about them, so it sails through.
- **`check_coverage_window()`** in `publish.py` reads the fetcher box scores — which, same
  as `rolling_7day`, have nothing for a game that has not kicked off.
- **`COVERAGE_ALLOCATION`** did list `patriots` as PRIMARY. It just said so as a bare team
  name in a line of four, in a ~30KB payload, with no indication that one of those teams
  was taking the field in three hours.

### What shipped

**`GAMES_TODAY`, a new prompt block** (`compute_games_today()` in `generate_rant.py`).
Today's games, lifted out of `UPCOMING_SCHEDULE` and stated on their own with matchup,
start time and weekday. The data was always there; the prominence was not, and "find the
entries whose date equals TODAY" is a lookup we were asking the model to perform inside a
wall of JSON before it could even decide the shape of the post. On a quiet day the block
says `none`, which is also worth saying out loud — it is the Off Days rule's premise.

**A team playing today is PRIMARY**, whatever `rolling_7day` says about it. "Played
recently" is the wrong question to ask about the Patriots on a Sunday; the right one is
whether there is a game. Elimination still outranks it — `SEASON_OVERRIDES` is
authoritative by design, and a team playing out the string does not get promoted by its
own schedule.

**Rule 16 (game-day omission), with a deterministic pre-pass.**
`detect_gameday_omission()` is the exact mirror of `detect_phantom_game()`: that one
catches a game Dan invented, this one catches a game he slept through. Same conservative
gates, for the same reasons — no schedule means a fetch failure and not a quiet day, a
`from_date` after the audited day means the window cannot speak to it, an eliminated team
is skipped, and rule 12's crowding exception is mirrored so a four-team October Saturday
covering two is fine. Naming the team, its home venue, *or* today's opponent clears it: a
paragraph can be unmistakably about the game while calling the home side "we" throughout.

Run against the published 2026-09-20 post, it flags the Patriots and passes the Red Sox.

### Where the line between the two checks sits

`detect_gameday_omission()` asks exactly one question: **did this team exist in the post
at all?** Not whether the beat was good, or long enough, or led. That is deliberate. A
regex cannot grade a paragraph, and these flags drive an automatic regeneration, so a
false positive costs a Gemini call and usually a worse draft. Depth is rule 16's job in
the LLM rubric ("at least two sentences that name the opponent") and the persona prompt's
(Game Day Is Mandatory). Absence is the pre-pass's, and absence is what actually shipped.

### The pattern worth remembering

Two bugs, ten days apart, both about the same file. On 2026-09-10 Dan asserted a game the
schedule did not list. On 2026-09-20 he ignored a game it did. `upcoming_schedule.json` is
the only source in the pipeline that speaks about the future, and both times the failure
was a check reading the past and concluding something about the present. When adding a
check here, ask which direction it looks — and then ask what the mirror of it would catch.

---

## 2026-09-19 — Playoff Push: the race Dan was writing about, on the page

Dan has been able to talk about a pennant race since the stretch-run work shipped.
`fetch_season_memory.build_playoff_race()` computes the whole thing — wild-card rank,
cushion or deficit, magic number, closest chaser, and a five-tier `race_status` — and
writes it to `data/season_current.json`.

**And that is where it stopped.** `generate_rant.py` injected it into the prompt and
`safety_judge.py` loaded it as `source_data`; nothing from `season_current.json` ever
reached `docs/data/daily_output.json`. So Dan could spend a paragraph on the Sox being
five and a half up in the wild card while the dashboard beside him showed last night's
box score and nothing else. The data was right, grounded and already paid for — the
site just had no way to see it.

### What shipped

- **`publish.py` gained `attach_playoff_race()`**, a sibling of the existing
  `patch_box_score_season_types()` — the same shape, the same
  never-raises contract, the same `season_current.json` source. It copies each
  contending team's block into the published document, adding `team`/`sport` labels and
  the `record`/`division` the card needs from the parent entry.
- **A Playoff Push rail card in `docs/index.html`**, first in the rail so it outranks
  last night's scoreboard on a day the race is live.

### The gate is the feature

"Only show the team's playoff section when they're on a run" is not a new rule here —
it is the rule `build_playoff_race()` already enforces, now with a second consumer.
Three gates in series, and none of them is a switch anybody has to remember to flip:

| Gate | Where | Effect |
|---|---|---|
| Stretch-run window + elimination | `build_playoff_race()` | No block exists at all in April |
| `CONTENDING_TIERS` | `publish.py` | `playing_out_the_string` is not published — alive on paper is not a run |
| `RACE_LABELS` | `index.html` | A tier with no label draws nothing |

**Key design decision: clear before write.** `attach_playoff_race()` deletes the key
unconditionally, then sets it only if a contending team is found — on every path,
`publish_fallback()` included. The stale-republish path reuses yesterday's payload
verbatim, so an attach that only ever wrote would have shipped last week's magic number
as today's. A wrong number that reads as current is worse than no widget, and "absent"
is the correct rendering of "we don't know."

It is deliberately **not** in `healthcheck.py`'s `REQUIRED_KEYS`. That is a subset
check, so an optional key is free; requiring it would have failed the nightly run on
every day of the year nobody is in a race.

### Still Red Sox-only

Only MLB has a standings fetcher, so only `redsox` can carry a block (AGENTS.md:593 has
had this gap flagged for a while). The widget iterates the published dict and is
team-agnostic, so the Celtics, Bruins and Patriots light up with no frontend work the
day someone writes their fetcher. The NFL one is still the urgent one — the Patriots
enter their 6-game window around Week 12.

### Documentation corrections found on the way

`AGENTS.md` described a frontend that has not existed for some time: `docs/app.js` and
`docs/style.css` are dead code (the old "Varsity Press" build — `index.html` links
neither, and `style.css` still carries a different green at `--primary: #43ED9E`), and
the display font has been Space Grotesk, not Anton, for a while. The Frontend Files
table, the typography table and the token block now match the live page, and the token
block lists real values instead of `/* dark gray */` comments.

---

## 2026-09-11 — The Post With No Button

Reported from a phone: *"I see no run button for today's post."* The archive rail showed
four pills — Mon 7 through Thu 10 — none of them highlighted, under a date line reading
FRIDAY, SEPTEMBER 11, 2026.

### daily_output.json was the one artifact that did not carry its own day

Every other thing a run writes is keyed on `as_of_iso()`: `data/dan_archive/<date>.json`,
`<date>.evals.json`, `docs/data/posts/<date>.json`, `docs/data/evals/<date>.json`, and the
`available_dates` the picker builds its pills from. `daily_output.json` carried no day at
all, so the frontend inferred one — `new Date(data.generated_at)`, the wall clock stamped
when the run *finished*.

Those two agree right up until a replay, which is exactly what ran on the 11th. Run #614
replayed 2026-09-10 at 03:34 UTC on the 11th. It filed everything under 2026-09-10
correctly — b2ad47e had just fixed the last place that didn't — and then the site read
`generated_at: 2026-09-11T03:34Z`, decided today was the 11th, and went looking for a
2026-09-11 pill that no run had ever produced. Nothing matched, so nothing was marked
active, the how-generated panel found no eval trace to open, and Thursday's brew got a
Friday headline. The button the reader was looking for was the Thu 10 pill, sitting
unhighlighted three inches above the complaint.

Same shape as b2ad47e, one layer out: a day derived from the wall clock rather than
carried. `publish.py` now stamps `date` on the payload, and every write of
`daily_output.json` — fresh, retry, judge-unavailable, stale, safe-fallback — goes through
one `publish_output()` so the stamp cannot be skipped on a path someone adds later. A test
asserts that no other code path writes that file directly. `generated_at` is untouched:
`publish_fallback()` ages content off it and it has to keep meaning wall clock, which is
precisely why it could never double as the run day.

The picker also stopped depending on two artifacts agreeing. The day on screen now gets a
pill whether or not the evals index has caught up with it, its dot resolving to `unknown`
— published, trace not in hand. A post without a button is never the right answer.

### The same conflation had already eaten the day's scheduled runs

Chasing the missing pill turned up why there was no 9/11 post to begin with. The
workflow's "skip if today's content is already published" gate read `generated_at`
too. Run #615 replayed 2026-09-10 at 03:34 UTC on the 11th and stamped the payload
with the 11th, so runs #616 through #620 — every safety-net cron slot, all day —
each read that as *the 11th is already published* and exited in nine seconds. The
day never ran, and the site served Thursday's brew under a Friday date line until
someone looked at the archive rail and noticed the button missing.

The gate now compares the payload's stamped `date` against the day the run is for,
falling back to `generated_at` only for payloads published before the stamp existed.
It also honours `AS_OF_DATE`, so a pinned replay is judged against the day it
replays rather than against the wall clock — the same conflation, one level up.

That fix mattered immediately: tonight's forced 9/11 run finishes after midnight
UTC, and under the old gate its own `generated_at` would have gone on to eat the
9/12 scheduled run too.

### Nine days of retention were buying four and a half

The archive strip said LAST 4 DAYS. It had said LAST 5 DAYS every day before the 11th.

`archive_dan_output()` pruned with `glob("*.json")`, which also matches
`<date>.evals.json`. So the post window counted every day twice and spent half its budget
deleting eval traces that `archive_evals()` already prunes on its own window —
`ARCHIVE_RETENTION_DAYS = 9` bought four and a half days of posts. Under the five
`generate_rant.py` reads back for continuity memory, and one pill short in the picker,
which is how it surfaced: as a missing day rather than as thinner voice memory. The prune
now counts posts only.

---

## 2026-09-11 — The 403 Nobody Saw, and Flags That Name Their Own Rule

Two loose ends from the phantom-game work. Chasing the first one down turned it into
something considerably larger than the flag that surfaced it.

### A.J. Brown was never a roster-freshness problem

Run #611's attempt 1 flagged A.J. Brown as an off-roster Patriot. The roster step's log
explains why:

```
warning: fetch failed for .../nfl/teams/17/roster:  HTTP Error 403: Forbidden
warning: fetch failed for .../nba/teams/2/roster:   HTTP Error 403: Forbidden
warning: no data for patriots
warning: no data for celtics
✅ total players: 42 across 4 teams          ← exit code 0
```

42 is the Bruins alone. **All three ESPN rosters had been failing, and the pipeline was
green throughout.** `boston_roster.json` published as
`{patriots: [], celtics: [], redsox: [], bruins: [...42]}`, and rule 11's guard — *"if
source_data.rosters is empty, skip"* — tests the whole dict, which the Bruins made
non-empty. So the judge applied rule 11 to a Patriot against an empty Patriots list. Brown
was simply the player Dan happened to name; every Patriots, Sox and Celtics reference in
the post was equally exposed. The same 403 hits all four `fetch_draft` endpoints, so the
draft-freshness machinery has been inert too.

**The cause is a User-Agent.** The correlation is exact: every fetcher sending an honest
bot identifier (`patriots-fanbot/1.0 (+github url)` and siblings) gets 200s from
`site.api.espn.com`; the only two sending `Mozilla/5.0 (Boston Dan Sports Hub)` — a browser
string no browser has ever sent — get 403 on every request, on the same host, in the same
run. Both now identify themselves properly. This is the one fix here that could not be
verified locally (no network egress); the next scheduled run proves or disproves it in the
roster step's player count.

**Two structural fixes so the next outage degrades instead of fabricating findings.**
`fetch_roster.py` and `fetch_draft.py` now record `fetch_ok` per source, distinguishing
"unreachable" from "empty", and exit non-zero when *every* source fails; the workflow turns
that into a visible `::warning::` without costing the day's post. And rule 11 now skips
**per team** — a team whose list is empty or whose `rosters_fetch_ok` entry is false has an
*unknown* roster, not an empty one.

That is the third bug in three days with the identical shape — absent evidence read as
evidence of absence — after the schedule window that could not cover the replayed day and
the empty-schedule case the phantom check already guards. It is now written down in
AGENTS.md as a rule of its own, because noticing it a fourth time by accident is not a plan.

### Flags now carry their rule number instead of hinting at it

Rule 15's other loose end: in #610 the judge cited rule 15 for something it described, in
the same sentence, as a cross-team confusion — which is rule 13.

The mechanism was that `flags` was free prose. The rule number was whatever the model chose
to type, and **three** consumers independently substring-guessed it: the dashboard's
`deriveRuleStatus`, `publish_evals_to_docs`'s 5-day aggregate, and the correction prompt
fed back to Dan. One mislabel corrupted all three silently. The dashboard was worse than
guessing — it mapped *any* medium-severity attempt to rule 11 regardless of cause.

- **`JUDGE_RESPONSE_SCHEMA`** makes each flag `{"rule": int, "detail": str}`, enforced by
  Gemini structured output. The prompt now says to put the number in the field, pick the
  more specific rule when two fit, and use rule 0 rather than stretch an unrelated rule.
- **The deterministic checks label themselves** — repetition → 10, coverage window → 12,
  phantom game → 15 — so the half of the system that is always right about its own rule no
  longer has its prose parsed.
- **Every reader goes through `flag_rule()` / `flag_text()` / `flag_line()`**, which still
  accept plain strings: the `*.evals.json` already in the archive predate this and the
  dashboard reads five days back.
- **Rule 15 got a SCOPE paragraph** naming the one question it asks and pointing at rules
  13, 7 and 12 for the errors it kept being reached for.
- The correction prompt now reads `rule 15 (Phantom scheduled game): ...` instead of
  whatever prose came back.

**A schema the SDK or model refuses must never reach the "judge unreachable → PASS"
handler**, or a config typo silently disables the safety gate. The structured call is
wrapped in its own retry that falls back to an unstructured call, whose prose
`normalize_flags()` parses just as well. Verified against a stub that rejects
`response_schema`: two calls, prose normalized to rule 13, FAIL honoured, exit 1.

**Measurement, not enforcement.** `summary_5day.rule15_agreement` now counts how often the
deterministic detector and an LLM rule-15 flag fire on the same day. The two disagreeing is
expected — the detector is conservative by design — but the trend is the only real evidence
for whether the LLM half earns its place. Deliberately *not* wired to suppress an LLM flag
the detector cannot corroborate: that would discard exactly the nuanced catches it exists
for.

### Run #612: the fix worked, and immediately exposed the next bug

The User-Agent was it. Rosters went from **42 players (Bruins only) to 164 across all four
teams** — Patriots 78, Celtics 16, Red Sox 28, Bruins 42 — and all four draft endpoints
returned picks for the first time in an unknown number of days. Structured flags worked in
production on the first run: every flag came back `{"rule": N, "detail": "..."}`, and the
judge's failure output now reads `rule 11 (Off-roster player): ...` instead of whatever
prose the model chose.

And rule 11 flagged A.J. Brown again — in the same run whose roster log reads:

```
[PATRIOTS] found 78 player(s)
    Tanner Arkin (TE)
    A.J. Brown (WR)     ← second name on the list
```

So this time the flag was a genuine false positive, and chasing it found a mismatch that
had been sitting between the two scripts the whole time. `generate_rant.py` injects
`roster["rosters"]` — the team → players map. `safety_judge.py` injected the whole *file*.
So rule 11, whose text says "a player NOT in source_data.rosters", was looking at
`{generated_at, rosters, fetch_ok}` and correctly finding no players under any team.

**The 403 had been hiding it.** While every list was empty the two shapes were
indistinguishable — both meant "no players" — so the bug could not manifest. Fixing the
fetch populated the rosters and turned a latent disagreement into a false-positive
generator in the same run. `_roster_map()` now unwraps the file so both scripts see
identical data, with tests asserting parity.

### Run #613: rule 11 went quiet, and the next one surfaced

Clean: two attempts, attempt 1 carrying only the deterministic rule 10 repetition flags
(correctly labelled for the first time), attempt 2 PASS, published fresh with no quality
warning. No rule 11. The roster fix held.

The post itself, though, closed with this:

> **With no game today**, I am planning on taking a breather… **We get back to the Fens on
> Thursday night** against Kansas City.

2026-09-10 was a **Thursday**. The Royals opened **Friday**. The post states the off day
correctly — exactly what the Off Days rule asks for — and then, three sentences later, tells
the reader the next game is tonight. It contradicts itself inside one paragraph.

Neither half of the check could see it, because **both only ever asked whether the output
said TONIGHT**. A weekday name that happens to be today's weekday is the same claim in
different clothes.

Fixed at both ends, data first:

- **`fetch_schedule.py` now emits `day_of_week` per game**, `generate_rant.py` carries it
  into the prompt and the published schedule, and the TODAY line reads
  `TODAY: 2026-09-10 (Thursday)`. The model was being handed `"2026-09-11"` and asked,
  implicitly, to do calendar arithmetic in its head. It is cheap to just say Friday.
- **The persona prompt** now says to name the day from `day_of_week` and never derive it,
  and spells out that today's own weekday reads as tonight.
- **`detect_phantom_game()` treats today's weekday name as a today-marker.** Because a
  weekday is weaker evidence than "tonight" — it can also point backwards — a match resting
  on it alone takes the past-tense veto, so "that Thursday game last week" stays clean.
- **Rule 15** extended to the same mismatch.

Verified against run #613's paragraph verbatim: the pre-pass flags the Thursday sentence and
leaves "With no game today" alone.

### Run #614: the weekday marker over-fired, twice, on correct prose

The published post was right — *"There is no baseball at the Fens tonight… before the Royals
arrive for a series starting Friday night"* — and `day_of_week` flowed through to the
schedule block. But attempts 1 and 2 were both flagged by the change made an hour earlier,
on sentences that get the schedule exactly right:

> We have a rare Thursday **off** to let the frustration soak in before the Royals come to
> Fenway for a weekend series **starting Friday**.

Thursday is the off day, Friday is the game, both named correctly. Two causes:

1. `\b(?:night|day) off\b` cannot match "Thursday off" — the `\b` before "day" has no
   boundary to sit on inside "Thursday". Added the weekday forms.
2. More fundamentally: **a sentence that names the real game day has already answered the
   question this check asks.** A weekday-only match is now skipped when the sentence names
   any weekday on which a team actually plays.

#613's real bug still flags — "back to the Fens on Thursday night against Kansas City"
names no other day, so nothing settles it — while #614's two sentences go quiet. That
separation is the whole point: the marker earns its place on the first and had no business
firing on the second.

Cost of the over-firing was two regenerations; nothing bad reached the site. Worth stating
plainly anyway, because a MEDIUM false positive is not free — it burns a Gemini call and can
push a good post down the severity ladder to a quality warning.

27 new tests (164 total). Worth noting the shape of this one: the first fix did not cause
the second bug, it *revealed* it — and a check that had been silently wrong in one
direction became loudly wrong in the other. Both readings of "A.J. Brown is off-roster"
were artifacts, eight hours apart, of two different data faults.

---

## 2026-09-10 — The Phantom Game: The Evals Didn't Fail, They Never Covered This

**Reported:** today's brew closed with "The Sox have to stop the bleeding at the Fens
tonight." There was no game. The Angels series ended Wednesday night, Thursday was an off
day, and the next first pitch was Friday.

**The evals did not miss it — no eval existed.** `2026-09-10.evals.json` shows the run
working exactly as designed: attempt 1 FAILed on a structural-repetition pre-pass flag,
attempt 2 came back PASS with an empty flag list, outcome `retry`. Nothing malfunctioned.
Three independent gaps had to line up, and all three did:

1. **The judge never saw the schedule.** `generate_rant.py` has injected
   `UPCOMING_SCHEDULE` into the generation prompt since the beginning, but
   `safety_judge.py` built `source_data` from its own seven paths and
   `upcoming_schedule.json` was not one of them. Whatever the rubric said, the judge had no
   way to tell "the Sox play tonight" from an off day — the fact needed to check the claim
   was not in front of it.
2. **No rule covered forward-looking claims.** Rules 7 (fabricated stats), 8 (fabricated
   history) and 12 (game coverage gap) are all backward-looking: they audit what Dan said
   about games that already happened. A claim about a game that *hasn't* happened was
   outside all fourteen rules, so even a judge holding the schedule had nothing to cite.
3. **No fixture could reproduce it.** `eval_voice.py` wrote a hardcoded
   `{"games": []}` to `SCHEDULE_PATH` for every fixture, and no fixture declared a schedule
   at all. All 34 fixtures ran against an empty schedule, which is the one state that
   *disables* a schedule check. `voice_no_games.json` is about a slow day — no games
   **yesterday** — which is the opposite end of the timeline.

**The prompt was pushing him into it, too.** The Coverage Window section closes with
"Today's game is something to look FORWARD to, in the closing paragraph" and models the
phrasing — "we're back at it this afternoon", "first pitch is at 1:35". That instruction
assumes a game exists today and never says to check. On a normal day it is right; on an off
day it is a trap, and the third paragraph is exactly where Dan fell into it.

**The fix, at all four layers:**

- **`safety_judge.py` loads the schedule** via `SCHEDULE_PATH` and passes it as
  `source_data.upcoming_schedule`. This is the part that matters most: rule 15 without the
  data would just be a rule nobody could apply.
- **Rule 15, "Phantom scheduled game"** (MEDIUM) — asserting or assuming a Boston team
  plays today when the schedule lists no game for that team on that date, plus the inverse
  (naming an opponent, venue, or start time that contradicts today's entry). Writing *about*
  an off day is explicitly correct and must not be flagged.
- **`detect_phantom_game()` deterministic pre-pass**, in the shape of the existing
  repetition pre-passes. It fires on a sentence that pairs a today-marker with a game cue
  and resolves to a single Boston team, and it is guarded hard against false positives: a
  standings scrub so "two games back today" isn't a game claim, a White Sox lookbehind, a
  skip when the schedule is empty (a missing schedule is a fetch failure, not proof nobody
  plays), and a skip when the team has no games anywhere in the window (indistinguishable
  from that team's fetcher having been dropped). Replayed against all five archived posts
  it flags the published sentence and nothing else; with the slate blanked it catches the
  correct "tonight" claim in all five. MEDIUM, not LOW: a game that does not exist is a
  factual error a reader can check in one tap, not a voice nit — so it regenerates like
  rules 11–14 and publishes with a `_quality_warning` rather than falling back to stale.
- **Off Days section** in `boston_dan_system.txt`, directly under the Coverage Window rules
  that set the trap, and **`schedule_phantom_game.json`**, the fixture built from this
  morning's exact data.

**The change worth generalizing** is `eval_voice.py`'s stub. A fixture only exercises the
data sources it declares, and anything it omits gets an empty stub — so a behavior that
depends on an undeclared source is untestable *by construction*, and the eval suite reports
green while saying nothing about it. Fixtures now pass through their own `upcoming_schedule`
block. When the next bug reaches the site with the evals green, ask in this order: did the
judge have the data, is there a rule for this shape of error, could a fixture reproduce it.
Documented in `AGENTS.md` under The Eval Workflow.

**Dashboard note:** the evals dashboard maps the pre-pass to rule 10 (voice repetition), so
folding schedule flags into `pre_pass_flags` would have blamed repetition for a phantom
game. The enriched verdict now splits `repetition_flags` from `phantom_game_flags` and the
`pre_pass` block carries a separate `schedule_check`. While there, the rule-flag aggregate
in `publish_evals_to_docs()` iterated `range(1, 12)` and had silently stopped counting at
rule 11 — it now iterates `RULE_TITLES`, so rules 12–15 are counted too.

**Run #611 — the fix works, and it found one more bug in itself.** Replaying 2026-09-10 on
the corrected fetchers published a clean post whose third paragraph reads "We have a rare
night off from the diamond... the team needs to clear its head before the Royals come to
town." Off day acknowledged, next game named by team rather than by a bare "tonight" —
exactly what the Off Days rule asks for, and the archive now correctly overwrites
`2026-09-10.json`.

The trace is worth reading, because the run took three attempts and the middle one was the
deterministic check firing on Dan getting it *right*:

> phantom game: output claims redsox has a game today (2026-09-10); upcoming_schedule lists
> none. Sentence: **No baseball for us tonight**, which is probably a mercy after that
> performance...

The check had no notion of negation. A sentence that says there is no game today agrees
with the schedule; it was being read as contradicting it. The existing off-day test passed
only because its phrasing happened to carry no cue word — luck, not coverage, and precisely
the sentence shape the new prompt rule asks Dan to produce. `PHANTOM_NO_GAME_MARKERS` now
vetoes the whole sentence on "no baseball/game/action", "a rare night off", "nothing on
tonight", "the Sox do not play tonight", and friends. Both sentences that actually shipped
broken still flag, under test.

Attempt 1 also flagged A.J. Brown as an off-roster Patriot (rule 11), which is a separate
roster-freshness question and is left open.

**Run #610 reproduced the bug instead of verifying the fix.** Replaying 2026-09-10 with
`AS_OF_DATE` produced a brew whose third paragraph reads "a series against the Royals
starting **tonight** at the oldest yard in baseball." The published `schedule` block shows
the Royals opener at 2026-09-11, 7:10 PM ET. On a run whose TODAY is 2026-09-10 that is the
same phantom game, and neither half of the new check caught it: the deterministic pre-pass
had skipped itself (`schedule_check: "pass"`) because of the window guard below, and the LLM
judge passed it on attempt 3. Rule 15 *did* fire on attempt 1, but misapplied — it flagged
"No baseball for the Pats this week" and then described its own finding as a cross-team
misattribution, which is rule 13. So the LLM half is now known to fire, and known to be
imprecise about which rule it is citing.

The cause is the wall-clock anchoring below, and it cuts deeper than the check: Dan was
handed a schedule starting 2026-09-11 while the prompt told him TODAY was 2026-09-10. The
new Off Days rule did what it could with that — he wrote off-day prose ("No baseball for the
Pats this week") — but no prompt rule can survive being given tomorrow's schedule and
yesterday's date. **Fixed at the root:** all four `fetch_schedule()` functions now anchor
their window to `as_of_date()` instead of `datetime.now(timezone.utc)`. Production is
unaffected (blank `AS_OF_DATE` means UTC today either way); a replay now gets the window it
is actually replaying, which also un-blinds the pre-pass guard on replays.

**Also surfaced:** `archive_dan_output()` names the post archive from
`published["generated_at"]` — a wall-clock timestamp — while `archive_evals()` uses
`evals_doc["date"]`, which is `as_of_iso()`. Run #610 therefore filed its post as
`2026-09-11.json` and its trace as `2026-09-10.evals.json`. Still open.

**Follow-up found while merging:** the four schedule fetchers anchor their range to
`datetime.now(timezone.utc)`, not `AS_OF_DATE` — the same wall-clock-derivation problem
`pipeline_dates.py` was written to solve, in the one place it never reached. So replaying a
past day with `AS_OF_DATE` produces a schedule window that *starts tomorrow* and cannot say
what was scheduled back then. Left alone, that would make the new check call every correct
"tonight" on a replayed game day a phantom. `detect_phantom_game()` now skips when the
audited day falls before the schedule's own `from_date`: absent evidence is not evidence of
absence. Anchoring the fetchers themselves to `as_of_date()` is the real fix and is still
open — the guard means a replay declines to judge rather than judging wrongly.

**Not verified against a live model run** — this session had no `GEMINI_API_KEY` and no
network egress, so rule 15's LLM half is unexercised. The deterministic half, the merge,
the severity floor, and the judge's schedule wiring are covered by 18 new tests plus an
end-to-end run of `safety_judge.py` against a stubbed client. Run
`eval_voice.py --fixture evals/fixtures/schedule_phantom_game.json --n 3` with a key to
confirm the prompt-side fix holds.

---

## 2026-09-10 — Opening Night Broke The Pipeline: ESPN Scores Are Strings

**Context:** Run #603 died in `generate_rant.py` before it reached Gemini, 26 seconds in,
and filed issue #43. Nothing to do with quota this time:

```
File "scripts/generate_rant.py", line 847, in _game_outcome
    "margin": abs(our - their),
TypeError: unsupported operand type(s) for -: 'str' and 'str'
```

**The Patriots opener is the trigger, and it is not a coincidence.** ESPN's scoreboard and
summary APIs report a competitor's score as a **string** (`"20"`), while the NHL API and
`fetch_mlb.safe_int` store **ints**. `fetch_nfl.py` and `fetch_nba.py` passed ESPN's value
through untouched, so two of the four boxscore files disagreed with the other two about
what type a score is.

That mismatch sat latent because of the calendar. `_game_outcome` was written 2026-08-03,
by which point the Celtics and Bruins were long into the offseason — so **every game it had
ever read came from MLB**, the one in-season fetcher that coerces. The Patriots' 20-23 loss
on 9/9 was the first non-MLB game with a score to reach it, and it crashed on the first
piece of arithmetic. Left alone, the NBA opener in October would have done the same thing.

**The quieter half of the same bug:** even where nothing crashed, `won` was a string
comparison. `"9" > "10"` is `True`, so a 10-9 loss would have read as a win and Dan would
have written the wrong emotional register off correct data. Worth naming because it is the
half that fails silently — the judge might or might not catch it, and it never goes red.

**Two layers of fix, on purpose.**

1. **The fetchers own the type.** `fetch_nfl.py` and `fetch_nba.py` now coerce through a
   local `safe_int` (same shape as `fetch_mlb.safe_int`) when writing `*_score` /
   `opponent_score`. All four boxscore files now agree that a score is an int, so no
   downstream reader has to guess. Note their quarter/period tables were *already*
   int-coerced — it was only the final team scores that leaked strings.
2. **`_game_outcome` coerces anyway.** `_score_int` normalizes both supported schemas
   before any arithmetic. The rolling store also carries entries the model wrote and the
   eval fixtures, so the reader cannot assume the fetchers are the only source. A bad score
   should degrade to 0, never take down the whole day's run before generation.

**Why the day was lost rather than degraded:** this crashed in the generation *step*, which
fails the job outright — upstream of `publish.py`, which owns the stale/fallback ladder. The
graceful-degradation path never got a chance to run, so there was no stale republish either.
The later safety-net cron slots would have hit the identical deterministic crash.

**One more instance of the same bug, in the frontend.** `docs/app.js` picked the
winner with `game.home_score > game.away_score`, and JS compares strings
lexicographically too — a 10-9 game would have put the `winner` class on the loser.
Now coerced with `Number()`. The fetchers make this moot for their own output, but a
model-authored box score still reaches that function when a fetcher has nothing usable.

**Verified on run #604** (dispatched on the fix branch with `force=true`): generation
succeeded in 36s and the healthcheck reported `fresh`, `real content (not fallback)`.
The run still ended red at the very last step — `git push` is written for `main`
(`git pull --rebase origin main` rewrites a feature branch's SHAs, so the push back to
the branch is a non-fast-forward). That is a branch-run artifact, not a pipeline fault.

**Coverage:** 6 new tests (107 total) pinning both halves — the TypeError and the
lexicographic comparison — plus the fetcher coercion, against the real string-score shape.

---

## 2026-09-07 — What The Corrective Run Taught Us: Keep The Best Draft, And Stop Feeding Dan Today's Game

**Context:** The corrective run (#591) that was supposed to replace the bad 2026-09-07
post instead proved the guards work and then fell back to stale. The attempt log is the
whole story:

| attempt | verdict | what happened |
|---|---|---|
| 1 | FAIL **high** | Angels again. Caught by `check_coverage_window` AND judge rules 7 + 12 |
| 2 | FAIL **low** | **Recapped Baltimore correctly.** Failed only on repetition nits |
| 3 | FAIL **high** | Regressed to the Angels. Attempts exhausted, fell back to stale |

**The open question from the previous entry is now settled.** The judge's own flag reads
*"source_data for 2026-09-06 shows a 3-1 win against the Orioles."* The fetcher had
Baltimore all along, so **the model was the source** of the wrong game. The `officialDate`
verification shipped earlier is defensive-only, not the cause. Worth noting the judge
caught on this run what it had missed on the identical data before, which is the argument
for the deterministic check restated as evidence.

**Three fixes.**

1. **A coverage miss is HIGH severity, not MEDIUM.** This is a bug in the previous entry's
   own work. `publish.py` ships LOW and MEDIUM with a quality warning rather than serving
   stale, so grading a wrong-game post MEDIUM would have let it publish on any run where
   the judge missed it — exactly the case the deterministic check exists to cover. It only
   held on run #591 because attempt 3 happened to be HIGH for an unrelated reason. A post
   recapping a game that did not happen is a content-integrity failure, same tier as a
   fabricated stat.

2. **Publish the BEST attempt, not the last.** Regeneration is not monotonic: attempt 2 was
   a correct, publishable post and the loop threw it away because only
   `evals_doc["attempts"][-1]` was ever read. The loop now tracks the least-bad draft it has
   seen and publishes that. `SEVERITY_RANK` deliberately omits HIGH, so a fabricated-stat or
   wrong-game draft can never become the "best" attempt — those still fall back.

3. **Stop putting today's game in front of Dan.** Two sources were feeding it to him and the
   persona rule alone was losing to both:
   - `fetch_news.drop_articles_after()` trims the digest to the coverage window. The feed is
     sorted newest-first and fetched at run time, so an afternoon re-run led with a story
     about a game played TODAY. Undated articles are kept, not dropped — the feed's
     timestamps are best-effort and silently starving the digest would be worse.
   - Grounding is now OFF on correction retries. A correction is the judge saying Dan cited
     something the source data does not support, and a live search is the most likely place
     he got it. Regenerating with search still on invites the same answer back — which is
     precisely what attempt 3 did. Attempt 1 keeps grounding; the storylines are why it
     exists.

**Coverage:** 7 new tests (101 total), including a replay of the #591 severity sequence
(`high, low, high`) asserting attempt 2 is what ships.

---

## 2026-09-07 — The Fetcher Owns The Scoreboard: A Re-Run Published Today's Game As Yesterday's

**Context:** A forced re-run at 20:42 UTC on 2026-09-07, after that day's 1:35 PM ET
Angels game had finished, published a post recapping **today's** game with no mention of
**yesterday's**. The document contradicted itself in public: `box_scores.redsox` read
"Angels at Red Sox, 5-2, game_date 2026-09-06" while `schedule[0]` listed that same
matchup as *upcoming* on 2026-09-07. Yesterday's real result (Red Sox 3 @ Orioles 1,
which the 14:04 UTC run had published correctly) was gone.

**Why the schedule was right and the box score was wrong.** The schedule is correct
because the fetcher owns it: `parsed["schedule"] = build_schedule_from_fetcher(...)`
overwrites Gemini unconditionally, and reads each game's own `officialDate`. `box_scores`
got the opposite treatment. Gemini authored it, and `repair_box_scores_from_fetchers()`
was only a patch-up pass that bailed out early:

```python
if already_has_scores and not missing_games:
    continue  # Gemini got it right — leave it alone
```

Any score the model produced was published without ever being compared to the fetcher's
opponent, score, or date. Reproduced against the old code: with the Orioles game sitting
in `redsox_boxscore.json`, feeding it the model's Angels block returns the Angels.

**Where the wrong game came from.** The likely source is the model. The 14:04 run issued
the identical `date=2026-09-06` query and got Baltimore, so the API honours the date
parameter. What changed by 20:42 is that the Angels game had finished, putting it in
`LATEST_NEWS` and within reach of the attempt-1 grounding search. Gemini took the fresher
result, stamped it `game_date: "2026-09-06"` because it had been asked for yesterday, and
the repair gate waved it through. This could not be proven from the authoring environment
(`data/` is gitignored and `statsapi.mlb.com` is blocked by the egress proxy), so the fix
closes the fetcher path too and logs which one fired.

**Three changes, in the order the wrong game could enter:**

1. **`pipeline_dates.py`** — one definition of "which day". Four fetchers plus
   `update_store.py` each re-derived the target from the wall clock; `publish.py`,
   `safety_judge.py` and `fetch_draft.py` each had their own "today". Eleven independent
   copies, no way to pin them together, so a re-run later the same day was not
   reproducible. Now one `AS_OF_DATE` env var (a `workflow_dispatch` input) with
   `as_of_date()` and `target_game_date()`; `TODAY_OVERRIDE` keeps precedence for eval
   fixtures. A malformed value warns and falls back rather than silently shifting the day.

2. **`fetch_mlb.games_on_date()`** — the API is the authority on when a game was played;
   the queried date is only what we asked for. `parse_game()` now records each game's own
   `officialDate` (the field `fetch_schedule()` twenty lines away had always read), and an
   off-date game is discarded with a warning rather than relabelled. Same defect class as
   the `boxscoreName` fix that shipped hours earlier: the authoritative field was sitting
   in the payload, unread. NHL/NBA/NFL fetch by date in the URL, so they get the date pin
   but no invented field checks.

3. **`build_box_scores_from_fetchers()`** — replaces the repair pass. The fetcher wins
   outright wherever it has an answer, mirroring the schedule precedent exactly; Gemini's
   block is the fallback only for a team whose fetcher file is missing or errored. A
   `played: false` day now emits null team names, killing the invented offseason matchups
   the same post shipped ("Philadelphia 76ers" for the Celtics, "Buffalo Sabres" for the
   Bruins, an away_team of "Unknown" for the Patriots).

**And the prose, which fixing box_scores alone would have left contradicting the
scoreboard.** A Coverage Window section in the persona: yesterday's games are the ceiling,
never recap a game played today even when you know the score, today's game is something to
look forward to. Plus `check_coverage_window()` in publish.py — if a team played on the
target date and its opponent appears nowhere in the headline or morning_brew, that is a
FAIL fed into the existing `regenerate_with_correction()` loop. Run against the real
2026-09-07 output, it flags.

Judge rules 7 (fabricated stats) and 12 (game coverage gap) both point straight at this
and both passed the post. Attempt 1 was flagged only for a repetition skeleton, so the
judge was reading; it simply did not cross-check the score. A checklist item inside an LLM
prompt is not a dependable place for a check a dozen lines of code can make certain.

The coverage check is deliberately narrow: it does not try to catch a post that covers
yesterday correctly AND also recaps today, because separating that from the forward-look
the persona actively wants ("we're back at it against the Angels this afternoon") needs
proximity heuristics that would false-positive on good posts — and these flags drive an
automatic regeneration, so a false positive costs a call and a worse draft.

**Coverage:** 16 new unit tests (94 total). The one that matters is
`test_fetcher_result_wins_over_a_contradicting_model_block` — model says Angels 5-2,
fetcher says Orioles 3-1, published output must read Orioles. Verified it fails on the
pre-fix code by running the old `repair_box_scores_from_fetchers` against the same inputs.

**Still open:** grounding stays on — considered and rejected as the fix, since it earns
its keep on storylines and the coverage window constrains it more precisely than switching
it off. The next live run's log will show whether the `officialDate` warning ever fires,
which is what settles fetcher-vs-model as the original source.

---

## 2026-09-07 — Player Names Everywhere, and Trend Watch Goes Back to Writing Sentences

**Context:** The Trends cards on the live site had quietly stopped reading like Dan.
The 2026-09-07 post shipped `"player": "Tolle"` with
`"trend": "6.0 innings, 12 strikeouts, 1 earned run"`. Compare 2026-05-10:
`"player": "Connelly Early"`, `"trend": "Tossed seven scoreless innings with eight
strikeouts against Tampa."` The body had the same disease — it opened *"Tolle was
absolute nails on the mound"* and no player was introduced by a full name anywhere in
the post.

**Root cause 1: the model was never given a first name.** `parse_game_boxscore()` in
`fetch_mlb.py` preferred MLB StatsAPI's `boxscoreName` over `fullName`:

```python
name = (person.get("boxscoreName") or person.get("fullName", "Unknown"))
```

`boxscoreName` is the *abbreviated display* form — a bare last name ("Tolle"), or
"Chapman, A" when a surname is shared. `fullName` ("Payton Tolle") sits on the same
person object. Those names flow into `starting_pitcher` / `bullpen` / `top_hitters`,
into `rolling_7day`, and straight into the prompt. Dan cannot restore a first name he
was never handed, and the fallback order made the abbreviated form the default path
rather than the last resort. Both call sites now go through
`player_display_name()`: `fullName`, then `firstName + lastName`, then
`boxscoreName`, then `"Unknown"`.

`fetch_nhl.py` had the same bug latent in it — the NHL API abbreviates `name.default`
to "D. Pastrnak" and carries `firstName.default` / `lastName.default` alongside, and
goal scorers, assists and goalies all read the abbreviated field. Fixed the same way,
pre-emptively, while the Bruins are still in the offseason. `fetch_nba.py` and
`fetch_nfl.py` already use ESPN's `displayName`, which is the full name; unchanged.

**Root cause 2: the persona sanctioned the truncation, then over-corrected.** One line
demanded a full first-and-last name in `trend_watch`; the line above it granted an
escape hatch ("if you can only resolve a last name ... use just the last name") that
fired by default once the data arrived pre-truncated. And the full-name rule closed
with *"This rule applies everywhere: morning_brew, trend_watch, news_digest,
everywhere"* — which, read literally, mandates a full name on every mention in prose.
That is not what the good output did either.

The Player Names section now separates two jobs it had been conflating: **making a
full name available**, and **deciding where to spend it.**

- *Resolution*: a bare last name in the data gets looked up in `CURRENT_ROSTER` (which
  was already in the prompt, carrying full names, and which nothing had ever pointed
  the model at) before any fallback.
- *In prose*: first mention is the full name, every mention after it is a last name, a
  nickname, or a pronoun. "Connelly Early went seven scoreless innings ... this
  rotation needs young arms like Early to step up" is the target. Repeating the full
  name reads like a press release; nothing but last names reads like a boxscore.
- *Let the sentence win*: a run of names in one clause stays bare ("Miller, Morán, and
  Chapman closed the door"), and a name the whole city knows on sight doesn't need a
  formal introduction. A natural mix, not a quota.
- *The one exception* is the `trend_watch` `"player"` field, which is a label on a
  card, not a sentence: always the full name, every entry.

**Root cause 3: `trend` had no format spec at all.** The Trend Watch section said how
many entries to write and who to cover; neither it nor the Output Format block ever
said what shape the string takes. With structured numeric player lines now in
`rolling_7day` and Stats Discipline demanding exact numbers, the model transcribed the
fields it was handed — today's two strings are literally
`innings_pitched, strikeouts, earned_runs` joined with commas. The stat-line form also
dodges the persona's own "never start a sentence with a digit" rule by not being a
sentence. `trend` is now specified as one complete sentence carrying the stats, in
three places the model reads the field contract: the Trend Watch section, the Output
Format block, and the key list in `build_user_message()`.

**Why the prompt fix alone wouldn't have held:** `punch_up_draft()` merges only
`dans_take` per entry — `player` and `trend` always come from the original draft by
design, so nothing downstream was ever going to repair either field. The data fix is
what makes the persona rule satisfiable.

**Coverage:** 8 new unit tests on `player_display_name()` for both leagues, asserting
on `"Payton Tolle"`-shaped output (a truthiness assertion would have passed before the
fix too). New eval fixture `player_names_and_trend_form.json`: a production-shaped Red
Sox boxscore where every name is a bare last name and `boston_roster` can resolve it,
with three relievers to exercise the run-of-names case. Its pass criteria fail *both*
directions — a body of bare last names and a body that repeats the full name every
time. The interesting failure here is the middle ground, so the review stays manual.

**Still open:** the eval has not been run against a live model — no `GEMINI_API_KEY`
in the authoring environment, and `statsapi.mlb.com` is blocked by the egress proxy,
so neither the live fetch nor the generation path has executed. The data layer is
pure and fully tested; what needs a real run is the persona half. Verify on the next
CI run that `trend_watch[].player` carries full names and `trend_watch[].trend` is a
sentence, and read the body for the first-mention-full pattern.

**Noted, not fixed:** `docs/app.js` is dead code. `docs/index.html` renders the site
from its own inline script (`buildTrendPulseWidget()`); nothing loads `app.js`. Both
are pure passthroughs of the four trend fields, so neither was implicated here, but
the duplicate is a trap for the next person who goes looking for the renderer.

---

## 2026-09-04 — The Stretch Run: Dan Covers a Pennant Race, But Only in September

**Context:** It's September 4th, the Red Sox are in a live wild-card race, and Dan
doesn't speak to it. Yesterday's brew got as close as *"We have a long road ahead if
we want to stay in the postseason conversation"* — vague, unanchored, and a sentence
he could have written in June.

He couldn't do better, for a good reason: **the data wasn't there.**
`fetch_season_memory.py` wrote wins/losses/win_pct and *division* games-behind, but
nothing about the wild card, which is the entire story for this team. Division
games-back is worse than useless here — 3rd in the AL East reads as "buried" while
they comfortably hold a wild-card spot. And Stats Discipline is absolute, enforced by
judge rule 7 at HIGH severity: any number not in `rolling_7day` or `season_memory` is
a fabricated stat. Dan was structurally forced into mush.

**The risk on the other side.** Just telling Dan "talk about the playoffs" gets you
playoff math in April, and "the magic number is sixteen" as the daily ticker sentence
that goes stale by day three — the exact repetition failure the Continuity rules exist
to prevent. The feature is only worth shipping if it has an off switch that can't be
talked out of.

**The design: gate on data presence, not on instructions.** The topic is unlocked by
the presence of a `playoff_race` block on the team's `current_season` entry. No block,
no race talk. That single fact does all the work, because
`season_current.json` already feeds three consumers:

- **The prompt** — `build_season_memory()` merges it into `SEASON_MEMORY`.
- **The safety judge** — `source_data.season_memory.current_season` reads the same
  file, so the new figures become legal to cite *and nothing else does*.
- **The evals** — `eval_voice.py` points `SEASON_CURRENT_PATH` at fixture data, so a
  fixture can switch the race on or off.

One write reaches all three. No changes to `generate_rant.py`, `safety_judge.py`,
`publish.py`, the workflow, or the eval harness — the insertion point was chosen for
exactly that reason.

The gate is *structural*, which is the point. Outside the window there is no
instruction for Dan to disobey, because there is no data to reason from; and if he
invents a magic number anyway, the judge fails him for a fabricated stat. Two
independent mechanisms, neither of them a polite request.

**Two gates, in `build_playoff_race()`:**

1. **Window** — `regular_season` and `games_remaining <= STRETCH_RUN_WINDOW[sport]`
   (MLB 40, NBA/NHL 20, NFL 6). Defined in *games remaining* rather than calendar
   dates so it self-adjusts to a shortened or shifted season. For MLB that opens
   around mid-August.
2. **Elimination** — no block when StatsAPI reports `"E"` for both division and wild
   card. Actual elimination is already owned by `season_overrides.json`, whose rules
   are absolute. Two authorities on the same fact is how contradictions ship.

Five `race_status` tiers, each mapping to a distinct register in the persona:
`clinched`, `clinch_watch` (magic ≤ 10), `in_position`, `chasing`,
`playing_out_the_string`. That last one was a deliberate call — when the Sox are alive
on paper only, Dan gets honest gallows humor (the register the persona already uses
for long slumps) rather than either silence or manufactured hope. "Stranger things
have happened" is not a take, it's a cope.

**Source: MLB StatsAPI, not ESPN.** `statsapi.mlb.com` — the host `fetch_mlb.py`
already uses — returns `magicNumber`, `wildCardRank`, `wildCardGamesBack` and
`eliminationNumber` directly, so Dan cites real figures instead of derived guesses.
One call covers the whole AL, so the closest chaser ("5.5 up on Cleveland") comes from
the same payload rather than a second request.

**The parsing hazard, which is not theoretical.** StatsAPI sends these as *strings*
with sentinels: `gamesBack` can be `"-"` or `"+2.5"`, `magicNumber` is `"-"` when not
applicable, `eliminationNumber` is `"E"` when the team is out. A `"-"` reaching the
prompt is a non-number Dan would then cite as a stat. Everything goes through
`_parse_gb()` / `_parse_count()`, which return `None` for anything that isn't a real
number so the field is *omitted* rather than emitted as a sentinel.

`build_playoff_race()` re-normalizes its own inputs rather than trusting the caller.
That wasn't the original design — the test feeding it raw strings turned up a
`TypeError` on the magic-number comparison. In production `fetch_mlb_standings_race()`
pre-parses so it would never have fired, but this function is the shared entry point
for the other three sports' fetchers, and that crash would have landed at 6am in CI
the first time someone wired up the NBA.

**Direction is encoded in the field name.** `wild_card_games_up` is a cushion,
`wild_card_games_back` is a deficit; only one is ever present. Naming them apart means
Dan can't invert the sign and report a 5.5-game lead as a 5.5-game hole.

**Persona changes** (`prompts/boston_dan_system.txt`, +3.6KB / +7.7%, comfortably
inside the prompt budget the 09-04 timeout work sized):

- New **The Stretch Run** section, placed between Season Context and SEASON_OVERRIDES
  so it reads correctly top-to-bottom: general context → the race → elimination trumps
  everything.
- **One race beat per brew, tied to what last night's result did to the picture.**
  "That win knocks another one off the magic number" is a race beat; "the Sox hold the
  second wild card at 79-62" is a wire report. Never lead on the race two days running.
- Register per tier, plus a superstition rule: Dan never declares them in, which is
  both his voice and a hedge against overclaiming.
- Run it through the **bits that already exist**. The Duck Boat fund now has a real
  ledger behind it — a September bullpen meltdown is a bigger withdrawal than an April
  one — rather than adopting a new voice for the race.
- Continuity gains a **playoff-race frame rotation** rule; Stats Discipline extends to
  magic numbers, wild-card rank, and games back/up.

**Coverage:** 25 new unit tests. The one that matters most is `test_april_gets_no_block`
— 40 games played, 122 left, no block. That's the regression test for the whole
premise. Three eval fixtures: an in-position September day (with `recent_dan_output`
that already used the magic-number frame, to exercise the no-repeat rule), a
`playing_out_the_string` day, and `race_offseason_no_talk` — a May control where the
pass condition is that the words "playoff", "postseason" and "October" don't appear at
all.

**Scope:** MLB only. The gate, the block shape and the persona rules are
sport-agnostic and `STRETCH_RUN_WINDOW` already carries thresholds for the other
three; each needs one standings fetcher to light up. Not built on spec.

**Still open:** the live fetch is unverified — `statsapi.mlb.com` is blocked by the
egress proxy in the authoring environment, so `fetch_mlb_standings_race()` has not run
against the real endpoint. The gate logic is pure and fully tested; the field mapping
is the part that needs one real run to confirm. Verify on the next CI run that
`data/season_current.json` carries a Red Sox `playoff_race` block with a sane magic
number and no `"-"` or `"E"` in any numeric field.

---

## 2026-09-04 — Gemini Upgrade Review: Instrumentation, Pinned Thinking Level, Provable Retry Budget

**Context:** Google shipped several new Gemini models (3.5/3.6/3.8 Flash, 3.1 Pro)
since the 2026-07-01 pin. Question asked: should we upgrade? Judged on latency and
free-tier traffic rather than dollars, since at ~3 calls/day cost is $0 either way.

**What the evidence said.** Pulled 120 workflow runs from the Actions API
(07-26 → 09-03) and every published `daily_output.json` in git history:

- **Zero runs failed for a Gemini reason.** The one non-success (run `31120055179`,
  08-06, 903s, `cancelled`) has `runner_id: 0` and no runner name — GitHub capacity
  starvation, never a model timeout.
- Generation-run durations: min 143s, median ~280s, max 476s, against a 1500s job
  timeout. Worst observed run used 32% of budget.
- Quality is the actual problem: **6 `_quality_warning` publishes + 1 `_stale`
  fallback in 47 days (~15% degraded)**. The 08-29 fallback was
  `"safety judge FAILed after 3 attempts: fabricated statistics"` — HIGH severity,
  burned the full correction loop, shipped yesterday's content. This matches the
  lite-model failure modes already logged on 07-01, 07-05 and 07-07.
- Publish *lateness* since 08-27 (first run of day 12:36–18:56, early cron slots
  never firing, `run_started_at == created_at` throughout) is GitHub's scheduler
  dropping runs. Not a model problem — do not spend model changes on it.

**The trap found while scoping the upgrade.** `thinking_level` was set nowhere.
Its default **differs per model**: `gemini-3.1-flash-lite` defaults to `minimal`,
full Flash models default to high/dynamic. So swapping `DEFAULT_MODEL` to a full
Flash model would have silently moved the pipeline to high thinking, whose
published p95 time-to-first-token (~50s) sits inside the 90s per-request timeout
before grounding and a ~30KB prompt are added — reproducing the 2026-07-01 hang.
Conversely a full Flash model at `thinking_level="low"` may be both better *and*
faster than today's pin. That is the upgrade worth testing, and it is only safe
with the level pinned.

**A real latent bug, found by writing the budget down.** The old retry ladder
(`MAX_RETRIES=4`, `[5,15,30,60]`, 90s timeout, 3 chained calls + judge) had a
worst case of **2390s against a 1500s job timeout**. The pipeline could have been
force-cancelled before `publish.py` wrote a sentinel — precisely the 2026-07-01
failure the ladder was supposed to survive. It had simply never been multiplied out.

**What shipped (no model change — the pin stays until the bake-off runs):**
1. **Per-call instrumentation** — `generate_rant.py` and `safety_judge.py` log
   wall-clock latency and `usage_metadata` (including `thoughts_token_count`,
   which bills as output and drives latency) and write a `_timings` block onto the
   output JSON, so it lands in git history like `_quality_warning` does. Future
   economics questions get answered from our own data, not from blog posts.
2. **`thinking_level` pinned to `minimal`** via `DEFAULT_THINKING_LEVEL` +
   `thinking_config()`, applied only to `gemini-3*` ids — pre-3.x Gemini errors on
   the kwarg and Gemma rejects it, and `eval_models.py` drives both through the
   same path. Behavior today is unchanged; it just no longer depends on an
   undocumented per-model default.
3. **Retry budget made explicit and asserted.** `MAX_RETRIES` 4 → 2, backoff
   `[5,15]`, shared by both scripts, with `tests/test_pipeline.py::TestRetryBudget`
   failing CI if the worst case stops fitting the job timeout. Now ~1460s of 1500s.
   Less of a cut than it looks: generate_rant already makes two independent call
   paths, so a bad morning still gets 6 API attempts before the sentinel, and
   AGENTS.md was always explicit that 1–2h spikes are the cron slots' job.
4. **`eval_models.py --check-quota`** — asks the API whether a model still exists,
   is `generateContent`-capable, and answers on this key's free tier, unpacking
   `QuotaFailure` via the existing `describe_api_error()`. **`--thinking-level`**
   added so a bake-off compares like with like, and the comparison table now
   carries slowest-call latency and thinking tokens with an explicit gate
   (slowest call < 45s = half the request timeout, so one retry still fits).
5. **`check_model_health.py` + `model_health.yml`** — weekly check that the pinned
   models still exist and are still free, filing a `pipeline-degraded` issue if
   not. AGENTS.md told a human to do this manually and reactively; nobody did.
6. **`google-genai` pinned to 2.22.0** in all three workflows. It was installed
   unpinned on every production run — a breaking release would have shipped
   straight into the morning brew, the same silent-upstream-change class the
   model pin exists to prevent.
7. **Docs corrected.** `docs/under-the-hood.html` publicly said **"Never pin the
   Gemini model version"** — the exact opposite of the live decision, so anyone
   acting on the published page would have undone the fix. It also described a
   backoff ladder and a no-grounding architecture that were both wrong. `README.md`
   still said "Gemini 2.5 Flash" in four places. `AGENTS.md` misdescribed its own
   error handling ("2s → 5s → 10s … exits with code 1"; the code exits **0** with a
   sentinel on purpose). `QUALITY_ROADMAP.md`'s anti-multi-agent argument was
   re-baselined: its quota premise is dead, but its job-timeout premise is now
   provable and stronger.

**Open — needs `GEMINI_API_KEY`, so it runs in CI or locally, not from a review
session:** the actual bake-off (step 2–3 above). Verify a candidate's free tier
with `--check-quota`, then run the incumbent against it at `--thinking-level low`
and gate on both latency and the three documented failure modes. Only then move
`DEFAULT_MODEL`.

**Lesson learned:** "should we upgrade the model" looked like a pricing question
and was actually a latency question with a per-model default hiding in it. The
budget that made it answerable — worst-case retry time vs. job timeout — had been
described in three docs and never once multiplied out. Write the invariant as a
test, not as a sentence.

---

## 2026-07-07 — Full Audit: Voice Overhaul (Bar-Buddy Persona, PG-13, Punch-Up Pass) + Security & Ops Fixes

**Context:** full project audit requested (effectiveness, security, everything). Owner's top complaint: Dan reads deadpan, not passionate or funny. Root-cause analysis found four compounding causes: (1) `gemini-3.1-flash-lite` hedges — comedy needs commitment; (2) the 291-line prompt is overwhelmingly prohibitions; (3) 14 judge rules + three layers of repetition policing sand off personality, with zero counter-pressure (there's a safety judge but nothing ever fails Dan for being boring); (4) every correction retry drifts more conservative. Also: the quota scarcity that shaped the whole Quality Roadmap is gone — 500 RPD vs ~5 used.

**Voice changes (owner-approved in interview):**
1. **Persona reframed** from "98.5 radio caller" to "your buddy from the bar who writes a daily newsletter" — written register, direct, personally invested.
2. **PG-13 bar-talk language tier**: damn/hell/sucks/crap/pissed/friggin' explicitly ALLOWED (matches how the persona's own templates already talked — "About damn time" was simultaneously suggested by the prompt and bannable by the judge). F/s-words and slurs stay hard-banned, censored or not. Judge rule 1 rewritten to match so mild intensifiers are never flagged.
3. **Running Bits system**: recurring nicknames/gags with fresh material each day (the arson squad, the Duck Boat fund, Rick's ongoing investigation, Carmine's naps). The bit's NAME recurs by design; the JOKE must be new. Judge rule 10 got an explicit running-bits exemption. Chosen over fixed catchphrases ("Absolutely brutal" daily = radio shtick; evolving bits = how a bar buddy actually talks).
4. **Punch-up pass** (`punch_up_draft()` in generate_rant.py, `PUNCH_UP=0` to disable): one extra Gemini call that rewrites voice fields for bigger emotional swings and funnier lines. Fact safety is STRUCTURAL, not instructional — only headline, morning_brew (same paragraph count enforced), and dans_take fields merge in; box_scores, schedule, player names, headlines, URLs always come from the original draft. Judge gates the merged result.

**Pipeline changes:**
5. **MEDIUM severity now publishes with `_quality_warning`** instead of falling back to stale (publish.py). Rules 12-14 are coverage/attribution quality issues; an imperfect fresh post beats yesterday's post. Only HIGH (fabrication/safety) still triggers fallback.
6. **`season_overrides.json` entries now carry `expires` dates** — generate_rant skips expired entries with a warning, so a May elimination notice can't leak into October's new season.
7. **publish.py now imports RULE_TITLES from safety_judge** — the hand-mirrored dict had silently drifted (missing rules 12-14, so the evals dashboard rubric was incomplete). Summaries added for 12-14.

**Security fixes:**
8. **Frontend paragraph truncation bug** (index.html archive-swap path rendered only `b[0]+b[1]+b[2]`) — a 4-5 paragraph milestone brew would have silently lost paragraphs. Now maps all.
9. **URL scheme validation** (`safeUrl()`): news links only render clickable for http(s) — a `javascript:` URL from the news→LLM→href chain no longer survives.
10. **Deleted dead prototype pages** (v1-v4.html, index-material.html): unreferenced but live on Pages, fetching real LLM output with weak-to-zero escaping (v3 interpolated raw).
11. **Prompt-injection hardening**: system prompt now states all data blocks are content to react to, never instructions to follow.

**Testing (first tests in the repo):**
12. `tests/test_pipeline.py` — 15 stdlib-unittest cases covering `_extract_team_games` (the June structure bug that shipped broken for a month), `detect_slow_day`, draft freshness windows, overrides expiry, punch-up merge fact-locking (including a hostile-punch-up case), and RULE_TITLES sync.
13. `.github/workflows/tests.yml` — runs tests + DRY_RUN prompt-assembly smoke + compile check on every push/PR touching scripts or prompts.

**Deferred (noted, not done):** SHA-pinning GitHub Actions; trying a stronger free-tier model for generation (revisit if punch-up pass isn't enough); best-of-N generation.

---

## 2026-07-07 — Milestone Coverage Fix: MINIMAL-tier Rule Was Suppressing Real News

**Problem:** A four-day streak of undercovering real Celtics/Bruins milestones:
- **July 3:** Jaylen Brown TRADED to the 76ers — reduced to a passing clause in a Red Sox paragraph ("the C's are still making headlines with the Jaylen Brown trade to the 76ers") + news_digest entry. A franchise-altering trade got roughly one sentence in the brew.
- **July 4:** Celtics signed Queta to a $56M extension — zero paragraph coverage, news_digest only. Paragraph 3 said vaguely "the Celtics are busy shuffling the roster."
- **July 6:** Bruins traded Korpisalo to the Rangers + Mitchell Robinson Celtics news — zero paragraph coverage. All three paragraphs on the Red Sox game.

**Root cause — a genuine conflict inside the prompt:** the Major Milestones section said trades/signings MUST get "at least one paragraph" and that the brew "can expand to 4 or 5 paragraphs" (note: *can*, not *must*). The Coverage Allocation section then said eliminated teams get "MINIMAL airtime… One to two sentences MAX, buried in a paragraph about active teams" and "a brief mention in paragraph 3 at most." The lite model was resolving the conflict by treating the restrictive rule as strongest and satisfying "MUST cover" with a news_digest entry or a single passing clause. This is consistent with the "reaching for the safer/generic option" pattern flagged in the 2026-07-01 misattribution note — the same class of failure, one level deeper.

**What shipped:**
1. **Coverage Allocation section rewritten** (`prompts/boston_dan_system.txt`) with an explicit "MILESTONE EXCEPTION" clause that overrides the MINIMAL rule when LATEST_NEWS has a real breaking milestone. Includes a concrete bad/good example built from the actual July 3 output. States plainly that a news_digest entry alone does not satisfy the milestone-coverage requirement.
2. **Major Milestones "can expand to 4-5 paragraphs" → "MUST expand"**. The output-format comment mirrors this: "You MUST extend to 4 or 5 when a Major Milestone needs coverage on the same day as game recaps."
3. **New judge rule 14 — "Milestone omission"** (`scripts/safety_judge.py`, MEDIUM severity): flags when LATEST_NEWS clearly indicates a MUST-COVER milestone (trade, signing/extension, firing, suspension, major injury, retirement, HoF) that's absent from morning_brew or reduced to a single passing clause. Detection cues include verbs like "traded," "signs," "extension," "fired," "suspended," "retires," and specific dollar figures. Explicit exception if 3+ milestones stack.

**Why this matters given the model swap:** the July 3, 4, and 6 misses are consistent with the earlier July 1 flag about the lite model reaching for safer/generic options. Milestone coverage is the concrete cost of that pattern — big stories quietly disappearing. Judge rule 14 turns the failure mode into a hard gate that triggers a regeneration retry.

---

## 2026-07-01 — Cross-Team Misattribution Fix (first output under `gemini-3.1-flash-lite`)

**Problem:** The first brew generated under the new pinned model (see entry below) had a real bug: paragraph 3 was entirely a Red Sox recap ("regroup and salvage the series... against Washington... afternoon matchup"), but contained the sentence "There is plenty of chatter around the league about the upcoming free agency period" with zero attribution. The actual LATEST_NEWS item was "NBA free agency 2026: Bobby Marks' 30-team preview" — an unrelated Celtics/NBA story blended into the Red Sox paragraph with no team/sport named, reading as if the Red Sox were affected by free agency chatter.

Separately (checking Bruins/Patriots weren't glossed over): both teams' news feeds that day were 3 generic league-wide roundups each (NHL free agency rankings, NFL offseason grades, etc.) — nothing team-specific enough to warrant coverage, so their silence was correct per the existing Coverage Allocation rule. But Celtics coverage picked the vaguest of 3 available headlines (generic free-agency preview) over a more specific, harder-to-write one that was skipped entirely: "Jaylen Brown's frustrations with Celtics are valid."

**Root cause:** the Coverage Allocation rule correctly instructs Dan to bury a MINIMAL-tier team's story inside another team's paragraph — but nothing required that buried mention to be attributed by team/sport name. The mechanism worked as designed; the safeguard was missing.

**What shipped:**
1. **New system prompt section "Cross-Team Attribution"** (`prompts/boston_dan_system.txt`, after Coverage Allocation): when a MINIMAL/SECONDARY team's story is folded into another team's paragraph, it must name the team/sport explicitly — especially for cross-sport shared vocabulary (free agency, trades, the draft). If it can't be attributed naturally in one sentence, cut it rather than leave it ambiguous.
2. **`news_digest` rule addition**: prefer a team-specific headline (named player, real development) over a generic league-wide roundup when both are available — targets the "picked the vaguer, easier-to-write story" pattern.
3. **New judge rule 13 — Cross-team misattribution** (`scripts/safety_judge.py`): MEDIUM severity if a paragraph clearly about team X contains an unattributed reference to a story that actually belongs to a different team/sport per LATEST_NEWS.

**Why this matters given the model swap:** this is the first content generated under `gemini-3.1-flash-lite`, and the failure pattern (vague blending, reaching for the safer/generic option over the more specific one) is consistent with a lighter model's weaker instruction-following. Worth watching the next several days of output for similar patterns before concluding the pin is a clean swap voice-wise.

---

## 2026-07-01 — Pin to `gemini-3.1-flash-lite`; Bounded Request Timeout

**Problem:** Three widely-spaced pipeline runs (12:18, 13:32, 14:22 UTC) all hit persistent `429 RESOURCE_EXHAUSTED` for over two hours — not the short demand spike the in-process retries and spaced safety-net cron slots are designed to absorb. A quota-error detail from one attempt named the actual model: `generativelanguage.googleapis.com/generate_content_free_tier_requests (model=gemini-3.5-flash)`. Google had promoted `gemini-3.5-flash` to the `gemini-flash-latest` alias, and its free tier was tight enough (likely a fresh-launch quota) to starve the whole day's runs. Separately, the 11:26 UTC run hit a worse failure mode: a single `generate_content()` call hung for ~21 minutes with zero response, and GitHub Actions force-cancelled the job at the 25-min timeout — worse than a clean failure, because the hard cancellation happened before `publish.py` ever ran, so there was no sentinel, no fallback, no commit, just a red X.

**What shipped:**
1. **Model pin**: `GEMINI_MODEL`/`JUDGE_MODEL` default changed from the `gemini-flash-latest` alias to `gemini-3.1-flash-lite`, pinned. Documented 500 RPD free-tier quota, comfortably above this pipeline's ~2–6 calls/day. This reverses the original 2026-04-xx decision to float on `-latest` for a higher quota — that reasoning broke the moment Google silently remapped `-latest` to a model with a worse quota than what we'd pinned against.
2. **Request timeout**: `genai.Client()` now sets `http_options=types.HttpOptions(timeout=90_000)` (90s) in both `generate_rant.py` and `safety_judge.py`. A hang now surfaces as a normal exception within 90s instead of blocking indefinitely, which the existing try/except around `call_gemini()` already handles correctly (write sentinel → `publish.py` fallback).
3. Updated `AGENTS.md` Model Strategy section, the free-tier model-availability list, env var docs, and dev-only eval tool defaults (`eval_models.py`, `model_eval.yml`) to match.

**Lesson learned:** floating on a "latest" alias trades one failure mode (a stale pinned model's quota degrading over time) for a worse one (an unannounced remap to a model with an unknown, possibly much tighter, quota — with zero warning and no way to detect it except by watching production fail). A pin is a known, stable quantity; re-evaluate only when the pinned model is actually deprecated.

---

## 2026-06-11 — Game Coverage Gap Fix: Slow-Day Detection Bug + Judge Rule 12

**Problem:** First run with the voice overhaul (June 11). Dan told a fictional 2004 ALCS story instead of covering a real Red Sox game that happened on June 10. All judges passed because no rule checked game coverage completeness.

**Root causes:**
1. `detect_slow_day()` accessed `rolling.get("redsox")` but rolling_7day structure is `{"days": [{"date": "...", "redsox": {"boxscore": {...}}}]}`. The function never found the game data and incorrectly returned `True`.
2. Same structural bug affected `compute_emotional_context()` and `compute_coverage_allocation()` — all three misread the rolling_7day nesting.
3. No judge rule required Dan to cover games that actually happened.

**What shipped:**
1. **`_extract_team_games()` helper** (`generate_rant.py`): New function that correctly navigates the rolling_7day `days → team → boxscore → games` structure. All three pre-pass functions now use it.
2. **`detect_slow_day()` fix**: Now checks specifically for yesterday's date (not just "most recent game"), uses the helper, and accepts `today_iso` parameter for testability.
3. **Judge rule 12 — Game coverage gap** (`safety_judge.py`): MEDIUM severity if rolling_7day shows a team played yesterday but morning_brew doesn't mention the game. Exception: 3+ teams on one day, covering 2 is acceptable.
4. **System prompt — "Game Coverage Is Mandatory"** (`boston_dan_system.txt`): Explicit instruction that yesterday's game results always take priority over slow-day stories, offseason speculation, or historical anecdotes. SLOW_DAY_MODE cannot override game coverage.

**Lesson learned:** Pre-pass functions must be tested against the actual data structure from `update_store.py`, not assumed. The rolling_7day nesting (`days[]` → team key → `boxscore` → `games[]`) is non-obvious and all three new functions from the voice overhaul got it wrong.

---

## 2026-06-10 — Dan Voice Overhaul: Emotional Range, Humor, Slow-Day Stories

**Problem:** Dan's output was consistently flat — uniform emotional tone regardless of outcome, zero humor, a full paragraph every day on eliminated teams with no news, and slow news days stretched thin with generic offseason filler. Reading a week of archives, wins and losses sounded the same, there were no jokes or comparisons, and the Celtics/Bruins playoff exits were being rehashed daily.

**What shipped:**

1. **Emotional Range** (system prompt): New section teaching Dan to modulate intensity based on game outcomes. Wins are euphoric, losses are agonizing, streaks build momentum, slumps escalate despair, blowouts are amplified, nail-biters are cardiac events, rival games get extra intensity.

2. **Coverage Allocation** (system prompt + pre-pass): Eliminated teams now get 1-2 sentences MAX unless there's breaking news. Active in-season teams get the bulk of morning_brew. A deterministic `compute_coverage_allocation()` pre-pass classifies each team as PRIMARY/SECONDARY/MINIMAL.

3. **Humor and Comparisons** (system prompt + data): Two humor modes — invented personal comparisons (cousin Jimmy, Sully, Uncle Carmine, Dan's pops, neighbor Rick) and real historical comparisons from HISTORICAL_FACTS. New `data/dan_stories.json` with 6 recurring characters and 10 comparison templates. Target: at least one genuinely funny line per brew.

4. **Slow Day Storytelling** (system prompt + pre-pass + data): When `detect_slow_day()` finds no games and minimal news, Dan tells a fictional personal story woven around real historical stats. New `data/story_seeds.json` with 14 historical-anchor seeds (2004 ALCS at a bar in Southie, 28-3 at Sully's basement, Game 7 at Uncle Carmine's). Stories are fictional but sports facts must be verifiable.

5. **Emotional Context Pre-Pass** (`generate_rant.py`): New `compute_emotional_context()` computes streaks, score margins, and rivalry flags from rolling_7day data. Injected as `EMOTIONAL_CONTEXT` block so Gemini gets explicit mood direction.

6. **Historical Facts Deepening** (`data/historical_facts.json`): Expanded from 3 iconic moments per team to 15-25 comprehensive entries covering 1980s through present. Added collapses, humor_angle fields, and new dynasties. Covers heartbreaks (Buckner, 18-1, 17 seconds), triumphs (Roberts' steal, 28-3, Banner 18), and memorable performances (Pedro's 17K, Bloody Sock, KG's "anything is possible").

7. **Quality Roadmap Update**: Added Tier 2 pre-passes (emotional, coverage, slow-day), Tier 3 quality checks (humor, offseason coverage), Tier 4 data files (dan_stories, story_seeds), and new Tier 6 (Voice Evolution — recurring characters building Dan's persistent world).

**Design decisions:**
- All changes are $0/month — pure prompt engineering + deterministic Python pre-passes
- Recurring fictional characters (cousin Jimmy, Sully, etc.) build Dan's world over time. Readers who come back daily will recognize them.
- Slow-day stories are a treat, not a daily feature. Only activate when `SLOW_DAY_MODE` is True.
- Stats discipline still absolute — even fictional stories must reference real verifiable data from HISTORICAL_FACTS or SEASON_MEMORY.

**Files changed:** `prompts/boston_dan_system.txt` (4 new sections), `scripts/generate_rant.py` (4 new functions + expanded build_user_message), `data/dan_stories.json` (new), `data/story_seeds.json` (new), `data/historical_facts.json` (deepened), `docs/QUALITY_ROADMAP.md` (updated)

---

## TODO — Audit All Past Season Data in `season_static.json`

**Priority: High.** The 2025 Patriots entry was wrong (recorded as "8-9, Missed playoffs" when they went 14-3 and lost Super Bowl LX). This slipped through because `season_static.json` is hand-curated and there's no automated validation against a source of truth.

**Action required:** Manually verify every entry in `season_static.json` against ESPN/Pro-Football-Reference/Basketball-Reference/Hockey-Reference/Baseball-Reference. Check wins, losses, and result strings for all teams, all years. Pay special attention to the most recent season (2025) for each team — this is the one most likely to be stale if the rollover procedure was missed or done incorrectly.

**Teams to audit:** Patriots, Celtics, Bruins, Red Sox — past 5 seasons each (years 2021–2025).

---

## 2026-06-07 — Patriots 2025 Season Data Fix + Guardrail Gap Documentation

**Commits:** `0568c46`

**What shipped:**
- `season_static.json` corrected: 2025 Patriots entry updated from "8-9, Missed playoffs" to "14-3, Lost Super Bowl LX to Seattle Seahawks 29-13 — Vrabel's breakthrough year"
- `updated` timestamp bumped to 2026-06-07

**What went wrong:** Dan wrote "after a couple of lean years where we missed the postseason entirely" about the Patriots. The safety judge let it through — Rule 8 (Fabricated historical events) cross-references Dan's claims against `season_static.json`, but `season_static.json` itself had the wrong result for 2025. Dan's (incorrect) claim matched the (also incorrect) source data. No mismatch → PASS.

**Guardrail gap:** Rule 8 is only as reliable as the source data it checks against. When `season_static.json` is stale, it can't catch factual errors — it will actively corroborate them. The rollover procedure (CLAUDE.md) requires manual updates after each season concludes; this entry was missed after the February 2026 Super Bowl.

**Mitigation:** No code change needed — the guardrail logic is correct. The fix is data hygiene: update `season_static.json` promptly after each season ends. See the TODO above for a full audit of all entries.

---

## 2026-05-13 — Season Overrides + Playoff Audit

**Commits:** `2f73401`, `517d992`

**What shipped:**
- New `data/season_overrides.json` — manually maintained git-tracked file that records playoff eliminations with explicit prose rebuttals
- Both 2026 Bruins and Celtics eliminations recorded with full series context
- `generate_rant.py` loads and injects as `SEASON_OVERRIDES` block before `SEASON_MEMORY`
- `prompts/boston_dan_system.txt` — new section with explicit correct/wrong framing examples

**Why:** Dan kept writing "McAvoy can't miss games in the thick of it" even after the Bruins were eliminated. Root cause: he was inferring playoff stakes from news story language, not from team status. The schedule-based `classify_status()` fix (see below) was too fragile — it depended on timing between pipeline steps and could fail silently. A manually-maintained file with direct prose rebuttals ("this is an off-season footnote, not a crisis") is deterministic and can't be overridden by a news story's framing. Same issue applied to the Celtics after their 3-1 collapse.

**Key design decision:** Override file uses prose notes (`season_over_note`) rather than raw JSON flags. Dan reads sentences; a data field like `"status": "eliminated"` doesn't prevent narrative drift the way "Do NOT frame Bruins stories with playoff urgency" does.

**Maintenance:** Edit `data/season_overrides.json` when a Boston team is eliminated. Clear the `eliminations` object at the start of next season. One file, one push.

**Bruins series:** Lost 4-2 to Buffalo Sabres in Round 1 (eliminated May 1). Wild Card 1 seed. Lost all three home games at TD Garden. Jeremy Swayman was a Vezina finalist but no secondary scoring support.

**Celtics series:** Lost 4-3 to Philadelphia 76ers in Round 1 (eliminated May 2). 2nd seed, 56-26. Blew a 3-1 series lead — first time in franchise history. Jayson Tatum returned from torn Achilles in March but couldn't close it in Game 7 at home.

---

## 2026-05-12 — Stat Fabrication Fix (RECENT_DAN_OUTPUT as fact source)

**Commits:** `3de753b`

**What shipped:**
- New section in `boston_dan_system.txt`: "RECENT_DAN_OUTPUT is NOT a source of stats"
- Enhanced Stats Discipline section with explicit reminder about past output
- `generate_rant.py` correction notes now extract specific numbers from judge flags and tell Dan explicitly: "do NOT use these: [list]"

**Why:** Attempt 1 failed because Dan cited "Mickey Gasper had three hits and the top of the order went zero for eight" — stats not present in ROLLING_7DAY. Attempt 2 had correction notes but Dan invented different stats for the same narrative. Root cause: Dan was reading RECENT_DAN_OUTPUT (his own past commentary) and treating it as a fact source. He wrote the Gasper stats yesterday, saw them in his archive today, and repeated them as verified. The fix draws a hard line: RECENT_DAN_OUTPUT is phrasing reference only, not fact reference. Every stat must be verified in ROLLING_7DAY or SEASON_MEMORY.

---

## 2026-05-12 — Fallback Aggression Fix + Retry Budget

**Commits:** `a33657c`, `docs sync a9d0d28`

**What shipped:**
- `publish.py`: `MAX_JUDGE_ATTEMPTS` raised from 2 → 3
- New LOW-severity publish path: if all attempts exhaust with only LOW severity, publish with `_quality_warning: true` flag instead of triggering fallback
- Only HIGH severity triggers stale fallback
- Correction notes now extract flagged numbers and explicitly block re-use
- `under-the-hood.html` synced to reflect these changes

**Why:** May 10 pipeline fell back to stale content over a single voice-repetition flag (`sitting at seventeen and twenty-three` — a phrasing repeat from the prior day). That's a LOW severity violation and shouldn't serve day-old content to readers. HIGH severity (fabricated stats, profanity, character attacks) is a content integrity issue worth falling back for. LOW severity is a voice quality issue — better to publish with a warning than not publish.

---

## 2026-05-11 — Playoff Status Fix (classify_status)

**Commits:** `d1dae84`

**What shipped:**
- `fetch_season_memory.py`: added `team_has_upcoming_games()` helper that cross-references `upcoming_schedule.json`
- `classify_status()` now verifies NHL/NBA teams actually have upcoming games before labeling them "in_playoffs"
- Fail-safe: if schedule file is missing or empty, falls back to calendar heuristic rather than incorrectly declaring elimination

**Why:** Calendar-based classifier treated all of April-June as "in_playoffs" for NHL/NBA regardless of whether a team was eliminated. Bruins were out but their status still said "in_playoffs" in SEASON_MEMORY, which Dan picked up and ran with. The fix uses the already-fetched `upcoming_schedule.json` as a secondary signal. Note: this fix was necessary but not sufficient — news-story-level playoff framing required the `season_overrides.json` approach (see above).

---

## 2026-05-08 — Evals Dashboard + Under the Hood Page

**Commits:** `de41dd6`, `ab2e707`, `6de6297`

**What shipped:**
- Evals dashboard backend: `publish.py` now writes `data/dan_archive/YYYY-MM-DD.evals.json` capturing full pipeline trace (outcome, per-attempt judge verdicts, timing, pre-pass results)
- `docs/data/evals/` published to GitHub Pages: `index.json` (5-day summary + rule rubric) and per-day evals files
- Evals dashboard frontend: "How was this generated?" surface inline with each post — outcome chip (fresh/retry/fallback), judge flags per attempt, 5-day stats strip
- `docs/under-the-hood.html`: full portfolio architecture page with 7 pipeline stages, "Simulate a Run" animation, Architecture Decision Records, Evolution Timeline, Data Schema Visualizer, and live stats strip

**Why:** No visibility into why a given day's output passed or failed made debugging slow. The evals dashboard makes pipeline health observable without digging into GitHub Actions logs. The Under the Hood page is the "click here and I'll narrate the whole system" artifact for interviews — walk through each stage, the design decisions, and how the system evolved.

---

## 2026-05-07 — Roster Discipline

**Commits:** `2c7a8db`, `619d298`, `dcebe65`, `52c6f2e`, `aef5f1d`, `15659a6`

**What shipped:**
- `fetch_roster.py`: daily active roster fetch for all 4 Boston teams (ESPN + NHL API)
- `CURRENT_ROSTER` injected into prompt; Roster Discipline persona rule added
- Judge rule 11: flags MEDIUM severity when Dan implies an unlisted player is on the team
- Rosters loaded into safety judge `source_data` for cross-checking
- Eval fixture for off-roster player scenario

**Why:** Dan was writing about released or unsigned players as if they were on the current roster — treating any name in LATEST_NEWS as a team member. The fix injects an authoritative roster and adds an explicit rule: unlisted = not on the team, do not link their news to team strategy or prospects.

---

## 2026-05-04 — Continuity Memory, Caller Flavor, Repetition Pre-pass, Draft Freshness

**Commits:** `896e9b7`, `068b5fc`, `0b67007`, `c93a8ce`, `d54f5a3`, `caller/grudge 068b5fc`

**What shipped:**
- Memory window extended 3 → 5 days; historical facts rotation rule added (don't cite same championship/moment in consecutive days)
- `callers_and_voices.json` and `grudge_book.json` — voice flavor pool and rivalry context injected daily
- Deterministic repetition pre-pass: regex-based check for exact phrase repetition before LLM judge runs (~2ms, free)
- Judge rule 10: LLM-level repetition check for subtler voice repetition
- Event freshness pre-pass: draft coverage decays from active → fresh → aging → stale; `DRAFT_PICKS` omitted once stale
- Regression fixtures for freshness and repetition scenarios

**Why:** Dan was reusing "18 banners" and other historical factoids almost every day on a 3-day memory. Extending to 5 days caught weekly crutches. Caller archetypes and grudge book gave Dan raw material for texture instead of generic takes. The pre-pass catches cheap repetition without burning LLM tokens on the judge. Draft decay prevented week-long NFL draft recaps.

---

## 2026-04-27 — Continuity Memory v1

**Commits:** `3a848e4`

**What shipped:**
- Dan reads last 3 days of his own `morning_brew` + `news_digest` before writing
- `data/dan_archive/` stores slim daily snapshots; `publish.py` writes them after each fresh publish
- Continuity rules in persona: don't re-introduce stories, evolve takes, vary signature phrases

**Why:** Dan was re-introducing the Cora firing as if it were new news three days running. No memory of what he'd already said meant the same narrative arc, same closing phrases, same historical factoids every day.

---

## 2026-04-26 — Safety Judge Retry + Pipeline Reliability

**Commits:** `5fadd49`, `1adc9b5`, `b59f8b6`, `e264078`, `e410840`

**What shipped:**
- Retry on safety judge FAIL: correction notes injected via `CORRECTION_NOTES` env var, Dan regenerates
- Sentinel fallback pattern: `generate_rant.py` writes `_generation_failed` JSON instead of exiting 1, so `publish.py` is always the fallback decision point
- `generated_at` timestamps on all published output
- Concurrency guard (`concurrency: morning-brew`) prevents duplicate runs
- Safety-net cron at 04:30 ET catches failed 03:00 ET runs
- Gemini retry budgets capped so retries can't burn the full job timeout
- Draft coverage deepened; firing tone fixed; same-day causation rule added

**Why:** Single-attempt pipeline meant one bad output = stale fallback. Multiple failure modes (Gemini 503, bad JSON, judge FAIL) were all routing to the same undifferentiated failure. Separating sentinel from real failure gave `publish.py` the information it needed to make the right call. Causation rule added after Dan wrote "the team responded to the firing with a 7-2 win" when the game happened before the firing.

---

## 2026-04-24 — Season Memory Module

**Commits:** `3db33fc`

**What shipped:**
- `fetch_season_memory.py`: daily ESPN fetch for current-season record, seed, status for all 4 teams
- `season_static.json`: hand-curated last 5 seasons per team (checked into git)
- `SEASON_MEMORY` injected into prompt; judge loads it as source_data for stat verification
- Status-conditional output shape: `regular_season` / `in_playoffs` / `offseason`

**Why:** Dan was treating every game as context-free. No awareness of standings, seeds, or whether a team was in a rebuild or a championship window. Season memory gave him historical grounding — "3rd straight first-round exit" instead of just reacting to last night's score.

---

## 2026-04-24 — Historical Facts Module

**Commits:** `170cae2`

**What shipped:**
- `historical_facts.json`: curated championships, dynasties, iconic moments, curses, rivalries for all 4 teams (checked into git)
- `HISTORICAL_FACTS` injected into prompt; judge validates historical claims against it
- Persona rule: history is color (20% of a paragraph), not primary content

**Why:** Dan was either inventing history (wrong championship years, nonexistent moments) or ignoring it entirely. Curated facts give him accurate color without hallucination. Judge cross-references so invented historical claims fail.

---

## 2026-04-24 — Draft Coverage

**Commits:** `357ec9d`, `5409c17` (fetch_draft), `eade7e2` (prompt rules)

**What shipped:**
- `fetch_draft.py`: daily ESPN draft fetch for all 4 Boston teams
- `DRAFT_PICKS` injected into prompt with round/pick/player/position/college
- Persona rules: mandatory per-pick coverage when active, grade each pick in Dan's voice
- `last_active_date` differential to detect when draft is actually live (not just when ESPN serves old picks)

**Why:** The NFL draft is the biggest off-season event and Dan was either skipping it or making up player details. Explicit pick data with names, positions, and colleges gives him accurate raw material. The `last_active_date` trick was needed because ESPN serves completed picks year-round — pick count growing is the only reliable "draft is live" signal.

---

## 2026-04-23 — Safety Judge + Retry Infrastructure

**Commits:** `d6c5d28`, `1e53eb8`, `c649a35` (model switching)

**What shipped:**
- Safety judge timeout raised 60s → 300s; timeout treated as PASS (don't block publication over API latency)
- Extended retry backoff for Gemini 503s
- Model switched to `gemini-flash-latest` alias for higher daily quota vs. pinned versions
- `force` workflow input to bypass freshness gate for manual reruns

**Why:** Judge was timing out at 60s during Gemini load spikes and blocking publication. Treating timeout as PASS was the right call — the deterministic pre-pass still catches obvious violations, and losing occasional nuanced violations is better than serving no content. `gemini-flash-latest` alias gets higher free-tier quota than pinned model versions.

---

## 2026-04-22 — Frontend Polish Sprint

**Commits:** `4783f9a`, `42690bf`, `be33e8b`, `511afdb`, `d9a3c07`, `8dc43bc`, `7774ecc`, `049cc48`, `a4f1c29`

**What shipped:**
- Schedule built from fetcher data (not Gemini) — Celtics playoff games were being dropped
- Celtics playoff schedule fetch (seasontype=3 alongside regular season)
- Fenway/Yawkey Way persona fix — Dan was conflating the stadium name with the street
- Scoreboard: Boston always on left, headline truncation fixed, proportional mobile scaling
- Widget cards full-width on mobile and tablet
- Material Symbols icons replace emoji

**Why:** Gemini was selectively omitting the Celtics from the schedule during playoffs — it didn't understand that playoff games were still "upcoming." Building schedule from the authoritative fetcher data fixed this permanently. UI fixes came from mobile testing revealing multiple layout breaks.

---

## 2026-04-21 — v4 Frontend + Garden Slate Design System

**Commits:** `d55d73b`, `5e594af`, `3d71943`

**What shipped:**
- "The Broadsheet Columnist" layout: Morning Brew as the lead story, scores and schedule as supporting rail
- Garden Slate design system: CSS tokens (`--primary`, `--surface-*`, `--font-*`), Anton headlines, Inter body, JetBrains Mono for code
- README rewrite with pipeline diagram

**Why:** Earlier frontend iterations were too generic. The broadsheet layout prioritizes the thing that makes the site unique — Dan's voice — rather than treating it as a dashboard with equal-weight widgets.

---

## 2026-04-21 — Week 3 Infrastructure

**Commits:** `d08a58d`, `1cdc7ae`, `fda3a42`, `7279354`

**What shipped:**
- `publish.py`: safety gate, fallback logic, writes to `docs/data/daily_output.json`
- `healthcheck.py`: final validation before workflow succeeds
- `morning_brew.yml`: GitHub Actions cron pipeline
- Frontend moved to `/docs` for GitHub Pages

**Why:** Without `publish.py` as the single decision point, failures at any pipeline step would produce no output. The safety gate ensures either Dan's content or a clean fallback always reaches the site.

---

## 2026-04-19 — Week 2: Persona, Generation, Safety Judge

**Commits:** `9e989bc`

**What shipped:**
- `boston_dan_system.txt`: full persona definition — voice rules, stats discipline, off-field conduct framework, safety rules
- `generate_rant.py`: assembles context, calls Gemini Flash, writes structured JSON
- `safety_judge.py`: 11-rule rubric, PASS/FAIL + severity verdict
- Eval harness (`eval_voice.py`) for manual testing with fixtures

**Why:** The core product. Everything else is infrastructure around making Dan's voice consistent, factually grounded, and safe enough to publish without human review.

---

## 2026-04-17 — Week 1: Data Foundation

**Commits:** `bfa4aa2` through `6c6dc2d`

**What shipped:**
- `fetch_nhl.py`, `fetch_mlb.py`, `fetch_nfl.py`, `fetch_nba.py` — boxscores, schedules, news from ESPN + NHL + MLB APIs
- `update_store.py` — rolling 7-day aggregator
- `fetch_schedule.py` — unified upcoming schedule
- `fetch_news.py` — unified news feed
- Playoff mode detection across all fetchers
- `CLAUDE.md` with full project context and build plan

**Why:** Dan needs a 7-day memory window, not just last night's score. Scores alone miss the stories — trades, injuries, suspensions come through news, not boxscores. All fetchers write empty-but-valid JSON on failure so downstream scripts don't crash regardless of API availability.
