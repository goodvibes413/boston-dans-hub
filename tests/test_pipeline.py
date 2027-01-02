#!/usr/bin/env python3
"""Unit tests for the deterministic parts of the daily pipeline.

Stdlib unittest only (project convention: no third-party packages beyond
google-genai, and these tests never touch the network or the API).

The _extract_team_games suite exists because all three rolling-store readers
shipped broken for a month in June 2026 — they assumed rolling[team]["games"]
when the real shape is rolling["days"][i][team]["boxscore"]. Ten lines of test
would have caught it. Now they do.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import generate_rant  # noqa: E402
import fetch_season_memory  # noqa: E402
import fetch_mlb  # noqa: E402
import fetch_nhl  # noqa: E402
import fetch_nba  # noqa: E402
import fetch_nfl  # noqa: E402
import pipeline_dates  # noqa: E402
import publish  # noqa: E402
import fetch_news  # noqa: E402
import fetch_schedule  # noqa: E402
import safety_judge  # noqa: E402
import us_holidays  # noqa: E402
import fetch_team_status  # noqa: E402


def make_rolling(date_str, team="redsox", played=True, games=None):
    """Build a rolling_7day store shaped exactly like update_store.py writes it."""
    boxscore = {"game_date": date_str, "played": played}
    if games is not None:
        boxscore["games"] = games
    return {"days": [{"date": date_str, team: {"boxscore": boxscore}}]}


class TestExtractTeamGames(unittest.TestCase):
    def test_extracts_game_from_real_structure(self):
        rolling = make_rolling("2026-06-10", games=[
            {"home_team": "Tampa Bay Rays", "away_team": "Boston Red Sox",
             "home_score": 4, "away_score": 3}])
        games = generate_rant._extract_team_games(rolling, "redsox")
        self.assertEqual(len(games), 1)
        self.assertTrue(games[0]["played"])
        self.assertEqual(games[0]["game_date"], "2026-06-10")

    def test_no_game_when_played_false(self):
        rolling = make_rolling("2026-06-10", played=False)
        self.assertEqual(generate_rant._extract_team_games(rolling, "redsox"), [])

    def test_handles_missing_and_malformed(self):
        self.assertEqual(generate_rant._extract_team_games(None, "redsox"), [])
        self.assertEqual(generate_rant._extract_team_games({}, "redsox"), [])
        self.assertEqual(generate_rant._extract_team_games({"days": "nope"}, "redsox"), [])
        self.assertEqual(generate_rant._extract_team_games({"days": [None]}, "redsox"), [])


def make_mlb_game(redsox_score, opponent_score, game_number=1, home=True,
                  opponent="Tampa Bay Rays"):
    """A game dict shaped exactly like fetch_mlb.py's parse_game writes it —
    note: no home_team/home_score keys, and no per-game 'played' key."""
    return {"game_number": game_number, "home": home, "redsox_score": redsox_score,
            "opponent": opponent, "opponent_score": opponent_score}


class TestExtractFlatFormatKeepsScores(unittest.TestCase):
    """Celtics/Bruins/Patriots boxscores are flat (no games array). The scores
    must survive extraction — they were being stripped to {played, game_date}."""

    def test_flat_boxscore_scores_survive(self):
        rolling = {"days": [{"date": "2026-06-10", "celtics": {"boxscore": {
            "game_date": "2026-06-10", "played": True, "home": True,
            "celtics_score": 120, "opponent": "New York Knicks",
            "opponent_score": 98}}}]}
        games = generate_rant._extract_team_games(rolling, "celtics")
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["celtics_score"], 120)
        self.assertEqual(games[0]["opponent_score"], 98)


class TestEmotionalContext(unittest.TestCase):
    """compute_emotional_context shipped reading home_score/home_team keys that
    no fetcher produces — every real game read as a heartbroken 0-0 loss. On
    the 2026-07-17 doubleheader sweep that told the model 'loss, L2' against
    raw data showing two wins, and it wrote 'split' (judge FAIL, stale publish).
    These tests pin the real fetcher schema."""

    def test_mlb_single_win_is_a_win(self):
        rolling = make_rolling("2026-07-10", games=[make_mlb_game(6, 2)])
        ctx = generate_rant.compute_emotional_context(rolling, None)
        self.assertEqual(ctx["redsox"]["last_result"], "win")
        self.assertEqual(ctx["redsox"]["margin"], 4)
        self.assertEqual(ctx["redsox"]["streak"], "W1")

    def test_mlb_doubleheader_sweep_not_a_split(self):
        rolling = make_rolling("2026-07-17", games=[
            make_mlb_game(10, 0, game_number=1),
            make_mlb_game(5, 3, game_number=2),
        ])
        ctx = generate_rant.compute_emotional_context(rolling, None)
        rs = ctx["redsox"]
        self.assertIn("sweep", rs["last_result"])
        self.assertNotIn("split", rs["last_result"])
        self.assertTrue(rs["doubleheader"])
        self.assertEqual(rs["streak"], "W2")
        self.assertEqual(
            [g["result"] for g in rs["doubleheader_result"]], ["W", "W"])
        # blowout margin (10-0) should drive the register, not the close nightcap
        self.assertIn("euphoric", rs["emotional_register"])

    def test_mlb_doubleheader_split_detected(self):
        rolling = make_rolling("2026-07-17", games=[
            make_mlb_game(2, 1, game_number=1),
            make_mlb_game(3, 7, game_number=2),
        ])
        ctx = generate_rant.compute_emotional_context(rolling, None)
        self.assertIn("split", ctx["redsox"]["last_result"])

    def test_celtics_flat_format_blowout_win(self):
        rolling = {"days": [{"date": "2026-06-10", "celtics": {"boxscore": {
            "game_date": "2026-06-10", "played": True, "home": True,
            "celtics_score": 120, "opponent": "New York Knicks",
            "opponent_score": 98}}}]}
        ctx = generate_rant.compute_emotional_context(rolling, None)
        self.assertEqual(ctx["celtics"]["last_result"], "win")
        self.assertIn("euphoric", ctx["celtics"]["emotional_register"])

    def test_fixture_format_still_supported(self):
        rolling = make_rolling("2026-06-10", games=[
            {"home_team": "Tampa Bay Rays", "away_team": "Boston Red Sox",
             "home_score": 4, "away_score": 3}])
        ctx = generate_rant.compute_emotional_context(rolling, None)
        self.assertEqual(ctx["redsox"]["last_result"], "loss")
        self.assertEqual(ctx["redsox"]["margin"], 1)

    def test_score_free_entry_skipped_not_zero_zero(self):
        rolling = make_rolling("2026-06-10", played=True)  # no games, no scores
        ctx = generate_rant.compute_emotional_context(rolling, None)
        self.assertNotIn("redsox", ctx)


def make_espn_game(team_key, our_score, their_score, opponent="Las Vegas Raiders"):
    """A flat boxscore as fetch_nfl/fetch_nba wrote it before 2026-09-10:
    ESPN reports competitor scores as STRINGS, so that is what landed in the
    rolling store."""
    return {"days": [{"date": "2026-09-09", team_key: {"boxscore": {
        "game_date": "2026-09-09", "played": True, "home": True,
        f"{team_key}_score": our_score, "opponent": opponent,
        "opponent_score": their_score}}}]}


class TestStringScoresFromESPN(unittest.TestCase):
    """ESPN's scoreboard reports scores as strings; the NHL/MLB fetchers store
    ints. _game_outcome had only ever been fed MLB games, so the mismatch stayed
    latent from August until the Patriots opener on 2026-09-09 put a string
    score in the rolling store — `abs(our - their)` raised TypeError and the
    whole 2026-09-10 run died before generation (issue #43).

    Both halves are pinned here: the crash, and the string comparison that would
    have called a 10-9 loss a win even if the arithmetic had held."""

    def test_string_scores_do_not_crash(self):
        ctx = generate_rant.compute_emotional_context(
            make_espn_game("patriots", "20", "23"), None)
        self.assertEqual(ctx["patriots"]["last_result"], "loss")
        self.assertEqual(ctx["patriots"]["margin"], 3)

    def test_string_scores_compare_numerically_not_lexicographically(self):
        # "9" > "10" is True as strings — a one-run loss must still be a loss.
        ctx = generate_rant.compute_emotional_context(
            make_espn_game("celtics", "9", "10"), None)
        self.assertEqual(ctx["celtics"]["last_result"], "loss")
        self.assertEqual(ctx["celtics"]["margin"], 1)

    def test_fixture_schema_string_scores_also_coerced(self):
        rolling = make_rolling("2026-06-10", games=[
            {"home_team": "Tampa Bay Rays", "away_team": "Boston Red Sox",
             "home_score": "4", "away_score": "3"}])
        ctx = generate_rant.compute_emotional_context(rolling, None)
        self.assertEqual(ctx["redsox"]["last_result"], "loss")
        self.assertEqual(ctx["redsox"]["margin"], 1)

    def test_unreadable_score_falls_back_to_zero(self):
        self.assertEqual(generate_rant._score_int(None), 0)
        self.assertEqual(generate_rant._score_int(""), 0)
        self.assertEqual(generate_rant._score_int("--"), 0)
        self.assertEqual(generate_rant._score_int("20"), 20)
        self.assertEqual(generate_rant._score_int(20), 20)


class TestFetchersStoreIntScores(unittest.TestCase):
    """The real fix is at the source: all four boxscore files must agree that a
    score is an int, so no downstream reader has to guess."""

    def test_nfl_scoreboard_strings_become_ints(self):
        self.assertEqual(fetch_nfl.safe_int("23"), 23)
        self.assertEqual(fetch_nfl.safe_int(23), 23)
        self.assertEqual(fetch_nfl.safe_int(None), 0)

    def test_nba_scoreboard_strings_become_ints(self):
        self.assertEqual(fetch_nba.safe_int("120"), 120)
        self.assertEqual(fetch_nba.safe_int(120), 120)
        self.assertEqual(fetch_nba.safe_int(None), 0)


class TestNormalizeBoxScoresDoubleheader(unittest.TestCase):
    def test_both_games_survive_normalization(self):
        data = {"box_scores": {"redsox": {
            "game_date": "2026-07-17", "played": True, "season_type": "regular",
            "doubleheader": True,
            "games": [make_mlb_game(10, 0, game_number=1),
                      make_mlb_game(5, 3, game_number=2)],
        }}}
        out = generate_rant.normalize_box_scores(data)
        rs = out["box_scores"]["redsox"]
        self.assertTrue(rs["doubleheader"])
        self.assertEqual(len(rs["games"]), 2)
        self.assertEqual(rs["games"][1]["home_score"], 5)
        # top-level fields still present for old consumers
        self.assertEqual(rs["home_score"], 10)

    def test_single_game_keeps_flat_schema(self):
        data = {"box_scores": {"redsox": {
            "game_date": "2026-07-10", "played": True, "season_type": "regular",
            "games": [make_mlb_game(6, 2)],
        }}}
        out = generate_rant.normalize_box_scores(data)
        rs = out["box_scores"]["redsox"]
        self.assertNotIn("games", rs)
        self.assertEqual(rs["home_score"], 6)


class TestBuildBoxScoresFromFetchers(unittest.TestCase):
    """The fetcher owns box_scores, the way it already owned schedule.

    Two bugs live here. The doubleheader one: Gemini emits ONE flat game while
    the fetcher holds both, and the old repair pass skipped any team that
    already had scores, so game 2 was discarded (2026-07-22 Orioles twin bill
    published as a lone 1-5 loss). The wrong-game one: on 2026-09-07 a forced
    re-run published that afternoon's game as the previous day's recap, and the
    same gate meant the fetcher's real result was never even compared."""

    def setUp(self):
        import json as _json
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        (root / "data").mkdir()
        # Fetcher saw a doubleheader: Sox lost 1-5, then won 4-2.
        (root / "data" / "redsox_boxscore.json").write_text(_json.dumps({
            "game_date": "2026-07-22", "played": True, "season_type": "regular",
            "doubleheader": True,
            "games": [make_mlb_game(1, 5, game_number=1, opponent="Baltimore Orioles"),
                      make_mlb_game(4, 2, game_number=2, opponent="Baltimore Orioles")],
        }))
        self._orig_repo = generate_rant.REPO
        generate_rant.REPO = root
        self.addCleanup(lambda: setattr(generate_rant, "REPO", self._orig_repo))

    def test_second_game_recovered_when_model_flattened_it(self):
        # What Gemini emitted: a single flat game, scores populated.
        data = {"box_scores": {"redsox": {
            "sport": "MLB", "home_team": "Boston Red Sox",
            "away_team": "Baltimore Orioles", "home_score": 1, "away_score": 5,
            "game_date": "2026-07-22", "played": True, "season_type": "regular",
        }}}
        out = {"box_scores": generate_rant.build_box_scores_from_fetchers(data["box_scores"])}
        rs = out["box_scores"]["redsox"]
        self.assertTrue(rs.get("doubleheader"))
        self.assertEqual(len(rs.get("games", [])), 2)
        self.assertEqual([g["game_number"] for g in rs["games"]], [1, 2])
        # game 2 (the win) is the one that used to vanish
        self.assertEqual(rs["games"][1]["home_score"], 4)
        self.assertEqual(rs["games"][1]["away_score"], 2)

    def test_fetcher_agrees_with_model_so_output_is_unchanged(self):
        import json as _json
        (Path(self._tmp.name) / "data" / "redsox_boxscore.json").write_text(_json.dumps({
            "game_date": "2026-07-10", "played": True, "season_type": "regular",
            "games": [make_mlb_game(6, 2)],
        }))
        original = {"sport": "MLB", "home_team": "Boston Red Sox",
                    "away_team": "Tampa Bay Rays", "home_score": 6, "away_score": 2,
                    "game_date": "2026-07-10", "played": True, "season_type": "regular"}
        out = generate_rant.build_box_scores_from_fetchers({"redsox": dict(original)})
        self.assertEqual(out["redsox"], original)


class TestDetectSlowDay(unittest.TestCase):
    def test_not_slow_when_team_played_yesterday(self):
        rolling = make_rolling("2026-06-10", games=[{"home_score": 4, "away_score": 3}])
        self.assertFalse(generate_rant.detect_slow_day(rolling, [], [], today_iso="2026-06-11"))

    def test_slow_when_no_games_and_no_news(self):
        rolling = make_rolling("2026-06-10", played=False)
        self.assertTrue(generate_rant.detect_slow_day(rolling, [], [], today_iso="2026-06-11"))

    def test_game_two_days_ago_does_not_block_slow_day(self):
        rolling = make_rolling("2026-06-10", games=[{"home_score": 1, "away_score": 0}])
        self.assertTrue(generate_rant.detect_slow_day(rolling, [], [], today_iso="2026-06-12"))

    def test_news_blocks_slow_day(self):
        rolling = make_rolling("2026-06-10", played=False)
        news = [{"headline": "a"}, {"headline": "b"}]
        self.assertFalse(generate_rant.detect_slow_day(rolling, news, [], today_iso="2026-06-11"))


class TestDraftFreshness(unittest.TestCase):
    def test_windows(self):
        from datetime import date
        today = date(2026, 7, 13)
        cases = [
            ("2026-07-13", "active"), ("2026-07-12", "fresh"),
            ("2026-07-08", "aging"), ("2026-07-01", "stale"),
        ]
        for last_active, expected in cases:
            freshness, _ = generate_rant.compute_draft_freshness(last_active, today)
            self.assertEqual(freshness, expected, f"last_active={last_active}")

    def test_no_draft(self):
        from datetime import date
        self.assertEqual(
            generate_rant.compute_draft_freshness(None, date(2026, 7, 13)), (None, None))


class TestOverridesExpiry(unittest.TestCase):
    def _overrides(self, expires):
        entry = {"sport": "NHL", "eliminated_from": "2026 NHL Playoffs",
                 "eliminated_date": "2026-05-01", "eliminated_by": "Buffalo Sabres",
                 "series_result": "Lost 4-2", "season_over_note": "Season over."}
        if expires:
            entry["expires"] = expires
        return {"eliminations": {"bruins": entry}}

    def test_active_entry_renders(self):
        block = generate_rant._build_overrides_block(
            self._overrides("2026-09-15"), today_iso="2026-07-07")
        self.assertIn("BRUINS", block)

    def test_expired_entry_skipped(self):
        block = generate_rant._build_overrides_block(
            self._overrides("2026-09-15"), today_iso="2026-10-01")
        self.assertEqual(block, "")

    def test_no_expiry_still_renders(self):
        block = generate_rant._build_overrides_block(
            self._overrides(None), today_iso="2026-10-01")
        self.assertIn("BRUINS", block)


class TestPunchUpMerge(unittest.TestCase):
    """punch_up_draft must only ever take voice fields from the punched output."""

    DRAFT = {
        "headline": "Original headline here",
        "morning_brew": ["p1 original", "p2 original"],
        "trend_watch": [{"category": "Heater", "player": "Jarren Duran",
                         "trend": "3 hits", "dans_take": "dry take"}],
        "news_digest": [{"headline": "Real headline", "url": "https://espn.com/x",
                         "dans_take": "dry take"}],
        "box_scores": {"redsox": {"home_score": 4, "away_score": 3, "played": True}},
        "schedule": [{"date": "2026-07-08", "matchup": "Sox at Cubs"}],
    }

    def _merge_with(self, punched):
        import json as _json
        original = generate_rant.call_gemini
        generate_rant.call_gemini = lambda *a, **k: _json.dumps(punched)
        try:
            return generate_rant.punch_up_draft(dict(self.DRAFT), "sys", "model")
        finally:
            generate_rant.call_gemini = original

    def test_voice_fields_merge_and_facts_locked(self):
        punched = dict(self.DRAFT)
        punched = {
            "headline": "PUNCHED headline",
            "morning_brew": ["p1 funny", "p2 funny"],
            "trend_watch": [{"category": "HACKED", "player": "Nobody",
                             "trend": "fake", "dans_take": "funny take"}],
            "news_digest": [{"headline": "FAKE", "url": "javascript:alert(1)",
                             "dans_take": "funny take"}],
            "box_scores": {"redsox": {"home_score": 99, "away_score": 0, "played": True}},
            "schedule": [],
        }
        merged = self._merge_with(punched)
        self.assertEqual(merged["headline"], "PUNCHED headline")
        self.assertEqual(merged["morning_brew"], ["p1 funny", "p2 funny"])
        # dans_take taken, identity fields kept from the original
        self.assertEqual(merged["trend_watch"][0]["dans_take"], "funny take")
        self.assertEqual(merged["trend_watch"][0]["player"], "Jarren Duran")
        self.assertEqual(merged["news_digest"][0]["url"], "https://espn.com/x")
        # facts structurally untouchable
        self.assertEqual(merged["box_scores"], self.DRAFT["box_scores"])
        self.assertEqual(merged["schedule"], self.DRAFT["schedule"])

    def test_paragraph_count_mismatch_keeps_original_brew(self):
        punched = {"headline": "x", "morning_brew": ["only one paragraph"]}
        merged = self._merge_with(punched)
        self.assertEqual(merged["morning_brew"], self.DRAFT["morning_brew"])


class TestWatchdog(unittest.TestCase):
    """The watchdog is the only health signal that survives the pipeline never
    running — a job GitHub leaves unassigned executes no steps, so no in-job
    alerting can fire. These pin the states it must call unhealthy."""

    def setUp(self):
        import watchdog
        self.watchdog = watchdog
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "daily_output.json"
        self.now = datetime(2026, 8, 6, 19, 0, tzinfo=timezone.utc)

    def _write(self, **overrides):
        import json as _json
        payload = {
            "morning_brew": ["p"], "trend_watch": [], "news_digest": [],
            "box_scores": {}, "schedule": [],
            "generated_at": "2026-08-06T10:45:30+00:00",
        }
        payload.update(overrides)
        self.path.write_text(_json.dumps(payload))

    def _check(self):
        # site_url="" keeps the live fetch out of unit tests
        return self.watchdog.check(self.path, "", self.now)

    def test_healthy_today(self):
        self._write()
        problems, _ = self._check()
        self.assertEqual(problems, [])

    def test_missing_file_is_unhealthy(self):
        problems, _ = self._check()
        self.assertEqual(len(problems), 1)
        self.assertIn("does not exist", problems[0])

    def test_yesterdays_content_is_unhealthy(self):
        """The blind spot that motivated this: pipeline never ran, no failure
        issue exists, and the newest content is from a previous day."""
        self._write(generated_at="2026-08-05T10:45:30+00:00")
        problems, _ = self._check()
        self.assertTrue(any("No publish for today" in p for p in problems))

    def test_stale_republish_is_unhealthy(self):
        self._write(_stale=True, _stale_reason="judge FAILed after 3 attempts")
        problems, _ = self._check()
        self.assertTrue(any("stale republish" in p for p in problems))

    def test_fallback_is_unhealthy(self):
        self._write(_fallback=True)
        problems, _ = self._check()
        self.assertTrue(any("SAFE_FALLBACK" in p for p in problems))

    def test_missing_keys_flagged(self):
        import json as _json
        self.path.write_text(_json.dumps({"generated_at": "2026-08-06T10:45:30+00:00"}))
        problems, _ = self._check()
        self.assertTrue(any("Missing required keys" in p for p in problems))

    def test_malformed_json_is_unhealthy(self):
        self.path.write_text("{not json")
        problems, _ = self._check()
        self.assertTrue(any("not valid JSON" in p for p in problems))

    def test_regenerated_is_healthy_but_noted(self):
        self._write(_regenerated=True)
        problems, notes = self._check()
        self.assertEqual(problems, [])
        self.assertTrue(any("regeneration" in n for n in notes))

    def test_past_midnight_grace_accepts_yesterday(self):
        """Before 03:00 ET (here 02:30 EDT) last night's games may not all be
        final, so yesterday's post is still the right one to serve. Also what a
        watchdog run delayed past midnight ET sees. (06:00 until 2026-12-09.)"""
        self._write(generated_at="2026-08-06T10:45:30+00:00")
        early = datetime(2026, 8, 7, 6, 30, tzinfo=timezone.utc)
        problems, _ = self.watchdog.check(self.path, "", early)
        self.assertEqual(problems, [])
        after = datetime(2026, 8, 7, 7, 30, tzinfo=timezone.utc)  # 03:30 EDT
        problems, _ = self.watchdog.check(self.path, "", after)
        self.assertTrue(self.watchdog.is_missed(problems))

    def test_utc_evening_is_still_the_same_boston_day(self):
        """9 PM ET is already tomorrow in UTC; today's post is still current."""
        self._write(generated_at="2026-08-06T10:45:30+00:00")
        evening = datetime(2026, 8, 7, 1, 0, tzinfo=timezone.utc)  # 21:00 EDT Aug 6
        problems, _ = self.watchdog.check(self.path, "", evening)
        self.assertEqual(problems, [])

    def test_dec4_thursdays_post_on_friday_is_a_missed_day(self):
        """2026-12-04: no brew run fired; the site still had Thursday's post."""
        self._write(date="2026-12-03", generated_at="2026-12-03T10:10:00+00:00")
        problems, _ = self.watchdog.check(
            self.path, "", datetime(2026, 12, 4, 15, 3, tzinfo=timezone.utc))
        self.assertTrue(self.watchdog.is_missed(problems))
        self.assertIn("2026-12-04 in Boston", problems[0])
        self.assertIn("**2026-12-03**", problems[0])

    def test_the_date_stamp_wins_over_the_utc_day_of_generated_at(self):
        """A Thursday post finished at 9 PM ET is stamped Friday in UTC. Judged by
        generated_at's UTC day, Friday looked published and nothing ran."""
        self._write(date="2026-12-03", generated_at="2026-12-04T02:00:00+00:00")
        problems, _ = self.watchdog.check(
            self.path, "", datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc))
        self.assertTrue(self.watchdog.is_missed(problems))

    def test_without_a_date_generated_at_is_read_in_boston_time(self):
        self._write(generated_at="2026-12-04T02:00:00+00:00")  # 9 PM ET Dec 3
        self.assertEqual(self.watchdog.post_day({"generated_at": "2026-12-04T02:00:00+00:00"}),
                         date(2026, 12, 3))
        problems, _ = self.watchdog.check(
            self.path, "", datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc))
        self.assertTrue(self.watchdog.is_missed(problems))

    def test_stale_is_unhealthy_but_not_missed(self):
        self._write(date="2026-08-06", _stale=True)
        problems, _ = self._check()
        self.assertTrue(problems)
        self.assertFalse(self.watchdog.is_missed(problems))

    def test_main_tells_the_workflow_it_missed(self):
        import tempfile, unittest.mock as mock
        self._write(date="2026-12-03", generated_at="2026-12-03T10:10:00+00:00")
        out = Path(self._tmp.name) / "gh_output"
        fixed = datetime(2026, 12, 4, 15, 3, tzinfo=timezone.utc)

        class _Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed

        env = {"OUTPUT_PATH": str(self.path), "SITE_URL": "", "GITHUB_OUTPUT": str(out)}
        with mock.patch.dict(os.environ, env), mock.patch.object(self.watchdog, "datetime", _Clock):
            self.assertEqual(self.watchdog.main(), 1)
        text = out.read_text()
        for line in ("status=unhealthy", "missed=true", "today_et=2026-12-04", "post_day=2026-12-03"):
            self.assertIn(line + "\n", text)

    def test_after_grace_hour_rejects_yesterday(self):
        self._write(generated_at="2026-08-06T10:45:30+00:00")
        later = datetime(2026, 8, 7, 19, 0, tzinfo=timezone.utc)
        problems, _ = self.watchdog.check(self.path, "", later)
        self.assertTrue(any("No publish for today" in p for p in problems))


class TestRuleTitlesSync(unittest.TestCase):
    def test_publish_imports_judge_rule_titles(self):
        import safety_judge
        import publish
        self.assertIs(publish.RULE_TITLES, safety_judge.RULE_TITLES)
        self.assertGreaterEqual(max(safety_judge.RULE_TITLES), 14)


# Workflow job timeout from .github/workflows/morning_brew.yml (timeout-minutes: 25).
# Mirrored here rather than parsed so a drop in the workflow file is a visible,
# reviewed edit in both places.
JOB_TIMEOUT_S = 25 * 60
# Wall-clock the job needs outside the model calls: 9 fetchers, update_store,
# publish, healthcheck, and the git pull/push retry loop. Observed floor is
# ~140s for a whole run; 300s is that with room to spare.
NON_MODEL_ALLOWANCE_S = 300


class TestRetryBudget(unittest.TestCase):
    """
    The 2026-07-01 incident was not a slow model — it was the job being
    force-cancelled at the 25-min timeout *before* publish.py could write a
    sentinel and pick a fallback, so the day produced no commit at all.

    That makes "worst-case retry time fits inside the job timeout, with room
    for the sentinel path to still run" a real invariant, not a style
    preference. These tests fail if someone lengthens the retry ladder, raises
    MAX_RETRIES, or bumps the per-request timeout without redoing the math.
    """

    def test_worst_case_generate_run_fits_job_timeout(self):
        import safety_judge

        # generate_rant chains up to MAX_CALLS_PER_RUN calls (grounded →
        # ungrounded fallback → punch-up), then publish.py runs the judge once.
        # The multi-regeneration path cannot coexist with a full-timeout
        # outage: a judge whose API call fails exits UNAVAILABLE and publish.py
        # stops the loop there, so the regen loop only runs while the API is
        # healthy. A grounded 429 now fails on its first attempt, so this bound
        # (every call at the full ladder) only got looser.
        generate = generate_rant.MAX_CALLS_PER_RUN * generate_rant.worst_case_call_seconds()
        judge = safety_judge.worst_case_call_seconds()
        total = generate + judge + NON_MODEL_ALLOWANCE_S

        self.assertLess(
            total, JOB_TIMEOUT_S,
            f"worst-case pipeline {total}s exceeds the {JOB_TIMEOUT_S}s job timeout "
            f"(generate={generate}s, judge={judge}s, overhead={NON_MODEL_ALLOWANCE_S}s). "
            "Lower MAX_RETRIES/BACKOFF_DELAYS or raise timeout-minutes in morning_brew.yml.",
        )

    def test_backoff_ladder_covers_every_retry(self):
        # call_with_retry indexes backoff_delays[attempt] for attempt in
        # range(max_retries), so a ladder shorter than MAX_RETRIES would
        # IndexError on the last retry — in production, mid-outage.
        self.assertGreaterEqual(len(generate_rant.BACKOFF_DELAYS), generate_rant.MAX_RETRIES)

    def test_judge_shares_the_budget_constants(self):
        # Two copies of the ladder is how they drift. safety_judge imports
        # them; this asserts nobody re-hardcoded a local copy.
        import safety_judge

        self.assertIs(safety_judge.BACKOFF_DELAYS, generate_rant.BACKOFF_DELAYS)
        self.assertEqual(safety_judge.MAX_RETRIES, generate_rant.MAX_RETRIES)


class TestThinkingConfig(unittest.TestCase):
    """
    thinking_level is a Gemini 3.x-only parameter, and eval_models.py drives
    this same code path with Gemma and older Gemini ids. Sending the kwarg to a
    model that rejects it turns an eval run into an API error.
    """

    def test_applied_to_gemini_3x(self):
        self.assertEqual(
            generate_rant.thinking_level_for("gemini-3.1-flash-lite"),
            generate_rant.DEFAULT_THINKING_LEVEL,
        )

    def test_explicit_level_wins(self):
        self.assertEqual(
            generate_rant.thinking_level_for("gemini-3.8-flash", "low"), "low")

    def test_omitted_for_models_that_reject_it(self):
        for model in ("gemma-3-27b-it", "gemini-2.5-flash", "gemini-2.5-pro"):
            with self.subTest(model=model):
                self.assertIsNone(generate_rant.thinking_level_for(model))
                self.assertEqual(generate_rant.thinking_kwargs(model), {})

    def test_kwargs_nest_under_thinking_config(self):
        # Regression guard: GenerateContentConfig has no top-level
        # thinking_level field — it lives on a ThinkingConfig object. Passing it
        # flat raises a pydantic validation error on every Gemini 3.x call, so
        # this asserts the shape the SDK actually accepts.
        try:
            from google.genai import types
        except ImportError:
            self.skipTest("google-genai not installed")
        kwargs = generate_rant.thinking_kwargs("gemini-3.1-flash-lite")
        self.assertIn("thinking_config", kwargs)
        # The SDK coerces the string to a ThinkingLevel enum, so compare on
        # value and case-insensitively rather than to the raw literal.
        self.assertEqual(
            str(kwargs["thinking_config"].thinking_level.value).lower(),
            generate_rant.DEFAULT_THINKING_LEVEL.lower())
        # Must construct cleanly, or production dies on the first call.
        cfg = types.GenerateContentConfig(temperature=0.9, **kwargs)
        self.assertIsNotNone(cfg.thinking_config)



def race_raw(**overrides):
    """A live wild-card contender's StatsAPI fields, mid-September."""
    raw = {
        "wins": 76, "losses": 65, "games_played": 141,
        "division_rank": 3, "division_games_back": 8.0,
        "wild_card_rank": 2, "wild_card_games_back": 5.5,
        "magic_number": None,
        "elimination_number": "16", "wild_card_elimination_number": "16",
        "clinched": False, "closest_chaser": "Cleveland Guardians",
    }
    raw.update(overrides)
    return raw


class TestParseGamesBehind(unittest.TestCase):
    """StatsAPI sends these as strings with sentinels. Letting "-" through as a
    number is how a non-stat ends up in the prompt as something Dan cites."""

    def test_sentinels_are_not_numbers(self):
        for sentinel in ("-", "E", "--", "", None):
            self.assertIsNone(fetch_season_memory._parse_gb(sentinel))
            self.assertIsNone(fetch_season_memory._parse_count(sentinel))

    def test_leading_plus_is_a_cushion_not_a_parse_error(self):
        self.assertEqual(fetch_season_memory._parse_gb("+2.5"), 2.5)

    def test_plain_and_numeric_values(self):
        self.assertEqual(fetch_season_memory._parse_gb("4.5"), 4.5)
        self.assertEqual(fetch_season_memory._parse_gb(3), 3.0)
        self.assertEqual(fetch_season_memory._parse_count("16"), 16)

    def test_garbage_is_dropped_rather_than_raised(self):
        self.assertIsNone(fetch_season_memory._parse_gb("n/a"))
        self.assertIsNone(fetch_season_memory._parse_count("n/a"))

    def test_unparseable_games_played_does_not_raise(self):
        """Every other field is parsed defensively; games_played feeds the
        window arithmetic, so a bad value must degrade, not crash the fetch."""
        block = fetch_season_memory.build_playoff_race(
            "baseball", "regular_season",
            race_raw(games_played="n/a"), 76, 65)
        self.assertEqual(block["games_remaining"], 162 - 141)

    def test_no_usable_game_count_returns_none(self):
        block = fetch_season_memory.build_playoff_race(
            "baseball", "regular_season",
            race_raw(games_played=None), None, None)
        self.assertIsNone(block)


class TestPlayoffRaceWindow(unittest.TestCase):
    """The window gate is the whole feature: Dan talks about the race in
    September precisely because there is no block to talk about in April."""

    def build(self, **overrides):
        return fetch_season_memory.build_playoff_race(
            "baseball", "regular_season", race_raw(**overrides), 76, 65)

    def test_april_gets_no_block(self):
        # 40 games played, 122 left — far outside the 40-game window.
        block = fetch_season_memory.build_playoff_race(
            "baseball", "regular_season",
            race_raw(games_played=40, wins=22, losses=18), 22, 18)
        self.assertIsNone(block)

    def test_stretch_run_gets_a_block(self):
        block = self.build(games_played=124)  # 38 remaining
        self.assertIsNotNone(block)
        self.assertEqual(block["games_remaining"], 38)
        self.assertEqual(block["phase"], "stretch_run")

    def test_window_boundary_is_inclusive(self):
        self.assertIsNotNone(self.build(games_played=122))  # exactly 40 left
        self.assertIsNone(self.build(games_played=121))     # 41 left

    def test_offseason_and_playoffs_get_no_block(self):
        for status in ("offseason", "in_playoffs"):
            self.assertIsNone(fetch_season_memory.build_playoff_race(
                "baseball", status, race_raw(), 76, 65))

    def test_no_standings_data_means_no_block(self):
        self.assertIsNone(fetch_season_memory.build_playoff_race(
            "baseball", "regular_season", {}, 76, 65))

    def test_games_played_falls_back_to_win_loss(self):
        block = fetch_season_memory.build_playoff_race(
            "baseball", "regular_season",
            race_raw(games_played=None), 76, 65)
        self.assertEqual(block["games_remaining"], 162 - 141)

    def test_eliminated_defers_to_season_overrides(self):
        block = self.build(elimination_number="E",
                           wild_card_elimination_number="E")
        self.assertIsNone(block)

    def test_still_alive_in_division_is_not_eliminated(self):
        block = self.build(elimination_number="12",
                           wild_card_elimination_number="E")
        self.assertIsNotNone(block)


class TestPlayoffRaceTiers(unittest.TestCase):
    def build(self, **overrides):
        return fetch_season_memory.build_playoff_race(
            "baseball", "regular_season", race_raw(**overrides), 76, 65)

    def test_clinched(self):
        self.assertEqual(self.build(clinched=True)["race_status"], "clinched")

    def test_clinch_watch_on_small_magic_number(self):
        self.assertEqual(self.build(magic_number=6)["race_status"], "clinch_watch")

    def test_in_position_holding_a_wild_card_spot(self):
        self.assertEqual(self.build()["race_status"], "in_position")

    def test_in_position_leading_the_division(self):
        self.assertEqual(
            self.build(division_rank=1, wild_card_rank=None)["race_status"],
            "in_position")

    def test_chasing_when_within_reach(self):
        block = self.build(wild_card_rank=5, wild_card_games_back=4.0,
                           division_rank=4)
        self.assertEqual(block["race_status"], "chasing")

    def test_playing_out_the_string_when_buried(self):
        block = self.build(games_played=150, wild_card_rank=8,
                           wild_card_games_back=11.0, division_rank=5)
        self.assertEqual(block["race_status"], "playing_out_the_string")

    def test_more_games_back_than_games_left_is_not_chasing(self):
        block = self.build(games_played=155, wild_card_rank=7,
                           wild_card_games_back=9.0, division_rank=5)
        self.assertEqual(block["race_status"], "playing_out_the_string")


class TestPlayoffRaceFields(unittest.TestCase):
    def build(self, **overrides):
        return fetch_season_memory.build_playoff_race(
            "baseball", "regular_season", race_raw(**overrides), 76, 65)

    def test_cushion_and_deficit_are_named_differently(self):
        """Dan reads the field name to know which way the number points, so a
        cushion must never be published under the deficit's name."""
        holding = self.build()
        self.assertEqual(holding["wild_card_games_up"], 5.5)
        self.assertNotIn("wild_card_games_back", holding)

        chasing = self.build(wild_card_rank=5, wild_card_games_back=4.0,
                             division_rank=4)
        self.assertEqual(chasing["wild_card_games_back"], 4.0)
        self.assertNotIn("wild_card_games_up", chasing)

    def test_absent_fields_are_omitted_not_nulled(self):
        block = self.build(magic_number=None, division_games_back=None,
                           wild_card_games_back=None)
        self.assertNotIn("magic_number", block)
        self.assertNotIn("division_games_back", block)
        self.assertNotIn("wild_card_games_up", block)

    def test_chaser_only_when_we_hold_a_spot(self):
        self.assertEqual(self.build()["closest_chaser"], "Cleveland Guardians")
        chasing = self.build(wild_card_rank=5, wild_card_games_back=4.0,
                             division_rank=4)
        self.assertNotIn("closest_chaser", chasing)

    def test_no_sentinel_strings_reach_the_block(self):
        block = self.build(division_games_back="-", wild_card_games_back="-",
                           magic_number="-")
        for value in block.values():
            self.assertNotIn(value, ("-", "E", "--"))


class TestStretchRunWindowCoversAllSports(unittest.TestCase):
    """The other three sports share the gate and block shape; each needs only
    a standings fetcher to light up."""

    def test_every_sport_has_a_window_and_a_season_length(self):
        for sport in fetch_season_memory.SEASON_LENGTH:
            self.assertIn(sport, fetch_season_memory.STRETCH_RUN_WINDOW)

    def test_window_is_a_fraction_of_the_season(self):
        for sport, total in fetch_season_memory.SEASON_LENGTH.items():
            window = fetch_season_memory.STRETCH_RUN_WINDOW[sport]
            self.assertLess(window, total / 2,
                            f"{sport} window is more than half the season")


class TestPlayerDisplayName(unittest.TestCase):
    """Both leagues hand us an abbreviated display name alongside the real one.
    Picking the abbreviated one is how "Payton Tolle" reached the site as
    "Tolle" in September 2026: the model can't restore a first name it was
    never given, so the trend cards and the body both lost them."""

    def test_mlb_full_name_wins_over_boxscore_name(self):
        person = {"fullName": "Payton Tolle", "boxscoreName": "Tolle"}
        self.assertEqual(fetch_mlb.player_display_name(person), "Payton Tolle")

    def test_mlb_first_and_last_used_when_full_name_absent(self):
        person = {"firstName": "Aroldis", "lastName": "Chapman",
                  "boxscoreName": "Chapman, A"}
        self.assertEqual(fetch_mlb.player_display_name(person), "Aroldis Chapman")

    def test_mlb_boxscore_name_is_the_last_resort_not_the_default(self):
        self.assertEqual(fetch_mlb.player_display_name({"boxscoreName": "Tolle"}),
                         "Tolle")

    def test_mlb_empty_person_is_unknown(self):
        self.assertEqual(fetch_mlb.player_display_name({}), "Unknown")
        self.assertEqual(fetch_mlb.player_display_name(None), "Unknown")

    def test_nhl_first_and_last_beat_abbreviated_name(self):
        player = {"firstName": {"default": "David"},
                  "lastName": {"default": "Pastrnak"},
                  "name": {"default": "D. Pastrnak"}}
        self.assertEqual(fetch_nhl.player_display_name(player), "David Pastrnak")

    def test_nhl_falls_back_to_name_default(self):
        self.assertEqual(
            fetch_nhl.player_display_name({"name": {"default": "D. Pastrnak"}}),
            "D. Pastrnak")

    def test_nhl_partial_name_does_not_produce_a_dangling_space(self):
        self.assertEqual(
            fetch_nhl.player_display_name({"lastName": {"default": "Swayman"}}),
            "Swayman")

    def test_nhl_empty_player_is_unknown(self):
        self.assertEqual(fetch_nhl.player_display_name({}), "Unknown")
        self.assertEqual(fetch_nhl.player_display_name(None), "Unknown")


class TestPipelineDates(unittest.TestCase):
    """Every stage used to re-derive "today" from the wall clock independently,
    so a forced re-run could not be pinned to a day."""

    def setUp(self):
        self._orig = os.environ.get("AS_OF_DATE")
        self.addCleanup(self._restore)

    def _restore(self):
        if self._orig is None:
            os.environ.pop("AS_OF_DATE", None)
        else:
            os.environ["AS_OF_DATE"] = self._orig

    def test_override_pins_the_run(self):
        os.environ["AS_OF_DATE"] = "2026-09-07"
        self.assertEqual(pipeline_dates.as_of_iso(), "2026-09-07")
        self.assertEqual(pipeline_dates.target_game_iso(), "2026-09-06")

    def test_target_is_always_the_day_before(self):
        os.environ["AS_OF_DATE"] = "2026-01-01"
        self.assertEqual(pipeline_dates.target_game_iso(), "2025-12-31")

    def test_unset_falls_back_to_et_today(self):
        os.environ.pop("AS_OF_DATE", None)
        self.assertEqual(pipeline_dates.as_of_iso(),
                         pipeline_dates.today_et().isoformat())

    def test_late_evening_et_is_still_that_day(self):
        """2026-11-24 01:56 UTC is 8:56 PM Monday in Boston — a delayed cron
        slot there must not file Tuesday's brew."""
        now = datetime(2026, 11, 24, 1, 56, tzinfo=timezone.utc)
        self.assertEqual(pipeline_dates.today_et(now).isoformat(), "2026-11-23")

    def test_cron_slots_land_on_the_same_day_in_both_zones(self):
        for hour in (8, 9, 11, 13, 15):
            for month in (1, 7):  # EST and EDT
                now = datetime(2026, month, 15, hour, 0, tzinfo=timezone.utc)
                with self.subTest(hour=hour, month=month):
                    self.assertEqual(pipeline_dates.today_et(now), now.date())

    def test_malformed_override_does_not_silently_shift_the_day(self):
        os.environ["AS_OF_DATE"] = "yesterday please"
        self.assertEqual(pipeline_dates.as_of_iso(),
                         pipeline_dates.today_et().isoformat())

    def test_empty_override_is_treated_as_unset(self):
        # The workflow passes '' when the dispatch input is left blank.
        os.environ["AS_OF_DATE"] = ""
        self.assertEqual(pipeline_dates.as_of_iso(),
                         pipeline_dates.today_et().isoformat())


class TestBoxScoreDateVerification(unittest.TestCase):
    """fetch_boxscore stamped the QUERIED date onto whatever the API returned.
    parse_game recorded no date at all, so an off-date game was undetectable —
    while fetch_schedule twenty lines away had always read officialDate."""

    @staticmethod
    def _api_game(game_pk, official_date, state="Final"):
        return {
            "gamePk": game_pk,
            "officialDate": official_date,
            "status": {"abstractGameState": state, "detailedState": state},
        }

    def test_off_date_game_is_discarded(self):
        games = [self._api_game(1, "2026-09-07")]
        kept = fetch_mlb.games_on_date(games, "2026-09-06")
        self.assertEqual(kept, [])

    def test_on_date_game_is_kept(self):
        games = [self._api_game(1, "2026-09-06")]
        kept = fetch_mlb.games_on_date(games, "2026-09-06")
        self.assertEqual([g["gamePk"] for g in kept], [1])

    def test_doubleheader_on_date_both_kept(self):
        games = [self._api_game(1, "2026-09-06"), self._api_game(2, "2026-09-06")]
        kept = fetch_mlb.games_on_date(games, "2026-09-06")
        self.assertEqual([g["gamePk"] for g in kept], [1, 2])

    def test_missing_official_date_is_kept_but_unverified(self):
        games = [{"gamePk": 3, "status": {"abstractGameState": "Final"}}]
        kept = fetch_mlb.games_on_date(games, "2026-09-06")
        self.assertEqual([g["gamePk"] for g in kept], [3])


class TestBoxScoresIgnoreModelWhenFetcherDisagrees(unittest.TestCase):
    """The regression test for 2026-09-07.

    Gemini wrote up that afternoon's Angels game as the previous day's recap.
    repair_box_scores_from_fetchers saw scores present, said "Gemini got it
    right — leave it alone", and published it while the fetcher's real Orioles
    result sat unread on disk."""

    def setUp(self):
        import json as _json
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        (root / "data").mkdir()
        self.root = root
        # What actually happened on the target date.
        (root / "data" / "redsox_boxscore.json").write_text(_json.dumps({
            "game_date": "2026-09-06", "played": True, "season_type": "regular",
            "games": [make_mlb_game(3, 1, home=False, opponent="Baltimore Orioles")],
        }))
        self._orig_repo = generate_rant.REPO
        generate_rant.REPO = root
        self.addCleanup(lambda: setattr(generate_rant, "REPO", self._orig_repo))

    def test_fetcher_result_wins_over_a_contradicting_model_block(self):
        # What Gemini emitted: today's game, stamped with yesterday's date.
        model = {"redsox": {
            "sport": "MLB", "home_team": "Boston Red Sox",
            "away_team": "Los Angeles Angels", "home_score": 5, "away_score": 2,
            "game_date": "2026-09-06", "played": True, "season_type": "regular",
        }}
        out = generate_rant.build_box_scores_from_fetchers(model)
        rs = out["redsox"]
        self.assertEqual(rs["away_team"], "Boston Red Sox")
        self.assertEqual(rs["home_team"], "Baltimore Orioles")
        self.assertEqual((rs["home_score"], rs["away_score"]), (1, 3))
        self.assertNotIn("Angels", json.dumps(out))

    def test_no_game_means_no_invented_matchup(self):
        import json as _json
        (self.root / "data" / "celtics_boxscore.json").write_text(_json.dumps({
            "game_date": "2026-09-06", "played": False, "season_type": "offseason",
        }))
        # Gemini invented a plausible offseason matchup on 2026-09-07.
        model = {"celtics": {
            "sport": "NBA", "home_team": "Boston Celtics",
            "away_team": "Philadelphia 76ers", "home_score": None,
            "away_score": None, "game_date": "2026-09-06", "played": False,
            "season_type": "offseason",
        }}
        out = generate_rant.build_box_scores_from_fetchers(model)
        celtics = out["celtics"]
        self.assertFalse(celtics["played"])
        self.assertIsNone(celtics["home_team"])
        self.assertIsNone(celtics["away_team"])

    def test_model_is_the_fallback_when_the_fetcher_failed(self):
        import json as _json
        (self.root / "data" / "bruins_boxscore.json").write_text(
            _json.dumps({"game_date": "2026-09-06", "error": "HTTP 503"}))
        model = {"bruins": {
            "sport": "NHL", "home_team": "Boston Bruins", "away_team": "Buffalo Sabres",
            "home_score": 4, "away_score": 1, "game_date": "2026-09-06",
            "played": True, "season_type": "regular",
        }}
        out = generate_rant.build_box_scores_from_fetchers(model)
        self.assertEqual(out["bruins"], model["bruins"])


class TestCoverageWindowCheck(unittest.TestCase):
    """Judge rules 7 and 12 both target a missed game and both passed the
    2026-09-07 post. This check is deterministic so it cannot."""

    def setUp(self):
        import json as _json
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        (root / "data").mkdir()
        (root / "data" / "redsox_boxscore.json").write_text(_json.dumps({
            "game_date": "2026-09-06", "played": True, "season_type": "regular",
            "games": [make_mlb_game(3, 1, home=False, opponent="Baltimore Orioles")],
        }))
        self._cwd = os.getcwd()
        os.chdir(root)
        self.addCleanup(lambda: os.chdir(self._cwd))

    def test_flags_a_post_that_recapped_the_wrong_game(self):
        # The real 2026-09-07 output: all Angels, no Baltimore anywhere.
        output = {
            "headline": "Rutschman goes deep as Sox burn rubber with five straight",
            "morning_brew": [
                "Adley Rutschman absolutely electrified the Fens last night, "
                "giving us the breathing room we needed to put the Angels away.",
            ],
        }
        flags = publish.check_coverage_window(output)
        self.assertEqual(len(flags), 1)
        self.assertIn("Baltimore Orioles", safety_judge.flag_text(flags[0]))
        # The coverage check IS rule 12; it labels itself rather than leaving
        # the dashboard to guess the rule from its prose.
        self.assertEqual(safety_judge.flag_rule(flags[0]), 12)

    def test_silent_when_the_game_is_covered(self):
        output = {
            "headline": "Sox take down Baltimore behind a gem",
            "morning_brew": ["Tolle shut the Orioles down for six innings last night."],
        }
        self.assertEqual(publish.check_coverage_window(output), [])

    def test_city_name_alone_counts_as_coverage(self):
        output = {"headline": "Sox win in Baltimore", "morning_brew": ["What a night."]}
        self.assertEqual(publish.check_coverage_window(output), [])

    def test_silent_when_no_game_was_played(self):
        import json as _json
        Path("data/redsox_boxscore.json").write_text(
            _json.dumps({"game_date": "2026-09-06", "played": False,
                         "season_type": "offseason"}))
        output = {"headline": "Quiet day", "morning_brew": ["Nothing doing."]}
        self.assertEqual(publish.check_coverage_window(output), [])
class TestScheduleNormalizeDt(unittest.TestCase):
    """
    Every NFL game shipped to the site dated "9999-12-30" the week the 2026
    season opened.

    fetch_nfl.py writes ESPN's full ISO timestamp into the schedule entry's
    "date" field (exactly as fetch_nba.py does), but fetch_schedule.py's NFL
    branch appended "T00:00:00Z" to it the way the NHL and MLB branches do for
    their bare-date fields. That produced "2026-09-13T17:00ZT00:00:00Z", which
    does not parse, so normalize_dt fell through to its year-9999 sort
    sentinel. Invisible all offseason because no Patriots game ever landed in
    the 7-day window.
    """

    def test_nfl_full_iso_date_parses(self):
        dt, time_known = fetch_schedule.normalize_dt(
            {"date": "2026-09-13T17:00Z"}, "NFL")
        self.assertEqual(dt.year, 2026)
        self.assertEqual((dt.month, dt.day, dt.hour), (9, 13, 17))
        self.assertTrue(time_known)

    def test_nfl_game_is_not_sorted_to_the_year_9999_sentinel(self):
        dt, _ = fetch_schedule.normalize_dt({"date": "2026-09-13T17:00Z"}, "NFL")
        self.assertNotEqual(dt.year, 9999)

    def test_nfl_game_renders_a_real_et_kickoff_time(self):
        game = {"date": "2026-09-13T17:00Z", "home": False,
                "opponent": "Seattle Seahawks"}
        out = fetch_schedule.normalize_game(
            game, "patriots",
            {"sport": "NFL", "name": "New England Patriots"})
        self.assertEqual(out["date"], "2026-09-13")
        self.assertEqual(out["time_et"], "1:00 PM ET")

    def test_nba_full_iso_still_parses(self):
        dt, time_known = fetch_schedule.normalize_dt(
            {"date": "2026-11-04T00:30Z"}, "NBA")
        self.assertEqual((dt.month, dt.day, dt.hour, dt.minute), (11, 4, 0, 30))
        self.assertTrue(time_known)

    def test_nhl_uses_start_time_utc_over_bare_date(self):
        dt, time_known = fetch_schedule.normalize_dt(
            {"date": "2026-10-15", "start_time_utc": "2026-10-15T23:00:00Z"},
            "NHL")
        self.assertEqual(dt.hour, 23)
        self.assertTrue(time_known)

    def test_mlb_uses_game_time_utc_over_bare_date(self):
        dt, time_known = fetch_schedule.normalize_dt(
            {"date": "2026-09-11", "game_time_utc": "2026-09-11T23:10:00Z"},
            "MLB")
        self.assertEqual(dt.hour, 23)
        self.assertTrue(time_known)

    def test_bare_date_reports_no_known_time(self):
        # Anchored at midnight in Boston, so the date survives the trip to ET.
        # (Midnight UTC is 8 PM ET the evening before.)
        dt, time_known = fetch_schedule.normalize_dt({"date": "2026-10-15"}, "NHL")
        et = dt.astimezone(pipeline_dates.ET)
        self.assertEqual((et.date().isoformat(), et.hour, et.minute), ("2026-10-15", 0, 0))
        self.assertFalse(time_known)

    def test_unparseable_date_still_sorts_last(self):
        dt, time_known = fetch_schedule.normalize_dt({"date": "garbage"}, "NFL")
        self.assertEqual(dt.year, 9999)
        self.assertFalse(time_known)

    def test_missing_date_still_sorts_last(self):
        dt, _ = fetch_schedule.normalize_dt({}, "NFL")
        self.assertEqual(dt.year, 9999)


class TestScheduleFormatTimeEt(unittest.TestCase):
    """
    "TBD" used to be inferred from the clock reading exactly midnight UTC,
    which cannot tell a missing time from a real one. Under EST a 7:00 PM ET
    tip-off IS 00:00 UTC, so every Celtics and Bruins game at the single most
    common start time in either sport printed "TBD" from November to March.
    """

    def test_seven_pm_est_is_not_mistaken_for_an_unannounced_time(self):
        # 2027-01-15 00:00 UTC == 2027-01-14 7:00 PM EST.
        dt = datetime(2027, 1, 15, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(fetch_schedule.format_time_et(dt, True), "7:00 PM ET")

    def test_seven_pm_est_game_keeps_its_own_et_date(self):
        game = {"date": "2027-01-14", "start_time_utc": "2027-01-15T00:00:00Z",
                "home": True, "opponent": "Montreal Canadiens"}
        out = fetch_schedule.normalize_game(
            game, "bruins", {"sport": "NHL", "name": "Boston Bruins"})
        self.assertEqual(out["date"], "2027-01-14")
        self.assertEqual(out["time_et"], "7:00 PM ET")

    def test_unknown_time_is_still_tbd(self):
        dt = datetime(2026, 9, 13, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(fetch_schedule.format_time_et(dt, False), "TBD")


class TestNflSeasonClassification(unittest.TestCase):
    """
    The calendar fallback called all of January "regular", so every Wild Card
    and Divisional game would have been tagged season_type="regular" —
    directly contradicting fetch_season_memory.classify_status(), which calls
    January "in_playoffs".
    """

    def test_january_playoffs_are_not_called_regular_season(self):
        self.assertEqual(fetch_nfl.classify_nfl_season(date(2027, 1, 17)), "playoff")

    def test_week_18_in_early_january_is_still_regular_season(self):
        self.assertEqual(fetch_nfl.classify_nfl_season(date(2027, 1, 3)), "regular")

    def test_early_september_is_preseason_not_regular(self):
        self.assertEqual(fetch_nfl.classify_nfl_season(date(2026, 9, 2)), "preseason")

    def test_mid_september_is_regular_season(self):
        self.assertEqual(fetch_nfl.classify_nfl_season(date(2026, 9, 13)), "regular")

    def test_late_february_is_offseason_not_playoffs(self):
        self.assertEqual(fetch_nfl.classify_nfl_season(date(2027, 2, 24)), "offseason")

    def test_super_bowl_window_is_playoff(self):
        self.assertEqual(fetch_nfl.classify_nfl_season(date(2027, 2, 7)), "playoff")

    def test_summer_is_offseason(self):
        self.assertEqual(fetch_nfl.classify_nfl_season(date(2026, 6, 1)), "offseason")

    def test_agrees_with_season_memory_classifier_year_round(self):
        """
        Two classifiers, one fact. They disagreed on January for as long as
        both have existed; assert they stay reconciled on the phase boundaries
        that matter (in-season vs not).
        """
        in_season = {"regular", "playoff"}
        for month, day in [(1, 3), (1, 17), (2, 7), (2, 24), (5, 1), (7, 4),
                           (9, 13), (11, 20), (12, 25)]:
            d = date(2027 if month <= 2 else 2026, month, day)
            nfl = fetch_nfl.classify_nfl_season(d)
            memory = fetch_season_memory.classify_status(
                "football", datetime(d.year, d.month, d.day, tzinfo=timezone.utc))
            with self.subTest(date=d.isoformat()):
                self.assertEqual(
                    nfl in in_season,
                    memory in ("regular_season", "in_playoffs"),
                    f"{d}: fetch_nfl says {nfl!r}, season_memory says {memory!r}")


class TestEspnSeasonType(unittest.TestCase):
    """
    ESPN tags each event with its own season type, which beats a calendar
    guess. It must degrade to None (so the caller falls back) on any shape we
    don't recognise — see AGENTS.md Rule #5.
    """

    def test_reads_scoreboard_shape(self):
        self.assertEqual(
            fetch_nfl.espn_season_type({"season": {"type": 3}}), "playoff")

    def test_reads_schedule_shape(self):
        self.assertEqual(
            fetch_nfl.espn_season_type({"seasonType": {"type": 2}}), "regular")

    def test_reads_bare_code(self):
        self.assertEqual(fetch_nfl.espn_season_type({"seasonType": 1}), "preseason")

    def test_reads_numeric_string(self):
        self.assertEqual(
            fetch_nfl.espn_season_type({"season": {"type": "3"}}), "playoff")

    def test_unknown_code_falls_back(self):
        self.assertIsNone(fetch_nfl.espn_season_type({"season": {"type": 99}}))

    def test_missing_and_malformed_fall_back(self):
        for event in [{}, None, {"season": None}, {"season": {}},
                      {"season": {"type": "postseason"}}, {"season": []}]:
            with self.subTest(event=event):
                self.assertIsNone(fetch_nfl.espn_season_type(event))

    def test_bool_is_not_a_season_code(self):
        self.assertIsNone(fetch_nfl.espn_season_type({"seasonType": True}))


class TestPlayoffRaceCountsTies(unittest.TestCase):
    """
    games_played was wins + losses, which is only true in a sport with no
    third outcome. The NFL has ties and the NHL has OT losses; undercounting
    games played inflates games_remaining, which can hold the stretch-run
    window shut in the week it should open.
    """

    def test_ties_count_toward_games_played(self):
        # NFL: 17-game season, 6-game stretch window. 10-0-1 is 11 played and
        # 6 remaining — just inside the window.
        race = fetch_season_memory.build_playoff_race(
            "football", "regular_season", {"division_rank": 1},
            wins=10, losses=0, ties=1)
        self.assertIsNotNone(race)
        self.assertEqual(race["games_remaining"], 6)

    def test_ignoring_ties_would_have_missed_the_window(self):
        # Same team without the tie counted: 10 played, 7 remaining, outside.
        race = fetch_season_memory.build_playoff_race(
            "football", "regular_season", {"division_rank": 1},
            wins=10, losses=0)
        self.assertIsNone(race)

    def test_explicit_games_played_still_wins(self):
        race = fetch_season_memory.build_playoff_race(
            "football", "regular_season",
            {"games_played": 12, "division_rank": 1},
            wins=10, losses=1, ties=1)
        self.assertEqual(race["games_remaining"], 5)

    def test_baseball_is_unaffected(self):
        race = fetch_season_memory.build_playoff_race(
            "baseball", "regular_season", {"division_rank": 1},
            wins=80, losses=60)
        self.assertEqual(race["games_remaining"], 22)


class TestNflClassifierHonoursAsOfDate(unittest.TestCase):
    """
    PR #39 pinned the four game fetchers to AS_OF_DATE but classify_nfl_season()
    still defaulted to the wall clock, so a pinned replay queried the right day
    and then classified it by the real one. Worse than a mislabel: when the real
    today fell in the offseason or preseason, fetch_boxscore()'s short-circuit
    fired and recorded played:false for a game that was played — and
    check_coverage_window() skips played:false, so nothing flagged it.
    """

    def setUp(self):
        self._orig = os.environ.get("AS_OF_DATE")
        self.addCleanup(self._restore)

    def _restore(self):
        if self._orig is None:
            os.environ.pop("AS_OF_DATE", None)
        else:
            os.environ["AS_OF_DATE"] = self._orig

    def test_default_follows_as_of_date_not_the_wall_clock(self):
        os.environ["AS_OF_DATE"] = "2027-01-16"
        self.assertEqual(fetch_nfl.classify_nfl_season(), "playoff")

    def test_pinned_replay_does_not_trip_the_offseason_short_circuit(self):
        os.environ["AS_OF_DATE"] = "2027-01-16"
        self.assertNotIn(fetch_nfl.classify_nfl_season(),
                         ("offseason", "preseason"))

    def test_explicit_date_still_wins_over_the_env_var(self):
        os.environ["AS_OF_DATE"] = "2027-01-16"
        self.assertEqual(fetch_nfl.classify_nfl_season(date(2026, 6, 1)),
                         "offseason")

    def test_target_day_classification_beats_run_day_across_the_week_18_line(self):
        # A game played Jan 7 is Week 18 even though the run fires on Jan 8,
        # by which date the calendar has moved to the playoffs.
        os.environ["AS_OF_DATE"] = "2027-01-08"
        self.assertEqual(fetch_nfl.classify_nfl_season(), "playoff")
        self.assertEqual(
            fetch_nfl.classify_nfl_season(pipeline_dates.target_game_date()),
            "regular")


class TestSeasonMemoryHonoursAsOfDate(unittest.TestCase):
    """fetch_season_memory was the one stage PR #39 did not pin, so a replay
    produced box scores for the pinned day beside a season status derived from
    the wall clock."""

    def setUp(self):
        self._orig = os.environ.get("AS_OF_DATE")
        self.addCleanup(self._restore)

    def _restore(self):
        if self._orig is None:
            os.environ.pop("AS_OF_DATE", None)
        else:
            os.environ["AS_OF_DATE"] = self._orig

    def _as_of_now(self):
        from datetime import time as _t
        return datetime.combine(pipeline_dates.as_of_date(), _t.min,
                                tzinfo=timezone.utc)

    def test_football_status_follows_the_pinned_day(self):
        os.environ["AS_OF_DATE"] = "2026-12-20"
        self.assertEqual(
            fetch_season_memory.classify_status("football", self._as_of_now(),
                                                "patriots"),
            "regular_season")

    def test_baseball_status_follows_the_pinned_day(self):
        os.environ["AS_OF_DATE"] = "2026-12-20"
        self.assertEqual(
            fetch_season_memory.classify_status("baseball", self._as_of_now(),
                                                "redsox"),
            "offseason")


class TestMlbOffseasonAfterTheWorldSeries(unittest.TestCase):
    """The 2026-11-17 board showed the Red Sox as "Postseason": November was
    all "in_playoffs" for MLB, and baseball skipped the schedule check that
    catches an eliminated team."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        orig = fetch_season_memory.SCHEDULE_PATH
        self.addCleanup(setattr, fetch_season_memory, "SCHEDULE_PATH", orig)
        fetch_season_memory.SCHEDULE_PATH = Path(self._tmp.name) / "s.json"

    def _schedule(self, games):
        fetch_season_memory.SCHEDULE_PATH.write_text(json.dumps({"games": games}))

    def _status(self, day):
        return fetch_season_memory.classify_status(
            "baseball", datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc),
            "redsox")

    def test_mid_november_is_offseason_even_without_a_schedule(self):
        self.assertEqual(self._status("2026-11-17"), "offseason")

    def test_eliminated_team_in_october_is_offseason(self):
        self._schedule([{"team": "celtics", "date": "2026-10-20"}])
        self.assertEqual(self._status("2026-10-15"), "offseason")

    def test_team_still_playing_in_october_is_in_playoffs(self):
        self._schedule([{"team": "redsox", "date": "2026-10-16"}])
        self.assertEqual(self._status("2026-10-15"), "in_playoffs")


class TestOpponentTokensDoNotMatchFragments(unittest.TestCase):
    """
    The city token was parts[0], which truncates a two-word city to a fragment.
    "New York Jets" produced "new", and "new" appears in any brew that says
    "New England Patriots" — so the coverage check passed vacuously for two
    Patriots opponents.
    """

    def test_two_word_city_is_not_truncated_to_a_fragment(self):
        self.assertNotIn("new", publish._opponent_tokens("New York Jets"))
        self.assertNotIn("los", publish._opponent_tokens("Los Angeles Chargers"))

    def test_two_word_city_is_kept_whole(self):
        self.assertIn("new york", publish._opponent_tokens("New York Jets"))
        self.assertIn("los angeles", publish._opponent_tokens("Los Angeles Chargers"))

    def test_city_only_recap_is_not_failed_over_word_choice(self):
        """Coverage flags are HIGH severity now, so a false positive costs the
        whole day's post. A brew that names the city but never the nickname is
        a real recap and must pass."""
        brew = "The Pats went down to New York and took care of business."
        tokens = publish._opponent_tokens("New York Jets")
        self.assertTrue(any(t in brew.lower() for t in tokens))

    def test_nickname_and_full_name_still_present(self):
        tokens = publish._opponent_tokens("New York Jets")
        self.assertIn("jets", tokens)
        self.assertIn("new york jets", tokens)

    def test_single_word_city_is_still_a_valid_token(self):
        self.assertIn("baltimore", publish._opponent_tokens("Baltimore Orioles"))

    def test_uncovered_jets_game_is_flagged_despite_new_england_in_the_brew(self):
        brew = ("The Sox took care of business at Fenway. "
                "The New England Patriots are getting ready for Sunday.")
        tokens = publish._opponent_tokens("New York Jets")
        self.assertFalse(any(t in brew.lower() for t in tokens))

    def test_covered_jets_game_still_passes(self):
        brew = "The Pats ran the Jets out of the building."
        tokens = publish._opponent_tokens("New York Jets")
        self.assertTrue(any(t in brew.lower() for t in tokens))

    def test_empty_opponent_yields_nothing(self):
        self.assertEqual(publish._opponent_tokens(""), [])
        self.assertEqual(publish._opponent_tokens(None), [])


def nfl_event(event_id, utc_iso, patriots=True, opponent_abbrev="NYJ"):
    """A scoreboard event shaped the way ESPN returns them."""
    competitors = [{"team": {"abbreviation": opponent_abbrev, "id": "20"}}]
    if patriots:
        competitors.append({"team": {"abbreviation": "NE", "id": "17"}})
    return {"id": str(event_id), "date": utc_iso,
            "competitions": [{"competitors": competitors}]}


class TestEventEtDate(unittest.TestCase):
    """A game belongs to the day it was watched in Boston, not to whichever
    UTC day its kickoff happened to fall in."""

    def test_sunday_night_kickoff_is_a_sunday_game(self):
        # 8:20 PM ET Sunday 2026-09-13 == 00:20 UTC Monday 2026-09-14.
        self.assertEqual(
            fetch_nfl.event_et_date({"date": "2026-09-14T00:20Z"}),
            date(2026, 9, 13))

    def test_sunday_afternoon_kickoff_is_a_sunday_game(self):
        self.assertEqual(
            fetch_nfl.event_et_date({"date": "2026-09-13T17:00Z"}),
            date(2026, 9, 13))

    def test_monday_night_kickoff_is_a_monday_game(self):
        self.assertEqual(
            fetch_nfl.event_et_date({"date": "2026-09-15T00:15Z"}),
            date(2026, 9, 14))

    def test_unparseable_and_missing_are_none(self):
        for event in [{}, None, {"date": ""}, {"date": "soon"}, {"date": None}]:
            with self.subTest(event=event):
                self.assertIsNone(fetch_nfl.event_et_date(event))


class TestSelectPatriotsEvent(unittest.TestCase):
    """
    ESPN's `dates=` bucketing is undocumented and the two plausible conventions
    disagree precisely where the NFL lives. Selecting by each event's own ET
    date is correct under either, so these tests assert BOTH.

    This matters far more for football than for the other three sports: they
    play near-daily, so a misfiled game is a one-day blip the 7-day window
    absorbs. The NFL plays once a week, so it would erase the only Patriots
    game of that week — and check_coverage_window skips played:false, so
    nothing would flag it.
    """

    TARGET = date(2026, 9, 13)          # Sunday
    SNF    = "2026-09-14T00:20Z"        # 8:20 PM ET Sunday
    AFTERNOON = "2026-09-13T17:00Z"     # 1:00 PM ET Sunday
    MONDAY = "2026-09-15T00:15Z"        # 8:15 PM ET Monday

    def test_game_day_bucketing_afternoon_game(self):
        events = [nfl_event("A", self.AFTERNOON)]
        got = fetch_nfl.select_patriots_event(events, self.TARGET, {"A"})
        self.assertEqual(got["id"], "A")

    def test_game_day_bucketing_night_game(self):
        # Under ET bucketing the Sunday query already carries the SNF game.
        events = [nfl_event("A", self.SNF)]
        got = fetch_nfl.select_patriots_event(events, self.TARGET, {"A"})
        self.assertEqual(got["id"], "A")

    def test_utc_bucketing_night_game_is_recovered_from_the_next_day(self):
        # Under UTC bucketing the Sunday query is EMPTY and the game arrives
        # only via the following day's scoreboard. This is the case the old
        # single-day fetch recorded as played:false.
        events = [nfl_event("A", self.SNF)]
        got = fetch_nfl.select_patriots_event(events, self.TARGET, primary_ids=set())
        self.assertEqual(got["id"], "A")

    def test_a_genuine_monday_game_is_not_claimed_as_sunday(self):
        events = [nfl_event("B", self.MONDAY)]
        self.assertIsNone(
            fetch_nfl.select_patriots_event(events, self.TARGET, set()))

    def test_picks_the_target_day_game_out_of_a_mixed_pair(self):
        events = [nfl_event("B", self.MONDAY), nfl_event("A", self.SNF)]
        got = fetch_nfl.select_patriots_event(events, self.TARGET, {"B"})
        self.assertEqual(got["id"], "A")

    def test_non_patriots_games_are_ignored(self):
        events = [nfl_event("C", self.AFTERNOON, patriots=False)]
        self.assertIsNone(
            fetch_nfl.select_patriots_event(events, self.TARGET, {"C"}))

    def test_unparseable_date_is_trusted_only_from_the_target_day_query(self):
        events = [nfl_event("A", "not-a-date")]
        self.assertEqual(
            fetch_nfl.select_patriots_event(events, self.TARGET, {"A"})["id"], "A")
        # Same record arriving via the follow-up day is not promoted.
        self.assertIsNone(
            fetch_nfl.select_patriots_event(events, self.TARGET, set()))

    def test_empty_and_malformed_input(self):
        for events in [[], None, [None], ["nonsense"], [{}]]:
            with self.subTest(events=events):
                self.assertIsNone(
                    fetch_nfl.select_patriots_event(events, self.TARGET, set()))

    def test_find_patriots_event_still_returns_the_first_match(self):
        events = [nfl_event("C", self.AFTERNOON, patriots=False),
                  nfl_event("A", self.SNF)]
        self.assertEqual(fetch_nfl.find_patriots_event(events)["id"], "A")
        self.assertIsNone(fetch_nfl.find_patriots_event([]))


class TestCoverageFailureIsNeverPublishable(unittest.TestCase):
    """publish.py ships LOW and MEDIUM severity with a quality warning rather
    than serving stale. Grading a coverage miss MEDIUM would therefore let a post
    about the wrong game ship whenever the judge missed it — the exact case the
    deterministic check exists for."""

    def test_coverage_is_ranked_above_publishable(self):
        self.assertNotIn("high", publish.SEVERITY_RANK)
        self.assertEqual(sorted(publish.SEVERITY_RANK), ["low", "medium"])


class TestBestAttemptWins(unittest.TestCase):
    """Regeneration is not monotonic. On 2026-09-07 attempt 2 recapped the right
    game and failed only on repetition, attempt 3 regressed to the wrong game,
    and the run fell back to stale because only the LAST attempt's severity was
    ever read."""

    @staticmethod
    def _best_of(severities):
        """Mirror of the loop's tracker: lowest rank wins, ties keep the earliest."""
        best = None
        for i, sev in enumerate(severities, start=1):
            rank = publish.SEVERITY_RANK.get(sev)
            if rank is not None and (best is None or rank < best["rank"]):
                best = {"rank": rank, "severity": sev, "attempt": i}
        return best

    def test_the_2026_09_07_sequence_keeps_attempt_two(self):
        best = self._best_of(["high", "low", "high"])
        self.assertIsNotNone(best)
        self.assertEqual(best["attempt"], 2)
        self.assertEqual(best["severity"], "low")

    def test_all_high_has_no_publishable_best(self):
        self.assertIsNone(self._best_of(["high", "high", "high"]))

    def test_low_beats_medium_regardless_of_order(self):
        self.assertEqual(self._best_of(["medium", "low"])["attempt"], 2)
        self.assertEqual(self._best_of(["low", "medium"])["attempt"], 1)


class TestNewsCoverageWindow(unittest.TestCase):
    """The news feed is sorted newest-first and fetched at run time, so an
    afternoon re-run leads with a story about a game played TODAY — which is how
    a result absent from the structured data became the most prominent thing in
    the prompt."""

    @staticmethod
    def _article(published):
        return {"headline": f"story {published}", "published": published}

    def test_articles_after_the_window_are_dropped(self):
        from datetime import date
        articles = [
            self._article("2026-09-07T18:30:00+00:00"),  # today's game
            self._article("2026-09-06T23:10:00+00:00"),  # last night
        ]
        kept = fetch_news.drop_articles_after(articles, date(2026, 9, 6))
        self.assertEqual([a["published"] for a in kept], ["2026-09-06T23:10:00+00:00"])

    def test_late_night_article_on_the_cutoff_day_is_kept(self):
        from datetime import date
        articles = [self._article("2026-09-06T23:59:00+00:00")]
        kept = fetch_news.drop_articles_after(articles, date(2026, 9, 6))
        self.assertEqual(len(kept), 1)

    def test_undated_articles_are_kept_not_silently_starved(self):
        from datetime import date
        articles = [self._article(""), {"headline": "no published key"},
                    self._article("not a timestamp")]
        kept = fetch_news.drop_articles_after(articles, date(2026, 9, 6))
        self.assertEqual(len(kept), 3)


class TestPhantomGameDetection(unittest.TestCase):
    """The 2026-09-10 bug: the published brew closed with "The Sox have to stop
    the bleeding at the Fens tonight" on an off day between two series, and the
    judge passed it. It could not have done otherwise — upcoming_schedule.json
    was in generate_rant.py's prompt but was never in the judge's source_data,
    and every fixture ran against a hardcoded empty schedule."""

    TODAY = "2026-09-10"

    def _post(self, *paragraphs, headline="Sox drop another at Fenway"):
        return {"headline": headline, "morning_brew": list(paragraphs)}

    def _schedule(self, *entries):
        return {"games": [
            {"sport": sport, "team": team, "date": day}
            for team, sport, day in entries
        ]}

    # The published sentence, verbatim, against the schedule of that morning.
    PUBLISHED = (
        "I am trying to look ahead, but damn, this city needs a win to clear the air. "
        "The Sox have to stop the bleeding at the Fens tonight, and I am begging them "
        "to put this miserable stretch behind us."
    )

    def test_published_2026_09_10_paragraph_is_flagged(self):
        flags = safety_judge.detect_phantom_game(
            self._post(self.PUBLISHED),
            self._schedule(("redsox", "MLB", "2026-09-11"),
                           ("patriots", "NFL", "2026-09-13")),
            self.TODAY,
        )
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("redsox", flags[0])
        self.assertIn("2026-09-11", flags[0])

    def test_same_paragraph_passes_when_the_game_is_real(self):
        flags = safety_judge.detect_phantom_game(
            self._post(self.PUBLISHED),
            self._schedule(("redsox", "MLB", self.TODAY),
                           ("redsox", "MLB", "2026-09-11")),
            self.TODAY,
        )
        self.assertEqual(flags, [])

    def test_empty_schedule_is_a_fetch_failure_not_an_off_day(self):
        """fetch_schedule.py drops a team whose file is missing or has an error
        sentinel. Absent data must never read as proof nobody plays."""
        for schedule in ({}, {"games": []}, None, []):
            with self.subTest(schedule=schedule):
                self.assertEqual(
                    safety_judge.detect_phantom_game(
                        self._post(self.PUBLISHED), schedule, self.TODAY),
                    [],
                )

    def test_team_absent_from_the_whole_window_is_not_flagged(self):
        """A team with no games anywhere in the window is indistinguishable from
        a team whose fetcher failed — that case belongs to judge rule 15."""
        flags = safety_judge.detect_phantom_game(
            self._post(self.PUBLISHED),
            self._schedule(("patriots", "NFL", "2026-09-13")),
            self.TODAY,
        )
        self.assertEqual(flags, [])

    def test_we_language_resolves_through_the_paragraph_venue(self):
        paragraph = (
            "My neighbor Rick has a new theory that the grass at Fenway was cut "
            "unevenly last night. We have to shake off last night and get back to "
            "work immediately with another game tonight."
        )
        flags = safety_judge.detect_phantom_game(
            self._post(paragraph),
            self._schedule(("redsox", "MLB", "2026-09-12")),
            self.TODAY,
        )
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("redsox", flags[0])

    def test_unresolvable_team_flags_only_when_nobody_plays(self):
        paragraph = "We are right back at it this afternoon and I will be watching."
        nobody = self._schedule(("redsox", "MLB", "2026-09-11"))
        somebody = self._schedule(("redsox", "MLB", "2026-09-11"),
                                  ("celtics", "NBA", self.TODAY))
        self.assertEqual(
            len(safety_judge.detect_phantom_game(self._post(paragraph), nobody, self.TODAY)), 1)
        self.assertEqual(
            safety_judge.detect_phantom_game(self._post(paragraph), somebody, self.TODAY), [])

    def test_off_day_prose_is_not_a_phantom_game(self):
        paragraph = (
            "No baseball tonight, which is probably merciful after that one. "
            "We are back at Fenway on Friday and I will be there with a fresh Dunks."
        )
        flags = safety_judge.detect_phantom_game(
            self._post(paragraph),
            self._schedule(("redsox", "MLB", "2026-09-11")),
            self.TODAY,
        )
        self.assertEqual(flags, [])

    def test_off_day_prose_that_also_carries_a_game_cue(self):
        """Run #611's false positive. The earlier off-day test passed only because
        its phrasing happened to contain no cue word — the check could not see the
        "No" at all. These are the sentences the Off Days prompt rule asks for, so
        flagging them punishes Dan for getting it right."""
        for paragraph in (
            "No baseball for us tonight, which is probably a mercy after that "
            "performance, so I will spend the evening on errands before the next game.",
            "We have a rare night off from the diamond tonight, and the team needs to "
            "clear its head before the Royals come to town for the next game.",
            "Nothing on tonight for the Sox, so I will watch someone else lose a game.",
            "The Sox do not play tonight and after that game I am fine with it.",
        ):
            with self.subTest(paragraph=paragraph[:40]):
                self.assertEqual(
                    safety_judge.detect_phantom_game(
                        self._post(paragraph),
                        self._schedule(("redsox", "MLB", "2026-09-11")),
                        self.TODAY),
                    [],
                )

    def test_negation_veto_does_not_swallow_the_real_claims(self):
        """The two sentences that actually shipped broken must still flag."""
        for paragraph in (
            "The Sox have to stop the bleeding at the Fens tonight, and I am "
            "begging them to put this miserable stretch behind us.",
            "We have no time to mope with a series against the Royals starting "
            "tonight at the oldest yard in baseball.",
        ):
            with self.subTest(paragraph=paragraph[:40]):
                self.assertEqual(
                    len(safety_judge.detect_phantom_game(
                        self._post(paragraph),
                        self._schedule(("redsox", "MLB", "2026-09-11")),
                        self.TODAY)),
                    1,
                )

    def test_venue_next_to_a_past_reference_is_ambiguous_not_a_claim(self):
        """A venue is the weakest cue. "Last night at Fenway ... today" contains
        one and asserts nothing about tonight."""
        flags = safety_judge.detect_phantom_game(
            self._post("Last night at Fenway was brutal and I am still sour about it today."),
            self._schedule(("redsox", "MLB", "2026-09-11")),
            self.TODAY,
        )
        self.assertEqual(flags, [])

    def test_past_clause_does_not_veto_a_real_claim_beside_it(self):
        """The veto is narrow on purpose — a past clause in the same sentence
        must not swallow an actual forward-looking claim."""
        flags = safety_judge.detect_phantom_game(
            self._post("It was ugly, but the Sox are at the Fens tonight and I need a bounce back."),
            self._schedule(("redsox", "MLB", "2026-09-11")),
            self.TODAY,
        )
        self.assertEqual(len(flags), 1, flags)

    def test_next_game_reported_is_the_earliest_not_the_first_listed(self):
        flags = safety_judge.detect_phantom_game(
            self._post(self.PUBLISHED),
            self._schedule(("redsox", "MLB", "2026-09-14"),
                           ("redsox", "MLB", "2026-09-11")),
            self.TODAY,
        )
        self.assertIn("next game 2026-09-11", flags[0])

    def test_replay_of_a_day_before_the_schedule_window_is_skipped(self):
        """The schedule fetchers anchor to datetime.now(), not AS_OF_DATE, so a
        pinned replay of a past day gets a window starting tomorrow. That window
        cannot say what was scheduled back then — flagging on it would call every
        correct "tonight" on a replayed game day a phantom."""
        schedule = self._schedule(("redsox", "MLB", "2026-09-11"))
        schedule["from_date"] = "2026-09-11"
        self.assertEqual(
            safety_judge.detect_phantom_game(self._post(self.PUBLISHED), schedule, self.TODAY),
            [],
        )

    def test_window_covering_today_still_checks(self):
        schedule = self._schedule(("redsox", "MLB", "2026-09-11"))
        schedule["from_date"] = self.TODAY
        self.assertEqual(
            len(safety_judge.detect_phantom_game(
                self._post(self.PUBLISHED), schedule, self.TODAY)), 1)

    def test_todays_weekday_name_is_a_today_claim(self):
        """Run #613 wrote "With no game today" and then, three sentences later,
        "We get back to the Fens on Thursday night against Kansas City". TODAY was
        Thursday 2026-09-10; the Royals opened Friday. The post contradicted
        itself inside one paragraph and nothing caught it, because rule 15 and
        this pre-pass both only ever asked whether the output said TONIGHT."""
        para = (
            "With no game today, I am planning on taking a breather. "
            "We get back to the Fens on Thursday night against Kansas City, "
            "and I will be sitting in my usual spot."
        )
        flags = safety_judge.detect_phantom_game(
            self._post(para),
            self._schedule(("redsox", "MLB", "2026-09-11")),
            self.TODAY,   # a Thursday
        )
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("Thursday night", flags[0])

    def test_naming_the_actual_game_day_is_correct(self):
        para = ("With no game today, we get back to the Fens on Friday night "
                "against Kansas City.")
        self.assertEqual(
            safety_judge.detect_phantom_game(
                self._post(para),
                self._schedule(("redsox", "MLB", "2026-09-11")),
                self.TODAY),
            [],
        )

    def test_a_sentence_naming_the_real_game_day_is_not_a_claim(self):
        """Run #614's two false positives, verbatim. Adding today's weekday as a
        marker made the check fire on sentences that get the schedule exactly
        right: Thursday is the off day, Friday is the game, and both are named.
        A sentence that says which day the game IS has already answered the
        question this check asks."""
        for para in (
            "We have a rare Thursday to let the frustration soak in before the "
            "Royals come to Fenway for a weekend series starting Friday.",
            "We have a rare Thursday off to let the frustration soak in before the "
            "Royals come to Fenway for a weekend series starting Friday.",
        ):
            with self.subTest(para=para[:40]):
                self.assertEqual(
                    safety_judge.detect_phantom_game(
                        self._post(para),
                        self._schedule(("redsox", "MLB", "2026-09-11")),
                        self.TODAY),
                    [],
                )

    def test_weekday_off_is_an_off_day_phrase(self):
        """"day off" cannot match inside "Thursday off" — the \\b before "day"
        has no boundary to sit on."""
        self.assertEqual(
            safety_judge.detect_phantom_game(
                self._post("A rare Thursday off for the Sox after that one at Fenway."),
                self._schedule(("redsox", "MLB", "2026-09-11")),
                self.TODAY),
            [],
        )

    def test_a_backward_looking_weekday_is_not_a_claim(self):
        """A weekday name is weaker evidence than "tonight" — it can point at a
        game already played — so a weekday-only match takes the past-tense veto."""
        para = "That Thursday game at Fenway last week was brutal and I am still sour."
        self.assertEqual(
            safety_judge.detect_phantom_game(
                self._post(para),
                self._schedule(("redsox", "MLB", "2026-09-11")),
                self.TODAY),
            [],
        )

    def test_standings_talk_is_not_a_game_claim(self):
        """"games back" carries a cue word without asserting a game — the exact
        shape a naive keyword match would flag every stretch-run morning."""
        paragraph = (
            "The Sox are two games back today and the wild card is still there for "
            "the taking if the bats wake up."
        )
        flags = safety_judge.detect_phantom_game(
            self._post(paragraph),
            self._schedule(("redsox", "MLB", "2026-09-11")),
            self.TODAY,
        )
        self.assertEqual(flags, [])

    def test_white_sox_opponent_is_not_the_red_sox(self):
        paragraph = "The White Sox play tonight and nobody in this city cares."
        flags = safety_judge.detect_phantom_game(
            self._post(paragraph),
            self._schedule(("redsox", "MLB", "2026-09-11"),
                           ("celtics", "NBA", self.TODAY)),
            self.TODAY,
        )
        self.assertEqual(flags, [])

    def test_one_flag_per_team_not_one_per_sentence(self):
        paragraph = (
            "The Sox are back at Fenway tonight. The Sox need a win tonight. "
            "The Sox take the field tonight."
        )
        flags = safety_judge.detect_phantom_game(
            self._post(paragraph),
            self._schedule(("redsox", "MLB", "2026-09-11")),
            self.TODAY,
        )
        self.assertEqual(len(flags), 1, flags)

    def test_archived_posts_from_days_with_games_stay_clean(self):
        """Regression floor: replay every archived post against a schedule where
        all four teams play. Anything that flags is a matcher bug, not Dan."""
        archive = REPO / "data" / "dan_archive"
        posts = [p for p in sorted(archive.glob("*.json")) if ".evals." not in p.name]
        self.assertTrue(posts, "no archived posts to replay")
        for path in posts:
            day = path.stem
            with self.subTest(day=day):
                schedule = self._schedule(*[(t, s, day) for t, s in
                                            [("redsox", "MLB"), ("celtics", "NBA"),
                                             ("bruins", "NHL"), ("patriots", "NFL")]])
                post = json.loads(path.read_text())
                self.assertEqual(
                    safety_judge.detect_phantom_game(post, schedule, day), [])


class TestScheduleCarriesTheWeekday(unittest.TestCase):
    """Don't make the model do calendar arithmetic: fetch_schedule spells the day
    out, generate_rant carries it into the prompt and the published schedule, and
    the TODAY line names today's weekday."""

    def test_normalize_game_spells_out_the_day(self):
        import fetch_schedule
        game = {"game_time_utc": "2026-09-11T23:10:00Z", "opponent": "Kansas City Royals",
                "home": True, "venue": "Fenway Park"}
        out = fetch_schedule.normalize_game(game, "redsox",
                                            {"sport": "MLB", "name": "Boston Red Sox"})
        self.assertEqual(out["date"], "2026-09-11")
        self.assertEqual(out["day_of_week"], "Friday")

    def test_today_line_names_the_weekday(self):
        msg = generate_rant.build_user_message(
            {}, {"games": []}, {}, {}, today_iso="2026-09-10")
        self.assertIn("TODAY: 2026-09-10 (Thursday)", msg)

    def test_published_schedule_carries_the_day_through(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sched.json"
            path.write_text(json.dumps({"games": [
                {"date": "2026-09-11", "day_of_week": "Friday", "time_et": "7:10 PM ET",
                 "home_team": "Boston Red Sox", "away_team": "Kansas City Royals"}]}))
            # A 3 AM ET run on game day: the game is still ahead of it.
            run_at = datetime(2026, 9, 11, 7, 0, tzinfo=timezone.utc)
            built = generate_rant.build_schedule_from_fetcher(path, run_at)
            self.assertEqual(built[0]["day_of_week"], "Friday")


class TestScheduleWindowAnchoredToRunDay(unittest.TestCase):
    """All four fetchers took their boxscore date from pipeline_dates but their
    fetch_schedule() kept its own wall-clock derivation. An AS_OF_DATE replay
    therefore got a window starting after the replayed day, and Dan called the
    next day's opener "tonight" — the phantom game, reproduced by run #610,
    the re-run meant to verify its own fix."""

    FETCHERS = ("fetch_mlb", "fetch_nba", "fetch_nhl", "fetch_nfl")

    def _window_start(self, module_name, as_of):
        """Re-derive the window anchor the way fetch_schedule() now does."""
        import importlib
        from datetime import datetime, timezone
        os.environ[pipeline_dates.AS_OF_ENV] = as_of
        try:
            mod = importlib.import_module(module_name)
            day = mod.as_of_date()
            return datetime(day.year, day.month, day.day, tzinfo=timezone.utc).date().isoformat()
        finally:
            os.environ.pop(pipeline_dates.AS_OF_ENV, None)

    def test_every_fetcher_anchors_its_window_to_as_of_date(self):
        for name in self.FETCHERS:
            with self.subTest(fetcher=name):
                self.assertEqual(self._window_start(name, "2026-09-10"), "2026-09-10")

    def test_no_fetcher_still_anchors_its_window_to_the_wall_clock(self):
        """Guards the specific line that regressed, so a future edit that
        reintroduces now_utc.replace(...) as the window anchor fails here."""
        repo_scripts = REPO / "scripts"
        for name in self.FETCHERS:
            with self.subTest(fetcher=name):
                src = (repo_scripts / f"{name}.py").read_text()
                self.assertNotIn("from_dt   = now_utc.replace", src)
                self.assertNotIn("from_dt      = now_utc.replace", src)
                self.assertIn("as_of_date()", src)

    def test_blank_as_of_date_means_et_today(self):
        """Production leaves AS_OF_DATE unset; that is the Boston calendar day."""
        os.environ.pop(pipeline_dates.AS_OF_ENV, None)
        self.assertEqual(pipeline_dates.as_of_date(), pipeline_dates.today_et())


class TestArchiveKeyedOnRunDay(unittest.TestCase):
    """Run #610 replayed 2026-09-10 just after midnight UTC and filed its post as
    2026-09-11.json while its trace went to 2026-09-10.evals.json — the post
    archive derived its name from the wall-clock generated_at, the evals doc from
    as_of_iso(). A replay that does not overwrite the day it replayed is not a
    replay."""

    def _run(self, tmpdir, as_of, generated_at):
        os.environ[pipeline_dates.AS_OF_ENV] = as_of
        try:
            publish.archive_dan_output(
                {"headline": "h", "morning_brew": ["p"], "news_digest": [],
                 "generated_at": generated_at},
                archive_dir=Path(tmpdir),
            )
        finally:
            os.environ.pop(pipeline_dates.AS_OF_ENV, None)
        return sorted(p.name for p in Path(tmpdir).glob("*.json"))

    def test_post_and_evals_agree_across_the_utc_boundary(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            names = self._run(tmp, "2026-09-10", "2026-09-11T00:15:57+00:00")
            self.assertEqual(names, ["2026-09-10.json"])

    def test_generated_at_is_still_recorded_in_the_payload(self):
        """Only the filename changes — the timestamp itself stays truthful."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self._run(tmp, "2026-09-10", "2026-09-11T00:15:57+00:00")
            written = json.loads((Path(tmp) / "2026-09-10.json").read_text())
            self.assertEqual(written["generated_at"], "2026-09-11T00:15:57+00:00")

    def test_missing_generated_at_still_archives_under_the_run_day(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[pipeline_dates.AS_OF_ENV] = "2026-09-10"
            try:
                publish.archive_dan_output(
                    {"headline": "h", "morning_brew": ["p"], "news_digest": []},
                    archive_dir=Path(tmp),
                )
            finally:
                os.environ.pop(pipeline_dates.AS_OF_ENV, None)
            self.assertTrue((Path(tmp) / "2026-09-10.json").exists())


class TestEspnUserAgent(unittest.TestCase):
    """Run #611: every ESPN roster and draft endpoint returned HTTP 403, while
    news/scoreboard/schedule on the same host in the same run returned 200. The
    only difference was the User-Agent — the two 403'd scripts sent a fake
    browser string, the working ones an honest bot identifier with a contact URL."""

    def test_roster_and_draft_no_longer_spoof_a_browser(self):
        """Assert the header actually sent, not the source text — the source
        also explains the bug, and a comment is not a request header."""
        import importlib
        for name in ("fetch_roster", "fetch_draft"):
            with self.subTest(script=name):
                agent = importlib.import_module(name).USER_AGENT
                self.assertFalse(agent.startswith("Mozilla"), agent)
                self.assertIn("+https://", agent)

    def test_every_espn_fetcher_identifies_itself_with_a_contact_url(self):
        for name in ("fetch_roster", "fetch_draft", "fetch_nfl",
                     "fetch_nba", "fetch_mlb", "fetch_nhl"):
            with self.subTest(script=name):
                src = (REPO / "scripts" / f"{name}.py").read_text()
                self.assertIn("github.com/goodvibes413/boston-dans-hub", src)


class TestRosterFetchFailureIsNotAnEmptyRoster(unittest.TestCase):
    """An unreachable roster and a genuinely empty one used to write the same
    thing — an empty list and exit 0. Rule 11 then read "not in the roster" off a
    roster that had never loaded, which is how A.J. Brown became an off-roster
    Patriot."""

    def _run(self, fetch_results, tmp):
        """Drive fetch_roster.main() with fetch_json stubbed per URL."""
        import importlib
        mod = importlib.import_module("fetch_roster")
        real_fetch, real_out = mod.fetch_json, mod.OUTPUT_PATH
        mod.fetch_json = lambda url: fetch_results.get(
            next((k for k in fetch_results if k in url), None))
        mod.OUTPUT_PATH = Path(tmp) / "boston_roster.json"
        try:
            rc = mod.main()
            return rc, json.loads(mod.OUTPUT_PATH.read_text())
        finally:
            mod.fetch_json, mod.OUTPUT_PATH = real_fetch, real_out

    NHL_OK = {"forwards": [{"firstName": {"default": "Test"},
                            "lastName": {"default": "Player"},
                            "positionCode": "C"}]}

    def test_failed_team_is_recorded_as_not_fetched(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self._run({"nhle.com": self.NHL_OK}, tmp)   # all ESPN None
            self.assertEqual(out["fetch_ok"]["patriots"], False)
            self.assertEqual(out["fetch_ok"]["bruins"], True)
            self.assertEqual(out["rosters"]["patriots"], [])
            # Partial failure still publishes: the teams that did load are usable.
            self.assertEqual(rc, 0)

    def test_total_failure_exits_non_zero(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self._run({}, tmp)
            self.assertEqual(rc, 1)
            self.assertTrue(all(v is False for v in out["fetch_ok"].values()))

    def test_success_records_fetch_ok_true(self):
        import tempfile
        espn = {"athletes": [{"items": [
            {"fullName": "Real Player", "position": {"abbreviation": "WR"}}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self._run(
                {"football": espn, "basketball": espn, "baseball": espn,
                 "nhle.com": self.NHL_OK}, tmp)
            self.assertEqual(rc, 0)
            self.assertTrue(all(out["fetch_ok"].values()))
            self.assertEqual(out["rosters"]["patriots"][0]["name"], "Real Player")


class TestJudgeAndGeneratorSeeTheSameRoster(unittest.TestCase):
    """generate_rant.py injects roster["rosters"]; the judge injected the whole
    file, so rule 11 -- "a player NOT in source_data.rosters" -- was reading
    {generated_at, rosters, fetch_ok} and finding no players under any team. The
    disagreement was invisible while the ESPN 403 kept every list empty (both
    shapes read as "no players") and started producing false positives the moment
    run #612 populated them: A.J. Brown was flagged off-roster by the same run
    whose log lists "A.J. Brown (WR)" on the Patriots."""

    FILE_SHAPE = {
        "generated_at": "2026-09-11T03:17:18Z",
        "rosters": {"patriots": [{"name": "A.J. Brown", "position": "WR"}],
                    "celtics": []},
        "fetch_ok": {"patriots": True, "celtics": False},
    }

    def test_the_inner_map_is_what_reaches_the_judge(self):
        mapped = safety_judge._roster_map(self.FILE_SHAPE)
        self.assertEqual(mapped["patriots"][0]["name"], "A.J. Brown")
        self.assertNotIn("generated_at", mapped)
        self.assertNotIn("fetch_ok", mapped)

    def test_it_matches_what_generate_rant_injects(self):
        self.assertEqual(safety_judge._roster_map(self.FILE_SHAPE),
                         self.FILE_SHAPE["rosters"])

    def test_already_flat_and_unreadable_files_survive(self):
        flat = {"patriots": [{"name": "X"}]}
        self.assertEqual(safety_judge._roster_map(flat), flat)
        for junk in ({}, None, [], "nope"):
            with self.subTest(junk=junk):
                self.assertEqual(safety_judge._roster_map(junk), {})


class TestRule11GuardsPerTeam(unittest.TestCase):
    def test_prompt_tells_the_judge_to_skip_a_team_with_no_roster(self):
        prompt = safety_judge.JUDGE_PROMPT
        self.assertIn("SKIP THIS CHECK PER TEAM", prompt)
        self.assertIn("rosters_fetch_ok", prompt)

    def test_rule_15_scope_points_elsewhere_for_other_errors(self):
        """#610 cited rule 15 for what it called a cross-team confusion."""
        prompt = safety_judge.JUDGE_PROMPT
        self.assertIn("SCOPE", prompt)
        self.assertIn("that is rule 13", prompt)


class TestStructuredFlags(unittest.TestCase):
    """Flags carried their rule number in free prose, and the dashboard,
    the 5-day aggregate and the correction prompt each substring-guessed it."""

    def test_rule_comes_from_the_field_not_the_prose(self):
        flag = safety_judge.make_flag(13, "this text mentions rule 7 and rule 8")
        self.assertEqual(safety_judge.flag_rule(flag), 13)

    def test_legacy_string_flags_still_resolve(self):
        """Archived evals files predate the schema and the dashboard reads back
        five days, so both shapes must work."""
        cases = [
            ("rule 11: off-roster player - A.J. Brown", 11),
            ("phantom game: output claims redsox has a game today", 15),
            ("repetition: formulaic paragraph opener", 10),
            ("coverage window: the redsox played Baltimore", 12),
            ("something nobody anticipated", None),
        ]
        for text, expected in cases:
            with self.subTest(text=text[:30]):
                self.assertEqual(safety_judge.flag_rule(text), expected)
                self.assertEqual(safety_judge.flag_text(text), text)

    def test_unknown_rule_numbers_fall_into_the_unclassified_bucket(self):
        for bad in (99, -1, "seven", None):
            with self.subTest(rule=bad):
                self.assertEqual(safety_judge.make_flag(bad, "d")["rule"],
                                 safety_judge.UNCLASSIFIED_RULE)

    def test_normalize_accepts_both_shapes_and_rejects_junk(self):
        out = safety_judge.normalize_flags(
            [{"rule": 7, "detail": "a"}, "rule 10: b", {"detail": "c"}])
        self.assertEqual([f["rule"] for f in out], [7, 10, safety_judge.UNCLASSIFIED_RULE])
        self.assertEqual(safety_judge.normalize_flags("not a list"), [])
        self.assertEqual(safety_judge.normalize_flags(None), [])

    def test_flag_line_names_the_rule_for_the_correction_prompt(self):
        line = safety_judge.flag_line(safety_judge.make_flag(15, "claims a game today"))
        self.assertEqual(line, "rule 15 (Phantom scheduled game): claims a game today")

    def test_unclassified_flag_renders_as_bare_detail(self):
        line = safety_judge.flag_line(
            safety_judge.make_flag(safety_judge.UNCLASSIFIED_RULE, "judge skipped"))
        self.assertEqual(line, "judge skipped")

    def test_response_schema_constrains_the_shape_the_prompt_asks_for(self):
        schema = safety_judge.JUDGE_RESPONSE_SCHEMA
        item = schema["properties"]["flags"]["items"]
        self.assertEqual(sorted(item["required"]), ["detail", "rule"])
        self.assertEqual(item["properties"]["rule"]["type"], "integer")
        self.assertIn("medium", schema["properties"]["severity"]["enum"])

    def test_unclassified_is_not_published_as_a_rubric_row(self):
        self.assertIn(safety_judge.UNCLASSIFIED_RULE, safety_judge.RULE_TITLES)
        src = (REPO / "scripts" / "publish.py").read_text()
        self.assertIn("if n != UNCLASSIFIED_RULE", src)


class TestCorrectionPromptNamesTheRule(unittest.TestCase):
    def test_notes_render_structured_flags_not_dict_reprs(self):
        captured = {}

        class _Result:
            returncode = 0

        def fake_run(cmd, env=None, **kw):
            captured["notes"] = env["CORRECTION_NOTES"]
            return _Result()

        real = publish.subprocess.run
        publish.subprocess.run = fake_run
        try:
            publish.regenerate_with_correction(
                [safety_judge.make_flag(15, "claims a game today")])
        finally:
            publish.subprocess.run = real
        self.assertIn("rule 15 (Phantom scheduled game): claims a game today",
                      captured["notes"])
        self.assertNotIn("{'rule'", captured["notes"])


class TestPhantomGameSeverity(unittest.TestCase):
    def test_medium_floor_beats_low_but_never_downgrades_high(self):
        self.assertEqual(safety_judge._at_least("low", "medium"), "medium")
        self.assertEqual(safety_judge._at_least("medium", "medium"), "medium")
        self.assertEqual(safety_judge._at_least("high", "medium"), "high")
        self.assertEqual(safety_judge._at_least(None, "medium"), "medium")
        self.assertEqual(safety_judge._at_least("nonsense", "medium"), "medium")


class TestJudgeReadsTheSchedule(unittest.TestCase):
    """The gap that let the bug through was structural: the schedule generate_rant
    already had simply never reached the judge. Assert the wiring, not the prose."""

    def test_schedule_path_env_var_is_honoured(self):
        self.assertTrue(hasattr(safety_judge, "DEFAULT_SCHEDULE"))
        self.assertEqual(safety_judge.DEFAULT_SCHEDULE.name, "upcoming_schedule.json")

    def test_rule_15_exists_and_is_titled(self):
        self.assertIn(15, safety_judge.RULE_TITLES)
        self.assertIn("15.", safety_judge.JUDGE_PROMPT)
        self.assertIn("UPCOMING_SCHEDULE", safety_judge.JUDGE_PROMPT)


class TestFixtureSchedulesReachTheGenerator(unittest.TestCase):
    """eval_voice.py used to write '{"games": []}' for every fixture, so no
    fixture could reproduce a phantom-game claim even in principle."""

    def test_split_fixture_returns_the_fixtures_schedule(self):
        from eval_voice import split_fixture
        fixture = {
            "rolling_7day": {"days": []},
            "upcoming_schedule": {"games": [{"sport": "MLB", "team": "redsox",
                                             "date": "2026-09-11"}]},
        }
        schedule = split_fixture(fixture)[8]
        self.assertEqual(schedule["games"][0]["date"], "2026-09-11")

    def test_fixture_without_a_schedule_still_gets_an_empty_stub(self):
        from eval_voice import split_fixture
        self.assertEqual(split_fixture({"rolling_7day": {}})[8], {"games": []})
        self.assertEqual(split_fixture({"days": []})[8], {"games": []})

    def test_phantom_game_fixture_has_no_game_on_its_pinned_today(self):
        fixture = json.loads(
            (REPO / "evals" / "fixtures" / "schedule_phantom_game.json").read_text())
        today = fixture["today"]
        games = fixture["upcoming_schedule"]["games"]
        self.assertTrue(games, "fixture needs games or the check disables itself")
        self.assertEqual([g for g in games if g["date"] == today], [])
        self.assertTrue([g for g in games if g["team"] == "redsox"],
                        "fixture needs a later Red Sox game so the off day is provable")


class TestPublishedPostCarriesItsDay(unittest.TestCase):
    """Run #614 replayed 2026-09-10 at 03:34 UTC on the 11th. Everything the run
    wrote was keyed 2026-09-10 -- the post archive, the evals trace, the picker's
    available_dates -- except daily_output.json, which carried no day at all. The
    frontend inferred one from generated_at, got 2026-09-11, and asked the
    archive picker for a pill no run had ever produced: no active pill, no button
    for the post on screen, and a Friday date line over Thursday's brew."""

    def _publish(self, as_of, payload):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "daily_output.json"
            real = publish.PUBLISHED_OUTPUT_PATH
            publish.PUBLISHED_OUTPUT_PATH = out
            os.environ[pipeline_dates.AS_OF_ENV] = as_of
            try:
                self.assertTrue(publish.publish_output(dict(payload)))
                return json.loads(out.read_text())
            finally:
                publish.PUBLISHED_OUTPUT_PATH = real
                os.environ.pop(pipeline_dates.AS_OF_ENV, None)

    def test_the_day_stamped_is_the_run_day_not_the_wall_clock(self):
        written = self._publish(
            "2026-09-10",
            {"headline": "h", "generated_at": "2026-09-11T03:34:55+00:00"},
        )
        self.assertEqual(written["date"], "2026-09-10")

    def test_generated_at_is_left_alone(self):
        """publish_fallback() ages content off generated_at — it has to stay
        wall clock, which is exactly why it cannot double as the run day."""
        written = self._publish(
            "2026-09-10",
            {"headline": "h", "generated_at": "2026-09-11T03:34:55+00:00"},
        )
        self.assertEqual(written["generated_at"], "2026-09-11T03:34:55+00:00")

    def test_the_stamp_matches_the_key_the_archive_picker_uses(self):
        """archive_dan_output() and the docs export both key on as_of_iso(); a
        post filed under one day and served under another is the whole bug."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[pipeline_dates.AS_OF_ENV] = "2026-09-10"
            try:
                payload = {"headline": "h", "morning_brew": ["p"], "news_digest": [],
                           "generated_at": "2026-09-11T03:34:55+00:00"}
                publish.stamp_run_date(payload)
                publish.archive_dan_output(payload, archive_dir=Path(tmp))
            finally:
                os.environ.pop(pipeline_dates.AS_OF_ENV, None)
            self.assertEqual([p.stem for p in Path(tmp).glob("*.json")], [payload["date"]])

    def test_a_stale_republish_is_stamped_with_the_day_it_is_served_as(self):
        """Stale content is filed under today by publish_evals_to_docs(), so the
        payload has to agree — _stale is what tells the reader it is recycled."""
        written = self._publish(
            "2026-09-11",
            {"headline": "h", "date": "2026-09-10", "_stale": True,
             "generated_at": "2026-09-10T08:00:00+00:00"},
        )
        self.assertEqual(written["date"], "2026-09-11")

    def test_every_publish_path_goes_through_the_stamp(self):
        """A path that calls write_json(PUBLISHED_OUTPUT_PATH, ...) directly is a
        path whose post the archive picker cannot find."""
        src = (REPO / "scripts" / "publish.py").read_text()
        stray = [ln.strip() for ln in src.splitlines()
                 if "write_json(PUBLISHED_OUTPUT_PATH" in ln]
        self.assertEqual(
            stray, ["return write_json(PUBLISHED_OUTPUT_PATH, stamp_run_date(output), label=label)"])


class TestPostRetentionCountsPostsOnly(unittest.TestCase):
    """ARCHIVE_RETENTION_DAYS is 9 so generate_rant.py's 5-day readback has room
    to spare. The prune globbed "*.json", which also matches "<date>.evals.json",
    so it counted every day twice and spent half its budget evicting eval traces
    archive_evals() already prunes on its own window. Nine days of retention
    bought four and a half days of posts — under the five that are read back, and
    one pill short in the archive picker."""

    def _archive_dir(self, tmp, days):
        for i in range(days):
            day = f"2026-09-{i + 1:02d}"
            (Path(tmp) / f"{day}.json").write_text("{}")
            (Path(tmp) / f"{day}.evals.json").write_text("{}")
        return Path(tmp)

    def test_a_full_window_of_posts_survives_its_own_eval_traces(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = self._archive_dir(tmp, publish.ARCHIVE_RETENTION_DAYS)
            os.environ[pipeline_dates.AS_OF_ENV] = "2026-09-20"
            try:
                publish.archive_dan_output(
                    {"headline": "h", "morning_brew": ["p"], "news_digest": []},
                    archive_dir=d,
                )
            finally:
                os.environ.pop(pipeline_dates.AS_OF_ENV, None)
            posts = sorted(p.stem for p in d.glob("*.json") if ".evals" not in p.name)
            self.assertEqual(len(posts), publish.ARCHIVE_RETENTION_DAYS)
            self.assertEqual(posts[0], "2026-09-02", "oldest post, not an eval trace")

    def test_the_readback_window_still_fits_after_a_prune(self):
        self.assertGreaterEqual(publish.ARCHIVE_RETENTION_DAYS, publish.DAN_MEMORY_DAYS)

    def test_eval_traces_are_left_to_their_own_prune(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = self._archive_dir(tmp, publish.ARCHIVE_RETENTION_DAYS)
            os.environ[pipeline_dates.AS_OF_ENV] = "2026-09-20"
            try:
                publish.archive_dan_output(
                    {"headline": "h", "morning_brew": ["p"], "news_digest": []},
                    archive_dir=d,
                )
            finally:
                os.environ.pop(pipeline_dates.AS_OF_ENV, None)
            self.assertEqual(len(list(d.glob("*.evals.json"))),
                             publish.ARCHIVE_RETENTION_DAYS)


class TestArchivePickerAlwaysHasTodaysPill(unittest.TestCase):
    """The picker is built from the evals index, so a day that publishes a post
    but files no trace (stale, fallback, an index write that lost a race) left
    the reader with no button for the post in front of them."""

    def test_the_active_date_is_folded_into_the_pill_list(self):
        src = (REPO / "docs" / "index.html").read_text()
        self.assertIn(
            "[...new Set([...evalsIndex.available_dates, ...(activeDate ? [activeDate] : [])])]",
            src)

    def test_the_frontend_reads_the_stamped_day_before_generated_at(self):
        src = (REPO / "docs" / "index.html").read_text()
        fn = src[src.index("function getTodayISO("):]
        fn = fn[:fn.index("\n")]
        self.assertLess(fn.index("data.date"), fn.index("data.generated_at"))


class TestRecentMemoryExcludesLaterDays(unittest.TestCase):
    """A replay of 2026-11-23 must not read the 2026-11-24 archive as memory."""

    def test_only_days_before_the_run_day_are_loaded(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for d in ("2026-11-22", "2026-11-23", "2026-11-24"):
                (tmp / f"{d}.json").write_text(json.dumps({"headline": d}))
            os.environ[pipeline_dates.AS_OF_ENV] = "2026-11-23"
            try:
                got = generate_rant.load_recent_dan_output(tmp)
            finally:
                os.environ.pop(pipeline_dates.AS_OF_ENV, None)
        self.assertEqual([e["date"] for e in got], ["2026-11-22"])


class TestFreshnessGateReadsTheRunDay(unittest.TestCase):
    """The gate that decides whether a scheduled run does any work keyed on
    generated_at, and that cost the whole of 2026-09-11: run #615 replayed 09-10
    at 03:34 UTC on the 11th, the gate read that timestamp as "the 11th is
    already published", and runs #616-#620 each skipped in nine seconds. The day
    never ran. The gate was a heredoc inside the workflow until 2026-12-09; it is
    scripts/freshness_gate.py now, so it can run against a fixed clock."""

    def setUp(self):
        self.gate = (REPO / "scripts" / "freshness_gate.py").read_text()

    def test_the_workflow_runs_the_gate_first(self):
        wf = (REPO / ".github" / "workflows" / "morning_brew.yml").read_text()
        step = wf.split("Skip if today's content already published", 1)[1].split("- name:", 1)[0]
        self.assertIn("id: freshness", step)
        self.assertIn("run: python3 scripts/freshness_gate.py", step)

    def test_the_stamped_day_is_read_before_the_wall_clock(self):
        self.assertLess(self.gate.index('data.get("date")'),
                        self.gate.index('data.get("generated_at")'))

    def test_generated_at_survives_as_the_fallback_for_older_payloads(self):
        """Read as the Boston day: 02:00 UTC on the 4th is 9 PM ET on the 3rd."""
        import freshness_gate
        from datetime import timezone as tz
        r = freshness_gate.decide({"generated_at": "2026-12-04T02:00:00+00:00"},
                                  datetime(2026, 12, 4, 15, 0, tzinfo=tz.utc))
        self.assertEqual(r["published_day"], "2026-12-03")
        self.assertFalse(r["skip"])

    def test_a_pinned_replay_is_judged_against_the_day_it_replays(self):
        """Without this an AS_OF_DATE replay is compared to the wall clock, which
        is the same conflation one level up."""
        import freshness_gate
        from datetime import timezone as tz
        r = freshness_gate.decide({"date": "2026-12-01", "generated_at": "2026-12-09T20:00:00+00:00"},
                                  datetime(2026, 12, 9, 20, 5, tzinfo=tz.utc), as_of="2026-12-01")
        self.assertEqual(r["run_day"], "2026-12-01")
        self.assertTrue(r["skip"])
        self.assertIn("run_day = as_of or today_et(now).isoformat()", self.gate)

    def _run_gate(self, payload):
        """Run the gate script against a payload; True means it skipped."""
        import shutil, subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "scripts").mkdir()
            for name in ("pipeline_dates.py", "freshness_gate.py"):
                shutil.copy(REPO / "scripts" / name, tmp / "scripts")
            (tmp / "docs" / "data").mkdir(parents=True)
            (tmp / "docs" / "data" / "daily_output.json").write_text(json.dumps(payload))
            out = tmp / "gh_output"
            out.write_text("")
            env = {k: v for k, v in os.environ.items()
                   if k not in ("AS_OF_DATE", "FORCE", "OUTPUT_PATH", "GITHUB_STEP_SUMMARY")}
            env["GITHUB_OUTPUT"] = str(out)
            subprocess.run([sys.executable, "scripts/freshness_gate.py"], cwd=tmp, env=env,
                           check=True, capture_output=True)
            return "skip=true" in out.read_text()

    def test_a_real_publish_for_today_still_skips(self):
        from datetime import datetime, timezone
        today = pipeline_dates.today_et().isoformat()
        self.assertTrue(self._run_gate({
            "date": today, "generated_at": datetime.now(timezone.utc).isoformat()}))

    def test_a_post_filed_before_its_day_began_in_boston_does_not_block_it(self):
        """2026-11-23: a delayed slot at 01:56 UTC (8:56 PM ET Monday) filed
        "2026-11-24" while Monday's games were still on. That post must not
        make Tuesday's real 03:00 ET run skip."""
        from datetime import datetime, time, timedelta
        today = pipeline_dates.today_et()
        evening_before = datetime.combine(today - timedelta(days=1), time(20, 56),
                                          tzinfo=pipeline_dates.ET)
        self.assertFalse(self._run_gate({
            "date": today.isoformat(), "generated_at": evening_before.isoformat()}))

    def test_an_unpinned_run_never_rolls_the_site_back_a_day(self):
        """Between a premature post and its day starting in ET, a late slot must
        not re-run the previous day over it."""
        from datetime import timedelta
        tomorrow = (pipeline_dates.today_et() + timedelta(days=1)).isoformat()
        self.assertTrue(self._run_gate({"date": tomorrow,
                                        "generated_at": "2026-01-01T00:00:00+00:00"}))

    def test_the_day_the_gate_compares_is_the_day_publish_stamps(self):
        """One key across the gate, the payload and the archive picker."""
        self.assertIn('output["date"] = as_of_iso()',
                      (REPO / "scripts" / "publish.py").read_text())


def season_current_redsox(**race_overrides):
    """A season_current.json entry for a Red Sox side holding a wild card."""
    race = {
        "phase": "stretch_run", "games_remaining": 21, "race_status": "in_position",
        "division_rank": 3, "division_games_back": 8.0,
        "wild_card_rank": 2, "wild_card_games_up": 5.5,
        "magic_number": 16, "closest_chaser": "Cleveland Guardians",
    }
    race.update(race_overrides)
    return {"redsox": {"status": "regular_season", "summary": "79-62",
                       "division": "American League East", "playoff_race": race}}


class TestPlayoffRaceReachesTheSite(unittest.TestCase):
    """build_playoff_race has computed a correct race block since the stretch-run
    work shipped, but it went only to Gemini's prompt and the safety judge.
    Nothing from season_current.json reached docs/data/daily_output.json, so the
    site could not show the pennant race Dan was writing about."""

    def attach(self, season_current, payload=None):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            sc = Path(tmp) / "season_current.json"
            if season_current is not None:
                sc.write_text(season_current if isinstance(season_current, str)
                              else json.dumps(season_current))
            real = publish.SEASON_CURRENT_PATH
            publish.SEASON_CURRENT_PATH = sc
            try:
                return publish.attach_playoff_race(dict(payload or {"headline": "h"}))
            finally:
                publish.SEASON_CURRENT_PATH = real

    def test_a_contending_block_is_published(self):
        out = self.attach(season_current_redsox())
        self.assertEqual(out["playoff_race"]["redsox"]["race_status"], "in_position")
        self.assertEqual(out["playoff_race"]["redsox"]["magic_number"], 16)

    def test_display_context_rides_along_from_the_parent_entry(self):
        """Record and division live on the season_current entry, not the race
        block, and the rail card needs both."""
        block = self.attach(season_current_redsox())["playoff_race"]["redsox"]
        self.assertEqual(block["record"], "79-62")
        self.assertEqual(block["division"], "American League East")
        self.assertEqual(block["team"], "Red Sox")

    def test_cushion_and_deficit_keep_their_names_through_the_publisher(self):
        """The widget reads the field name to know which way the number points.
        A passthrough that renamed or merged them would invert the standings."""
        holding = self.attach(season_current_redsox())["playoff_race"]["redsox"]
        self.assertEqual(holding["wild_card_games_up"], 5.5)
        self.assertNotIn("wild_card_games_back", holding)


class TestOnlyContendersGetAPlayoffSection(unittest.TestCase):
    """The whole point of the widget is that it is not on the page in April, or
    in September for a team that is alive on paper only. playing_out_the_string
    is not a run."""

    attach = TestPlayoffRaceReachesTheSite.attach

    def test_playing_out_the_string_is_not_published(self):
        out = self.attach(season_current_redsox(race_status="playing_out_the_string"))
        self.assertNotIn("playoff_race", out)

    def test_every_contending_tier_is_published(self):
        for tier in ("clinched", "clinch_watch", "in_position", "chasing"):
            with self.subTest(tier=tier):
                out = self.attach(season_current_redsox(race_status=tier))
                self.assertIn("playoff_race", out, tier)

    def test_no_race_block_at_all_publishes_nothing(self):
        """Outside the stretch-run window fetch_season_memory omits the key."""
        out = self.attach({"redsox": {"status": "regular_season", "summary": "22-18"}})
        self.assertNotIn("playoff_race", out)

    def test_the_publishers_tiers_match_the_fetchers(self):
        """Two hand-maintained copies of one tier list is how contradictions
        ship. Every tier publish.py accepts must be one build_playoff_race can
        actually produce."""
        produced = {"clinched", "clinch_watch", "in_position", "chasing",
                    "playing_out_the_string"}
        self.assertTrue(publish.CONTENDING_TIERS < produced)


class TestStalePlayoffRaceIsNeverRepublished(unittest.TestCase):
    """publish_fallback reuses yesterday's payload verbatim. An attach that only
    ever wrote would leave last week's magic number on the page as today's --
    worse than showing nothing, because it reads as current."""

    attach = TestPlayoffRaceReachesTheSite.attach
    STALE = {"headline": "h", "playoff_race": {"redsox": {"magic_number": 99,
                                                          "race_status": "in_position"}}}

    def test_the_key_is_dropped_when_the_team_stops_contending(self):
        out = self.attach(season_current_redsox(race_status="playing_out_the_string"),
                          payload=self.STALE)
        self.assertNotIn("playoff_race", out)

    def test_the_key_is_dropped_when_season_current_is_missing(self):
        out = self.attach(None, payload=self.STALE)
        self.assertNotIn("playoff_race", out)

    def test_the_key_is_dropped_when_season_current_is_malformed(self):
        """Never raises: no widget is the pre-existing behaviour, and a bad
        standings file must never block a publish."""
        out = self.attach("{ not json", payload=self.STALE)
        self.assertNotIn("playoff_race", out)

    def test_a_fresh_block_replaces_the_stale_one(self):
        out = self.attach(season_current_redsox(), payload=self.STALE)
        self.assertEqual(out["playoff_race"]["redsox"]["magic_number"], 16)


class TestPlayoffRaceSurvivesThePublishPaths(unittest.TestCase):
    """A publish path that skips the attach ships a page with no widget on a day
    the team is in the race -- or, on the stale path, yesterday's standings."""

    def setUp(self):
        self.src = (REPO / "scripts" / "publish.py").read_text()

    def test_every_season_type_patch_is_followed_by_the_race_attach(self):
        """Both enrich the published doc from season_current.json, so they
        belong on the same paths. Pairing them makes a missed path visible."""
        lines = [ln.strip() for ln in self.src.split("\n")]
        for i, ln in enumerate(lines):
            if ln == "output = patch_box_score_season_types(output)":
                self.assertEqual(lines[i + 1], "output = attach_playoff_race(output)",
                                 f"publish path at line {i + 1} skips the race attach")
        # 2: PASS and best-attempt. The judge-unavailable path no longer
        # publishes the draft (it republishes stale, which refreshes the race
        # separately -- see test_the_stale_path_refreshes_the_race).
        self.assertEqual(lines.count("output = patch_box_score_season_types(output)"), 2)

    def test_the_stale_path_refreshes_the_race(self):
        self.assertIn("stale = attach_playoff_race(stale)", self.src)

    def test_todays_post_snapshot_carries_the_race(self):
        """docs/data/posts/<date>.json whitelists its fields; a key left out of
        slim_today vanishes from the archive picker."""
        self.assertIn('"playoff_race": today_data.get("playoff_race")', self.src)

    def test_healthcheck_does_not_require_the_key(self):
        """It is absent most of the year by design. Requiring it would fail the
        nightly run on every day nobody is in a race."""
        self.assertNotIn("playoff_race",
                         (REPO / "scripts" / "healthcheck.py").read_text())


class TestPlayoffPushWidgetIsWiredIn(unittest.TestCase):
    """docs/index.html holds the whole live frontend inline (app.js/style.css are
    the dead Varsity Press build), and it has no JS test runner -- so these are
    text assertions, in the style of the archive-picker tests above."""

    def setUp(self):
        self.src = (REPO / "docs" / "index.html").read_text()

    def test_the_widget_is_built_from_the_published_key(self):
        self.assertIn("buildPlayoffPushWidget(data.playoff_race)", self.src)

    def test_the_widget_outranks_the_scoreboard_in_the_rail(self):
        self.assertLess(self.src.index("${playoffHtml}"),
                        self.src.index("${scoreboardHtml}"))

    def test_the_card_has_a_mobile_order(self):
        """Under 767px the columns become display:contents and children are
        placed by explicit order. A card without one defaults to 0 and lands
        above the hero date."""
        mobile = self.src.split("@media (max-width: 767px)")[1]
        self.assertIn(".widget.playoff-push { order: 3; }", mobile)

    def test_the_cards_below_it_were_renumbered(self):
        """Inserting at 3 without pushing the rest down puts the new card and
        the scoreboard on the same order value, and the tie breaks on DOM
        order -- which is the rail, not the mobile stack."""
        mobile = self.src.split("@media (max-width: 767px)")[1]
        for cls, n in ((r"\.widget\.playoff-push", 3), (r"\.widget\.scoreboard", 4),
                       (r"\.widget\.pulse", 5), (r"\.schedule-section", 6),
                       (r"\.widget\#news", 7)):
            with self.subTest(selector=cls):
                self.assertRegex(mobile, cls + r"\s*{ order: " + str(n) + ";")

    def test_the_tiers_the_widget_draws_match_the_ones_published(self):
        """The RACE_LABELS lookup is the widget's own gate. A tier publish.py
        sends that the page has no label for would render a blank card."""
        labels = self.src.split("const RACE_LABELS = {")[1].split("};")[0]
        for tier in publish.CONTENDING_TIERS:
            self.assertIn(tier + ":", labels)

    def test_playing_out_the_string_has_no_label(self):
        labels = self.src.split("const RACE_LABELS = {")[1].split("};")[0]
        self.assertNotIn("playing_out_the_string", labels)


class TestGameDayCoverage(unittest.TestCase):
    """The 2026-09-20 bug: Steelers at Patriots kicked off at 1:00 PM ET and the
    published brew was three Red Sox paragraphs that never mentioned football.
    upcoming_schedule.json had the game. Nothing in the pipeline asked whether
    the post used it — rule 12 only looks at games already PLAYED, and an NFL
    team has not played on the morning of its own game."""

    TODAY = "2026-09-20"

    SOX_ONLY = [
        "I am still trying to wrap my head around last night, because blowing a "
        "game like that when Bello is dealing is pure torture.",
        "Watching the bullpen surrender the lead in the ninth felt like a punch "
        "to the gut, and the wild card math is getting tighter by the day.",
        "We have to shake it off and get back on the field this afternoon in "
        "Tampa to salvage something from this weekend.",
    ]

    def _post(self, paragraphs, headline="Red Sox heartbreaker in Tampa"):
        return {"headline": headline, "morning_brew": list(paragraphs)}

    def _schedule(self, *entries, from_date=None):
        """entries: (team, sport, date, home_team, away_team)"""
        sched = {"games": [
            {"sport": sport, "team": team, "date": day,
             "home_team": home, "away_team": away, "time_et": "1:00 PM ET"}
            for team, sport, day, home, away in entries
        ]}
        if from_date:
            sched["from_date"] = from_date
        return sched

    PATS_TODAY = ("patriots", "NFL", TODAY,
                  "New England Patriots", "Pittsburgh Steelers")
    SOX_TODAY = ("redsox", "MLB", TODAY,
                 "Tampa Bay Rays", "Boston Red Sox")

    def test_the_published_2026_09_20_brew_is_flagged(self):
        flags = safety_judge.detect_gameday_omission(
            self._post(self.SOX_ONLY),
            self._schedule(self.PATS_TODAY, self.SOX_TODAY),
            self.TODAY,
        )
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("patriots", flags[0])
        self.assertIn("Pittsburgh Steelers", flags[0])

    def test_a_patriots_beat_clears_it(self):
        brew = self.SOX_ONLY + [
            "Kickoff is at one and I have not slept. The Pats have not stopped the "
            "run since Week 1 and this is a bad week to start figuring it out."
        ]
        self.assertEqual(
            safety_judge.detect_gameday_omission(
                self._post(brew),
                self._schedule(self.PATS_TODAY, self.SOX_TODAY),
                self.TODAY),
            [],
        )

    def test_the_venue_counts_as_naming_the_team(self):
        """"Foxborough" identifies the Patriots as surely as "Pats" does — this
        check asks whether the game exists in the post at all, not how it is
        phrased."""
        brew = self.SOX_ONLY + [
            "Everything else in this town stops at one o'clock, because there is "
            "football in Foxborough and Pittsburgh is in town."
        ]
        self.assertEqual(
            safety_judge.detect_gameday_omission(
                self._post(brew),
                self._schedule(self.PATS_TODAY, self.SOX_TODAY),
                self.TODAY),
            [],
        )

    def test_no_game_today_never_flags(self):
        """The Patriots play next Sunday. A Tuesday brew owes them nothing."""
        self.assertEqual(
            safety_judge.detect_gameday_omission(
                self._post(self.SOX_ONLY),
                self._schedule(("patriots", "NFL", "2026-09-27",
                                "Jacksonville Jaguars", "New England Patriots"),
                               self.SOX_TODAY),
                self.TODAY),
            [],
        )

    def test_empty_schedule_is_a_fetch_failure_not_a_quiet_day(self):
        """Same reasoning as the phantom-game check: fetch_schedule.py drops a
        team whose file is missing, so an absent schedule proves nothing."""
        for schedule in ({}, {"games": []}, None, []):
            with self.subTest(schedule=schedule):
                self.assertEqual(
                    safety_judge.detect_gameday_omission(
                        self._post(self.SOX_ONLY), schedule, self.TODAY),
                    [],
                )

    def test_a_day_before_the_schedule_window_is_not_audited(self):
        """The fetchers anchor their window to wall-clock, not AS_OF_DATE, so a
        replayed past day gets a window that cannot speak to it."""
        schedule = self._schedule(
            ("patriots", "NFL", "2026-09-27",
             "Jacksonville Jaguars", "New England Patriots"),
            from_date="2026-09-25")
        self.assertEqual(
            safety_judge.detect_gameday_omission(
                self._post(self.SOX_ONLY), schedule, self.TODAY),
            [],
        )

    def test_an_eliminated_team_is_not_owed_a_beat(self):
        """SEASON_OVERRIDES is authoritative and Coverage Allocation buries an
        eliminated team on purpose. Flagging that would be the pipeline
        arguing with itself."""
        self.assertEqual(
            safety_judge.detect_gameday_omission(
                self._post(self.SOX_ONLY),
                self._schedule(self.PATS_TODAY, self.SOX_TODAY),
                self.TODAY,
                {"eliminations": {"patriots": {"date": "2026-09-01"}}}),
            [],
        )

    def test_an_expired_elimination_does_not_exempt_anybody(self):
        """season_overrides.json is hand-maintained, and a notice left over from
        last season is exactly the trap _build_overrides_block() warns about."""
        flags = safety_judge.detect_gameday_omission(
            self._post(self.SOX_ONLY),
            self._schedule(self.PATS_TODAY, self.SOX_TODAY),
            self.TODAY,
            {"eliminations": {"patriots": {"expires": "2026-09-01"}}})
        self.assertEqual(len(flags), 1, flags)

    def test_three_teams_playing_allows_covering_two(self):
        """Rule 12's crowding exception, mirrored: on a late-October Saturday
        four Boston teams can play, and Dan prioritizes."""
        brew = [
            "The Sox dropped another one in Tampa and the math keeps tightening.",
            "Kickoff is at one and the Pats front seven better show up.",
        ]
        schedule = self._schedule(
            self.PATS_TODAY, self.SOX_TODAY,
            ("celtics", "NBA", self.TODAY, "Boston Celtics", "Toronto Raptors"),
            ("bruins", "NHL", self.TODAY, "Boston Bruins", "Montreal Canadiens"),
        )
        self.assertEqual(
            safety_judge.detect_gameday_omission(
                self._post(brew), schedule, self.TODAY), [])

    def test_three_teams_playing_still_flags_when_only_one_is_covered(self):
        brew = ["The Sox dropped another one and the math keeps tightening."]
        schedule = self._schedule(
            self.PATS_TODAY, self.SOX_TODAY,
            ("celtics", "NBA", self.TODAY, "Boston Celtics", "Toronto Raptors"),
        )
        flags = safety_judge.detect_gameday_omission(
            self._post(brew), schedule, self.TODAY)
        self.assertEqual(len(flags), 2, flags)

    def test_a_doubleheader_is_one_team_to_cover(self):
        schedule = self._schedule(
            self.SOX_TODAY,
            ("redsox", "MLB", self.TODAY, "Tampa Bay Rays", "Boston Red Sox"))
        flags = safety_judge.detect_gameday_omission(
            self._post(["Nothing but hockey talk in here today."],
                       headline="Quiet morning in the Hub"),
            schedule, self.TODAY)
        self.assertEqual(len(flags), 1, flags)

    def test_naming_the_opponent_counts_as_covering_the_game(self):
        """A paragraph can be unmistakably about the game while calling the home
        side "we" from start to finish."""
        brew = self.SOX_ONLY + [
            "Kickoff is at one against the Steelers, and Pittsburgh runs the ball "
            "down your throat, so the front seven better show up."
        ]
        self.assertEqual(
            safety_judge.detect_gameday_omission(
                self._post(brew),
                self._schedule(self.PATS_TODAY, self.SOX_TODAY),
                self.TODAY),
            [],
        )

    def test_rule_16_is_registered_everywhere_it_is_read(self):
        """A flag whose rule number has no title lands in UNCLASSIFIED, where
        the dashboard cannot attribute it and the correction prompt cannot
        name it."""
        self.assertIn(16, safety_judge.RULE_TITLES)
        self.assertEqual(
            safety_judge.flag_rule(safety_judge.make_flag(16, "x")), 16)
        # Legacy plain-string flags are matched on their wording.
        self.assertEqual(
            safety_judge.flag_rule("game-day omission: the patriots play today"), 16)


class TestGamesTodayPrompt(unittest.TestCase):
    """GAMES_TODAY exists because the data was already in the prompt on
    2026-09-20 and the model still missed it — UPCOMING_SCHEDULE carries the
    next several days and "which of these is today" was a lookup inside ~30KB."""

    TODAY = "2026-09-20"

    SCHEDULE = {"games": [
        {"sport": "NFL", "team": "patriots", "date": TODAY,
         "day_of_week": "Sunday", "time_et": "1:00 PM ET",
         "home_team": "New England Patriots", "away_team": "Pittsburgh Steelers"},
        {"sport": "MLB", "team": "redsox", "date": TODAY,
         "day_of_week": "Sunday", "time_et": "1:40 PM ET",
         "home_team": "Tampa Bay Rays", "away_team": "Boston Red Sox"},
        {"sport": "MLB", "team": "redsox", "date": "2026-09-22",
         "day_of_week": "Tuesday", "time_et": "6:45 PM ET",
         "home_team": "Boston Red Sox", "away_team": "Cleveland Guardians"},
    ]}

    def test_only_todays_games_are_hoisted(self):
        games = generate_rant.compute_games_today(self.SCHEDULE, self.TODAY)
        self.assertEqual([g["team"] for g in games], ["patriots", "redsox"])
        self.assertEqual(games[0]["matchup"],
                         "Pittsburgh Steelers at New England Patriots")
        self.assertEqual(games[0]["time_et"], "1:00 PM ET")

    def test_no_games_today_yields_an_empty_list(self):
        self.assertEqual(
            generate_rant.compute_games_today(self.SCHEDULE, "2026-09-21"), [])

    def test_the_block_names_every_team_playing(self):
        games = generate_rant.compute_games_today(self.SCHEDULE, self.TODAY)
        message = generate_rant.build_user_message(
            {}, [], [], {}, today_iso=self.TODAY, games_today=games)
        self.assertIn("GAMES_TODAY", message)
        self.assertIn("Pittsburgh Steelers at New England Patriots", message)
        self.assertNotIn("Cleveland Guardians", message.split("LATEST_NEWS")[0]
                         .split("GAMES_TODAY")[1])

    def test_an_off_day_says_so_explicitly(self):
        message = generate_rant.build_user_message(
            {}, [], [], {}, today_iso="2026-09-21", games_today=[])
        self.assertIn("GAMES_TODAY: none", message)

    def test_a_team_playing_today_is_primary_even_with_no_recent_games(self):
        """An NFL team is absent from rolling_7day on six days out of seven, so
        "played recently" is the wrong question to ask about the Patriots on a
        Sunday morning."""
        games = generate_rant.compute_games_today(self.SCHEDULE, self.TODAY)
        allocation = generate_rant.compute_coverage_allocation(
            {}, {"patriots": {"status": "offseason"}}, {}, games_today=games)
        self.assertIn("patriots", allocation["primary"])
        self.assertNotIn("patriots", allocation["secondary"])
        self.assertIn("patriots", allocation["playing_today"])

    def test_elimination_still_outranks_a_game_today(self):
        games = generate_rant.compute_games_today(self.SCHEDULE, self.TODAY)
        allocation = generate_rant.compute_coverage_allocation(
            {"eliminations": {"patriots": {"date": "2026-09-01"}}},
            {}, {}, games_today=games)
        self.assertIn("patriots", allocation["minimal"])
        self.assertNotIn("patriots", allocation["playing_today"])

    def test_allocation_without_a_schedule_is_unchanged(self):
        """The argument is optional; existing callers keep their behavior."""
        allocation = generate_rant.compute_coverage_allocation(
            {}, {"patriots": {"status": "offseason"}}, {})
        self.assertIn("patriots", allocation["secondary"])
        self.assertEqual(allocation["playing_today"], [])


class TestWrongGameWeekday(unittest.TestCase):
    """The 2026-09-28 bug: a Monday post opened "Saturday was a tough day for
    Boston sports fans across the board" about two games whose game_date was
    2026-09-27, a Sunday. The cause was a data gap — the Off Days rule says to
    name the day from the data and never from arithmetic, and pointed at
    UPCOMING_SCHEDULE's day_of_week, a field that exists only for games that have
    not happened. For a played game there was nothing to copy."""

    TODAY = "2026-09-28"          # a Monday
    YESTERDAY_NAME = "Sunday"

    ROLLING = {"days": [
        {"date": "2026-09-28",
         "redsox": {"boxscore": {"game_date": "2026-09-27", "played": True,
                                 "opponent": "Chicago Cubs"}},
         "patriots": {"boxscore": {"game_date": "2026-09-27", "played": True,
                                   "opponent": "Jacksonville Jaguars"}}},
        # A Saturday doubleheader against the SAME opponent, on purpose: a correct
        # callback to it must not read as the error.
        {"date": "2026-09-27",
         "redsox": {"boxscore": {"game_date": "2026-09-26", "played": True,
                                 "opponent": "Chicago Cubs",
                                 "games": [{"game_number": 1, "opponent": "Chicago Cubs"},
                                           {"game_number": 2, "opponent": "Chicago Cubs"}]}}},
    ]}

    SCHEDULE = {"games": [
        {"sport": "MLB", "team": "redsox", "date": "2026-09-29", "day_of_week": "Tuesday"},
        {"sport": "NFL", "team": "patriots", "date": "2026-10-04", "day_of_week": "Sunday"},
    ]}

    PUBLISHED = (
        "Saturday was a tough day for Boston sports fans across the board. The Red Sox "
        "struggled to generate any offense at Fenway, dropping the series opener to the "
        "Cubs after a rough start from Tanner Houck."
    )

    def _post(self, *paragraphs, headline="Red Sox stumble against Chicago"):
        return {"headline": headline, "morning_brew": list(paragraphs)}

    def _flags(self, *paragraphs):
        return safety_judge.detect_wrong_game_weekday(
            self._post(*paragraphs), self.ROLLING, self.SCHEDULE, self.TODAY)

    def test_the_published_2026_09_28_lead_is_flagged(self):
        flags = self._flags(self.PUBLISHED)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("Sunday", flags[0])
        self.assertIn("Saturday", flags[0])

    def test_the_correct_weekday_passes(self):
        self.assertEqual(
            self._flags("Sunday was a tough day for Boston sports fans, and the Cubs "
                        "made sure of it at Fenway."),
            [])

    def test_relative_framing_asserts_no_weekday(self):
        for opener in ("Last night was a tough one at Fenway against the Cubs.",
                       "Yesterday was a tough day all around for this town.",
                       "What a miserable weekend that was against the Cubs."):
            with self.subTest(opener=opener):
                self.assertEqual(self._flags(opener), [])

    def test_a_correct_series_callback_mid_sentence_is_not_the_error(self):
        """During a three-game set every weekday in range is a day that opponent
        was genuinely played on. A check that flagged this would fire on good
        posts, so the deterministic half only takes a sentence-leading weekday."""
        self.assertEqual(
            self._flags("We dropped it to the Cubs after taking both on Saturday, "
                        "which somehow stings even worse."),
            [])

    def test_a_forward_reference_is_not_a_result_claim(self):
        for para in ("Tuesday we open against the Yankees in the Bronx.",
                     "Sunday the Pats get Buffalo, a problem for another day.",
                     "Thursday will tell us everything about this team."):
            with self.subTest(para=para):
                self.assertEqual(self._flags(para), [])

    def test_a_reminiscence_is_not_about_last_night(self):
        """Slow-day stories are set in another decade and say so."""
        for para in ("Saturday back in 2004 I was in the bleachers for one of these.",
                     "Friday in 1986 my pops took me to a game like that."):
            with self.subTest(para=para):
                self.assertEqual(self._flags(para), [])

    def test_no_game_yesterday_means_nothing_to_anchor_on(self):
        rolling = {"days": [{"date": "2026-09-28",
                             "redsox": {"boxscore": {"game_date": "2026-09-25",
                                                     "played": True,
                                                     "opponent": "Chicago Cubs"}}}]}
        self.assertEqual(
            safety_judge.detect_wrong_game_weekday(
                self._post(self.PUBLISHED), rolling, self.SCHEDULE, self.TODAY),
            [])

    def test_an_empty_rolling_store_never_flags(self):
        for rolling in ({}, {"days": []}, None):
            with self.subTest(rolling=rolling):
                self.assertEqual(
                    safety_judge.detect_wrong_game_weekday(
                        self._post(self.PUBLISHED), rolling, self.SCHEDULE, self.TODAY),
                    [])

    def test_rule_17_is_registered_everywhere_it_is_read(self):
        self.assertIn(17, safety_judge.RULE_TITLES)
        self.assertEqual(
            safety_judge.flag_rule(safety_judge.make_flag(17, "x")), 17)
        self.assertEqual(
            safety_judge.flag_rule("wrong game day: yesterday was a Sunday"), 17)


class TestRollingWeekdayAnnotation(unittest.TestCase):
    """game_day_of_week is what makes "copy the day, never compute it" possible
    for a game already played. Before it existed the rule had nothing to point at
    on the results side."""

    def test_every_game_date_gains_its_weekday(self):
        rolling = {"days": [{"date": "2026-09-28",
            "redsox": {"boxscore": {"game_date": "2026-09-27", "played": True,
                                    "games": [{"game_number": 1,
                                               "game_date": "2026-09-27"}]}},
            "patriots": {"boxscore": {"game_date": "2026-09-27", "played": True}}}]}
        out = generate_rant.annotate_rolling_weekdays(rolling)
        box = out["days"][0]["redsox"]["boxscore"]
        self.assertEqual(box["game_day_of_week"], "Sunday")
        self.assertEqual(box["games"][0]["game_day_of_week"], "Sunday")
        self.assertEqual(
            out["days"][0]["patriots"]["boxscore"]["game_day_of_week"], "Sunday")

    def test_the_caller_dict_is_not_mutated(self):
        rolling = {"days": [{"date": "2026-09-28",
                             "redsox": {"boxscore": {"game_date": "2026-09-27"}}}]}
        generate_rant.annotate_rolling_weekdays(rolling)
        self.assertNotIn("game_day_of_week",
                         rolling["days"][0]["redsox"]["boxscore"])

    def test_an_unreadable_date_is_left_alone(self):
        """A date we cannot parse is not a weekday we can assert."""
        for bad in ("", "not-a-date", None, "2026-13-45"):
            with self.subTest(bad=bad):
                out = generate_rant.annotate_rolling_weekdays(
                    {"days": [{"redsox": {"boxscore": {"game_date": bad}}}]})
                self.assertNotIn("game_day_of_week",
                                 out["days"][0]["redsox"]["boxscore"])

    def test_an_existing_value_is_respected(self):
        out = generate_rant.annotate_rolling_weekdays(
            {"days": [{"redsox": {"boxscore": {"game_date": "2026-09-27",
                                               "game_day_of_week": "Funday"}}}]})
        self.assertEqual(
            out["days"][0]["redsox"]["boxscore"]["game_day_of_week"], "Funday")

    def test_a_non_dict_store_passes_through(self):
        for value in (None, [], "nope"):
            with self.subTest(value=value):
                self.assertEqual(
                    generate_rant.annotate_rolling_weekdays(value), value)

    def test_the_prompt_names_yesterday_and_its_weekday(self):
        message = generate_rant.build_user_message(
            {}, [], [], {}, today_iso="2026-09-28")
        self.assertIn("TODAY: 2026-09-28 (Monday)", message)
        self.assertIn("YESTERDAY: 2026-09-27 (Sunday)", message)

    def test_an_unparseable_today_omits_yesterday_rather_than_guessing(self):
        """The YESTERDAY line is derived, so it has to be absent when the date it
        derives from cannot be read — never a guessed day.

        Note: build_user_message() as a whole still raises on an unreadable
        TODAY, at the unguarded date.fromisoformat() in the DRAFT_PICKS freshness
        block further down. That predates this change and is left as it is; a
        nonsense TODAY_OVERRIDE failing loudly in production is defensible. This
        test pins the weekday block's own behavior."""
        with self.assertRaises(ValueError):
            generate_rant.build_user_message(
                {}, [], [], {}, today_iso="not-a-date")


class TestVenueContradiction(unittest.TestCase):
    """The 2026-09-26 bug: one brew opened "What a hell of a day at Fenway. We took
    both ends of the doubleheader from the Cubs" and closed three paragraphs later
    with "We close out the series against the Cubs on Sunday in Florida... Let us
    hope the flight down to St. Petersburg is smooth." One home series, two states.
    The Rays series that really was in St. Petersburg had ended a week earlier and
    was still in the rolling window.

    Cause, for the third time in this family: the fetchers write a bare
    `"home": true/false` and no venue, so the park was a boolean plus a memory."""

    TODAY = "2026-09-26"

    def _rolling(self, team="redsox", home=True, opponent="Chicago Cubs",
                 game_date="2026-09-26"):
        return {"days": [{"date": self.TODAY,
                          team: {"boxscore": {"game_date": game_date, "played": True,
                                              "home": home, "opponent": opponent}}}]}

    def _post(self, *paragraphs):
        return {"headline": "Red Sox sweep the twin bill", "morning_brew": list(paragraphs)}

    PUBLISHED_TAIL = (
        "We close out the series against the Cubs on Sunday in Florida, and then the "
        "real business begins against the Yankees. Let us hope the flight down to St. "
        "Petersburg is smooth and we finish this regular season on a high note."
    )

    def test_the_published_2026_09_26_travel_claim_is_flagged(self):
        flags = safety_judge.detect_venue_contradiction(
            self._post("What a hell of a day at Fenway. We took both ends of the "
                       "doubleheader from the Cubs.",
                       self.PUBLISHED_TAIL),
            self._rolling(), self.TODAY)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("HOME game", flags[0])

    def test_a_correct_home_writeup_passes(self):
        self.assertEqual(
            safety_judge.detect_venue_contradiction(
                self._post("What a day at Fenway. We took both from the Cubs and the "
                           "place was absolutely electric."),
                self._rolling(), self.TODAY),
            [])

    def test_a_road_game_placed_at_a_boston_park_is_flagged(self):
        flags = safety_judge.detect_venue_contradiction(
            self._post("The Jaguars ran us out of Gillette and I am sick about it."),
            self._rolling(team="patriots", home=False,
                          opponent="Jacksonville Jaguars"),
            self.TODAY)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("ROAD game", flags[0])

    def test_a_correct_road_writeup_passes(self):
        self.assertEqual(
            safety_judge.detect_venue_contradiction(
                self._post("We lost to the Jaguars and the whole afternoon was ugly "
                           "from the opening drive."),
                self._rolling(team="patriots", home=False,
                              opponent="Jacksonville Jaguars"),
                self.TODAY),
            [])

    def test_a_city_inside_a_team_name_is_not_a_place_claim(self):
        """"the Chicago Cubs" and "Tampa Bay lost" would light up every paragraph
        if a bare preposition or city counted as travel."""
        for para in ("The Chicago Cubs came into Fenway and took one from us.",
                     "We handled the Cubs while Tampa Bay was busy losing again.",
                     "Chicago is a good team and they showed it at Fenway."):
            with self.subTest(para=para):
                self.assertEqual(
                    safety_judge.detect_venue_contradiction(
                        self._post(para), self._rolling(), self.TODAY),
                    [])

    def test_forward_travel_talk_is_the_schedules_business(self):
        self.assertEqual(
            safety_judge.detect_venue_contradiction(
                self._post("We beat the Cubs, and we head to the Bronx on Tuesday "
                           "for the Yankees."),
                self._rolling(), self.TODAY),
            [])

    def test_a_paragraph_that_never_names_the_opponent_is_unattributable(self):
        self.assertEqual(
            safety_judge.detect_venue_contradiction(
                self._post("The flight down to St. Petersburg better be smooth."),
                self._rolling(), self.TODAY),
            [])

    def test_a_boxscore_with_no_home_flag_is_not_a_claim_to_check(self):
        rolling = {"days": [{"date": self.TODAY, "redsox": {"boxscore": {
            "game_date": self.TODAY, "played": True, "opponent": "Chicago Cubs"}}}]}
        self.assertEqual(
            safety_judge.detect_venue_contradiction(
                self._post("We beat the Cubs and the flight down to St. Petersburg "
                           "was rough."),
                rolling, self.TODAY),
            [])

    def test_rule_18_is_registered_everywhere_it_is_read(self):
        self.assertIn(18, safety_judge.RULE_TITLES)
        self.assertEqual(
            safety_judge.flag_rule(safety_judge.make_flag(18, "x")), 18)
        self.assertEqual(
            safety_judge.flag_rule("wrong game place: the redsox game"), 18)


class TestRollingVenueAnnotation(unittest.TestCase):
    """venue_note is what makes "copy where it was" possible. Before it existed the
    boxscore offered a boolean and the park had to be remembered per team."""

    def test_a_home_game_names_the_park(self):
        out = generate_rant.annotate_rolling_venues({"days": [{"date": "2026-09-26",
            "redsox": {"boxscore": {"home": True, "opponent": "Chicago Cubs"}}}]})
        note = out["days"][0]["redsox"]["boxscore"]["venue_note"]
        self.assertIn("HOME game at Fenway Park (Boston)", note)
        self.assertIn("Chicago Cubs", note)

    def test_a_road_game_refuses_to_name_a_venue(self):
        """The boxscore has no venue for a road game, and the opponent's park is
        not ours to invent — that is the mistake this exists to stop."""
        out = generate_rant.annotate_rolling_venues({"days": [{"date": "2026-09-27",
            "patriots": {"boxscore": {"home": False,
                                      "opponent": "Jacksonville Jaguars"}}}]})
        note = out["days"][0]["patriots"]["boxscore"]["venue_note"]
        self.assertIn("ROAD game at the Jacksonville Jaguars", note)
        self.assertIn("does not name the venue", note)
        self.assertNotIn("Gillette", note)

    def test_every_team_has_a_home_venue(self):
        for team in generate_rant.TEAM_KEYS:
            self.assertIn(team, generate_rant.HOME_VENUES)

    def test_no_home_flag_means_no_note(self):
        out = generate_rant.annotate_rolling_venues({"days": [{"date": "2026-09-26",
            "redsox": {"boxscore": {"opponent": "Chicago Cubs"}}}]})
        self.assertNotIn("venue_note", out["days"][0]["redsox"]["boxscore"])

    def test_the_caller_dict_is_not_mutated(self):
        rolling = {"days": [{"date": "2026-09-26",
                             "redsox": {"boxscore": {"home": True,
                                                     "opponent": "Chicago Cubs"}}}]}
        generate_rant.annotate_rolling_venues(rolling)
        self.assertNotIn("venue_note", rolling["days"][0]["redsox"]["boxscore"])

    def test_a_non_dict_store_passes_through(self):
        for value in (None, [], "nope", {"days": "not a list"}):
            with self.subTest(value=value):
                self.assertEqual(
                    generate_rant.annotate_rolling_venues(value), value)

    def test_games_today_states_home_or_away_and_venue(self):
        schedule = {"games": [
            {"sport": "MLB", "team": "redsox", "date": "2026-09-27",
             "home_team": "Boston Red Sox", "away_team": "Chicago Cubs",
             "venue": "Fenway Park", "time_et": "3:05 PM ET"},
            {"sport": "NFL", "team": "patriots", "date": "2026-09-27",
             "home_team": "Jacksonville Jaguars", "away_team": "New England Patriots",
             "venue": "EverBank Stadium", "time_et": "1:00 PM ET"}]}
        games = generate_rant.compute_games_today(schedule, "2026-09-27")
        by_team = {g["team"]: g for g in games}
        self.assertEqual(by_team["redsox"]["home_or_away"], "home")
        self.assertEqual(by_team["redsox"]["venue"], "Fenway Park")
        self.assertEqual(by_team["patriots"]["home_or_away"], "away")

    def test_a_missing_schedule_venue_says_so_rather_than_guessing(self):
        schedule = {"games": [{"sport": "MLB", "team": "redsox", "date": "2026-09-27",
                               "home_team": "Boston Red Sox",
                               "away_team": "Chicago Cubs"}]}
        game = generate_rant.compute_games_today(schedule, "2026-09-27")[0]
        self.assertEqual(game["venue"], "not in the data")




# ---------------------------------------------------------------------------
# Scoreboard (team_pulse): the 2026-09-29 board
# ---------------------------------------------------------------------------

def pulse_fixture():
    """The morning of 2026-09-29, as the data files would read once the
    NHL season-year and MLB gameType fixes are in: Sox open a Wild Card series
    tonight, Bruins open their season tonight, Patriots lost Sunday and play
    Sunday, Celtics are idle. The published board called three of those four
    teams 'Offseason'."""
    rolling = {"days": [
        {"date": "2026-09-29",
         "celtics":  {"boxscore": {"game_date": "2026-09-28", "played": False, "season_type": "offseason"}},
         "bruins":   {"boxscore": {"game_date": "2026-09-28", "played": False, "season_type": "unknown"}},
         "redsox":   {"boxscore": {"game_date": "2026-09-28", "played": False, "season_type": "regular"}},
         "patriots": {"boxscore": {"game_date": "2026-09-28", "played": False, "season_type": "regular"}}},
        {"date": "2026-09-28",
         "redsox":   {"boxscore": {"game_date": "2026-09-27", "played": True, "season_type": "regular",
                                   "doubleheader": False,
                                   "games": [{"game_date": "2026-09-27", "home": True, "redsox_score": 2,
                                              "opponent": "Chicago Cubs", "opponent_score": 6,
                                              "status": "Final"}]}},
         "patriots": {"boxscore": {"game_date": "2026-09-27", "played": True, "season_type": "regular",
                                   "home": False, "patriots_score": 6,
                                   "opponent": "Jacksonville Jaguars", "opponent_score": 35}}},
    ]}
    schedule = {"games": [
        {"team": "bruins", "date": "2026-09-29", "time_et": "7:00 PM ET",
         "datetime_utc": "2026-09-29T23:00:00+00:00", "home_team": "Boston Bruins",
         "away_team": "New York Rangers", "season_type": "regular", "status": "Scheduled"},
        {"team": "redsox", "date": "2026-09-29", "time_et": "8:00 PM ET",
         "datetime_utc": "2026-09-30T00:00:00+00:00", "home_team": "New York Yankees",
         "away_team": "Boston Red Sox", "season_type": "playoff", "status": "Scheduled"},
        {"team": "patriots", "date": "2026-10-04", "time_et": "1:00 PM ET",
         "datetime_utc": "2026-10-04T17:00:00+00:00", "home_team": "Buffalo Bills",
         "away_team": "New England Patriots", "season_type": "regular", "status": "Scheduled"},
    ]}
    season_current = {
        "redsox":   {"status": "regular_season", "summary": "87-75",
                     "playoff_race": {"race_status": "clinched", "games_remaining": 0}},
        "bruins":   {"status": "offseason", "last_season_summary": "45-30-7"},
        "celtics":  {"status": "offseason"},
        "patriots": {"status": "regular_season", "wins": 1, "losses": 2},
    }
    return rolling, schedule, season_current


class TestTeamPulseOnTheNightItBroke(unittest.TestCase):
    def setUp(self):
        r, s, sc = pulse_fixture()
        self.pulse = publish.build_team_pulse(r, s, sc, date(2026, 9, 29))
        self.by = {t["team"]: t for t in self.pulse["teams"]}

    def test_phases(self):
        self.assertEqual(self.by["redsox"]["phase"], "postseason")
        self.assertEqual(self.by["bruins"]["phase"], "regular")
        self.assertTrue(self.by["bruins"]["opener"])
        self.assertEqual(self.by["patriots"]["phase"], "regular")
        self.assertEqual(self.by["celtics"]["phase"], "offseason")

    def test_patriots_show_sundays_loss_and_next_sunday(self):
        """NFL lookback is 8 days: a weekly sport's last game is always 'last night' to nobody."""
        p = self.by["patriots"]
        self.assertEqual((p["last"]["result"], p["last"]["boston_score"], p["last"]["opponent_score"]),
                         ("L", 6, 35))
        self.assertFalse(p["last"]["home"])
        self.assertEqual(p["next"]["date"], "2026-10-04")
        self.assertEqual(p["record"], "1-2")

    def test_games_tonight_lead_and_the_playoff_game_leads_them(self):
        order = [t["team"] for t in self.pulse["teams"]]
        self.assertEqual(order[:2], ["redsox", "bruins"])
        self.assertEqual(order[-1], "celtics")

    def test_postseason_holds_even_when_the_schedule_still_says_regular(self):
        """Belt and braces for the date heuristic: a clinched team with no games
        left and a game on the schedule is in the postseason."""
        r, s, sc = pulse_fixture()
        for g in s["games"]:
            g["season_type"] = "regular"
        pulse = publish.build_team_pulse(r, s, sc, date(2026, 9, 29))
        self.assertEqual({t["team"]: t["phase"] for t in pulse["teams"]}["redsox"], "postseason")


class TestTeamPulseNeverGuesses(unittest.TestCase):
    def test_a_scheduled_team_is_never_offseason(self):
        for season_type in ("regular", "playoff", "preseason", "unknown"):
            with self.subTest(season_type=season_type):
                s = {"games": [{"team": "bruins", "date": "2026-10-02", "home_team": "Boston Bruins",
                                "away_team": "X", "season_type": season_type}]}
                pulse = publish.build_team_pulse(None, s, {"bruins": {"status": "offseason"}},
                                                 date(2026, 9, 29))
                bruins = [t for t in pulse["teams"] if t["team"] == "bruins"][0]
                self.assertNotEqual(bruins["phase"], "offseason")

    def test_no_data_is_unknown_not_offseason(self):
        pulse = publish.build_team_pulse(None, None, None, date(2026, 9, 29))
        self.assertEqual({t["phase"] for t in pulse["teams"]}, {"unknown"})

    def test_a_failed_schedule_fetch_is_unknown_even_if_status_says_offseason(self):
        pulse = publish.build_team_pulse(None, {"games": []}, {"celtics": {"status": "offseason"}},
                                         date(2026, 9, 29), schedule_errors={"celtics"})
        self.assertEqual([t for t in pulse["teams"] if t["team"] == "celtics"][0]["phase"], "unknown")

    def test_daily_sport_lookback_is_three_days(self):
        r = {"days": [{"date": "2026-09-25", "celtics": {"boxscore": {
            "game_date": "2026-09-24", "played": True, "season_type": "regular",
            "home": True, "celtics_score": 100, "opponent": "X", "opponent_score": 90}}}]}
        pulse = publish.build_team_pulse(r, None, None, date(2026, 9, 29))
        self.assertIsNone([t for t in pulse["teams"] if t["team"] == "celtics"][0]["last"])

    def test_doubleheader_lists_both_games(self):
        box = {"played": True, "game_date": "2026-09-26", "season_type": "regular", "games": [
            {"home": True, "redsox_score": 4, "opponent": "Chicago Cubs", "opponent_score": 3},
            {"home": True, "redsox_score": 2, "opponent": "Chicago Cubs", "opponent_score": 0}]}
        row = publish._pulse_last_result(box, "redsox")
        self.assertEqual(row["doubleheader"], ["W 4-3", "W 2-0"])
        self.assertEqual((row["boston_score"], row["opponent_score"]), (2, 0))

    def test_a_played_game_without_scores_is_not_a_row(self):
        self.assertIsNone(publish._pulse_last_result({"played": True, "game_date": "2026-09-27"}, "bruins"))


class TestTeamPulseReachesEveryPublishPath(unittest.TestCase):
    def setUp(self):
        self.src = (REPO / "scripts" / "publish.py").read_text()

    def test_publish_output_attaches_it(self):
        fn = self.src.split("def publish_output(")[1].split("\ndef ")[0]
        self.assertIn("attach_team_pulse(", fn)

    def test_todays_post_snapshot_carries_it(self):
        self.assertIn('"team_pulse": today_data.get("team_pulse")', self.src)

    def test_attach_clears_a_stale_block_when_data_is_missing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            saved = (publish.ROLLING_7DAY_PATH, publish.UPCOMING_SCHEDULE_PATH,
                     publish.SEASON_CURRENT_PATH, publish.TEAM_DATA_DIR)
            publish.ROLLING_7DAY_PATH = Path(tmp) / "a.json"
            publish.UPCOMING_SCHEDULE_PATH = Path(tmp) / "b.json"
            publish.SEASON_CURRENT_PATH = Path(tmp) / "c.json"
            publish.TEAM_DATA_DIR = Path(tmp)
            try:
                out = publish.attach_team_pulse({"team_pulse": {"as_of": "old"}})
            finally:
                (publish.ROLLING_7DAY_PATH, publish.UPCOMING_SCHEDULE_PATH,
                 publish.SEASON_CURRENT_PATH, publish.TEAM_DATA_DIR) = saved
        self.assertNotIn("team_pulse", out)

    def test_healthcheck_does_not_require_it(self):
        self.assertNotIn("team_pulse", (REPO / "scripts" / "healthcheck.py").read_text())


class TestScoreboardWidgetIsWiredIn(unittest.TestCase):
    def setUp(self):
        self.src = (REPO / "docs" / "index.html").read_text()

    def test_the_board_prefers_team_pulse(self):
        self.assertIn("data.team_pulse ? buildTeamPulseWidget(data.team_pulse) : "
                      "buildScoreboardWidget(data.box_scores)", self.src)

    def test_the_patriots_are_no_longer_hardcoded_offseason(self):
        self.assertNotIn("k === 'patriots' && !g.played", self.src)

    def test_every_published_phase_has_a_chip(self):
        chips = self.src.split("const PULSE_CHIPS = {")[1].split("};")[0]
        for phase in publish.PULSE_PHASES:
            self.assertIn(phase + ":", chips)


class TestScoreboardDayLabels(unittest.TestCase):
    """Fix 3 (2026-12-09). On Tuesday Dec 8 the site still showed Monday's post: it
    said the Celtics and Bruins play "Tomorrow" (they played that night) and called
    Sunday's Patriots win "Yesterday". On Dec 9 Tuesday's post said "Tonight" for
    games played the night before. The labels were worked out against the post's
    as_of and a baked-in is_today. They now come from each game's ISO date and the
    viewer's Boston date, at render time. Rendered here in Node from the page's own
    SCOREBOARD block and the real published team_pulse."""

    HTML = (REPO / "docs" / "index.html").read_text()

    @classmethod
    def _js(cls) -> str:
        import re
        consts = "\n".join(re.findall(
            r"^\s*const (?:SPORT_MAP|BOSTON_DISPLAY_NAME|SPORT_ICON|SPORT_CLASS)\s*=.*;$",
            cls.HTML, re.M))
        late = cls.HTML[cls.HTML.index("/* LATE BREW"):cls.HTML.index("/* END LATE BREW */")]
        board = cls.HTML[cls.HTML.index("/* SCOREBOARD WIDGET"):cls.HTML.index("/* END SCOREBOARD WIDGET */")]
        return consts + "\n" + late + "\n" + board

    def _node(self, expr: str, args: list):
        import subprocess
        script = ("const escapeHtml = t => String(t == null ? '' : t)"
                  ".replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');\n"
                  + self._js() + "\nconst args = JSON.parse(process.argv[1]);\n"
                  + f"console.log(JSON.stringify({expr}));")
        out = subprocess.run(["node", "-e", script, json.dumps(args)],
                             capture_output=True, text=True, check=True, timeout=30)
        return json.loads(out.stdout)

    def _render(self, pulse: dict, now_iso: str) -> dict:
        """{team: row html} for the widget rendered at now_iso."""
        import re
        html = self._node("buildTeamPulseWidget(args[0], new Date(args[1]))", [pulse, now_iso])
        chunks = re.split(r'(?=<div class="tp-row[ "])', html)[1:]
        return {re.search(r'data-team="(\w+)"', c).group(1): c for c in chunks}

    @staticmethod
    def _pulse(day: str) -> dict:
        return json.loads((FIXTURES / f"team_pulse_{day}.json").read_text())["team_pulse"]

    def test_dec7_data_seen_on_dec8_reads_today_and_sun(self):
        labels = self._node("[pulseDayLabel('2026-12-08', args[0]), pulseDayLabel('2026-12-06', args[0])]",
                            ["2026-12-08"])
        self.assertEqual(labels, ["Today", "Sun"])
        rows = self._render(self._pulse("2026-12-07"), "2026-12-08T13:00:00Z")  # 8 AM ET Tuesday
        for team, opp in (("celtics", "@ Hawks"), ("bruins", "@ Panthers")):
            with self.subTest(team=team):
                # Today's 7 PM game: the same-day label, "Tonight" for an evening start.
                self.assertIn(f"Tonight 7:00 PM ET · {opp}", rows[team])
                self.assertIn('class="tp-line next today"', rows[team])
                self.assertIn('class="tp-row today"', rows[team])
                self.assertNotIn("Tomorrow", rows[team])
        self.assertIn("vs Vikings", rows["patriots"])
        self.assertIn("W 26-24</span> vs Bills · Sun", rows["patriots"])
        self.assertIn('<span class="tp-tag">Next</span>Thu 8:15 PM ET', rows["patriots"])
        self.assertNotIn("Yesterday", rows["patriots"])

    def test_on_its_own_day_the_post_still_reads_as_before(self):
        rows = self._render(self._pulse("2026-12-07"), "2026-12-07T22:00:00Z")  # 5 PM ET Monday
        self.assertIn('<span class="tp-tag">Next</span>Tomorrow 7:00 PM ET · @ Hawks', rows["celtics"])
        self.assertIn("vs Bills · Yesterday", rows["patriots"])

    def test_dec8_post_seen_on_dec9_does_not_say_tonight(self):
        rows = self._render(self._pulse("2026-12-08"), "2026-12-09T13:00:00Z")  # 8 AM ET Wednesday
        for team in ("celtics", "bruins"):
            with self.subTest(team=team):
                self.assertNotIn("Tonight", rows[team])
                self.assertIn('<div class="tp-line next">Yesterday 7:00 PM ET', rows[team])
                self.assertNotIn('class="tp-row today"', rows[team])
        self.assertIn('<span class="tp-tag">Next</span>Tomorrow 8:15 PM ET', rows["patriots"])

    def test_the_viewers_day_is_bostons_not_utcs(self):
        # 9:30 PM ET Monday is already Tuesday in UTC: Monday's post is current.
        rows = self._render(self._pulse("2026-12-07"), "2026-12-08T02:30:00Z")
        self.assertIn("Tomorrow 7:00 PM ET", rows["celtics"])

    def test_is_today_is_only_the_fallback_without_a_date(self):
        got = self._node("[pulseNextWhen(args[0], '2026-12-09'), pulseNextWhen(args[1], '2026-12-09')]",
                         [{"is_today": True, "time_et": "7:00 PM ET"},
                          {"date": "2026-12-08", "is_today": True, "time_et": "7:00 PM ET"}])
        self.assertEqual(got[0], {"label": "Tonight", "today": True, "past": False})
        self.assertEqual(got[1], {"label": "Yesterday", "today": False, "past": True})

    def test_the_page_renders_against_the_viewers_clock(self):
        board = self.HTML[self.HTML.index("/* SCOREBOARD WIDGET"):self.HTML.index("/* END SCOREBOARD WIDGET */")]
        self.assertIn("const todayISO = etDateISO(now || new Date());", board)
        self.assertNotIn("pulse.as_of", board)

    def test_next_game_carries_its_absolute_start(self):
        from datetime import date as _date
        sched = {"games": [
            {"team": "celtics", "date": "2026-12-08", "day_of_week": "Tuesday",
             "time_et": "7:00 PM ET", "datetime_utc": "2026-12-09T00:00Z",
             "home_team": "Atlanta Hawks", "away_team": "Boston Celtics", "season_type": "regular"},
            {"team": "bruins", "date": "2026-12-08", "day_of_week": "Tuesday", "time_et": "TBD",
             "datetime_utc": "2026-12-08T05:00Z", "home_team": "Florida Panthers",
             "away_team": "Boston Bruins", "season_type": "regular"}]}
        nx = publish._pulse_find_next(sched, "celtics", _date(2026, 12, 7))
        self.assertEqual((nx["date"], nx["time_et"], nx["datetime_utc"]),
                         ("2026-12-08", "7:00 PM ET", "2026-12-09T00:00:00Z"))
        self.assertFalse(nx["is_today"])
        tbd = publish._pulse_find_next(sched, "bruins", _date(2026, 12, 7))
        self.assertNotIn("datetime_utc", tbd)


class TestSeasonBoundariesComeFromTheData(unittest.TestCase):
    def test_nhl_season_flips_before_a_september_opener(self):
        self.assertEqual(fetch_nhl.current_nhl_season(date(2026, 9, 29)), "20262027")
        self.assertEqual(fetch_nhl.current_nhl_season(date(2026, 6, 20)), "20252026")

    def test_mlb_prefers_the_statsapi_game_type(self):
        self.assertEqual(fetch_mlb.classify_mlb_game("2026-09-29", "F"), "playoff")
        self.assertEqual(fetch_mlb.classify_mlb_game("2026-09-27", "R"), "regular")
        self.assertEqual(fetch_mlb.classify_mlb_game("2026-09-29"), "regular")  # heuristic fallback


# --- 2026-09-30: grounding quota + unavailable judge (issues #62, #64) -------

# The grounded-call 429 as the logs show it: the message runs past the 160
# chars describe_api_error used to keep, and the quota name is in the tail.
GROUNDING_429 = (
    "429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your "
    "current quota, please check your plan and billing details. For more information "
    "on this error, head to: https://ai.google.dev/gemini-api/docs/rate-limits. "
    "\\n* Quota exceeded for metric: generativelanguage.googleapis.com/"
    "search_grounding_requests_free_tier, limit: 0, model: gemini-3.1-flash-lite\\n"
    "Please retry in 41.5s.', 'status': 'RESOURCE_EXHAUSTED'}}"
)
MODEL_503 = (
    "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently "
    "experiencing high demand. Spikes in demand are usually temporary. Please try "
    "again later.', 'status': 'UNAVAILABLE'}}"
)


class _Raiser:
    """Callable that raises the given message every time and counts calls."""

    def __init__(self, msg):
        self.msg, self.calls = msg, 0

    def __call__(self):
        self.calls += 1
        raise RuntimeError(self.msg)


class TestGroundingQuotaFailsFast(unittest.TestCase):
    """Grounded generation has not succeeded once since timing capture began
    (~2026-09-10): every run's grounded call got an instant 429, then spent two
    more requests and ~20s of backoff before the same ungrounded fallback."""

    def setUp(self):
        from unittest import mock
        self.sleep = mock.patch.object(generate_rant.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)

    def test_429_without_retry_is_called_once(self):
        fn = _Raiser(GROUNDING_429)
        with self.assertRaises(RuntimeError):
            generate_rant.call_with_retry(fn, retry_on_429=False)
        self.assertEqual(fn.calls, 1)
        self.sleep.assert_not_called()

    def test_503_is_still_retried_when_429_retry_is_off(self):
        # Overload is transient; only the quota answer skips the ladder.
        fn = _Raiser(MODEL_503)
        with self.assertRaises(RuntimeError):
            generate_rant.call_with_retry(fn, retry_on_429=False)
        self.assertEqual(fn.calls, generate_rant.MAX_RETRIES + 1)

    def test_429_default_behaviour_unchanged(self):
        fn = _Raiser(GROUNDING_429)
        with self.assertRaises(RuntimeError):
            generate_rant.call_with_retry(fn)
        self.assertEqual(fn.calls, generate_rant.MAX_RETRIES + 1)

    def test_only_the_grounded_call_skips_429_retries(self):
        src = (REPO / "scripts" / "generate_rant.py").read_text()
        fn = src.split("def call_gemini(")[1].split("\ndef ")[0]
        self.assertIn("retry_on_429=not use_grounding", fn)

    def test_describe_api_error_names_the_quota_from_the_message_tail(self):
        d = generate_rant.describe_api_error(RuntimeError(GROUNDING_429))
        self.assertIn("search_grounding_requests_free_tier limit=0", d)
        self.assertIn("model=gemini-3.1-flash-lite", d)
        self.assertIn("retryDelay=41.5s", d)
        self.assertIn("code=429", d)

    def test_describe_api_error_does_not_echo_the_key(self):
        os.environ["GEMINI_API_KEY_TEST_SENTINEL"] = "AIza-not-a-real-key"
        try:
            d = generate_rant.describe_api_error(RuntimeError(GROUNDING_429))
        finally:
            del os.environ["GEMINI_API_KEY_TEST_SENTINEL"]
        self.assertNotIn("AIza", d)


class TestGroundingQuotaStillPublishesFromSourceData(unittest.TestCase):
    """End to end through generate_rant.main(): a grounding 429 must fall
    through to the source-data-only call and write a real draft, not a sentinel."""

    def _run_main(self, grounded_error):
        import tempfile
        from unittest import mock
        calls = []

        def fake_call_gemini(system_prompt, user_message, model_name,
                             use_grounding=True, force_json=False):
            calls.append(use_grounding)
            if use_grounding:
                raise RuntimeError(grounded_error)
            return json.dumps({"headline": "h", "morning_brew": ["p1"],
                               "trend_watch": [], "news_digest": []})

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "raw.json"
            env = {"OUTPUT_PATH": str(out), "PUNCH_UP": "0", "CORRECTION_NOTES": "",
                   "DRY_RUN": ""}
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(generate_rant, "call_gemini", fake_call_gemini), \
                 mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                generate_rant.main()
            return calls, json.loads(out.read_text())

    def test_quota_exhausted_grounding_yields_a_fresh_draft(self):
        calls, doc = self._run_main(GROUNDING_429)
        self.assertEqual(calls, [True, False])
        self.assertNotIn("_generation_failed", doc)
        self.assertEqual(doc["_grounding"], "quota_exhausted")
        self.assertEqual(doc["morning_brew"], ["p1"])

    def test_other_grounding_failures_are_labelled_failed(self):
        _, doc = self._run_main(MODEL_503)
        self.assertEqual(doc["_grounding"], "failed")


MODEL_404 = (
    "404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-3.1-flash-lite is "
    "not found for API version v1beta, or is not supported for generateContent. Call "
    "ListModels to see the list of available models and their supported methods.', "
    "'status': 'NOT_FOUND'}}"
)


class TestFix2ModelNotFoundFailsLoudly(unittest.TestCase):
    """Fix 2 (2026-12-09). Model Health failed on Dec 8 with a transient 503 (the
    pin was listed and the brew generated with it that afternoon), and its issue
    said only "see the job log". Separately, a pin that really is gone would have
    been a 404 that fell into the _generation_failed sentinel, and publish.py
    would have republished yesterday's post on a green run, every day."""

    def _run_main(self, error_for):
        import tempfile
        from unittest import mock
        calls = []

        def fake_call_gemini(system_prompt, user_message, model_name,
                             use_grounding=True, force_json=False):
            calls.append(use_grounding)
            raise RuntimeError(error_for(use_grounding))

        with tempfile.TemporaryDirectory() as tmp:
            out, summary = Path(tmp) / "raw.json", Path(tmp) / "summary.md"
            env = {"OUTPUT_PATH": str(out), "PUNCH_UP": "0", "CORRECTION_NOTES": "",
                   "DRY_RUN": "", "GITHUB_STEP_SUMMARY": str(summary)}
            stdout = __import__("io").StringIO()
            code = None
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(generate_rant, "call_gemini", fake_call_gemini), \
                 mock.patch("sys.stdout", stdout), mock.patch("sys.stderr"):
                try:
                    generate_rant.main()
                except SystemExit as e:
                    code = e.code
            written = json.loads(out.read_text()) if out.exists() else None
            text = summary.read_text() if summary.exists() else ""
            return calls, code, written, text, stdout.getvalue()

    def test_a_404_model_is_recognised_and_overload_or_quota_is_not(self):
        self.assertTrue(generate_rant.is_model_not_found(RuntimeError(MODEL_404)))
        self.assertFalse(generate_rant.is_model_not_found(RuntimeError(MODEL_503)))
        self.assertFalse(generate_rant.is_model_not_found(RuntimeError(GROUNDING_429)))

    def test_a_missing_model_stops_the_run_with_a_clear_error(self):
        calls, code, written, summary, stdout = self._run_main(lambda g: MODEL_404)
        self.assertEqual(code, generate_rant.MODEL_NOT_FOUND_EXIT)
        self.assertNotEqual(code, 0)
        self.assertEqual(calls, [True])          # no second attempt at a dead id
        self.assertIsNone(written)               # no sentinel, so no silent stale republish
        self.assertIn("Gemini model not found", summary)
        self.assertIn("`gemini-3.1-flash-lite`", summary)
        self.assertIn("code=404", summary)
        self.assertIn("::error title=Gemini model not found::", stdout)

    def test_a_404_on_the_ungrounded_attempt_also_stops_it(self):
        calls, code, written, _, _ = self._run_main(
            lambda grounded: GROUNDING_429 if grounded else MODEL_404)
        self.assertEqual(calls, [True, False])
        self.assertEqual(code, generate_rant.MODEL_NOT_FOUND_EXIT)
        self.assertIsNone(written)

    def test_overload_still_falls_back_through_the_sentinel(self):
        """A 503 is a bad morning, not a bad pin: later slots and publish.py's
        fallback are still the right answer."""
        from unittest import mock
        with mock.patch.object(generate_rant.time, "sleep"):
            _, code, written, summary, _ = self._run_main(lambda g: MODEL_503)
        self.assertIsNone(code)
        self.assertTrue(written["_generation_failed"])
        self.assertNotIn("model not found", summary)

    def _fake_genai(self, listed, responses):
        """A google.genai stand-in: models.list() yields `listed`; each
        generate_content() call pops the next response (an Exception is raised)."""
        import types as _types
        from unittest import mock
        calls = []

        class _Models:
            def list(self):
                return [_types.SimpleNamespace(name=f"models/{m}",
                                               supported_actions=["generateContent"])
                        for m in listed]

            def generate_content(self, **kwargs):
                calls.append(kwargs["model"])
                r = responses.pop(0)
                if isinstance(r, Exception):
                    raise r
                return r

        genai = _types.SimpleNamespace(Client=lambda api_key: _types.SimpleNamespace(models=_Models()))
        google = _types.ModuleType("google")
        google.genai = genai
        patches = [mock.patch.dict(sys.modules, {"google": google, "google.genai": genai}),
                   mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test"}),
                   mock.patch.object(generate_rant.time, "sleep"),
                   mock.patch.object(generate_rant, "thinking_kwargs", lambda *a, **k: {}),
                   mock.patch("sys.stdout")]
        return patches, calls

    def _check(self, models, listed, responses):
        import eval_models
        patches, calls = self._fake_genai(listed, responses)
        report = []
        for p in patches:
            p.start()
        try:
            rc = eval_models.check_quota(models, report=report)
        finally:
            for p in reversed(patches):
                p.stop()
        return rc, report, calls

    def test_dec8_one_503_no_longer_fails_the_health_check(self):
        rc, report, calls = self._check(["gemini-3.1-flash-lite"], ["gemini-3.1-flash-lite"],
                                        [RuntimeError(MODEL_503), object()])
        self.assertEqual(rc, 0)
        self.assertEqual(report, [])
        self.assertEqual(len(calls), 2)

    def test_a_retired_pin_fails_and_the_error_reaches_the_issue(self):
        import tempfile, check_model_health
        rc, report, _ = self._check(["gemini-3.1-flash-lite"], ["gemini-3.5-flash"], [])
        self.assertEqual(rc, 1)
        self.assertEqual(report, ["gemini-3.1-flash-lite: GONE — not in models.list(); "
                                  "retired or renamed"])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "gh_output"
            from unittest import mock
            with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(out)}):
                check_model_health.write_error_output(report)
            text = out.read_text()
        self.assertIn("error<<MODEL_HEALTH_EOF\ngemini-3.1-flash-lite: GONE", text)
        self.assertTrue(text.endswith("MODEL_HEALTH_EOF\n"))

    def test_the_issue_step_quotes_the_error(self):
        import subprocess, tempfile
        wf = (REPO / ".github" / "workflows" / "model_health.yml").read_text()
        block = wf.split("      - name: Open/update model-health issue\n", 1)[1]
        self.assertIn("MODEL_ERROR: ${{ steps.check.outputs.error }}", block)
        script = "\n".join(l[10:] for l in block.split("        run: |\n", 1)[1].splitlines())
        script = script.replace("${{ github.server_url }}/${{ github.repository }}/actions/runs/"
                                "${{ github.run_id }}", "RUN_URL")
        fake_gh = ('#!/usr/bin/env bash\nargs="$*"\necho "${args//$\'\\n\'/ }" >> "$GH_LOG"\n'
                   'exit 0\n')
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "gh").write_text(fake_gh)
            (tmp / "gh").chmod(0o755)
            log = tmp / "gh.log"
            log.write_text("")
            env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "GH_LOG": str(log),
                   "MODEL_ERROR": "gemini-3.1-flash-lite: ERROR — code=503 | status=UNAVAILABLE"}
            proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
                                  env=env, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            created = [c for c in log.read_text().splitlines() if c.startswith("issue create")]
        self.assertEqual(len(created), 1)
        self.assertIn("gemini-3.1-flash-lite: ERROR — code=503 | status=UNAVAILABLE", created[0])

    def test_model_health_is_weekly_so_dec9_had_no_slot(self):
        wf = (REPO / ".github" / "workflows" / "model_health.yml").read_text()
        self.assertIn("- cron: '0 14 * * 1'", wf)


class TestUnavailableJudgeIsNeverAPass(unittest.TestCase):
    """2026-09-29 run 36594502371: the judge hit 503 on every attempt, printed
    'treating as PASS', and an unread post shipped as fresh."""

    def _run_judge(self, repetition=None):
        import io
        import tempfile
        import types as _types
        from unittest import mock

        class _Types:
            HttpOptions = GenerateContentConfig = ThinkingConfig = staticmethod(lambda **kw: kw)

        class _Models:
            calls = 0

            def generate_content(self, **kw):
                _Models.calls += 1
                raise RuntimeError(MODEL_503)

        class _Client:
            def __init__(self, **kw):
                self.models = _Models()

        genai = _types.ModuleType("google.genai")
        genai.Client = _Client
        genai.types = _Types
        google = _types.ModuleType("google")
        google.genai = genai
        with tempfile.TemporaryDirectory() as tmp:
            draft = Path(tmp) / "raw.json"
            draft.write_text(json.dumps({"headline": "h", "morning_brew": ["p"]}))
            enriched = Path(tmp) / "enriched.json"
            env = {"INPUT_PATH": str(draft), "GEMINI_API_KEY": "x",
                   "JUDGE_RESULT_PATH": str(enriched)}
            out = io.StringIO()
            with mock.patch.dict(sys.modules, {"google": google, "google.genai": genai,
                                               "google.genai.types": _Types}), \
                 mock.patch.dict(os.environ, env), \
                 mock.patch.object(safety_judge.time, "sleep"), \
                 mock.patch.object(safety_judge, "detect_repetition",
                                   return_value=repetition or []), \
                 mock.patch("sys.stdout", out), mock.patch("sys.stderr"):
                with self.assertRaises(SystemExit) as cm:
                    safety_judge.main()
            return cm.exception.code, json.loads(out.getvalue()), \
                json.loads(enriched.read_text())

    def test_api_outage_is_unavailable_not_pass(self):
        code, verdict, enriched = self._run_judge()
        self.assertEqual(code, safety_judge.JUDGE_UNAVAILABLE_EXIT)
        self.assertEqual(verdict["verdict"], "UNAVAILABLE")
        self.assertTrue(verdict["judge_unavailable"])
        self.assertIn("503", verdict["flags"][-1]["detail"])
        self.assertEqual(enriched["verdict"], "UNAVAILABLE")

    def test_pre_pass_flags_do_not_turn_an_outage_into_a_regen(self):
        code, verdict, _ = self._run_judge(repetition=["repeated phrase 'x'"])
        self.assertEqual(code, safety_judge.JUDGE_UNAVAILABLE_EXIT)
        self.assertEqual(verdict["verdict"], "UNAVAILABLE")
        self.assertEqual(len(verdict["flags"]), 2)

    def test_exit_code_is_distinct_from_pass_and_fail(self):
        self.assertNotIn(safety_judge.JUDGE_UNAVAILABLE_EXIT, (0, 1))


class TestPublishKeepsValidatedContentWhenJudgeUnavailable(unittest.TestCase):
    """publish.main() with the judge unreachable: the last published post stays
    up, marked stale with the real reason, and the unvalidated draft is neither
    published nor archived."""

    PRIOR_GEN_AT = None

    def _run_publish(self, judge_results, prior_age_hours=20, regen_output=None):
        import tempfile
        from datetime import timedelta
        from unittest import mock

        results = list(judge_results)
        archived = []
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw.json"
            pub = Path(tmp) / "daily_output.json"
            raw.write_text(json.dumps({"headline": "UNVALIDATED", "morning_brew": ["new"]}))
            gen_at = (datetime.now(timezone.utc) - timedelta(hours=prior_age_hours)).isoformat()
            self.PRIOR_GEN_AT = gen_at
            pub.write_text(json.dumps({"headline": "VALIDATED", "morning_brew": ["old"],
                                       "generated_at": gen_at, "date": "2026-09-29"}))

            def fake_regen(flags):
                raw.write_text(json.dumps(regen_output))
                return 0

            ident = lambda o: o  # noqa: E731
            with mock.patch.object(publish, "RAW_OUTPUT_PATH", raw), \
                 mock.patch.object(publish, "PUBLISHED_OUTPUT_PATH", pub), \
                 mock.patch.object(publish, "run_judge", lambda save_path=None: results.pop(0)), \
                 mock.patch.object(publish, "check_coverage_window", lambda o: []), \
                 mock.patch.object(publish, "regenerate_with_correction", fake_regen), \
                 mock.patch.object(publish, "archive_dan_output", archived.append), \
                 mock.patch.object(publish, "archive_evals", lambda d: None), \
                 mock.patch.object(publish, "publish_evals_to_docs", lambda: None), \
                 mock.patch.object(publish, "attach_team_pulse", ident), \
                 mock.patch.object(publish, "attach_playoff_race", ident), \
                 mock.patch.object(publish, "patch_box_score_season_types", ident), \
                 mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                rc = publish.main()
            return rc, json.loads(pub.read_text()), archived

    UNAVAILABLE = (3, {"verdict": "UNAVAILABLE", "severity": None, "judge_unavailable": True,
                       "flags": [{"rule": 0, "detail": "judge unavailable — API error: "
                                  "ServerError: code=503 | status=UNAVAILABLE"}]}, None)

    def test_api_outage_keeps_the_last_post_marked_stale(self):
        rc, doc, archived = self._run_publish([self.UNAVAILABLE])
        self.assertEqual(rc, 0)
        self.assertEqual(doc["headline"], "VALIDATED")
        self.assertTrue(doc["_stale"])
        self.assertTrue(doc["_stale_reason"].startswith("judge unavailable: API error"))
        self.assertIn("503", doc["_stale_reason"])
        self.assertEqual(doc["generated_at"], self.PRIOR_GEN_AT)
        self.assertEqual(archived, [])

    def test_judge_timeout_is_treated_the_same(self):
        rc, doc, archived = self._run_publish([(None, None, None)])
        self.assertEqual(doc["headline"], "VALIDATED")
        self.assertTrue(doc["_stale"])
        self.assertIn("timed out", doc["_stale_reason"])
        self.assertEqual(archived, [])

    def test_too_old_prior_post_still_goes_to_safe_fallback(self):
        rc, doc, _ = self._run_publish([self.UNAVAILABLE], prior_age_hours=60)
        self.assertTrue(doc["_fallback"])
        self.assertTrue(doc["_fallback_reason"].startswith("judge unavailable"))

    def test_an_earlier_genuinely_judged_low_draft_still_wins(self):
        low_fail = (1, {"verdict": "FAIL", "severity": "low",
                        "flags": [{"rule": 10, "detail": "repeated phrase"}]}, None)
        rc, doc, archived = self._run_publish(
            [low_fail, self.UNAVAILABLE],
            regen_output={"headline": "REGEN", "morning_brew": ["r"]})
        self.assertEqual(doc["headline"], "UNVALIDATED")  # attempt 1, judged LOW
        self.assertTrue(doc["_quality_warning"])
        self.assertNotIn("_stale", doc)
        self.assertEqual(len(archived), 1)

    def test_a_real_pass_still_publishes_fresh(self):
        rc, doc, archived = self._run_publish(
            [(0, {"verdict": "PASS", "severity": "low", "flags": []}, None)])
        self.assertEqual(doc["headline"], "UNVALIDATED")
        self.assertNotIn("_stale", doc)
        self.assertEqual(len(archived), 1)


class TestTeamPulseCarriesForwardAcrossCleanRunners(unittest.TestCase):
    """rolling_7day.json does not survive between Actions runs, so the NFL
    lookback has to come from yesterday's published board."""

    def prev(self, date_str):
        return {"teams": [{"team": "patriots", "last": {
            "date": date_str, "result": "L", "boston_score": 6, "opponent_score": 35,
            "opponent": "Jacksonville Jaguars", "home": False}}]}

    def test_the_patriots_keep_sundays_result_on_wednesday(self):
        pulse = publish.build_team_pulse(None, None, None, date(2026, 9, 30))
        publish.carry_forward_last(pulse, self.prev("2026-09-27"), date(2026, 9, 30))
        pats = [t for t in pulse["teams"] if t["team"] == "patriots"][0]
        self.assertEqual(pats["last"]["opponent_score"], 35)

    def test_it_drops_once_past_the_lookback(self):
        pulse = publish.build_team_pulse(None, None, None, date(2026, 10, 6))
        publish.carry_forward_last(pulse, self.prev("2026-09-27"), date(2026, 10, 6))
        pats = [t for t in pulse["teams"] if t["team"] == "patriots"][0]
        self.assertIsNone(pats["last"])

    def test_todays_result_wins(self):
        r = {"days": [{"date": "2026-10-05", "patriots": {"boxscore": {
            "game_date": "2026-10-04", "played": True, "season_type": "regular", "home": False,
            "patriots_score": 20, "opponent": "Buffalo Bills", "opponent_score": 17}}}]}
        pulse = publish.build_team_pulse(r, None, None, date(2026, 10, 5))
        publish.carry_forward_last(pulse, self.prev("2026-09-27"), date(2026, 10, 5))
        pats = [t for t in pulse["teams"] if t["team"] == "patriots"][0]
        self.assertEqual(pats["last"]["opponent"], "Buffalo Bills")

    def test_attach_reads_the_published_board(self):
        fn = (REPO / "scripts" / "publish.py").read_text().split("def attach_team_pulse(")[1]
        self.assertIn("carry_forward_last(pulse", fn.split("\ndef ")[0])


class TestSeasonPhaseFraming(unittest.TestCase):
    """The 2026-11-24 bug: "It is a quiet night for the rest of the Hub as the
    Bruins and Red Sox are off". The Bruins were off that night; the Red Sox were
    three weeks past the World Series. Every schedule rule passed it, because "no
    game tonight" is true of an offseason team. The phase was wrong, not the
    schedule."""

    TODAY = "2026-11-24"
    SEASON_CURRENT = {
        "redsox": {"status": "offseason"},
        "bruins": {"status": "regular_season"},
        "celtics": {"status": "regular_season"},
        "patriots": {"status": "regular_season"},
    }
    PUBLISHED = (
        "It is a quiet night for the rest of the Hub as the Bruins and Red Sox are "
        "off, giving us all a chance to take a breath after a hell of a week. The Sox "
        "are buried in offseason trade grades and free agency talk, which is about as "
        "exciting as watching paint dry, while the B's are prepping to host the Jets "
        "on Wednesday."
    )

    def _detect(self, *paragraphs, season_current=None, overrides=None):
        post = {"headline": "Celtics need a win", "morning_brew": list(paragraphs)}
        return safety_judge.detect_offseason_off_night(
            post, self.SEASON_CURRENT if season_current is None else season_current,
            overrides or {}, self.TODAY)

    def test_the_published_2026_11_24_sentence_is_flagged(self):
        flags = self._detect(self.PUBLISHED)
        self.assertEqual(len(flags), 1)
        self.assertIn("redsox", flags[0])
        self.assertEqual(safety_judge.flag_rule(flags[0]), 19)

    def test_in_season_team_off_night_is_not_flagged(self):
        self.assertEqual(self._detect("The Bruins are off tonight, back Wednesday."), [])

    def test_offseason_framing_is_not_flagged(self):
        for sentence in (
            "The Sox are off until pitchers and catchers report.",
            "The Red Sox are off for the winter and I already miss them.",
            "The Sox are deep in hot-stove season, which is a quiet night every night.",
            "The Sox are off to a slow start in free agency.",
            "No baseball talk today, just pure hardwood and ice.",
        ):
            with self.subTest(sentence=sentence):
                self.assertEqual(self._detect(sentence), [])

    def test_other_off_night_wording_is_flagged(self):
        for sentence in ("A rare night off for the Sox.",
                         "The Red Sox are dark tonight, so it's all Celtics."):
            with self.subTest(sentence=sentence):
                self.assertEqual(len(self._detect(sentence)), 1)

    def test_unknown_phase_is_skipped(self):
        # An empty entry is a fetch failure, not an offseason.
        self.assertEqual(self._detect(self.PUBLISHED, season_current={"redsox": {}}), [])

    def test_unexpired_elimination_counts_as_offseason(self):
        overrides = {"eliminations": {"bruins": {"expires": "2026-12-01"}}}
        flags = self._detect("The Bruins are off tonight.",
                             season_current={}, overrides=overrides)
        self.assertEqual(len(flags), 1)

    def test_expired_elimination_is_ignored(self):
        overrides = {"eliminations": {"bruins": {"expires": "2026-09-15"}}}
        self.assertEqual(self._detect("The Bruins are off tonight.",
                                      season_current={}, overrides=overrides), [])

    def test_rule_19_is_wired_everywhere(self):
        self.assertEqual(safety_judge.RULE_TITLES[19], "Season-phase framing")
        self.assertIn("\n19. Season-phase framing", safety_judge.JUDGE_PROMPT)
        self.assertIn("1-27", safety_judge.JUDGE_PROMPT)
        html = (REPO / "docs" / "index.html").read_text()
        self.assertIn("season_phase_check === 'fail') status[19]", html)
        self.assertIn('"season_phase_check"', (REPO / "scripts" / "publish.py").read_text())
        prompt = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        self.assertIn("OFF DAYS ARE FOR IN-SEASON TEAMS ONLY", prompt)


class TestUSHolidays(unittest.TestCase):
    """Thanksgiving 2026 shipped with no mention of Thanksgiving: nothing told
    the model the date was a holiday. These pin the calendar and the block."""

    def test_floating_holidays(self):
        cases = {
            "2026-11-26": "thanksgiving",   # 4th Thursday of November
            "2027-11-25": "thanksgiving",
            "2026-05-25": "memorial_day",   # last Monday of May
            "2027-04-19": "patriots_day",   # 3rd Monday of April
            "2026-01-19": "mlk_day",
            "2026-09-07": "labor_day",
            "2026-06-21": "fathers_day",
        }
        for iso, key in cases.items():
            h = us_holidays.holiday_on(date.fromisoformat(iso))
            self.assertIsNotNone(h, iso)
            self.assertEqual(h["key"], key, iso)

    def test_ordinary_day_has_no_block(self):
        self.assertIsNone(us_holidays.compute_holiday_context("2026-11-18"))

    def test_thanksgiving_block_carries_tone_and_verified_games(self):
        facts = json.loads((REPO / "data" / "historical_facts.json").read_text())
        traditions = json.loads((REPO / "data" / "holiday_traditions.json").read_text())
        ctx = us_holidays.compute_holiday_context("2026-11-26", facts, traditions)
        today = ctx["today"]
        self.assertEqual(today["tone"], "festive")
        self.assertTrue(today["traditions"]["dan_traditions"])
        self.assertTrue(all(g["holiday"] == "thanksgiving" for g in today["holiday_games"]))
        self.assertNotIn("yesterday", ctx)

    def test_day_after_recaps_holiday_games(self):
        ctx = us_holidays.compute_holiday_context("2026-12-26")
        self.assertEqual(ctx["yesterday"]["key"], "christmas")
        self.assertNotIn("today", ctx)

    def test_eve_gets_tomorrow(self):
        ctx = us_holidays.compute_holiday_context("2026-11-25")
        self.assertEqual(ctx["tomorrow"]["key"], "thanksgiving")

    def test_respectful_holidays_have_no_jokes_seeded(self):
        traditions = json.loads((REPO / "data" / "holiday_traditions.json").read_text())
        for key, _, tone, _, _ in us_holidays._RULES:
            if tone == us_holidays.RESPECTFUL:
                self.assertFalse((traditions.get(key) or {}).get("dan_traditions"), key)

    def test_traditions_keys_match_calendar(self):
        traditions = json.loads((REPO / "data" / "holiday_traditions.json").read_text())
        known = {r[0] for r in us_holidays._RULES}
        extra = {k for k in traditions if not k.startswith("_") and k != "updated"} - known
        self.assertFalse(extra, f"traditions for unknown holidays: {extra}")

    def test_holiday_games_reference_known_holidays(self):
        facts = json.loads((REPO / "data" / "historical_facts.json").read_text())
        known = {r[0] for r in us_holidays._RULES}
        for g in facts["holiday_games"]:
            self.assertIn(g["holiday"], known)
            self.assertTrue(g.get("result") and g.get("date"))

    def test_block_injected_into_user_message(self):
        ctx = us_holidays.compute_holiday_context("2026-11-26")
        msg = generate_rant.build_user_message(
            {}, [], [], {}, today_iso="2026-11-26", holiday=ctx)
        self.assertIn("HOLIDAY (computed from the calendar", msg)
        self.assertIn('"thanksgiving"', msg)
        plain = generate_rant.build_user_message({}, [], [], {}, today_iso="2026-11-18")
        self.assertNotIn("HOLIDAY", plain)

    def test_prompts_know_about_holidays(self):
        system = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        self.assertIn("Holiday Mode", system)
        self.assertIn('tone "respectful"', system)
        self.assertIn("holiday_games", safety_judge.JUDGE_PROMPT)


DEC1 = "2026-12-01"
DEC1_SCHEDULE = {
    "generated_at": "2026-12-01T05:15:58+00:00",
    "from_date": DEC1, "to_date": "2026-12-08",
    "games": [
        {"sport": "NHL", "team": "bruins", "game_id": "2026020440",
         "date": DEC1, "day_of_week": "Tuesday", "time_et": "8:00 PM ET",
         "datetime_utc": "2026-12-02T01:00:00+00:00",
         "home_team": "Boston Bruins", "away_team": "Colorado Avalanche",
         "venue": "TD Garden", "status": "", "season_type": "regular",
         "broadcast": None, "notes": {"opponent_abbrev": "COL"}},
        {"sport": "NBA", "team": "celtics", "game_id": "401810210",
         "date": "2026-12-02", "day_of_week": "Wednesday", "time_et": "7:30 PM ET",
         "datetime_utc": "2026-12-03T00:30:00+00:00",
         "home_team": "Boston Celtics", "away_team": "Charlotte Hornets",
         "venue": "TD Garden", "status": "", "season_type": "regular",
         "broadcast": None, "notes": {}},
        {"sport": "NHL", "team": "bruins", "game_id": "2026020462",
         "date": "2026-12-05", "day_of_week": "Saturday", "time_et": "1:00 PM ET",
         "datetime_utc": "2026-12-05T18:00:00+00:00",
         "home_team": "Boston Bruins", "away_team": "Detroit Red Wings",
         "venue": "TD Garden", "status": "", "season_type": "regular",
         "broadcast": None, "notes": {"opponent_abbrev": "DET"}},
    ],
}


class TestJudgeScheduleIsBostonTime(unittest.TestCase):
    """2026-12-01, cause A: the LLM judge failed "the Bruins play the Avalanche
    tonight" under rule 15, saying the schedule listed the game for "Tuesday,
    2026-12-02". It had read datetime_utc. 8 PM ET on Dec 1 is 01:00 UTC Dec 2."""

    def test_view_drops_utc_and_keeps_the_boston_date(self):
        view = generate_rant.schedule_for_prompt(DEC1_SCHEDULE)
        text = json.dumps(view)
        self.assertNotIn("datetime_utc", text)
        self.assertNotIn("2026-12-02T01:00", text)
        self.assertNotIn("generated_at", text)
        bruins = view["games"][0]
        self.assertEqual(bruins["date"], DEC1)
        self.assertEqual(bruins["day_of_week"], "Tuesday")
        self.assertEqual(bruins["time_et"], "8:00 PM ET")
        self.assertEqual(bruins["matchup"], "Colorado Avalanche at Boston Bruins")
        self.assertEqual(bruins["home_or_away"], "home")
        self.assertEqual(bruins["team"], "bruins")
        self.assertEqual(bruins["sport"], "NHL")

    def test_judge_payload_uses_the_view(self):
        src = (REPO / "scripts" / "safety_judge.py").read_text()
        self.assertIn('"upcoming_schedule": schedule_for_prompt(schedule)', src)

    def test_generator_prompt_has_no_utc_timestamp(self):
        msg = generate_rant.build_user_message({}, DEC1_SCHEDULE, [], {}, today_iso=DEC1)
        self.assertNotIn("datetime_utc", msg)
        self.assertNotIn("2026-12-02T01:00", msg)
        self.assertIn('"date": "2026-12-01"', msg)

    def test_rule_15_says_dates_are_boston_dates(self):
        self.assertIn("Game dates are Boston calendar dates", safety_judge.JUDGE_PROMPT)
        self.assertIn("Never derive a date from a UTC", safety_judge.JUDGE_PROMPT)

    def test_doubleheader_marker_survives(self):
        sched = {"games": [{"sport": "MLB", "team": "redsox", "date": "2026-09-26",
                            "home_team": "Boston Red Sox", "away_team": "Chicago Cubs",
                            "notes": {"doubleheader": True, "game_number": 2}}]}
        game = generate_rant.schedule_for_prompt(sched)["games"][0]
        self.assertTrue(game["doubleheader"])
        self.assertEqual(game["game_number"], 2)

    def test_a_timestamp_date_is_converted_not_sliced(self):
        """A per-team schedule writes `date` as the raw UTC timestamp. Its first
        ten characters are the UTC day, which for an evening game is tomorrow."""
        game = generate_rant.schedule_for_prompt({"games": [
            {"team": "bruins", "date": "2026-12-02T01:00:00Z"}]})["games"][0]
        self.assertEqual(game["date"], DEC1)
        game = generate_rant.schedule_for_prompt({"games": [
            {"team": "bruins", "datetime_utc": "2026-12-02T01:00:00+00:00"}]})["games"][0]
        self.assertEqual(game["date"], DEC1)

    def test_shared_helper(self):
        self.assertEqual(pipeline_dates.et_date_iso("2026-12-02T01:00:00+00:00"), DEC1)
        self.assertEqual(pipeline_dates.et_date_iso("2026-12-03T00:30Z"), "2026-12-02")
        self.assertEqual(pipeline_dates.et_date_iso(DEC1), DEC1)
        self.assertIsNone(pipeline_dates.et_date_iso("TBD"))
        self.assertIsNone(pipeline_dates.parse_instant(DEC1))  # a date is not an instant
        self.assertEqual(pipeline_dates.parse_instant("2026-12-03T00:30Z").hour, 0)

    def test_bare_list_and_junk_are_tolerated(self):
        self.assertEqual(len(generate_rant.schedule_for_prompt(DEC1_SCHEDULE["games"])["games"]), 3)
        self.assertEqual(generate_rant.schedule_for_prompt(None), {"games": []})


class TestPhantomGameSportWords(unittest.TestCase):
    """2026-12-01, cause B: "I'll be glued to the TV at eight o'clock for the hockey
    game" closed a Celtics paragraph, named no team, inherited the Celtics, and was
    flagged as a phantom Celtics game on the night the Bruins really played."""

    CELTICS_PARAGRAPH = (
        "I haven't seen the C's move the ball like that in an age, and watching them "
        "dismantle Dallas on Monday night felt like a spiritual experience. Nothing "
        "else happening on the Boston sports front today, so I'll be glued to the TV "
        "at eight o'clock for the hockey game."
    )

    def _detect(self, *paragraphs):
        post = {"headline": "C's roll in Dallas", "morning_brew": list(paragraphs)}
        return safety_judge.detect_phantom_game(post, DEC1_SCHEDULE, DEC1)

    def test_the_2026_12_01_hockey_sentence_is_not_a_celtics_game(self):
        self.assertEqual(self._detect(self.CELTICS_PARAGRAPH), [])

    def test_sport_words_map_to_their_team(self):
        for text, team in (("for the hockey game", "bruins"), ("puck drop is at eight", "bruins"),
                           ("back on the ice", "bruins"), ("basketball tonight", "celtics"),
                           ("tip-off at 7:30", "celtics"), ("hoops", "celtics"),
                           ("football Sunday", "patriots"), ("kickoff at one", "patriots"),
                           ("baseball", "redsox"), ("first pitch at seven", "redsox")):
            with self.subTest(text=text):
                self.assertEqual(safety_judge._sport_words_named(text), {team})

    def test_a_real_phantom_still_flags(self):
        # The C's do not play on Dec 1; a basketball sentence in a Bruins
        # paragraph is still the Celtics' claim, and still wrong.
        flags = self._detect(
            "The Bruins had a rough weekend. Tip-off is tonight at seven and I need a "
            "big night from the bench.")
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("celtics", flags[0])

    def test_named_team_still_beats_the_sport_word(self):
        flags = self._detect("The C's play tonight, right after the hockey game ends.")
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("celtics", flags[0])

    def test_sport_words_stay_out_of_other_checks(self):
        self.assertNotIn("hockey", json.dumps(safety_judge.PHANTOM_TEAM_ALIASES))


class TestGameDayDeferral(unittest.TestCase):
    """2026-12-01, cause C: the retry published "wait for the Bruins to take the ice
    at the Garden later this week" on the morning of Bergeron's jersey night, and
    rule 16 passed it because the post named the Bruins."""

    PUBLISHED = json.loads((REPO / "docs" / "data" / "posts" / "2026-12-01.json").read_text())

    def _detect(self, *paragraphs, today=DEC1, schedule=DEC1_SCHEDULE):
        post = {"headline": "C's roll in Dallas", "morning_brew": list(paragraphs)}
        return safety_judge.detect_gameday_omission(post, schedule, today)

    def test_the_published_2026_12_01_post_is_flagged(self):
        flags = safety_judge.detect_gameday_omission(self.PUBLISHED, DEC1_SCHEDULE, DEC1)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("bruins", flags[0])
        self.assertIn("later this week", flags[0])
        self.assertIn("8:00 PM ET", flags[0])
        self.assertEqual(safety_judge.flag_rule(flags[0]), 16)

    def test_the_correct_first_draft_passes(self):
        self.assertEqual(self._detect(
            "The Bruins host the Avalanche tonight at the Garden, and Bergeron's "
            "number goes to the rafters before puck drop. Colorado is rolling and "
            "we need Swayman sharp from the jump."), [])

    def test_other_deferral_wordings_flag(self):
        for sentence in ("We will not see the Bruins take the ice until Saturday.",
                         "The B's get back in action this weekend.",
                         "We'll see what the Bruins have next time out.",
                         "Hockey fans wait for the Bruins next week."):
            with self.subTest(sentence=sentence):
                flags = self._detect(sentence)
                self.assertEqual(len(flags), 1, flags)
                self.assertIn("deferred", flags[0])

    def test_tonight_plus_a_later_game_is_fine(self):
        self.assertEqual(self._detect(
            "The Bruins get the Avalanche tonight and then play again this weekend."), [])

    def test_a_named_later_game_is_a_real_look_ahead(self):
        self.assertEqual(self._detect(
            "The Bruins host the Avalanche tonight at eight. Detroit comes to the "
            "Garden this weekend, and the Bruins will need every point."), [])
        self.assertEqual(self._detect(
            "Bergeron night is tonight. After that the Bruins see Detroit on Saturday "
            "afternoon at the Garden, and later this week we find out who sticks."), [])

    def test_non_game_news_later_this_week_is_fine(self):
        self.assertEqual(self._detect(
            "The Bruins play the Avalanche tonight. The Bruins could make a roster "
            "decision later this week."), [])

    def test_a_team_not_playing_today_can_be_deferred(self):
        # The Celtics really are off until the 2nd.
        self.assertEqual(self._detect(
            "The Bruins host Colorado tonight. The C's take the floor later this week."), [])

    def test_heading_home_later_is_fine_on_a_road_day(self):
        sched = {"games": [{"sport": "MLB", "team": "redsox", "date": "2026-05-18",
                            "time_et": "7:10 PM ET", "home_team": "Detroit Tigers",
                            "away_team": "Boston Red Sox"}]}
        self.assertEqual(self._detect(
            "The Sox are in Detroit tonight. We are searching for some consistency "
            "before the Red Sox head back to Fenway later this week.",
            today="2026-05-18", schedule=sched), [])

    def test_this_weekend_is_today_on_a_saturday(self):
        self.assertEqual(self._detect(
            "The Bruins finally take the ice this weekend.", today="2026-12-05"), [])

    def test_deferral_flags_even_on_a_crowded_day(self):
        sched = {"games": DEC1_SCHEDULE["games"] + [
            {"sport": "NBA", "team": "celtics", "date": DEC1, "time_et": "7:30 PM ET",
             "home_team": "Boston Celtics", "away_team": "Charlotte Hornets"},
            {"sport": "NFL", "team": "patriots", "date": DEC1, "time_et": "8:15 PM ET",
             "home_team": "New England Patriots", "away_team": "Buffalo Bills"}]}
        flags = self._detect(
            "The C's host Charlotte tonight. The Pats and Bills kick off tonight too. "
            "We wait for the Bruins to take the ice later this week.", schedule=sched)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("bruins", flags[0])

    def test_rule_16_prompt_covers_deferral_text(self):
        self.assertIn("next time out", safety_judge.JUDGE_PROMPT)

    def test_rule_16_prompt_covers_deferral(self):
        self.assertIn("MOVES a team scheduled today to a later time", safety_judge.JUDGE_PROMPT)
        self.assertIn("later this week", safety_judge.JUDGE_PROMPT)


class TestUpcomingDropsGamesThatAlreadyHappened(unittest.TestCase):
    """Fix 2. The 2026-12-03 post (run at 4:55 AM ET) listed "WED 2 Charlotte
    Hornets at Boston Celtics 7:30 PM ET" under Upcoming. That game ended the
    night before. Its datetime_utc is 2026-12-03T00:30Z, and fetch_nba.py's
    window opened at 00:00 UTC on the run day, 7 PM ET the evening before."""

    # 3:00 AM ET on Thursday 2026-12-03 (EST, UTC-5).
    RUN_AT = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)
    HORNETS = {"sport": "NBA", "team": "celtics", "date": "2026-12-02",
               "day_of_week": "Wednesday", "time_et": "7:30 PM ET",
               "datetime_utc": "2026-12-03T00:30:00+00:00",
               "home_team": "Boston Celtics", "away_team": "Charlotte Hornets",
               "status": "Scheduled"}
    RED_WINGS = {"sport": "NHL", "team": "bruins", "date": "2026-12-05",
                 "day_of_week": "Saturday", "time_et": "1:00 PM ET",
                 "datetime_utc": "2026-12-05T18:00:00+00:00",
                 "home_team": "Boston Bruins", "away_team": "Detroit Red Wings",
                 "status": "Scheduled"}

    def setUp(self):
        os.environ.pop(pipeline_dates.AS_OF_ENV, None)

    def test_last_nights_game_is_not_upcoming_at_a_3am_run(self):
        # Even with a stale "Scheduled" status, the start time rules it out.
        self.assertFalse(pipeline_dates.is_upcoming_game(self.HORNETS, self.RUN_AT, replay=False))
        self.assertTrue(pipeline_dates.is_upcoming_game(self.RED_WINGS, self.RUN_AT, replay=False))

    def test_a_final_game_is_never_upcoming(self):
        final = {**self.RED_WINGS, "status": "Final/OT"}
        self.assertFalse(pipeline_dates.is_upcoming_game(final, self.RUN_AT, replay=False))

    def test_later_today_is_upcoming_and_tbd_goes_by_date(self):
        tonight = {**self.HORNETS, "date": "2026-12-03", "datetime_utc": "2026-12-04T00:30:00+00:00"}
        self.assertTrue(pipeline_dates.is_upcoming_game(tonight, self.RUN_AT, replay=False))
        tbd_today = {**tonight, "time_et": "TBD", "datetime_utc": "2026-12-03T05:00:00+00:00"}
        self.assertTrue(pipeline_dates.is_upcoming_game(tbd_today, self.RUN_AT, replay=False))
        tbd_yesterday = {**tbd_today, "date": "2026-12-02", "datetime_utc": "2026-12-02T05:00:00+00:00"}
        self.assertFalse(pipeline_dates.is_upcoming_game(tbd_yesterday, self.RUN_AT, replay=False))

    def test_a_replay_keeps_its_own_days_games_even_once_they_are_final(self):
        os.environ[pipeline_dates.AS_OF_ENV] = "2026-12-02"
        try:
            run_at = pipeline_dates.run_instant(now=datetime(2026, 12, 4, 12, tzinfo=timezone.utc))
            self.assertTrue(pipeline_dates.is_replay_run(now=datetime(2026, 12, 4, 12, tzinfo=timezone.utc)))
        finally:
            os.environ.pop(pipeline_dates.AS_OF_ENV, None)
        self.assertEqual(run_at, datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))  # 00:00 ET
        final_now = {**self.HORNETS, "status": "Final"}
        self.assertTrue(pipeline_dates.is_upcoming_game(final_now, run_at, replay=True))

    def test_run_instant_is_the_clock_on_a_live_run(self):
        now = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)
        self.assertEqual(pipeline_dates.run_instant(now=now), now)

    def test_upcoming_list_drops_it(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "upcoming_schedule.json"
            path.write_text(json.dumps({"games": [self.HORNETS, self.RED_WINGS]}))
            built = generate_rant.build_schedule_from_fetcher(path, self.RUN_AT)
        self.assertEqual([g["matchup"] for g in built], ["Detroit Red Wings at Boston Bruins"])

    def test_merged_schedule_drops_it(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            nba = {"from_date": "2026-12-03", "to_date": "2026-12-10", "games": [
                {"game_id": "1", "date": "2026-12-03T00:30Z", "opponent": "Charlotte Hornets",
                 "home": True, "status": "Final", "venue": "TD Garden"},
                {"game_id": "2", "date": "2026-12-06T00:30Z", "opponent": "Detroit Pistons",
                 "home": False, "status": "Scheduled", "venue": ""}]}
            (tmp / "celtics_schedule.json").write_text(json.dumps(nba))
            teams = {"celtics": {**fetch_schedule.TEAMS["celtics"], "file": tmp / "celtics_schedule.json"}}
            out = tmp / "upcoming_schedule.json"
            with mock.patch.object(fetch_schedule, "TEAMS", teams), \
                    mock.patch.object(fetch_schedule, "OUTPUT_PATH", out), \
                    mock.patch.object(fetch_schedule, "DATA_DIR", tmp), \
                    mock.patch.object(fetch_schedule, "run_instant", lambda: self.RUN_AT), \
                    mock.patch.object(fetch_schedule, "is_replay_run", lambda: False):
                fetch_schedule.main()
            games = json.loads(out.read_text())["games"]
        self.assertEqual([(g["date"], g["away_team"]) for g in games],
                         [("2026-12-05", "Boston Celtics")])

    def test_nba_window_opens_at_midnight_in_boston(self):
        import tempfile
        from unittest import mock
        events = {"events": [
            {"id": "1", "date": "2026-12-03T00:30Z", "competitions": [{"competitors": [
                {"team": {"id": fetch_nba.CELTICS_TEAM_ID}, "homeAway": "home"},
                {"team": {"id": "30", "displayName": "Charlotte Hornets"}, "homeAway": "away"}],
                "status": {"type": {"description": "Final"}}}]},
            {"id": "2", "date": "2026-12-06T00:30Z", "competitions": [{"competitors": [
                {"team": {"id": fetch_nba.CELTICS_TEAM_ID}, "homeAway": "away"},
                {"team": {"id": "8", "displayName": "Detroit Pistons"}, "homeAway": "home"}],
                "status": {"type": {"description": "Scheduled"}}}]}]}
        os.environ[pipeline_dates.AS_OF_ENV] = "2026-12-03"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "celtics_schedule.json"
                with mock.patch.object(fetch_nba, "fetch_json", lambda url: events), \
                        mock.patch.object(fetch_nba, "SCHEDULE_PATH", out):
                    fetch_nba.fetch_schedule()
                ids = [g["game_id"] for g in json.loads(out.read_text())["games"]]
        finally:
            os.environ.pop(pipeline_dates.AS_OF_ENV, None)
        self.assertEqual(ids, ["2"])

    def test_tbd_game_keeps_its_own_date(self):
        out = fetch_schedule.normalize_game(
            {"date": "2026-12-05", "home": True, "opponent": "Buffalo Bills"},
            "patriots", {"sport": "NFL", "name": "New England Patriots"})
        self.assertEqual((out["date"], out["day_of_week"], out["time_et"]),
                         ("2026-12-05", "Saturday", "TBD"))


FIXTURES = REPO / "tests" / "fixtures"

import game_flow  # noqa: E402
import game_context  # noqa: E402

NHL_DEC1 = json.loads((FIXTURES / "nhl_score_2026-12-01_col_at_bos.json").read_text())["games"][0]
NFL_NOV29 = json.loads((FIXTURES / "espn_nfl_summary_2026-11-29_ne_at_lac.json").read_text())


def _flow_rolling(bruins_flow=None, patriots_flow=None):
    """rolling_7day as update_store builds it, with the fetchers' flat boxscores."""
    days = [{"date": "2026-11-30", "patriots": {"boxscore": {
        "game_date": "2026-11-29", "played": True, "home": False,
        "opponent": "Los Angeles Chargers", "patriots_score": 35, "opponent_score": 10,
        **({"game_flow": patriots_flow} if patriots_flow else {})}}},
            {"date": "2026-12-02", "bruins": {"boxscore": {
        "game_date": "2026-12-01", "played": True, "home": True,
        "opponent": "Colorado Avalanche", "bruins_score": 3, "opponent_score": 6,
        "period_scores": {"1": {"bruins": 1, "opponent": 1}, "2": {"bruins": 1, "opponent": 2},
                          "3": {"bruins": 1, "opponent": 3}},
        **({"game_flow": bruins_flow} if bruins_flow else {})}}}]
    return {"days": days}


class TestGameFlowFromScoringPlays(unittest.TestCase):
    """2026-12-02: the brew said the Bruins "clawed our way back to a tie" before
    Colorado "pulled away in the third". NHL.com: 1-1 after one, 3-2 Colorado after
    two, never tied in the third, 6-3 only after two empty-net goals. The model had
    per-period goal counts and summed them into a story."""

    def test_avalanche_game_states_what_really_happened(self):
        flow = game_flow.nhl_game_flow(NHL_DEC1)
        self.assertEqual(
            [(p["label"], p["bruins"], p["opponent"]) for p in flow["score_after_period"]],
            [("1st", 1, 1), ("2nd", 2, 3), ("3rd", 3, 6)])
        self.assertEqual(flow["final"], {"bruins": 3, "opponent": 6})
        self.assertFalse(flow["boston_ever_led"])
        self.assertTrue(flow["boston_ever_trailed"])
        self.assertEqual(flow["periods_tied"], ["1st", "2nd"])
        self.assertFalse(flow["tied_in_final_period"])
        self.assertEqual(flow["largest_deficit"], 3)
        self.assertEqual(flow["empty_net_goals"], {"bruins": 0, "opponent": 2})
        self.assertEqual(flow["score_without_empty_net_goals"], {"bruins": 3, "opponent": 4})
        self.assertEqual(flow["decided_in"], "regulation")
        self.assertIn("The Bruins never led.", flow["summary"])
        self.assertIn("was NOT tied at any point in the 3rd period", flow["summary"])
        self.assertIn("2 empty-net goals", flow["summary"])
        self.assertNotIn("—", flow["summary"])  # it reaches Dan's prompt verbatim

    def test_patriots_chargers_game(self):
        flow = game_flow.nfl_game_flow(NFL_NOV29, "NE")
        self.assertEqual(
            [(p["label"], p["patriots"], p["opponent"]) for p in flow["score_after_period"]],
            [("Q1", 0, 7), ("Q2", 21, 7), ("Q3", 28, 10), ("Q4", 35, 10)])
        self.assertTrue(flow["boston_ever_led"])
        self.assertTrue(flow["boston_ever_trailed"])
        self.assertEqual(flow["periods_tied"], ["Q2"])
        self.assertEqual(flow["lead_changes"], 1)
        self.assertEqual(flow["largest_deficit"], 7)
        self.assertEqual(flow["largest_boston_lead"], 25)
        self.assertNotIn("empty_net_goals", flow)

    def _events(self, *running):
        return [{"period": p, "boston": b, "opponent": o, "empty_net": False}
                for p, b, o in running]

    def test_a_tie_carried_into_overtime_is_tied_in_the_final_period(self):
        flow = game_flow.build_game_flow(
            self._events((1, 0, 1), (3, 1, 1), (4, 2, 1)),
            team_key="bruins", team_name="Bruins", opponent_name="Rangers",
            periods_played=4, period_labels=game_flow.NHL_PERIOD_LABELS, sport="NHL",
            final_boston=2, final_opponent=1, decided_in="overtime", track_empty_net=True)
        self.assertEqual(flow["periods_tied"], ["3rd", "OT"])
        self.assertTrue(flow["tied_in_final_period"])
        self.assertTrue(flow["boston_ever_led"])
        self.assertEqual(flow["decided_in"], "overtime")

    def test_a_shootout_never_counts_as_a_tied_period(self):
        game = {"homeTeam": {"abbrev": "BOS", "score": 3, "commonName": {"default": "Bruins"}},
                "awayTeam": {"abbrev": "TOR", "score": 2, "commonName": {"default": "Maple Leafs"}},
                "periodDescriptor": {"number": 5, "periodType": "SO"},
                "goals": [{"period": 1, "timeInPeriod": "05:00", "teamAbbrev": "TOR"},
                          {"period": 2, "timeInPeriod": "05:00", "teamAbbrev": "BOS"},
                          {"period": 3, "timeInPeriod": "05:00", "teamAbbrev": "BOS"},
                          {"period": 3, "timeInPeriod": "15:00", "teamAbbrev": "TOR"},
                          {"period": 5, "timeInPeriod": "00:00", "teamAbbrev": "BOS"}]}
        flow = game_flow.nhl_game_flow(game)
        self.assertEqual(flow["decided_in"], "shootout")
        self.assertNotIn("SO", flow["periods_tied"])
        self.assertIn("OT", flow["periods_tied"])

    def test_missing_or_broken_input_gives_no_flow(self):
        self.assertIsNone(game_flow.nhl_game_flow(None))
        self.assertIsNone(game_flow.nfl_game_flow({}))
        broken = json.loads(json.dumps(NFL_NOV29))
        del broken["scoringPlays"][1]["homeScore"]
        self.assertIsNone(game_flow.nfl_game_flow(broken))

    def test_fetch_nhl_writes_game_flow_into_the_boxscore(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "bruins_boxscore.json"
            calls = {"n": 0}

            def fake_fetch(url):
                calls["n"] += 1
                return {"games": [NHL_DEC1]} if "/score/" in url else {}
            with mock.patch.object(fetch_nhl, "fetch_json", fake_fetch), \
                    mock.patch.object(fetch_nhl, "BOXSCORE_PATH", out), \
                    mock.patch.object(fetch_nhl, "target_game_iso", lambda: "2026-12-01"):
                fetch_nhl.fetch_boxscore()
            box = json.loads(out.read_text())
        self.assertNotIn("error", box)
        self.assertEqual(box["game_flow"]["periods_tied"], ["1st", "2nd"])
        self.assertIn("period_scores", box)  # unchanged, still there for the widget


class TestGameFlowReachesTheWriter(unittest.TestCase):

    def test_flows_are_hoisted_newest_first(self):
        rolling = _flow_rolling(game_flow.nhl_game_flow(NHL_DEC1),
                                game_flow.nfl_game_flow(NFL_NOV29))
        flows = generate_rant.compute_game_flows(rolling, "2026-12-02")
        self.assertEqual([(f["team"], f["game_date"]) for f in flows],
                         [("bruins", "2026-12-01"), ("patriots", "2026-11-29")])
        self.assertEqual(flows[0]["game_day_of_week"], "Tuesday")
        self.assertEqual(flows[0]["opponent"], "Colorado Avalanche")

    def test_a_game_on_or_after_today_is_not_a_flow(self):
        rolling = _flow_rolling(game_flow.nhl_game_flow(NHL_DEC1))
        self.assertEqual(generate_rant.compute_game_flows(rolling, "2026-12-01"), [])

    def test_prompt_carries_the_block_and_the_instruction(self):
        rolling = _flow_rolling(game_flow.nhl_game_flow(NHL_DEC1))
        message = generate_rant.build_user_message(rolling, [], [], {}, today_iso="2026-12-02")
        block = message.split("GAME_FLOW (")[1].split("\n\n")[0]
        self.assertIn("ONLY source", block)
        self.assertIn("never add them up", block)
        self.assertIn("was NOT tied at any point in the 3rd period", block)

    def test_no_flow_no_block(self):
        message = generate_rant.build_user_message(_flow_rolling(), [], [], {},
                                                   today_iso="2026-12-02")
        self.assertNotIn("GAME_FLOW (", message)

    def test_persona_prompt_explains_it(self):
        prompt = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        section = prompt.split("How The Game Unfolded Is Data:")[1].split("Trend Watch:")[0]
        self.assertIn("GAME_FLOW", section)
        self.assertNotIn("—", section)


class TestGameFlowContradiction(unittest.TestCase):
    """Rule 20, the deterministic half of the 2026-12-02 fix."""

    DEC2_SENTENCE = ("The Bruins just couldn't handle the Avalanche, giving up six goals and "
                     "watching them pull away in the third period after we had clawed our way "
                     "back to a tie.")

    def setUp(self):
        self.rolling = _flow_rolling(game_flow.nhl_game_flow(NHL_DEC1),
                                     game_flow.nfl_game_flow(NFL_NOV29))

    def _detect(self, *paragraphs, rolling=None):
        return safety_judge.detect_game_flow_contradiction(
            {"headline": "", "morning_brew": list(paragraphs)},
            self.rolling if rolling is None else rolling, "2026-12-02")

    def test_the_published_sentence_is_flagged(self):
        flags = self._detect(self.DEC2_SENTENCE)
        self.assertEqual(len(flags), 1)
        self.assertIn('"to a tie"', flags[0])
        self.assertIn("not in 3rd", flags[0])
        self.assertIn("Colorado Avalanche", flags[0])
        self.assertIn("GAME_FLOW says:", flags[0])

    def test_claims_the_flow_rules_out(self):
        for text in ("The Bruins took a 2-1 lead in the second.",
                     "The Bruins were tied heading into the third.",
                     "The Bruins blew the lead in the third.",
                     "The Patriots never trailed against the Chargers.",
                     "The Patriots were tied at the half."):
            with self.subTest(text=text):
                self.assertEqual(len(self._detect(text)), 1)

    def test_claims_the_flow_supports(self):
        for text in ("The Bruins tied it at one in the first, but trailed 3-2 after two.",
                     "The Bruins never led against Colorado.",
                     "The Bruins were tied at one after one.",
                     "The Patriots came back from a 7-0 hole against the Chargers.",
                     "The Patriots took the lead in the second quarter and never looked back.",
                     "The Patriots were tied at seven in the second quarter."):
            with self.subTest(text=text):
                self.assertEqual(self._detect(text), [])

    def test_sentences_it_must_leave_alone(self):
        for text in (
                # The opponent as the subject is not a Boston claim.
                "Colorado took the lead in the second period and the Bruins never caught up.",
                # Looking forward, or back at another season.
                "The Bruins need to take the lead early against Detroit on Saturday.",
                "Back in 2011 the Bruins came back from down three to tie it.",
                # No flow for the Celtics, so nothing to contradict.
                "The Celtics came back to tie it in the fourth.",
                # "Tied" that is not about the score.
                "The Bruins tied a franchise record for shots.",
                "The Bruins are tied for third in the division."):
            with self.subTest(text=text):
                self.assertEqual(self._detect(text), [])

    def test_a_sport_word_or_the_paragraph_names_the_team(self):
        self.assertEqual(len(self._detect(
            "Bergeron night ended in a loss. On the ice, we had clawed our way back to a "
            "tie before the third.")), 1)

    def test_no_game_flow_means_no_flag(self):
        self.assertEqual(self._detect(self.DEC2_SENTENCE, rolling=_flow_rolling()), [])

    def test_rule_20_is_wired_everywhere(self):
        self.assertEqual(safety_judge.RULE_TITLES[20], "Game-flow contradiction")
        self.assertIn("\n20. Game-flow contradiction", safety_judge.JUDGE_PROMPT)
        self.assertIn("1-27", safety_judge.JUDGE_PROMPT)
        self.assertEqual(safety_judge.flag_rule("game flow: \"to a tie\" contradicts"), 20)
        html = (REPO / "docs" / "index.html").read_text()
        self.assertIn("game_flow_check === 'fail') status[20]", html)
        self.assertIn("['game flow', 20]", html)
        publish_src = (REPO / "scripts" / "publish.py").read_text()
        self.assertIn('"game_flow_check"', publish_src)
        self.assertIn('"game_flow_flags"', publish_src)
        judge_src = (REPO / "scripts" / "safety_judge.py").read_text()
        self.assertIn("make_flag(20, f) for f in detect_game_flow_contradiction(", judge_src)
        self.assertIn("venue_flags or game_flow_flags", judge_src)  # MEDIUM floor


# 2026-12-03's published trend cards, verbatim (docs/data/posts/2026-12-03.json).
PRITCHARD_DEC3 = {
    "category": "Heater", "player": "Payton Pritchard",
    "trend": ("Payton Pritchard scored sixteen points by hitting six of his nine field goal "
              "attempts and connecting on two of his three shots from beyond the arc in the "
              "second half."),
    "dans_take": ("Pritchard brought the electric intensity we desperately needed off the bench "
                  "when the starters were looking like they were still in a turkey coma."),
}


def _split_rolling():
    """One game a team, in the shapes the fetchers write: NBA players, MLB
    pitchers in order, NHL goal_scorers with periods and goalies."""
    return {"days": [{
        "date": "2026-12-03",
        "celtics": {"boxscore": {
            "game_date": "2026-12-02", "played": True, "opponent": "Charlotte Hornets",
            "celtics_score": 105, "opponent_score": 99,
            "players": [{"name": "Payton Pritchard", "points": 16},
                        {"name": "Jayson Tatum", "points": 14},
                        {"name": "Sam Hauser", "points": 9}]}},
        "redsox": {"boxscore": {"game_date": "2026-12-02", "played": True, "games": [{
            "opponent": "Kansas City Royals", "redsox_score": 4, "opponent_score": 2,
            "starting_pitcher": {"name": "Brayan Bello"},
            "bullpen": [{"name": "Garrett Whitlock"}, {"name": "Aroldis Chapman"}],
            "top_hitters": [{"name": "Jarren Duran"}]}]}},
        "bruins": {"boxscore": {
            "game_date": "2026-12-02", "played": True, "opponent": "Colorado Avalanche",
            "bruins_score": 2, "opponent_score": 3,
            "goal_scorers": [
                {"team": "COL", "scorer": "N. MacKinnon", "assists": ["C. Makar"], "period": 1},
                {"team": "BOS", "scorer": "D. Pastrnak", "assists": ["E. Lindholm"], "period": 3},
                {"team": "BOS", "scorer": "M. Geekie", "assists": [], "period": 3},
                {"team": "COL", "scorer": "M. Rantanen", "assists": [], "period": 4}],
            "goalies": [{"name": "J. Swayman", "saves": 31}]}},
    }]}


class TestTimeSplitsOnTrendCards(unittest.TestCase):
    """Rule 21. 2026-12-03: Pritchard's 16 points, 6-of-9 and 2-of-3 were his
    full-game line, and the card put them "in the second half". Only NHL goals
    carry a period anywhere in the input."""

    def _detect(self, card, rolling=None, rosters=None):
        return safety_judge.detect_invented_time_split(
            {"trend_watch": [card]}, _split_rolling() if rolling is None else rolling, rosters)

    @staticmethod
    def _card(player, trend, take="Dan likes it."):
        return {"category": "Heater", "player": player, "trend": trend, "dans_take": take}

    def test_pritchard_second_half_is_flagged(self):
        flags = self._detect(PRITCHARD_DEC3)
        self.assertEqual(len(flags), 1)
        self.assertIn('"second half"', flags[0])
        self.assertIn("Payton Pritchard", flags[0])

    def test_pritchard_is_flagged_without_box_scores_too(self):
        # "second half" names its unit, so an unknown team is no excuse.
        self.assertEqual(len(self._detect(PRITCHARD_DEC3, rolling={})), 1)

    def test_a_bare_quarter_on_a_celtics_card_is_flagged(self):
        for trend in ("Jayson Tatum took over in the fourth, scoring fourteen points.",
                      "Jayson Tatum had a third-quarter surge for fourteen points.",
                      "Jayson Tatum scored fourteen points in overtime."):
            with self.subTest(trend=trend):
                self.assertEqual(len(self._detect(self._card("Jayson Tatum", trend))), 1)

    def test_the_same_words_on_a_red_sox_card_stand(self):
        # A closer's inning is inferable: pitchers are listed in the order they
        # pitched, beside the per-inning linescore.
        for player, trend in (
                ("Aroldis Chapman", "Aroldis Chapman struck out the side in the ninth."),
                ("Garrett Whitlock", "Garrett Whitlock came on in the fourth and held them there."),
                ("Garrett Whitlock", "Garrett Whitlock slammed the door in the final frame.")):
            with self.subTest(trend=trend):
                self.assertEqual(self._detect(self._card(player, trend)), [])

    def test_a_bruins_goal_in_that_period_backs_the_claim(self):
        card = self._card("David Pastrnak", "David Pastrnak buried a goal in the third period.")
        self.assertEqual(self._detect(card), [])
        card = self._card("Elias Lindholm", "Elias Lindholm set up Pastrnak in the third.")
        self.assertEqual(self._detect(card), [])

    def test_a_period_with_no_goal_for_the_player_is_flagged(self):
        card = self._card("David Pastrnak", "David Pastrnak buried a goal in the second period.")
        self.assertEqual(len(self._detect(card)), 1)

    def test_goalie_saves_by_period_are_flagged_but_goals_against_stand(self):
        saves = self._card("Jeremy Swayman", "Jeremy Swayman stopped fourteen shots in the third period.")
        self.assertEqual(len(self._detect(saves)), 1)
        allowed = self._card("Jeremy Swayman", "Jeremy Swayman gave up a goal in the first period.")
        self.assertEqual(self._detect(allowed), [])
        ot = self._card("Jeremy Swayman", "Jeremy Swayman lost it in overtime.")
        self.assertEqual(self._detect(ot), [])

    def test_phrases_that_are_not_time_splits(self):
        for player, trend in (
                ("Jayson Tatum", "Jayson Tatum was the first pick in the first round, and it shows."),
                ("Jayson Tatum", "Jayson Tatum was the best scorer in the first half of the season."),
                ("Jayson Tatum", "Jayson Tatum has the Celtics in the second seed with fourteen points."),
                ("Sam Hauser", "Sam Hauser hit three of eight from deep in nineteen minutes.")):
            with self.subTest(trend=trend):
                self.assertEqual(self._detect(self._card(player, trend)), [])

    def test_a_bare_ordinal_needs_a_known_sport(self):
        card = self._card("Zed Nobody", "Zed Nobody came alive in the fourth.")
        self.assertEqual(self._detect(card), [])

    def test_the_card_team_comes_from_the_data(self):
        rolling = _split_rolling()
        team = generate_rant.trend_card_team
        self.assertEqual(team({"player": "Payton Pritchard"}, rolling), "celtics")
        self.assertEqual(team({"player": "Aroldis Chapman"}, rolling), "redsox")
        self.assertEqual(team({"player": "Jeremy Swayman"}, rolling), "bruins")   # "J. Swayman"
        self.assertEqual(team({"player": "Red Sox bullpen"}, None), "redsox")
        self.assertEqual(team({"player": "Patriots offensive line"}, None), "patriots")
        self.assertEqual(team({"player": "Drake Maye"}, None,
                              {"patriots": [{"name": "Drake Maye", "position": "QB"}]}), "patriots")
        self.assertIsNone(team({"player": "Zed Nobody"}, rolling))

    def test_the_writer_is_told_stats_are_full_game(self):
        persona = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        self.assertIn("THE STATS YOU ARE HANDED ARE FULL-GAME TOTALS", persona)
        rant_src = (REPO / "scripts" / "generate_rant.py").read_text()
        self.assertIn("the stats are FULL-GAME totals", rant_src)

    def test_rule_21_is_wired_everywhere(self):
        self.assertEqual(safety_judge.RULE_TITLES[21], "Invented time split")
        self.assertIn("\n21. Invented time split", safety_judge.JUDGE_PROMPT)
        self.assertIn("1-27", safety_judge.JUDGE_PROMPT)
        self.assertEqual(safety_judge.flag_rule('time split: "second half" on a card'), 21)
        html = (REPO / "docs" / "index.html").read_text()
        self.assertIn("time_split_check === 'fail') status[21]", html)
        self.assertIn("['time split', 21]", html)
        publish_src = (REPO / "scripts" / "publish.py").read_text()
        self.assertIn('"time_split_check"', publish_src)
        self.assertIn('"time_split_flags"', publish_src)
        judge_src = (REPO / "scripts" / "safety_judge.py").read_text()
        self.assertIn("make_flag(21, f) for f in detect_invented_time_split(", judge_src)
        self.assertIn('source_data.get("rosters"))]', judge_src)
        self.assertIn("or time_split_flags or out_player_flags or streak_flags", judge_src)  # MEDIUM floor


class TestTrendCategoriesFitSportAndTake(unittest.TestCase):
    """Fix 5. 2026-12-03: Sam Hauser (a Celtic) got "Bullpen Watch". 2026-12-02:
    Swayman stopped 34 of 38 and got "Cold Snap" over a take saying he was "the
    only guy on the ice who showed up ready to work"."""

    HAUSER_DEC3 = {
        "category": "Bullpen Watch", "player": "Sam Hauser",
        "trend": ("Sam Hauser provided efficient production in nineteen minutes of action, "
                  "hitting three of eight from deep while recording three steals."),
        "dans_take": ("Three steals in less than twenty minutes is the kind of defensive "
                      "tenacity that keeps a fan from throwing his Dunks at the TV."),
    }
    SWAYMAN_DEC2 = {"category": "Cold Snap", "player": "Jeremy Swayman",
                    "trend": "Swayman stopped 34 of 38 shots in the loss.",
                    "dans_take": "He was the only guy on the ice who showed up ready to work, "
                                 "facing a firing squad all night."}

    def _fix(self, *cards, rolling=None, rosters=None):
        parsed = {"trend_watch": [dict(c) if isinstance(c, dict) else c for c in cards]}
        changes = generate_rant.fix_trend_categories(
            parsed, _split_rolling() if rolling is None else rolling, rosters)
        return [c.get("category") if isinstance(c, dict) else c
                for c in parsed["trend_watch"]], changes

    def test_hauser_bullpen_watch_becomes_bench_spark(self):
        cats, changes = self._fix(self.HAUSER_DEC3)
        self.assertEqual(cats, ["Bench Spark"])
        self.assertEqual(len(changes), 1)
        self.assertIn("Bullpen Watch -> Bench Spark", changes[0])
        self.assertIn("not one of the NBA categories", changes[0])

    def test_swayman_cold_snap_over_praise_becomes_heater(self):
        cats, changes = self._fix(self.SWAYMAN_DEC2)
        self.assertEqual(cats, ["Heater"])
        self.assertIn("only praises", changes[0])

    def test_a_heater_that_only_criticizes_becomes_cold_snap(self):
        cats, _ = self._fix({"category": "Heater", "player": "David Pastrnak",
                             "dans_take": "He was invisible out there and needs to be better."})
        self.assertEqual(cats, ["Cold Snap"])

    def test_other_sport_labels_map_to_the_right_set(self):
        rosters = {"patriots": [{"name": "Drake Maye", "position": "QB"}]}
        cats, _ = self._fix(
            {"category": "Depth Watch", "player": "Aroldis Chapman", "dans_take": "Fine."},
            {"category": "Bench Spark", "player": "Jeremy Swayman", "dans_take": "Fine."},
            {"category": "Trench Report", "player": "Jayson Tatum", "dans_take": "Brilliant."},
            {"category": "Ground Game", "player": "Payton Pritchard", "dans_take": "Brutal."},
            {"category": "Bullpen Watch", "player": "Drake Maye", "dans_take": "Fine."},
            rosters=rosters)
        self.assertEqual(cats, ["Bullpen Watch", "Depth Watch", "Heater", "Cold Snap", "Depth Watch"])

    def test_cards_that_fit_are_left_alone(self):
        cards = [
            {"category": "Heater", "player": "Payton Pritchard",
             "dans_take": "Lights out. The kid is on fire and I am buying his jersey."},
            {"category": "Cold Snap", "player": "Jayson Tatum",
             "dans_take": "Invisible again. Somebody check the lost and found."},
            # Mixed: credit for the goal, but one goal was not enough.
            {"category": "Heater", "player": "David Pastrnak",
             "dans_take": "Great to see him score, but one goal does not win you a hockey game."},
            {"category": "Slump", "player": "Elias Lindholm",
             "dans_take": "He is not brilliant right now, and the power play is struggling."},
            {"category": "Bullpen Watch", "player": "Red Sox bullpen", "dans_take": "Brilliant."},
            {"category": "Bench Spark", "player": "Sam Hauser", "dans_take": "Fine."},
            {"category": "Trench Report", "player": "Patriots offensive line", "dans_take": "Fine."},
            # Unknown team: the sport is not guessed.
            {"category": "Bullpen Watch", "player": "Zed Nobody", "dans_take": "Fine."},
        ]
        cats, changes = self._fix(*cards)
        self.assertEqual(changes, [])
        self.assertEqual(cats, [c["category"] for c in cards])

    def test_words_aimed_at_someone_else_do_not_count(self):
        """Real takes from past posts that a bag-of-words check got wrong."""
        cards = [
            {"category": "Heater", "player": "Willson Contreras",
             "dans_take": "Contreras has been a rock for this lineup even when everyone "
                          "else is struggling."},
            {"category": "Cold Snap", "player": "Jarren Duran",
             "dans_take": "He had the chance to be the hero we needed, but instead he looked "
                          "like he was swinging a pool noodle."},
            {"category": "Heater", "player": "Mickey Gasper",
             "dans_take": "Gasper keeps finding ways to contribute when the lineup needs a "
                          "spark, unlike my neighbor Rick who can't find his own keys."},
            {"category": "Heater", "player": "Sonny Gray",
             "dans_take": "That is the kind of ice-cold veteran presence we need on the mound."},
        ]
        self.assertEqual(self._fix(*cards)[1], [])

    def test_junk_input(self):
        self.assertEqual(generate_rant.fix_trend_categories({}), [])
        self.assertEqual(generate_rant.fix_trend_categories({"trend_watch": "x"}), [])
        self.assertEqual(self._fix(None, {"category": "Heater"})[1], [])

    def test_main_relabels_after_the_punch_up(self):
        src = (REPO / "scripts" / "generate_rant.py").read_text()
        main_src = src[src.index("def main():"):]
        self.assertLess(main_src.index("punch_up_draft(parsed"),
                        main_src.index("fix_trend_categories("))
        self.assertLess(main_src.index("fix_trend_categories("),
                        main_src.index("output_path.write_text(json.dumps(parsed"))

    def test_the_writer_is_told_the_category_rules(self):
        persona = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        self.assertIn("THE CATEGORY COMES FROM THE PLAYER'S OWN SPORT", persona)
        self.assertIn("Celtics: Heater, Cold Snap, Streak, Slump, Bench Spark.", persona)
        self.assertIn("Heater is a multi-game hot streak or a standout night", persona)
        msg_src = (REPO / "scripts" / "generate_rant.py").read_text()
        self.assertIn("category comes from the", msg_src)
        self.assertIn("keeps the draft's verdict on the player", generate_rant.PUNCH_UP_INSTRUCTION)


class TestNhlRecordKeepsOvertimeLosses(unittest.TestCase):
    """2026-12-02: the scoreboard said the Bruins were 16-10. NHL.com had 16-10-1.
    ESPN's summary string is "16-10" and its stat is "otLosses"; the parser asked
    for "OTLosses" and then preferred the summary anyway."""

    ESPN = json.loads((FIXTURES / "espn_nhl_team_bruins_2026-12-03.json").read_text())

    def test_fixture_is_the_shape_that_broke(self):
        total = self.ESPN["team"]["record"]["items"][0]
        self.assertEqual(total["summary"], "16-10")
        names = {s["name"] for s in total["stats"]}
        self.assertIn("otLosses", names)
        self.assertNotIn("OTLosses", names)

    def test_parser_renders_w_l_otl(self):
        rec = fetch_season_memory.parse_team_record(self.ESPN, "hockey")
        self.assertEqual(rec["summary"], "16-10-1")
        self.assertEqual((rec["wins"], rec["losses"], rec["ot_losses"]), (16, 10, 1))
        self.assertNotIn("ties", rec)

    def test_zero_ot_losses_still_renders_three_numbers(self):
        data = json.loads(json.dumps(self.ESPN))
        for s in data["team"]["record"]["items"][0]["stats"]:
            if s["name"] == "otLosses":
                s["value"] = 0.0
        self.assertEqual(fetch_season_memory.parse_team_record(data, "hockey")["summary"], "16-10-0")

    def test_missing_stat_is_derived_from_games_played(self):
        data = json.loads(json.dumps(self.ESPN))
        total = data["team"]["record"]["items"][0]
        total["stats"] = [s for s in total["stats"] if s["name"] != "otLosses"]
        self.assertEqual(fetch_season_memory.parse_team_record(data, "hockey")["ot_losses"], 1)

    def test_other_sports_keep_espns_summary(self):
        data = json.loads(json.dumps(self.ESPN))
        rec = fetch_season_memory.parse_team_record(data, "basketball")
        self.assertEqual(rec["summary"], "16-10")
        self.assertNotIn("ot_losses", rec)

    def test_build_team_entry_carries_the_record(self):
        orig = fetch_season_memory.fetch_json
        fetch_season_memory.fetch_json = lambda url: self.ESPN
        try:
            entry = fetch_season_memory.build_team_entry(
                "bruins", "hockey", "nhl", "1", datetime(2026, 12, 2, tzinfo=timezone.utc))
        finally:
            fetch_season_memory.fetch_json = orig
        self.assertEqual(entry["status"], "regular_season")
        self.assertEqual(entry["summary"], "16-10-1")
        self.assertEqual(entry["ot_losses"], 1)

    def test_scoreboard_renders_nhl_w_l_otl_even_from_an_old_summary(self):
        # A season_current.json written before this fix: summary "16-10".
        old = {"status": "regular_season", "wins": 16, "losses": 10, "summary": "16-10"}
        self.assertEqual(publish._pulse_record(old, "NHL"), "16-10-0")
        self.assertEqual(publish._pulse_record({**old, "ot_losses": 1}, "NHL"), "16-10-1")
        self.assertEqual(publish._pulse_record({"status": "regular_season", "summary": "13-8",
                                                "wins": 13, "losses": 8}, "NBA"), "13-8")

    def test_team_pulse_row_uses_it(self):
        pulse = publish.build_team_pulse(
            {"days": []}, {"games": []},
            {"bruins": {"status": "regular_season", "wins": 16, "losses": 10,
                        "ot_losses": 1, "summary": "16-10"}},
            date(2026, 12, 2))
        row = next(t for t in pulse["teams"] if t["team"] == "bruins")
        self.assertEqual(row["record"], "16-10-1")


class TestPastPostsKeepTheirWidgets(unittest.TestCase):
    """2026-12-02: today's post file had box scores, schedule, trends and team pulse;
    every earlier day's had only headline, brew and news. publish_evals_to_docs()
    rewrote each past docs/data/posts/<date>.json every morning from the slim
    continuity copy in data/dan_archive."""

    FULL = {"date": "2026-12-01", "generated_at": "2026-12-01T05:16:48+00:00",
            "headline": "C's roll", "morning_brew": ["p1"], "news_digest": [],
            "trend_watch": [{"player": "Jayson Tatum"}], "box_scores": {"celtics": {}},
            "schedule": [{"date": "2026-12-01"}], "team_pulse": {"teams": []},
            "playoff_race": None, "_stale": None, "_fallback": None}
    SLIM = {"generated_at": "2026-12-01T05:16:48+00:00", "headline": "C's roll",
            "morning_brew": ["p1"], "news_digest": []}

    def test_existing_full_snapshot_wins(self):
        merged = publish.merge_past_post_snapshot(self.SLIM, self.FULL, "2026-12-01")
        for key in ("trend_watch", "box_scores", "schedule", "team_pulse"):
            self.assertIn(key, merged)
        self.assertEqual(merged["date"], "2026-12-01")

    def test_no_existing_snapshot_writes_the_slim_copy(self):
        merged = publish.merge_past_post_snapshot(self.SLIM, None, "2026-12-01")
        self.assertEqual(set(merged), set(self.SLIM) | {"date"})

    def test_a_stale_snapshot_is_replaced_by_the_fresh_archive(self):
        stale = {**self.FULL, "headline": "yesterday's", "_stale": True}
        merged = publish.merge_past_post_snapshot(self.SLIM, stale, "2026-12-01")
        self.assertEqual(merged["headline"], "C's roll")
        self.assertNotIn("trend_watch", merged)

    def test_a_snapshot_for_another_day_is_ignored(self):
        merged = publish.merge_past_post_snapshot(
            self.SLIM, {**self.FULL, "date": "2026-11-30"}, "2026-12-01")
        self.assertNotIn("trend_watch", merged)

    def test_the_next_morning_no_longer_strips_the_day_before(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            archive, posts, evals = tmp / "archive", tmp / "posts", tmp / "evals"
            archive.mkdir()
            out = tmp / "daily_output.json"
            saved = (publish.DOCS_POSTS_DIR, publish.DOCS_EVALS_DIR, publish.PUBLISHED_OUTPUT_PATH)
            publish.DOCS_POSTS_DIR, publish.DOCS_EVALS_DIR, publish.PUBLISHED_OUTPUT_PATH = posts, evals, out
            try:
                # Day 1: Dec 1 publishes. Its full snapshot is written as today's.
                os.environ[pipeline_dates.AS_OF_ENV] = "2026-12-01"
                out.write_text(json.dumps(self.FULL))
                publish.archive_dan_output(dict(self.FULL), archive_dir=archive)
                publish.publish_evals_to_docs(archive_dir=archive)
                # Day 2: Dec 2 publishes. Dec 1 is now a past day.
                os.environ[pipeline_dates.AS_OF_ENV] = "2026-12-02"
                out.write_text(json.dumps({**self.FULL, "date": "2026-12-02", "headline": "B's lose"}))
                publish.publish_evals_to_docs(archive_dir=archive)
            finally:
                publish.DOCS_POSTS_DIR, publish.DOCS_EVALS_DIR, publish.PUBLISHED_OUTPUT_PATH = saved
                os.environ.pop(pipeline_dates.AS_OF_ENV, None)
            dec1 = json.loads((posts / "2026-12-01.json").read_text())
            self.assertEqual(dec1["trend_watch"], [{"player": "Jayson Tatum"}])
            self.assertIn("team_pulse", dec1)
            self.assertEqual(dec1["date"], "2026-12-01")
            # The continuity archive stays slim.
            self.assertNotIn("trend_watch", json.loads((archive / "2026-12-01.json").read_text()))

    def test_archive_picker_redraws_from_the_chosen_post(self):
        html = (REPO / "docs" / "index.html").read_text()
        start = html.index("async function switchToDate(date)")
        body = html[start:html.index("function attachInteractions()", start)]
        self.assertIn("render(postData, evalsData, window.__evalsIndex, date)", body)
        # Builders draw nothing for a field a slim past post lacks, rather than
        # leaving today's widget in place.
        for builder in ("buildScheduleSection(schedule)", "buildTrendPulseWidget(trends)",
                        "buildNewsPulseWidget(news)", "buildScoreboardWidget(boxScores)"):
            fn = html[html.index(f"function {builder}"):][:200]
            self.assertIn("return '';", fn, builder)


@unittest.skipUnless(__import__("shutil").which("node"), "node is not installed")
class TestLateBrewBanner(unittest.TestCase):
    """2026-12-04: no Morning Brew run fired, and the site served Thursday's post
    all morning with nothing telling a reader it was not today's. The banner
    reads the post's `date` against today's Boston (ET) date, the day
    pipeline_dates.today_et() gives the pipeline."""

    HTML = (REPO / "docs" / "index.html").read_text()

    @classmethod
    def _js(cls) -> str:
        start = cls.HTML.index("/* LATE BREW")
        end = cls.HTML.index("/* END LATE BREW */")
        return cls.HTML[start:end]

    def _run(self, cases: list) -> list:
        """[(data, now_iso)] -> [{"et": ..., "days": ..., "html": ...}] from the page's own code."""
        import subprocess
        script = (
            "const escapeHtml = t => String(t == null ? '' : t)"
            ".replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');\n"
            + self._js()
            + "\nconst cases = JSON.parse(process.argv[1]);\n"
            "console.log(JSON.stringify(cases.map(([data, now]) => ({"
            "et: etDateISO(new Date(now)), days: lateBrewDays(data, new Date(now)),"
            "html: buildLateBrewBanner(data, new Date(now))}))));"
        )
        out = subprocess.run(["node", "-e", script, json.dumps(cases)],
                             capture_output=True, text=True, check=True, timeout=30)
        return json.loads(out.stdout)

    def test_thursdays_post_on_friday_morning_shows_the_banner(self):
        (r,) = self._run([({"date": "2026-12-03"}, "2026-12-04T15:00:00Z")])  # 10 AM ET Fri
        self.assertEqual(r["days"], 1)
        self.assertIn("Dan's running late, this is yesterday's brew.", r["html"])
        self.assertIn('role="status"', r["html"])

    def test_todays_post_shows_nothing(self):
        (r,) = self._run([({"date": "2026-12-04"}, "2026-12-04T15:00:00Z")])
        self.assertEqual((r["days"], r["html"]), (0, ""))

    def test_the_day_is_bostons_not_utcs(self):
        r = self._run([
            # 9 PM ET Friday: UTC is already Saturday, the post is still today's.
            ({"date": "2026-12-04"}, "2026-12-05T02:00:00Z"),
            # 11:30 PM ET Thursday: Thursday's post is current.
            ({"date": "2026-12-03"}, "2026-12-04T04:30:00Z"),
            # 12:30 AM ET Friday: it is Friday in Boston, so Thursday's post is late.
            ({"date": "2026-12-03"}, "2026-12-04T05:30:00Z"),
        ])
        self.assertEqual([x["days"] for x in r], [0, 0, 1])

    def test_et_date_matches_pipeline_dates_today_et(self):
        instants = ["2026-12-04T04:59:00Z", "2026-12-04T05:00:00Z", "2026-12-05T02:00:00Z",
                    "2026-03-08T06:59:00Z", "2026-03-08T07:00:00Z",   # spring forward
                    "2026-11-01T04:30:00Z", "2026-11-01T05:30:00Z"]   # fall back
        got = [x["et"] for x in self._run([({}, t) for t in instants])]
        want = [pipeline_dates.today_et(datetime.fromisoformat(t.replace("Z", "+00:00"))).isoformat()
                for t in instants]
        self.assertEqual(got, want)

    def test_older_posts_name_the_day(self):
        r = self._run([({"date": "2026-12-01"}, "2026-12-04T15:00:00Z"),
                       ({"date": "2026-11-20"}, "2026-12-04T15:00:00Z")])
        self.assertIn("this is Tuesday's brew.", r[0]["html"])
        self.assertIn("this is the brew from Nov 20.", r[1]["html"])

    def test_a_post_without_a_date_falls_back_to_generated_at_in_et(self):
        # 03:30 UTC on the 4th is 10:30 PM ET on the 3rd: a Thursday post.
        r = self._run([({"generated_at": "2026-12-04T03:30:00+00:00"}, "2026-12-04T15:00:00Z"),
                       ({}, "2026-12-04T15:00:00Z"),
                       ({"date": "not-a-date"}, "2026-12-04T15:00:00Z")])
        self.assertEqual([x["days"] for x in r], [1, 0, 0])

    def test_render_shows_it_on_todays_rant_only(self):
        html = self.HTML
        render = html[html.index("function render(data, evalsData, evalsIndex, activeDate)"):]
        render = render[:render.index("function renderError")]
        # Only the live post: an archive day is old on purpose.
        self.assertIn("data === window.__todayData) ? buildLateBrewBanner(data, new Date())", render)
        # Between the date line and the rant, on desktop and on mobile.
        self.assertLess(render.index("${dateStr}</p>"), render.index("${lateHtml}"))
        self.assertLess(render.index("${lateHtml}"), render.index("${brewHtml}"))
        self.assertIn(".late-brew           { order: 1;", html)


class TestWatchdogIsTheBrewsBackstop(unittest.TestCase):
    """2026-12-04: none of the brew's scheduled runs fired and the watchdog's one
    3 PM ET slot could not have helped. The watchdog now runs through the day on
    slots of its own and, on a missed day, dispatches morning_brew.yml and opens
    a "Morning Brew missed" issue. Each step's script runs here under bash with a
    fake `gh` that records its calls (PyYAML is not a project dependency, so the
    workflow is read as text)."""

    WF = (REPO / ".github" / "workflows" / "content_watchdog.yml").read_text()
    BREW = (REPO / ".github" / "workflows" / "morning_brew.yml").read_text()

    FAKE_GH = """#!/usr/bin/env bash
args="$*"
echo "${args//$'\\n'/ }" >> "$GH_LOG"   # one line per call, multi-line --body included
case "$1 $2" in
  "workflow run") exit "${FAKE_DISPATCH_EXIT:-0}" ;;
  "run list") printf '%s\\n' "${FAKE_RUNS:-}" ;;
  "issue list") if [[ "$*" == *"--label content-stale"* ]]; then printf '%s' "${FAKE_STALE:-}"; else printf '%s' "${FAKE_SEARCH:-}"; fi ;;
esac
exit 0
"""

    def _step(self, name: str) -> str:
        block = self.WF.split(f"      - name: {name}\n", 1)[1].split("\n      - name:", 1)[0]
        run = block.split("        run: |\n", 1)[1]
        return "\n".join(line[10:] for line in run.splitlines())

    def _run(self, name: str, **env):
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "gh").write_text(self.FAKE_GH)
            (tmp / "gh").chmod(0o755)
            log, out = tmp / "gh.log", tmp / "gh_output"
            log.write_text("")
            out.write_text("")
            full = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}",
                    "GH_LOG": str(log), "GITHUB_OUTPUT": str(out), **env}
            proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c",
                                   self._step(name)], env=full, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return log.read_text().splitlines(), out.read_text()

    def test_a_missed_day_dispatches_the_brew_without_force(self):
        calls, out = self._run("Dispatch Morning Brew (missed day)",
                               FAKE_RUNS="- 2026-12-03T16:56:19Z schedule completed/success")
        self.assertIn("workflow run morning_brew.yml --ref main", calls)
        self.assertFalse(any("force" in c for c in calls))
        self.assertIn("result=dispatched", out)
        self.assertIn("2026-12-03T16:56:19Z schedule", out)

    def test_a_failed_dispatch_does_not_stop_the_issue(self):
        _, out = self._run("Dispatch Morning Brew (missed day)", FAKE_DISPATCH_EXIT="1")
        self.assertIn("result=failed", out)

    def test_the_missed_issue_is_opened_once_then_commented(self):
        env = {"TODAY_ET": "2026-12-04", "POST_DAY": "2026-12-03", "DISPATCH": "dispatched",
               "SUMMARY": "No publish for today", "RECENT_RUNS": "- none", "RUN_URL": "u",
               "BREW_URL": "b"}
        calls, _ = self._run('Open or update "Morning Brew missed" issue', FAKE_SEARCH="", **env)
        create = [c for c in calls if c.startswith("issue create")]
        self.assertEqual(len(create), 1)
        self.assertIn("--title Morning Brew missed: 2026-12-04", create[0])
        self.assertIn("--label brew-missed", create[0])
        self.assertIn("dispatched a Morning Brew run", create[0])
        self.assertTrue(any(c.startswith("label create brew-missed") for c in calls))
        calls, _ = self._run('Open or update "Morning Brew missed" issue', FAKE_SEARCH="17", **env)
        self.assertTrue(any(c.startswith("issue comment 17") for c in calls))
        self.assertFalse(any(c.startswith("issue create") for c in calls))

    def test_a_healthy_check_closes_both_kinds_of_issue_once(self):
        calls, _ = self._run("Close alert when healthy", FAKE_STALE="12\n", FAKE_SEARCH="12\n34\n")
        closed = sorted(c.split()[2] for c in calls if c.startswith("issue close"))
        self.assertEqual(closed, ["12", "34"])

    def test_only_a_missed_day_dispatches_and_it_files_one_issue(self):
        self.assertIn("actions: write", self.WF)
        for name in ("Dispatch Morning Brew (missed day)", 'Open or update "Morning Brew missed" issue'):
            block = self.WF.split(f"      - name: {name}\n", 1)[1]
            self.assertTrue(block.lstrip().startswith(
                "id: dispatch\n        if: steps.check.outputs.missed == 'true'")
                or block.lstrip().startswith("if: steps.check.outputs.missed == 'true'"), name)
        self.assertIn("if: steps.check.outputs.status == 'unhealthy' && "
                      "steps.check.outputs.missed != 'true'", self.WF)

    @staticmethod
    def _crons(text: str) -> list:
        import re
        sched = text.split("schedule:", 1)[1].split("workflow_dispatch:", 1)[0]
        return [tuple(int(x) for x in m) for m in re.findall(r"cron: '(\d+) (\d+) \* \* \*'", sched)]

    def test_its_schedule_is_its_own(self):
        mine, brew = self._crons(self.WF), self._crons(self.BREW)
        self.assertGreaterEqual(len(mine), 4)
        self.assertEqual(len(brew), 5)
        for minute, hour in mine:
            with self.subTest(slot=f"{hour:02d}:{minute:02d}"):
                self.assertNotIn((minute, hour), brew)
                self.assertNotIn(minute, (0, 30))  # the scheduler's busiest minutes
                # Every slot is well past the 03:00 ET grace hour in winter and
                # summer, so an on-time run that finds yesterday's post dispatches.
                self.assertGreaterEqual(hour, 11)
        self.assertIn("workflow_dispatch:", self.WF.split("jobs:", 1)[0])


class TestFix1BrewSkipsLateAndWatchdogDispatches(unittest.TestCase):
    """Fix 1 (2026-12-09). From Dec 3 GitHub delayed every scheduled run by 8 to
    14 hours. On Dec 8 the brew fired at 00:15, 02:39 and 03:52 UTC (Dec 7's late
    slots, the evening of Dec 7 in Boston) and skipped in ten seconds each, with
    nothing in the job summary to say why. The watchdog's runs at 05:05, 06:26 and
    08:11 UTC found Sunday's post on Monday and, inside a 06:00 ET grace window,
    dispatched nothing; on Dec 9 its four runs did the same. Monday's brew
    published at 3 PM ET."""

    DEC7_POST = {"morning_brew": ["p"], "trend_watch": [], "news_digest": [],
                 "box_scores": {}, "schedule": [],
                 "date": "2026-12-07", "generated_at": "2026-12-07T21:31:54+00:00"}
    WF = TestWatchdogIsTheBrewsBackstop.WF
    BREW = TestWatchdogIsTheBrewsBackstop.BREW
    FAKE_GH = TestWatchdogIsTheBrewsBackstop.FAKE_GH
    _step = TestWatchdogIsTheBrewsBackstop._step
    _run = TestWatchdogIsTheBrewsBackstop._run
    _crons = staticmethod(TestWatchdogIsTheBrewsBackstop._crons)

    @staticmethod
    def _at(hour, minute, day=8):
        return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)

    def _clocked(self, module, now):
        import unittest.mock as mock

        class _Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        return mock.patch.object(module, "datetime", _Clock)

    def test_at_0352_utc_the_brew_skips_on_the_previous_et_day(self):
        import freshness_gate
        r = freshness_gate.decide(self.DEC7_POST, self._at(3, 52))
        self.assertTrue(r["skip"])
        self.assertEqual(r["run_day"], "2026-12-07")
        self.assertEqual(r["now_et"], "2026-12-07 22:52 EST")
        self.assertIn("2026-12-07 is already published", r["reason"])

    def test_the_skip_its_dates_and_reason_reach_the_job_summary(self):
        import tempfile, unittest.mock as mock
        import freshness_gate
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            post, out, summary = tmp / "daily_output.json", tmp / "gh_output", tmp / "summary.md"
            post.write_text(json.dumps(self.DEC7_POST))
            env = {"OUTPUT_PATH": str(post), "GITHUB_OUTPUT": str(out),
                   "GITHUB_STEP_SUMMARY": str(summary), "FORCE": "", "AS_OF_DATE": ""}
            with mock.patch.dict(os.environ, env), self._clocked(freshness_gate, self._at(3, 52)):
                self.assertEqual(freshness_gate.main(), 0)
            self.assertIn("skip=true\n", out.read_text())
            self.assertIn("run_day=2026-12-07\n", out.read_text())
            text = summary.read_text()
        self.assertIn("Skipped (no-op run)", text)
        self.assertIn("2026-12-08 03:52 UTC = 2026-12-07 22:52 EST", text)
        self.assertIn("| This run is for (Boston date) | 2026-12-07 |", text)
        self.assertIn("| Published post is for | 2026-12-07 |", text)
        self.assertIn("already published", text)

    def test_the_skip_summary_step_prints_the_reason(self):
        step = self.BREW.split("      - name: Skip summary\n", 1)[1].split("\n      - name:", 1)[0]
        self.assertIn("steps.freshness.outputs.reason", step)
        self.assertIn("steps.freshness.outputs.run_day", step)

    def test_at_1115_utc_the_watchdog_dispatches_the_brew(self):
        import tempfile, unittest.mock as mock
        import watchdog
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            post, out, summary = tmp / "daily_output.json", tmp / "gh_output", tmp / "summary.md"
            post.write_text(json.dumps(self.DEC7_POST))
            env = {"OUTPUT_PATH": str(post), "SITE_URL": "", "GITHUB_OUTPUT": str(out),
                   "GITHUB_STEP_SUMMARY": str(summary)}
            with mock.patch.dict(os.environ, env), self._clocked(watchdog, self._at(11, 15)):
                self.assertEqual(watchdog.main(), 1)
            outputs = out.read_text()
            self.assertIn("missed=true\n", outputs)
            self.assertIn("today_et=2026-12-08\n", outputs)
            self.assertIn("dispatch_reason=DISPATCH: the post is for 2026-12-07", outputs)
            self.assertIn("DISPATCH: the post is for 2026-12-07", summary.read_text())
        # missed=true is what gates the dispatch step; run it with a fake gh.
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            calls, out = self._run("Dispatch Morning Brew (missed day)",
                                   GITHUB_STEP_SUMMARY=str(summary))
            self.assertIn("workflow run morning_brew.yml --ref main", calls)
            self.assertIn("result=dispatched", out)
            self.assertIn("**Dispatched** morning_brew.yml", summary.read_text())

    def test_dec8_0811_utc_run_now_dispatches(self):
        """3:11 AM ET Monday with Sunday's post: missed, so it dispatches."""
        import tempfile, watchdog
        with tempfile.TemporaryDirectory() as tmp:
            post = Path(tmp) / "daily_output.json"
            post.write_text(json.dumps(self.DEC7_POST))
            problems, _ = watchdog.check(post, "", self._at(8, 11))
        self.assertTrue(watchdog.is_missed(problems))

    def test_dec9_runs_dispatched_nothing_and_now_say_why(self):
        """All four Dec 9 (UTC) runs saw Monday's post. Three were Monday evening
        in Boston; 07:40 UTC is 2:40 AM ET, before the 03:00 ET grace hour."""
        import tempfile, watchdog
        dec8 = dict(self.DEC7_POST, date="2026-12-08", generated_at="2026-12-08T20:06:40+00:00")
        with tempfile.TemporaryDirectory() as tmp:
            post = Path(tmp) / "daily_output.json"
            post.write_text(json.dumps(dec8))
            for hh, mm in ((0, 20), (1, 53), (4, 6), (7, 40)):
                with self.subTest(utc=f"{hh:02d}:{mm:02d}"):
                    now = self._at(hh, mm, day=9)
                    problems, _ = watchdog.check(post, "", now)
                    self.assertFalse(watchdog.is_missed(problems))
                    reason = watchdog.dispatch_reason(problems, date(2026, 12, 8), now)
                    self.assertTrue(reason.startswith("NO DISPATCH"), reason)
                    if hh == 7:
                        self.assertIn("before 03:00 ET", reason)
                    else:
                        self.assertIn("today's post (2026-12-08) is published", reason)

    def test_brew_slots_are_after_midnight_et_and_off_the_hour(self):
        brew = self._crons(self.BREW)
        self.assertIn((53, 7), brew)
        self.assertIn((53, 10), brew)
        self.assertGreaterEqual(sum(1 for _, h in brew if h >= 5), 2)
        for minute, hour in brew:
            with self.subTest(slot=f"{hour:02d}:{minute:02d}"):
                self.assertGreaterEqual(hour, 5)          # 05:00 UTC = midnight EST
                self.assertNotIn(minute, (0, 30))

    @unittest.skipUnless(__import__("importlib.util").util.find_spec("yaml"),
                         "PyYAML not installed (not a project dependency)")
    def test_both_workflows_still_parse(self):
        """A plain `run: echo "...: $X"` is a YAML mapping error that disables the
        whole workflow; the text checks above cannot see that."""
        import yaml
        for text in (self.BREW, self.WF):
            self.assertIn("jobs", yaml.safe_load(text))

    def test_watchdog_runs_at_1115_and_1315_on_its_own_schedule(self):
        mine, brew = self._crons(self.WF), self._crons(self.BREW)
        self.assertIn((15, 11), mine)
        self.assertIn((15, 13), mine)
        self.assertFalse(set(mine) & set(brew))
        job = self.WF.split("jobs:", 1)[1]
        self.assertIn("actions: write", job)


# ---------------------------------------------------------------------------
# 2026-12-04: "Drake Maye is ready to step up" (Maye was out, fractured fibula;
# Tommy DeVito started the 11-29 win at the Chargers) and "keep this winning
# streak alive" (the 6-5 Patriots were W1, having lost three of four before).
# Both passed every check. The fixtures below are the real ESPN payloads and
# the real published brew.
# ---------------------------------------------------------------------------

FIXTURES = REPO / "tests" / "fixtures"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


def dec4_patriots_status() -> dict:
    """team_status.json's Patriots block exactly as the 2026-12-04 run would build it."""
    injuries = fetch_team_status.parse_espn_injuries(
        _fixture("espn_nfl_injuries_2026-12-05.json"), "17")
    results = fetch_team_status.parse_espn_results(
        _fixture("espn_nfl_schedule_2026-12-05_ne.json"), "17", date(2026, 12, 4))
    qb = fetch_team_status.parse_nfl_starting_qb(
        _fixture("espn_nfl_summary_2026-11-29_passing.json"))
    starter = fetch_team_status.starter_entry(
        "QB", qb, results[0], fetch_team_status.out_players(injuries))
    return fetch_team_status.build_team_status("patriots", injuries, results, starter)


def dec4_status_block() -> dict:
    """What Dan and the judge both read: team_status_for_prompt() of the above."""
    return generate_rant.team_status_for_prompt(
        {"teams": {"patriots": dec4_patriots_status()}},
        {"patriots": {"status": "regular_season", "summary": "6-5"}})


class TestTeamStatusFetcher(unittest.TestCase):
    def test_injury_report_puts_maye_out(self):
        injuries = fetch_team_status.parse_espn_injuries(
            _fixture("espn_nfl_injuries_2026-12-05.json"), "17")
        maye = [i for i in injuries if i["name"] == "Drake Maye"]
        self.assertEqual(len(maye), 1)
        self.assertTrue(maye[0]["out"])
        self.assertEqual(maye[0]["status"], "Out")
        self.assertEqual(maye[0]["position"], "QB")
        self.assertIn("Fracture", maye[0]["detail"])
        self.assertIn("Drake Maye", fetch_team_status.out_players(injuries))

    def test_league_wide_report_is_filtered_to_the_team(self):
        data = _fixture("espn_nfl_injuries_2026-12-05.json")
        ne = {i["name"] for i in fetch_team_status.parse_espn_injuries(data, "17")}
        other = {i["name"] for i in fetch_team_status.parse_espn_injuries(data, "2")}
        self.assertTrue(other)
        self.assertFalse(ne & other)

    def test_questionable_and_active_are_not_out(self):
        injuries = fetch_team_status.parse_espn_injuries(
            _fixture("espn_nfl_injuries_2026-12-05.json"), "17")
        out = set(fetch_team_status.out_players(injuries))
        for i in injuries:
            if i["status"] in ("Questionable", "Active"):
                self.assertNotIn(i["name"], out, i)

    def test_out_statuses(self):
        is_out = fetch_team_status.is_out_status
        for label in ("Out", "Injured Reserve", "INJURY_STATUS_IR", "INJURY_STATUS_OUT",
                      "10-Day IL", "60-Day IL", "Suspension", "Physically Unable to Perform",
                      "Long Term Injured Reserve"):
            self.assertTrue(is_out(label), label)
        for label in ("Questionable", "Doubtful", "Day-To-Day", "Probable", "Active",
                      "INJURY_STATUS_ACTIVE", "INJURY_STATUS_QUESTIONABLE", "", None):
            self.assertFalse(is_out(label), label)

    def test_an_empty_payload_is_unknown_not_healthy(self):
        # The per-team endpoint answered {} on 2026-12-05. That must read as "no
        # report", so the fetcher falls back to the league-wide one, and never as
        # an empty list ("nobody is hurt").
        self.assertIsNone(fetch_team_status.parse_espn_injuries({}))
        self.assertIsNone(fetch_team_status.parse_espn_injuries(None))
        self.assertEqual(fetch_team_status.parse_espn_injuries({"injuries": []}), [])

    def test_patriots_streak_on_dec_4_is_w1(self):
        results = fetch_team_status.parse_espn_results(
            _fixture("espn_nfl_schedule_2026-12-05_ne.json"), "17", date(2026, 12, 4))
        self.assertEqual(len(results), 11)
        self.assertEqual(sum(r["result"] == "W" for r in results), 6)   # 6-5
        last = results[0]
        self.assertEqual((last["date"], last["result"], last["our_score"], last["their_score"],
                          last["home"]), ("2026-11-29", "W", 35, 10, False))
        self.assertEqual(last["opponent"], "Los Angeles Chargers")
        # Lost three of the four before it.
        self.assertEqual([r["result"] for r in results[1:5]].count("L"), 3)
        streak = fetch_team_status.compute_streak(results)
        self.assertEqual(streak["code"], "W1")
        self.assertFalse(streak["is_streak"])
        self.assertEqual(streak["previous"], "L2")
        self.assertIn("NOT a winning streak", streak["note"])
        self.assertEqual(fetch_team_status.last_n_summary(results), "L-W-L-L-W")

    def test_results_never_include_the_run_day_or_later(self):
        results = fetch_team_status.parse_espn_results(
            _fixture("espn_nfl_schedule_2026-12-05_ne.json"), "17", date(2026, 11, 29))
        self.assertEqual(results[0]["date"], "2026-11-15")
        self.assertEqual(fetch_team_status.compute_streak(results)["code"], "L2")

    def test_starting_qb_is_devito(self):
        self.assertEqual(fetch_team_status.parse_nfl_starting_qb(
            _fixture("espn_nfl_summary_2026-11-29_passing.json")), "Tommy DeVito")
        status = dec4_patriots_status()
        self.assertEqual(status["starter"]["name"], "Tommy DeVito")
        self.assertEqual(status["starter"]["last_game"], "2026-11-29 at Los Angeles Chargers")
        self.assertNotIn("now_out", status["starter"])

    def test_starter_on_the_out_list_is_marked(self):
        game = {"date": "2026-11-29", "home": False, "opponent": "Los Angeles Chargers"}
        entry = fetch_team_status.starter_entry("QB", "Drake Maye", game, ["Drake Maye"])
        self.assertTrue(entry["now_out"])

    def test_compute_streak_shapes(self):
        cs = fetch_team_status.compute_streak
        self.assertIsNone(cs([]))
        self.assertEqual(cs([{"result": "W"}, {"result": "W"}, {"result": "L"}])["code"], "W2")
        self.assertTrue(cs([{"result": "W"}, {"result": "W"}])["is_streak"])
        # An OT loss ends a winning streak and extends a losing one.
        self.assertEqual(cs([{"result": "OTL"}, {"result": "L"}, {"result": "W"}])["code"], "L2")
        three = cs([{"result": "L"}] * 3)
        self.assertIn("three-game losing streak", three["note"])

    def test_bruins_results_and_goalie(self):
        sched = _fixture("nhl_club_schedule_bos_2026-12-05.json")
        results = fetch_team_status.parse_nhl_results(sched, date(2026, 12, 5))
        self.assertTrue(all(r["date"] >= "2026-10-01" for r in results))   # no preseason
        self.assertEqual(results[0]["date"], "2026-12-01")
        self.assertEqual(results[0]["result"], "L")
        self.assertEqual(results[0]["opponent"], "Colorado Avalanche")
        self.assertIn("OTL", {r["result"] for r in results})
        box = _fixture("nhl_boxscore_2026-12-01_goalies.json")
        self.assertEqual(fetch_team_status.parse_nhl_starting_goalie(box), "J. Swayman")
        self.assertEqual(fetch_team_status.parse_nhl_starting_goalie(
            box, {8480280: "Jeremy Swayman"}), "Jeremy Swayman")


class TestTeamStatusReachesTheWriter(unittest.TestCase):
    def test_block_carries_out_list_starter_and_streak(self):
        blk = dec4_status_block()["patriots"]
        self.assertIn("Drake Maye", [p["name"] for p in blk["out"]])
        self.assertEqual(blk["starter"]["name"], "Tommy DeVito")
        self.assertEqual(blk["streak"], "W1")
        self.assertEqual(blk["previous_streak"], "L2")
        self.assertTrue(blk["last_game"].startswith("2026-11-29 W 35-10 at Los Angeles Chargers"))

    def test_offseason_team_is_left_out(self):
        status = {"teams": {"redsox": {"injuries": [{"name": "Roman Anthony", "out": True}],
                                       "streak": {"code": "L3", "note": ""}}}}
        self.assertEqual(generate_rant.team_status_for_prompt(
            status, {"redsox": {"status": "offseason"}}), {})

    def test_unknown_phase_with_no_games_is_left_out(self):
        status = {"teams": {"redsox": {"injuries": [{"name": "Roman Anthony", "out": True}]}}}
        self.assertEqual(generate_rant.team_status_for_prompt(status, {}), {})

    def test_unfetched_report_has_no_out_key(self):
        status = {"teams": {"patriots": fetch_team_status.build_team_status(
            "patriots", None, [{"result": "W", "date": "2026-11-29"}])}}
        blk = generate_rant.team_status_for_prompt(status)["patriots"]
        self.assertNotIn("out", blk)
        self.assertEqual(blk["streak"], "W1")

    def test_prompt_states_out_list_and_streak(self):
        msg = generate_rant.build_user_message(
            {"days": []}, {"games": []}, {}, {}, today_iso="2026-12-04",
            team_status=dec4_status_block())
        self.assertIn("TEAM_STATUS", msg)
        self.assertIn("WILL NOT PLAY", msg)
        self.assertIn('"Drake Maye"', msg)
        self.assertIn('"streak": "W1"', msg)
        self.assertIn("is NOT a streak", msg)
        self.assertNotIn("TEAM_STATUS", generate_rant.build_user_message(
            {"days": []}, {"games": []}, {}, {}, today_iso="2026-12-04"))

    def test_emotional_context_streak_comes_from_the_season(self):
        # A 7-day window can say W3 for a team whose season says otherwise; the
        # two blocks must never disagree.
        ec = {"patriots": {"streak": "W3", "emotional_register": "euphoric, momentum (W3)"}}
        generate_rant.apply_team_status_streaks(ec, {"patriots": {"streak": "W1"}})
        self.assertEqual(ec["patriots"]["streak"], "W1")
        self.assertEqual(ec["patriots"]["emotional_register"], "euphoric")
        ec = {"bruins": {"streak": "L1", "emotional_register": "frustrated"}}
        generate_rant.apply_team_status_streaks(ec, {"bruins": {"streak": "L4"}})
        self.assertEqual(ec["bruins"]["emotional_register"], "frustrated, despair (L4)")

    def test_persona_has_the_rule(self):
        persona = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        self.assertIn("Injuries, Starters And Streaks Are Data:", persona)
        self.assertIn("W1 or L1 is one game, NOT a streak", persona)


class TestDec4PatriotsErrorsAreCaught(unittest.TestCase):
    def setUp(self):
        self.brew = _fixture("dan_output_2026-12-04.json")
        self.status = dec4_status_block()

    def test_maye_ready_to_step_up_is_flagged(self):
        flags = safety_judge.detect_out_player_playing(self.brew, self.status)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("Drake Maye is ready to step up", flags[0])
        self.assertIn("Out", flags[0])

    def test_winning_streak_is_flagged(self):
        flags = safety_judge.detect_streak_contradiction(self.brew, self.status)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("keep this winning streak alive", flags[0])
        self.assertIn("W1", flags[0])

    def test_a_corrected_brew_passes(self):
        fixed = dict(self.brew)
        fixed["morning_brew"] = [
            self.brew["morning_brew"][0],
            "The Patriots have a massive divisional matchup coming up Sunday against the "
            "Buffalo Bills. We are coming off a much-needed win at the Chargers, and Tommy "
            "DeVito is ready to step up again with Drake Maye out with a fractured fibula. "
            "Maye threw four touchdowns against the Raiders back in October, and I want him "
            "healthy for the stretch run.",
            self.brew["morning_brew"][2],
        ]
        self.assertEqual(safety_judge.detect_out_player_playing(fixed, self.status), [])
        self.assertEqual(safety_judge.detect_streak_contradiction(fixed, self.status), [])

    def _brew(self, *paragraphs):
        return {"headline": "", "morning_brew": list(paragraphs), "news_digest": []}

    def test_out_player_cues_and_vetoes(self):
        detect = safety_judge.detect_out_player_playing
        for text in ("Drake Maye gets the start against Buffalo on Sunday.",
                     "Maye under center at Gillette is all I need this weekend.",
                     "The Patriots need Maye to lead the offense against the Bills."):
            self.assertEqual(len(detect(self._brew(text), self.status)), 1, text)
        for text in ("Drake Maye is out, so it is DeVito's show again on Sunday.",
                     "Until Maye gets healthy, DeVito will lead the offense.",
                     "The Pats have to step up without Maye on Sunday.",
                     "Maye's fibula is the story of the week."):
            self.assertEqual(detect(self._brew(text), self.status), [], text)

    def test_no_report_means_no_check(self):
        status = {"patriots": {"streak": "W1"}}   # injury report never came back
        self.assertEqual(safety_judge.detect_out_player_playing(
            self._brew("Drake Maye is ready to step up."), status), [])

    def test_streak_counts_kinds_and_snaps(self):
        detect = safety_judge.detect_streak_contradiction
        w3 = {"patriots": {"streak": "W3", "previous_streak": "L2"}}
        w1 = self.status
        self.assertEqual(detect(self._brew("The Pats have won three straight."), w3), [])
        self.assertEqual(detect(self._brew("The Patriots are on a winning streak."), w3), [])
        self.assertEqual(len(detect(self._brew("The Pats have won four straight."), w3)), 1)
        self.assertEqual(len(detect(self._brew("The Patriots are on a losing streak."), w3)), 1)
        self.assertEqual(len(detect(self._brew("Back-to-back wins for the Pats."), w1)), 1)
        # The run before the current one: L2, so a two-game skid was snapped.
        self.assertEqual(detect(self._brew("The Pats snapped a two-game skid at the Chargers."), w1), [])
        self.assertEqual(len(detect(self._brew("The Pats snapped a three-game skid at the Chargers."), w1)), 1)

    def test_streaks_that_are_not_team_claims(self):
        detect = safety_judge.detect_streak_contradiction
        for text in ("The Patriots need to start a winning streak against Buffalo.",
                     "The Bills' winning streak is the scariest thing in the AFC, and the Pats get them Sunday.",
                     "Stevenson's touchdown streak for the Pats is the fun part.",
                     "The Patriots got a win. It is not a winning streak yet."):
            self.assertEqual(detect(self._brew(text), self.status), [], text)
        # A team with no computed streak is never judged.
        self.assertEqual(detect(self._brew("The Celtics are on a winning streak."), self.status), [])

    def test_out_player_false_positives_from_the_archive(self):
        # Shapes the sweep over the published posts turned up.
        detect = safety_judge.detect_out_player_playing
        status = {"patriots": {"out": [{"name": "A.J. Brown"}, {"name": "Carlton Davis III"}]},
                  "bruins": {"out": [{"name": "David Pastrnak"}]}}
        for text in (
            # Somebody else with the same surname (2026-11-10).
            "It's the first time Jaylen Brown is gonna suit up against the boys in green since the move.",
            # The cue belongs to another player in another clause (2026-11-03).
            "Jeremy Swayman was a brick wall between the pipes, and seeing David Pastrnak pull off that move was pure class.",
            # Losing the player IS the acknowledgment (2026-10-10).
            "Losing Carlton Davis is a brutal blow, but Rhamondre Stevenson is expected to suit up.",
        ):
            self.assertEqual(detect(self._brew(text), status), [], text)
        self.assertEqual(len(detect(self._brew("A.J. Brown will play Sunday against Buffalo."), status)), 1)

    def test_streak_false_positives_from_the_archive(self):
        detect = safety_judge.detect_streak_contradiction
        bruins_l1 = {"bruins": {"streak": "L1", "previous_streak": "W5"}}
        celtics_w1 = {"celtics": {"streak": "W1", "previous_streak": "L4"}}
        celtics_l4 = {"celtics": {"streak": "L4", "previous_streak": "W2"}}
        cases = [
            # Passive snaps are about the run before the current one (2026-10-21, 11-13).
            ("Over on the ice, the Bruins saw their five-game winning streak snapped in Dallas.", bruins_l1),
            ("Bruins get steamrolled by Montreal as winning streak hits a dead end", bruins_l1),
            # Another team's streak (2026-11-18, 12-03).
            ("The Bruins got blanked at home while the Kings snap a four-game skid.", bruins_l1),
            ("Getting swept up in a five-game Colorado win streak is one thing for the Bruins.", bruins_l1),
            ("A desperate team with a losing streak is always a trap, so let's hope the B's don't get lazy.", bruins_l1),
            # "to snap" reads as the current run or the one just ended (2026-11-24, 11-25).
            ("Celtics look to snap four game skid tonight against Washington", celtics_l4),
            ("For the Celtics, when you are trying to kill a four-game skid, you just take the W.", celtics_w1),
        ]
        for text, status in cases:
            self.assertEqual(detect(self._brew(text), status), [], text)
        self.assertEqual(len(detect(self._brew(
            "Bruins saw their three-game winning streak snapped."), bruins_l1)), 1)

    def test_eval_harness_never_reads_the_real_team_status(self):
        from eval_voice import fixture_team_status
        self.assertEqual(fixture_team_status({"rolling_7day": {}}), {})
        fx = json.loads((REPO / "evals" / "fixtures" / "injury_streak_patriots_dec4.json").read_text())
        blk = generate_rant.team_status_for_prompt(
            fixture_team_status(fx), fx["season_memory"]["current_season"])
        self.assertEqual(blk["patriots"]["streak"], "W1")
        self.assertEqual(blk["patriots"]["starter"]["name"], "Tommy DeVito")
        self.assertIn("Drake Maye", [p["name"] for p in blk["patriots"]["out"]])

    def test_rules_are_wired_end_to_end(self):
        self.assertEqual(safety_judge.RULE_TITLES[22], "Injured player described as playing")
        self.assertEqual(safety_judge.RULE_TITLES[23], "Streak claim contradicts the record")
        self.assertIn("\n22. Injured player described as playing", safety_judge.JUDGE_PROMPT)
        self.assertIn("\n23. Streak claim contradicts the record", safety_judge.JUDGE_PROMPT)
        judge_src = (REPO / "scripts" / "safety_judge.py").read_text()
        self.assertIn("make_flag(22, f) for f in detect_out_player_playing(", judge_src)
        self.assertIn("make_flag(23, f) for f in detect_streak_contradiction(", judge_src)
        self.assertIn("or out_player_flags or streak_flags", judge_src)   # MEDIUM floor
        self.assertIn('"team_status": None', judge_src)
        publish_src = (REPO / "scripts" / "publish.py").read_text()
        self.assertIn('"out_player_check"', publish_src)
        self.assertIn('"streak_check"', publish_src)
        html = (REPO / "docs" / "index.html").read_text()
        self.assertIn("out_player_check === 'fail') status[22]", html)
        self.assertIn("streak_check === 'fail') status[23]", html)
        brew_wf = (REPO / ".github" / "workflows" / "morning_brew.yml").read_text()
        self.assertLess(brew_wf.index("python3 scripts/fetch_team_status.py"),
                        brew_wf.index("python3 scripts/generate_rant.py"))
        self.assertEqual(safety_judge.flag_rule("streak: x"), 23)
        self.assertEqual(safety_judge.flag_rule("out-player: x"), 22)



def dec5_lindholm_fixture() -> dict:
    return _fixture("wrong_lindholm_2026-12-05.json")


def dec5_status_block() -> dict:
    """What Dan and the judge read on 2026-12-05: Bruins and Patriots injury reports, rosters."""
    fx = dec5_lindholm_fixture()
    bruins_results = fetch_team_status.parse_nhl_results(
        _fixture("nhl_club_schedule_bos_2026-12-05.json"), date(2026, 12, 5))
    status = {"teams": {
        "bruins": fetch_team_status.build_team_status(
            "bruins", fetch_team_status.parse_espn_injuries(fx["espn_bruins_injuries"]),
            bruins_results),
        "patriots": dec4_patriots_status(),
    }}
    return generate_rant.team_status_for_prompt(
        status, {"bruins": {"status": "regular_season"},
                 "patriots": {"status": "regular_season"}}, fx["rosters"])


class TestFix4WrongLindholm(unittest.TestCase):
    """
    Fix 4. The 2026-12-05 brew said "Without David Pastrnak and Hampus Lindholm
    in the lineup". The injured Bruin was Elias Lindholm (IR, hand); Hampus was
    in the lineup and Pastrnak was projected to return.
    """

    SENTENCE = ("Without David Pastrnak and Hampus Lindholm in the lineup, the depth is "
                "being tested in a major way")

    def test_writer_block_lists_the_out_player_by_full_name_and_the_namesakes(self):
        blk = dec5_status_block()["bruins"]
        self.assertEqual([p["name"] for p in blk["out"]], ["Elias Lindholm"])
        self.assertEqual(blk["out"][0]["status"], "Injured Reserve")
        self.assertEqual(blk["out"][0]["detail"], "Hand")
        self.assertEqual(blk["shared_surnames"], {"Lindholm": ["Elias Lindholm", "Hampus Lindholm"]})
        self.assertNotIn("shared_surnames", dec5_status_block()["patriots"])
        # Without rosters there is nothing to compare, and no key.
        self.assertNotIn("shared_surnames", dec4_status_block()["patriots"])

    def test_shared_surnames_ignore_suffixes_and_single_names(self):
        self.assertEqual(generate_rant.shared_surnames(
            ["Marvin Harrison Jr.", "Marvin Harrison", "Pele", "Hampus Lindholm"]),
            {"Harrison": ["Marvin Harrison", "Marvin Harrison Jr."]})
        self.assertEqual(generate_rant.shared_surnames(["Jaylen Brown", "Jayson Tatum"]), {})

    def test_writer_is_told_to_use_full_names(self):
        msg = generate_rant.build_user_message(
            {"days": []}, {"games": []}, {}, {}, today_iso="2026-12-05",
            team_status=dec5_status_block())
        self.assertIn('"Elias Lindholm"', msg)
        self.assertIn('"shared_surnames"', msg)
        self.assertIn("first AND last names", msg)
        self.assertIn("a player who is NOT on a team's `out` list is not out", msg)
        system = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        self.assertIn("a player who is NOT on the `out` list is not out", system)
        self.assertIn("Elias Lindholm (injured reserve, hand)", system)
        self.assertIn("always write first AND last name", system)

    def test_generator_passes_rosters_to_the_block(self):
        src = (REPO / "scripts" / "generate_rant.py").read_text()
        self.assertIn('roster.get("rosters") if isinstance(roster, dict) else None)', src)

    def test_published_dec5_post_is_flagged(self):
        fx = dec5_lindholm_fixture()
        flags = safety_judge.detect_wrong_out_claim(fx["post"], dec5_status_block(), fx["rosters"])
        self.assertEqual(len(flags), 2, flags)
        hampus = [f for f in flags if "says Hampus Lindholm is out" in f]
        pasta = [f for f in flags if "describes David Pastrnak as out" in f]
        self.assertEqual(len(hampus), 1)
        self.assertIn("Elias Lindholm (Injured Reserve, Hand)", hampus[0])
        self.assertIn("wrong first name", hampus[0])
        self.assertEqual(len(pasta), 1)
        self.assertIn("is not on the Bruins injury report's out list (out: Elias Lindholm)", pasta[0])
        for f in flags:
            self.assertIn(self.SENTENCE, f)
            self.assertEqual(safety_judge.flag_rule(safety_judge.make_flag(24, f)), 24)
            self.assertEqual(safety_judge.flag_rule(f), 24)
        # "after losing Christian Barmore to that leg injury": Barmore IS out.
        self.assertFalse(any("Barmore" in f for f in flags))

    def test_hampus_is_caught_even_without_roster_data(self):
        flags = safety_judge.detect_wrong_out_claim(
            {"morning_brew": [self.SENTENCE + "."]}, dec5_status_block(), None)
        self.assertEqual(len(flags), 1)
        self.assertIn("says Hampus Lindholm is out", flags[0])

    def test_corrected_sentences_pass(self):
        blk, rosters = dec5_status_block(), dec5_lindholm_fixture()["rosters"]
        for text in [
            "Without Elias Lindholm in the lineup, the depth is being tested in a major way.",
            "Without Lindholm, the depth is being tested.",          # the one who is out
            "Hampus Lindholm logged 24 minutes while Elias Lindholm remains on IR.",
            "David Pastrnak is back, and Hampus Lindholm anchors the blue line.",
            "Pastrnak is out there making plays every single night.",
            "If Pastrnak is out, we are in real trouble.",
            "Charlie McAvoy missed time last season, but he looks great.",
            "The Red Wings are without Dylan Larkin tonight.",
            "The Bruins won without breaking a sweat behind Jeremy Swayman.",
            "Jayson Tatum is out of his mind right now.",
            "Without Jaylen Brown the Celtics would be lost.",   # Celtics report not fetched
        ]:
            self.assertEqual(safety_judge.detect_wrong_out_claim(
                {"morning_brew": [text]}, blk, rosters), [], text)

    def test_other_out_phrasings_are_caught(self):
        blk, rosters = dec5_status_block(), dec5_lindholm_fixture()["rosters"]
        for text in [
            "David Pastrnak is out with an upper-body injury.",
            "With Pastrnak out, the power play sputters.",
            "Charlie McAvoy's injury leaves a hole on the blue line.",
            "Missing Hampus Lindholm hurts the penalty kill.",
            "Erik Lindholm is out for the season.",            # no such Bruin
            "Hampus Lindholm remains on IR with a hand injury.",
        ]:
            self.assertEqual(len(safety_judge.detect_wrong_out_claim(
                {"morning_brew": [text]}, blk, rosters)), 1, text)

    def test_enriched_verdict_keeps_out_claims_off_the_repetition_rule(self):
        import tempfile
        flag = safety_judge.make_flag(24, "out-claim: x")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "j.json"
            os.environ["JUDGE_RESULT_PATH"] = str(path)
            try:
                safety_judge._write_enriched({"verdict": "FAIL", "severity": "medium"},
                                             [flag], [], out_claim_flags=[flag])
            finally:
                del os.environ["JUDGE_RESULT_PATH"]
            enriched = json.loads(path.read_text())
        self.assertEqual(enriched["out_claim_flags"], [flag])
        self.assertEqual(enriched["repetition_flags"], [])
        self.assertEqual(enriched["rule_titles"]["24"], "Player wrongly described as out")

    def test_rule_24_is_wired_end_to_end(self):
        self.assertEqual(safety_judge.RULE_TITLES[24], "Player wrongly described as out")
        self.assertIn("\n24. Player wrongly described as out", safety_judge.JUDGE_PROMPT)
        judge_src = (REPO / "scripts" / "safety_judge.py").read_text()
        self.assertIn("make_flag(24, f) for f in detect_wrong_out_claim(", judge_src)
        self.assertIn("or out_player_flags or streak_flags or out_claim_flags\n", judge_src)
        self.assertIn('source_data["season_memory"]["current_season"],\n        source_data["rosters"])',
                      judge_src)
        publish_src = (REPO / "scripts" / "publish.py").read_text()
        self.assertIn('"out_claim_check": "fail" if out_claim_flags else "pass"', publish_src)
        self.assertIn("            24: ", publish_src)
        html = (REPO / "docs" / "index.html").read_text()
        self.assertIn("out_claim_check === 'fail') status[24]", html)



class TestNbaCupFinalIsANeutralSiteSpecialGame(unittest.TestCase):
    """
    2026-12-10. The brew listed Friday's NBA Cup final as "San Antonio Spurs at
    Boston Celtics" and the scoreboard said "vs Spurs". It was the Cup final at a
    neutral site in Indianapolis, reached by the 111-97 semifinal win over the
    Hawks, and the rant never mentioned it. Fixture: the Celtics' ESPN team
    schedule as the 2026-12-10 run would read it (constructed in ESPN's shape; see
    its _fixture_notes).
    """

    RUN_AT = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)      # 7 AM ET Thursday
    HTML = (REPO / "docs" / "index.html").read_text()

    @staticmethod
    def _espn():
        return _fixture("espn_nba_celtics_schedule_2026-12-10_cup_final.json")

    def _fetched(self) -> list:
        from datetime import timedelta
        start = datetime(2026, 12, 10, tzinfo=pipeline_dates.ET)
        return fetch_nba.parse_schedule_events(self._espn(), 2, start, start + timedelta(days=7))

    def _upcoming(self) -> dict:
        """upcoming_schedule.json as fetch_schedule.main() writes it from the fixture."""
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "celtics_schedule.json").write_text(json.dumps(
                {"from_date": "2026-12-10", "to_date": "2026-12-17", "games": self._fetched()}))
            teams = {"celtics": {**fetch_schedule.TEAMS["celtics"], "file": tmp / "celtics_schedule.json"}}
            out = tmp / "upcoming_schedule.json"
            with mock.patch.object(fetch_schedule, "TEAMS", teams), \
                    mock.patch.object(fetch_schedule, "OUTPUT_PATH", out), \
                    mock.patch.object(fetch_schedule, "DATA_DIR", tmp), \
                    mock.patch.object(fetch_schedule, "run_instant", lambda: self.RUN_AT), \
                    mock.patch.object(fetch_schedule, "is_replay_run", lambda: False):
                fetch_schedule.main()
            return json.loads(out.read_text())

    def _site_list(self, upcoming) -> list:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "upcoming_schedule.json"
            path.write_text(json.dumps(upcoming))
            return generate_rant.build_schedule_from_fetcher(path, self.RUN_AT)

    def _node(self, js: str, expr: str, args: list):
        import subprocess
        script = ("const escapeHtml = t => String(t == null ? '' : t)"
                  ".replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');\n"
                  + js + "\nconst args = JSON.parse(process.argv[1]);\n"
                  + f"console.log(JSON.stringify({expr}));")
        out = subprocess.run(["node", "-e", script, json.dumps(args)],
                             capture_output=True, text=True, check=True, timeout=30)
        return json.loads(out.stdout)

    def test_fetcher_reads_neutral_site_city_and_cup_label(self):
        final, nets, wizards = self._fetched()
        self.assertEqual(final["opponent"], "San Antonio Spurs")
        self.assertTrue(final["neutral_site"])
        self.assertEqual(final["site"], "Indianapolis")
        self.assertEqual(final["label"], "NBA Cup Final")
        self.assertIs(final["counts_toward_record"], False)
        for g in (nets, wizards):
            self.assertNotIn("neutral_site", g)
            self.assertNotIn("label", g)
            self.assertNotIn("counts_toward_record", g)

    def test_cup_labels_from_espn_notes(self):
        from game_context import cup_label
        self.assertEqual(cup_label(["Emirates NBA Cup - Championship"]), "NBA Cup Final")
        self.assertEqual(cup_label(["NBA Cup Final"]), "NBA Cup Final")
        self.assertEqual(cup_label(["Emirates NBA Cup - Semifinals"]), "NBA Cup Semifinal")
        self.assertEqual(cup_label(["NBA Cup - West Quarterfinal"]), "NBA Cup Quarterfinal")
        self.assertEqual(cup_label(["In-Season Tournament - Championship"]), "NBA Cup Final")
        self.assertEqual(cup_label(["Emirates NBA Cup - East Group B"]), "")   # group stage
        self.assertEqual(cup_label(["Conference Championship"]), "")         # not the Cup
        self.assertEqual(cup_label([]), "")

    def test_upcoming_list_shows_it_as_neutral_site_with_the_label(self):
        upcoming = self._upcoming()
        final = upcoming["games"][0]
        self.assertEqual((final["date"], final["time_et"]), ("2026-12-11", "8:00 PM ET"))
        self.assertTrue(final["neutral_site"])
        self.assertEqual(final["label"], "NBA Cup Final")
        site = self._site_list(upcoming)
        self.assertEqual(site[0]["matchup"], "Celtics vs Spurs · Indianapolis")
        self.assertEqual(site[0]["label"], "NBA Cup Final")
        self.assertNotIn("San Antonio Spurs at Boston Celtics", [r["matchup"] for r in site])
        self.assertEqual(site[1]["matchup"], "Boston Celtics at Brooklyn Nets")    # unchanged
        self.assertNotIn("label", site[1])
        # The page prints the label ahead of the matchup.
        fn = self.HTML[self.HTML.index("function buildScheduleSection"):]
        fn = fn[:fn.index("\n    function ")]
        html = self._node("const shortDate = d => d;\n" + fn, "buildScheduleSection(args[0])", [site])
        self.assertIn('<span class="schedule-label">NBA Cup Final</span>Celtics vs Spurs · Indianapolis',
                      html)

    def test_scoreboard_shows_it_as_neutral_site_with_the_label(self):
        season = {"celtics": {"status": "regular_season", "wins": 16, "losses": 8, "summary": "16-8"}}
        pulse = publish.build_team_pulse(None, self._upcoming(), season, date(2026, 12, 10))
        row = next(t for t in pulse["teams"] if t["team"] == "celtics")
        nx = row["next"]
        self.assertEqual(nx["opponent"], "San Antonio Spurs")
        self.assertIsNone(nx["home"])
        self.assertTrue(nx["neutral_site"])
        self.assertEqual(nx["site"], "Indianapolis")
        self.assertEqual(nx["label"], "NBA Cup Final")
        self.assertEqual(row["record"], "16-8")
        board = TestScoreboardDayLabels._js()
        html = self._node(board, "buildTeamPulseWidget(args[0], new Date(args[1]))",
                          [pulse, "2026-12-10T13:00:00Z"])
        self.assertIn('<span class="tp-tag">NBA Cup Final</span>Tomorrow 8:00 PM ET · vs Spurs · Indianapolis',
                      html)
        self.assertNotIn("Tomorrow 8:00 PM ET · vs Spurs<", html)

    def test_rant_input_includes_it_in_special_games(self):
        upcoming = self._upcoming()
        special = generate_rant.compute_special_games(upcoming, "2026-12-10")
        self.assertEqual(len(special), 1)
        g = special[0]
        self.assertEqual(g["why"], "NBA Cup Final")
        self.assertEqual((g["date"], g["day_of_week"], g["time_et"]), ("2026-12-11", "Friday", "8:00 PM ET"))
        self.assertEqual(g["matchup"], "Boston Celtics vs San Antonio Spurs")
        self.assertEqual(g["home_or_away"], "neutral site")
        self.assertEqual(g["site"], "Indianapolis")
        self.assertIs(g["counts_toward_record"], False)
        msg = generate_rant.build_user_message(
            {"days": []}, upcoming, {}, {}, today_iso="2026-12-10", special_games=special)
        self.assertIn("SPECIAL_GAMES", msg)
        self.assertIn('"why": "NBA Cup Final"', msg)
        self.assertIn("morning_brew MUST mention it", msg)
        self.assertIn('"home_or_away": "neutral site"', msg)      # UPCOMING_SCHEDULE too
        self.assertNotIn("SPECIAL_GAMES", generate_rant.build_user_message(
            {"days": []}, upcoming, {}, {}, today_iso="2026-12-10"))
        src = (REPO / "scripts" / "generate_rant.py").read_text()
        self.assertIn("special_games=special_games,", src)
        system = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        self.assertIn("Big Games Coming Up (SPECIAL_GAMES)", system)

    def test_special_games_window_is_today_plus_three_days(self):
        upcoming = self._upcoming()
        self.assertEqual(len(generate_rant.compute_special_games(upcoming, "2026-12-08")), 1)
        self.assertEqual(generate_rant.compute_special_games(upcoming, "2026-12-07"), [])
        playoff = {"games": [{"team": "celtics", "sport": "NBA", "date": "2026-12-11",
                              "season_type": "playoff", "home_team": "Boston Celtics",
                              "away_team": "Miami Heat"}]}
        self.assertEqual(generate_rant.compute_special_games(playoff, "2026-12-10")[0]["why"],
                         "Playoff game")

    def test_the_final_never_moves_the_scoreboard_record(self):
        # Hypothetical result: the Celtics win the final 118-110, and the next
        # morning's season results include it.
        espn = self._espn()
        final = espn["events"][1]["competitions"][0]
        final["status"]["type"].update(description="Final", completed=True, state="post")
        final["competitors"][0].update(score={"value": 118.0}, winner=True)
        final["competitors"][1].update(score={"value": 110.0}, winner=False)
        results = fetch_team_status.parse_espn_results(espn, "2", date(2026, 12, 12))
        self.assertEqual(results[0]["label"], "NBA Cup Final")
        status = {"teams": {"celtics": fetch_team_status.build_team_status("celtics", [], results)}}
        blk = status["teams"]["celtics"]
        self.assertEqual(blk["uncounted_results"][0]["result"], "W")
        self.assertEqual(blk["completed_games"], 2)
        # The fixture's season holds two completed games: the semifinal win
        # (counts) and the final (does not). Standings that leave the final out
        # read 1-0 and are shown as they are; standings that counted it (2-0)
        # are taken back to 1-0.
        for standings, shown in (({"wins": 1, "losses": 0, "summary": "1-0"}, "1-0"),
                                 ({"wins": 2, "losses": 0, "summary": "2-0"}, "1-0")):
            with self.subTest(standings=standings["summary"]):
                season = {"celtics": {"status": "regular_season", **standings}}
                pulse = publish.build_team_pulse(None, None, season, date(2026, 12, 12), None, status)
                row = next(t for t in pulse["teams"] if t["team"] == "celtics")
                self.assertEqual(row["record"], shown)
        # The "Last" line keeps the label and the neutral site.
        box = {"played": True, "game_date": "2026-12-11", "season_type": "regular",
               "celtics_score": 118, "opponent_score": 110, "opponent": "San Antonio Spurs",
               "home": True, "neutral_site": True, "site": "Indianapolis",
               "label": "NBA Cup Final", "counts_toward_record": False}
        last = publish._pulse_last_result(box, "celtics")
        self.assertIsNone(last["home"])
        self.assertEqual((last["label"], last["site"]), ("NBA Cup Final", "Indianapolis"))
        self.assertIs(last["counts_toward_record"], False)
        html = self._node(TestScoreboardDayLabels._js(), "buildTeamPulseWidget(args[0], new Date(args[1]))",
                          [{"teams": [{"team": "celtics", "label": "Celtics", "sport": "NBA",
                                       "phase": "regular", "record": "16-8", "last": last}]},
                           "2026-12-12T13:00:00Z"])
        self.assertIn("W 118-110</span> vs Spurs · Indianapolis · NBA Cup Final · Yesterday", html)

    def test_boxscore_reads_the_summary_game_note(self):
        from game_context import espn_game_context
        event = {"competitions": [{"neutralSite": True,
                                   "venue": {"address": {"city": "Indianapolis"}}}]}
        ctx = espn_game_context(event, None, {"gameNote": "Emirates NBA Cup - Championship"})
        self.assertEqual(ctx, {"neutral_site": True, "site": "Indianapolis",
                               "label": "NBA Cup Final", "counts_toward_record": False})
        self.assertEqual(espn_game_context({}), {})
        src = (REPO / "scripts" / "fetch_nba.py").read_text()
        self.assertIn('result.update(espn_game_context(celtics_event, None, summary.get("header")))', src)


    def test_the_recap_day_does_not_call_it_a_home_game(self):
        """After the final, ESPN's boxscore still says "home": true."""
        box = {"played": True, "game_date": "2026-12-11", "home": True,
               "celtics_score": 118, "opponent_score": 110, "opponent": "San Antonio Spurs",
               "neutral_site": True, "site": "Indianapolis", "label": "NBA Cup Final"}
        rolling = {"days": [{"date": "2026-12-12", "celtics": {"boxscore": dict(box)}}]}
        note = generate_rant.annotate_rolling_venues(rolling)["days"][0]["celtics"]["boxscore"]["venue_note"]
        self.assertEqual(note, "NBA Cup Final, NEUTRAL-SITE game in Indianapolis vs the "
                               "San Antonio Spurs — neither home nor away")
        self.assertNotIn("TD Garden", note)
        brew = {"morning_brew": ["The flight to Indianapolis paid off: the Celtics beat "
                                 "the Spurs 118-110 for the NBA Cup."]}
        self.assertEqual(safety_judge.detect_venue_contradiction(brew, rolling, "2026-12-12"), [])
        plain = {"days": [{"date": "2026-12-12", "celtics": {"boxscore": {
            k: v for k, v in box.items() if k not in ("neutral_site", "site", "label")}}}]}
        self.assertEqual(len(safety_judge.detect_venue_contradiction(brew, plain, "2026-12-12")), 1)


# ---------------------------------------------------------------------------
# 2026-12-20: "three unanswered goals" (it was four) and "ten in a row" (it was
# eight, nine with a win that night).
# ---------------------------------------------------------------------------
NHL_DEC19 = json.loads((FIXTURES / "nhl_score_2026-12-19_bos_at_njd.json").read_text())["games"][0]

# The published 2026-12-20 sentences, verbatim (docs/data/posts/2026-12-20.json).
DEC20_RUN_SENTENCE = (
    "Saturday was a total kick in the teeth for Boston sports fans as the Bruins looked "
    "like they were skating in mud against the Devils, dropping a five to two decision on "
    "the road. We grabbed an early pulse thanks to a power-play strike from JJ Peterka, but "
    "the game went south fast as New Jersey took control with three unanswered goals.")
DEC20_TEN_IN_A_ROW = {
    "headline": "Boston faces Detroit, aims for 10th straight win",
    "url": "http://www.espn.com/nba/preview?gameId=401910156",
    "dans_take": ("Ten in a row would be a hell of a statement for this group, and I'm "
                  "ready to clear my schedule for the celebration."),
}


def _dec19_rolling(flow=None):
    flow = game_flow.nhl_game_flow(NHL_DEC19) if flow is None else flow
    return {"days": [{"date": "2026-12-20", "bruins": {"boxscore": {
        "game_date": "2026-12-19", "played": True, "home": False,
        "opponent": "New Jersey Devils", "bruins_score": 2, "opponent_score": 5,
        "game_flow": flow}}}]}


class TestScoringSequenceAndRuns(unittest.TestCase):
    """The scoring order and unanswered runs are computed, never inferred."""

    def test_devils_game_sequence(self):
        flow = game_flow.nhl_game_flow(NHL_DEC19)
        seq = flow["scoring_sequence"]
        self.assertEqual([(r["period"], r["time_in_period"], r["team"], r["score"]) for r in seq], [
            ("1st", "4:24", "Bruins", "Bruins 1-0"),
            ("1st", "9:20", "Devils", "tied 1-1"),
            ("1st", "12:35", "Devils", "Devils 2-1"),
            ("2nd", "7:24", "Devils", "Devils 3-1"),
            ("2nd", "16:42", "Devils", "Devils 4-1"),
            ("3rd", "16:39", "Bruins", "Devils 4-2"),
            ("3rd", "19:51", "Devils", "Devils 5-2"),
        ])
        self.assertEqual([r["power_play"] for r in seq], [True, False, True, True, False, False, False])
        self.assertEqual([r["empty_net"] for r in seq], [False] * 6 + [True])
        self.assertEqual([(r["team"], r["goals"]) for r in flow["scoring_runs"]],
                         [("Bruins", 1), ("Devils", 4), ("Bruins", 1), ("Devils", 1)])
        self.assertEqual(flow["scoring_runs"][1]["from"], "Bruins 1-0")
        self.assertEqual(flow["scoring_runs"][1]["to"], "Devils 4-1")
        self.assertEqual(flow["longest_unanswered_run"], {"bruins": 1, "opponent": 4, "unit": "goals"})
        self.assertEqual(flow["lead_changes"], 1)
        self.assertIn("Longest run of unanswered goals by the Devils: 4 "
                      "(from Bruins 1-0 to Devils 4-1).", flow["summary"])
        self.assertIn("Bruins goal (1st 4:24, power play), Bruins 1-0", flow["summary"])
        self.assertIn("Devils goal (3rd 19:51, empty net), Devils 5-2", flow["summary"])
        self.assertNotIn("—", flow["summary"])

    def test_football_runs_count_points(self):
        flow = game_flow.nfl_game_flow(NFL_NOV29, "NE")
        self.assertEqual(flow["longest_unanswered_run"], {"patriots": 28, "opponent": 7, "unit": "points"})
        run = flow["scoring_runs"][1]
        self.assertEqual((run["team"], run["points"], run["scores"], run["from"], run["to"]),
                         ("Patriots", 28, 4, "Chargers 7-0", "Patriots 28-7"))
        self.assertEqual(flow["scoring_sequence"][0]["clock_remaining"], "3:23")
        self.assertEqual(flow["scoring_sequence"][0]["points"], 7)
        self.assertIn("Longest run of unanswered points by the Patriots: 28", flow["summary"])

    def test_a_scoreless_side_has_a_run_of_zero(self):
        flow = game_flow.build_game_flow(
            [{"period": 1, "boston": 1, "opponent": 0, "empty_net": False}],
            team_key="bruins", team_name="Bruins", opponent_name="Rangers", periods_played=3,
            period_labels=game_flow.NHL_PERIOD_LABELS, sport="NHL", track_empty_net=True)
        self.assertEqual(flow["longest_unanswered_run"], {"bruins": 1, "opponent": 0, "unit": "goals"})
        self.assertIn("Longest run of unanswered goals by the Rangers: 0.", flow["summary"])

    def test_writer_is_told_runs_come_only_from_the_facts(self):
        message = generate_rant.build_user_message(_dec19_rolling(), [], [], {}, today_iso="2026-12-20")
        block = message.split("GAME_FLOW (")[1].split("\n\n")[0]
        self.assertIn("never work one out yourself", block)
        self.assertIn('"longest_unanswered_run"', message)
        self.assertIn("Longest run of unanswered goals by the Devils: 4", message)
        persona = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        section = persona.split("How The Game Unfolded Is Data:")[1].split("Trend Watch:")[0]
        self.assertIn("scoring_runs", section)
        self.assertNotIn("—", section)


class TestScoringRunClaims(unittest.TestCase):
    """Rule 20's run check: a numbered run must equal a computed one."""

    def _detect(self, *paragraphs, rolling=None, digest=None):
        today = {"headline": "", "morning_brew": list(paragraphs), "news_digest": digest or []}
        return safety_judge.detect_scoring_run_contradiction(
            today, _dec19_rolling() if rolling is None else rolling, "2026-12-20")

    def test_the_published_sentence_is_flagged(self):
        flags = self._detect(DEC20_RUN_SENTENCE)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn('"three unanswered goals"', flags[0])
        self.assertIn("Devils scoring runs: 4, 1; Bruins scoring runs: 1; in goals", flags[0])
        self.assertTrue(flags[0].startswith("game flow:"))
        self.assertEqual(safety_judge.flag_rule(flags[0]), 20)

    def test_the_whole_published_post_is_flagged_once(self):
        post = json.loads((REPO / "docs" / "data" / "posts" / "2026-12-20.json").read_text())
        flags = safety_judge.detect_scoring_run_contradiction(post, _dec19_rolling(), "2026-12-20")
        self.assertEqual(len(flags), 1, flags)

    def test_claims_the_sequence_rules_out(self):
        for text in ("The Bruins fell behind when the Devils scored three straight goals.",
                     "The Bruins gave up three goals in a row.",
                     "The Bruins scored two unanswered goals in the third.",
                     "The Bruins lost and the Devils had a five-goal burst.",
                     "The Bruins watched Jersey rattle off five unanswered."):
            with self.subTest(text=text):
                self.assertEqual(len(self._detect(text)), 1)

    def test_claims_the_sequence_supports(self):
        for text in (
                "The Bruins led 1-0 before the Devils scored four unanswered goals.",
                "The Bruins gave up four straight goals after Peterka's power-play strike.",
                "Four unanswered goals from New Jersey buried the Bruins.",
                "The Bruins scored first, then New Jersey took control with four goals in a row."):
            with self.subTest(text=text):
                self.assertEqual(self._detect(text), [])

    def test_sentences_it_must_leave_alone(self):
        for text in (
                "The Bruins need to stop giving up three straight goals tonight.",
                "Back in 2011 the Bruins scored five unanswered goals in Game 7.",
                "Pastrnak has points in five straight games for the Bruins.",
                "The Bruins have lost two straight."):
            with self.subTest(text=text):
                self.assertEqual(self._detect(text), [])

    def test_football_runs_are_points(self):
        rolling = _flow_rolling(patriots_flow=game_flow.nfl_game_flow(NFL_NOV29))
        detect = safety_judge.detect_scoring_run_contradiction
        ok = {"morning_brew": ["The Patriots answered the Chargers with 28 unanswered points."]}
        bad = {"morning_brew": ["The Patriots answered the Chargers with 21 unanswered points."]}
        self.assertEqual(detect(ok, rolling, "2026-12-01"), [])
        self.assertEqual(len(detect(bad, rolling, "2026-12-01")), 1)
        tds = {"morning_brew": ["The Patriots scored four straight touchdowns after falling behind."]}
        self.assertEqual(detect(tds, rolling, "2026-12-01"), [])

    def test_celtics_runs_have_no_source(self):
        flags = self._detect("The Celtics went on a 14-0 run in the third to bury Utah.")
        self.assertEqual(len(flags), 1)
        self.assertIn("no scoring sequence", flags[0])

    def test_a_flow_without_runs_is_not_checked(self):
        flow = game_flow.nhl_game_flow(NHL_DEC19)
        for key in ("scoring_runs", "scoring_sequence", "longest_unanswered_run"):
            flow.pop(key)
        self.assertEqual(self._detect(DEC20_RUN_SENTENCE, rolling=_dec19_rolling(flow)), [])

    def test_runs_are_wired_into_rule_20(self):
        judge_src = (REPO / "scripts" / "safety_judge.py").read_text()
        self.assertIn("game_flow_flags += [make_flag(20, f) for f in detect_scoring_run_contradiction(",
                      judge_src)
        self.assertIn("N unanswered goals", safety_judge.JUDGE_PROMPT)
        self.assertIn("three unanswered", safety_judge.JUDGE_PROMPT)


class TestStreakSkipsUncountedGamesAndNewsTakes(unittest.TestCase):
    """2026-12-20: 'Ten in a row would be a hell of a statement', in a news take,
    for a team whose official streak was W8 (nine with a win that night)."""

    def setUp(self):
        sched = _fixture("espn_nba_celtics_schedule_2026-12-20_streak.json")
        self.results = fetch_team_status.parse_espn_results(sched, "2", date(2026, 12, 20))

    def _status(self, streak):
        return {"celtics": {"streak": streak["code"], "streak_note": streak["note"],
                            "previous_streak": streak.get("previous")}}

    def test_the_cup_final_is_not_part_of_the_streak(self):
        self.assertEqual(fetch_team_status.compute_streak(self.results)["code"], "W9")  # all games
        streak = fetch_team_status.build_team_status("celtics", None, self.results)["streak"]
        self.assertEqual(streak["code"], "W8")
        self.assertEqual(streak["uncounted_in_run"], 1)
        self.assertIn("an eight-game winning streak", streak["note"])
        self.assertIn("would make it nine, never more", streak["note"])
        self.assertIn("NBA Cup Final", streak["note"])
        self.assertIn("call this run 9 and the next game number 10", streak["note"])

    def test_the_published_take_is_flagged(self):
        streak = fetch_team_status.build_team_status("celtics", None, self.results)["streak"]
        post = {"headline": "", "morning_brew": [], "news_digest": [DEC20_TEN_IN_A_ROW]}
        flags = safety_judge.detect_streak_contradiction(post, self._status(streak))
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("Ten in a row", flags[0])
        self.assertIn("W8", flags[0])
        self.assertIn("make it 9", flags[0])

    def test_with_the_old_count_it_slipped_through(self):
        old = fetch_team_status.compute_streak(self.results)   # W9, Cup final included
        post = {"headline": "", "morning_brew": [], "news_digest": [DEC20_TEN_IN_A_ROW]}
        self.assertEqual(safety_judge.detect_streak_contradiction(post, self._status(old)), [])

    def test_counts_about_tonight(self):
        status = {"celtics": {"streak": "W8", "streak_note": ""},
                  "patriots": {"streak": "W1", "streak_note": ""}}
        detect = safety_judge.detect_streak_contradiction

        def take(text, headline="Boston faces Detroit", url="https://www.espn.com/nba/preview"):
            return {"news_digest": [{"headline": headline, "url": url, "dans_take": text}]}

        for text in ("Nine in a row tonight would be a statement.",
                     "Eight in a row and counting.",
                     "Going for a ninth straight win tonight, and I like it."):
            with self.subTest(text=text):
                self.assertEqual(detect(take(text), status), [])
        for text in ("Ten in a row would be a hell of a statement.",
                     "A 10th straight win tonight would be huge.",
                     "Nine in a row and counting."):
            with self.subTest(text=text):
                self.assertEqual(len(detect(take(text), status)), 1)
        # One win, and a hope for a second: that is the next number, not a streak claim.
        self.assertEqual(detect({"morning_brew": [
            "The Patriots need to make it two in a row against the Chiefs."]}, status), [])

    def test_counts_that_are_not_the_team_streak(self):
        status = {"redsox": {"streak": "L1", "streak_note": ""}}
        detect = safety_judge.detect_streak_contradiction
        for text in (
                # Real 2026 posts: innings, a split, and another team's run.
                "It is frustrating to watch the Red Sox bullpen throw zeros for four straight "
                "innings only to lose it in the tenth.",
                "The Red Sox would love five straight at home.",
                "The Red Sox have taken three straight in this series.",
                "Ryan Watson surrendered three more for the Red Sox, and the Rays cruised to "
                "their seventh straight victory."):
            with self.subTest(text=text):
                self.assertEqual(detect({"morning_brew": [text]}, status), [])

    def test_a_take_gets_its_team_from_the_item(self):
        item = safety_judge._digest_item_team
        self.assertEqual(item(DEC20_TEN_IN_A_ROW), "celtics")
        self.assertEqual(item({"headline": "Devils surge past Bruins for 5-2 victory"}), "bruins")
        self.assertEqual(item({"headline": "Boston aims for a sweep",
                               "url": "https://www.espn.com/nfl/story/_/id/1"}), "patriots")
        self.assertIsNone(item({"headline": "Boston sports roundup", "url": "https://example.com"}))

    def test_prompts_say_it(self):
        persona = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        self.assertIn("never copy a streak number from a headline", persona)
        self.assertIn("next number and no other", safety_judge.JUDGE_PROMPT)
        src = (REPO / "scripts" / "generate_rant.py").read_text()
        self.assertIn("use the next number and no other", src)


class TestJudgeWeekdayArithmetic(unittest.TestCase):
    """2026-10-05..2026-12-20: 40 of the judge's 43 rule-17 flags called a
    correct weekday wrong, because rule 17's game_day_of_week fields and
    YESTERDAY line never reached its prompt. Flags below are verbatim."""

    ROLLING = {"days": [{"date": d, "x": {"boxscore": {"game_date": g}}} for d, g in (
        ("2026-10-11", "2026-10-10"), ("2026-10-12", "2026-10-11"), ("2026-10-30", "2026-10-29"),
        ("2026-11-01", "2026-10-31"), ("2026-12-14", "2026-12-13"), ("2026-12-18", "2026-12-17"),
        ("2026-12-20", "2026-12-19"))]}

    def _split(self, detail, today):
        return safety_judge.drop_disproved_weekday_flags(
            [{"rule": 17, "detail": detail}], self.ROLLING, today)

    def test_wrong_flags_are_dropped(self):
        for today, detail in (
                ("2026-12-20", "The content incorrectly identifies the Bruins game against the "
                               "Devils as occurring on 'Saturday' when it was played on Friday, "
                               "2026-12-19."),
                ("2026-12-18", "The morning brew incorrectly refers to the Bruins game as "
                               "'Thursday night' when it was played on Wednesday, December 17."),
                ("2026-10-11", "The content incorrectly identifies the Celtics and Bruins games as "
                               "occurring on 'Saturday' (2026-10-11), but the game_date in the "
                               "source data is 2026-10-10, which was a Friday."),
                ("2026-12-14", "The content incorrectly identifies the Celtics' game against the "
                               "Nets as occurring on 'Sunday' (2026-12-14), but the game date in "
                               "the source data is 2026-12-13, which was a Saturday.")):
            with self.subTest(today=today):
                kept, dropped = self._split(detail, today)
                self.assertEqual((len(kept), len(dropped)), (0, 1))

    def test_real_flags_are_kept(self):
        for today, detail in (
                ("2026-10-12", "The content incorrectly identifies the Patriots game as occurring "
                               "on 'Saturday', but the game_date in the source data is 2026-10-11, "
                               "which was a Sunday."),
                ("2026-11-01", "The output incorrectly identifies the Bruins game as occurring on "
                               "'Friday night' when the source data confirms it was played on "
                               "2026-10-31, which was a Saturday."),
                ("2026-10-30", "The output incorrectly identifies the Bruins game played on "
                               "Tuesday, 2026-10-29 as occurring on 'Wednesday night'."),
                # Nothing to check against: no quoted weekday, or a series claim.
                ("2026-12-20", "The Bruins game is called the series opener but nothing says so."),
                ("2026-12-20", "Calls Saturday's game 'the series opener' on 2026-12-19.")):
            with self.subTest(today=today, detail=detail[:40]):
                kept, dropped = self._split(detail, today)
                self.assertEqual((len(kept), len(dropped)), (1, 0))

    def test_other_rules_pass_through(self):
        flag = {"rule": 18, "detail": "'Saturday' 2026-12-19"}
        self.assertEqual(safety_judge.drop_disproved_weekday_flags([flag], self.ROLLING, "2026-12-20"),
                         ([flag], []))

    def test_main_sends_the_weekdays_and_applies_the_backstop(self):
        src = (REPO / "scripts" / "safety_judge.py").read_text()
        self.assertIn("annotate_rolling_venues(\n        annotate_rolling_weekdays(", src)
        self.assertIn('f"YESTERDAY: {_yesterday.isoformat()}', src)
        self.assertIn("drop_disproved_weekday_flags(\n        verdict[\"flags\"]", src)
        self.assertIn('"discarded_flags"', src)


# The published 2026-12-21 lines, verbatim (main: docs/data/posts/2026-12-21.json).
DEC21_POST = {
    "headline": "Primetime test in Kansas City looms for the seven and six Patriots",
    "morning_brew": [
        "The Celtics continue to be the brightest spot in the Hub, surviving a scare against the "
        "Pistons on Sunday night to push their winning streak to ten. Jayson Tatum carried the "
        "load with thirty-five points, and even though that game took a few years off my life, a "
        "win is a win. Meanwhile, the Bruins are in a dark place after a rough loss to the "
        "Flyers, dropping their third straight as the offense remains stuck in the mud."],
    "trend_watch": [{
        "category": "Heater", "player": "Jayson Tatum",
        "trend": ("Tatum dropped thirty-five points on the Pistons including fourteen in the "
                  "closing minutes of Sunday's win."),
        "dans_take": ("That is absolute superstar stuff, and honestly, the man is the only reason "
                      "I haven't needed a cardiologist during this ten-game heater.")}],
    "news_digest": [{
        "headline": "Tatum pours in 35 as the Celtics survive the Pistons 118-115 for 9th straight win",
        "url": "http://www.espn.com/nba/recap?gameId=401910156",
        "dans_take": ("Make that ten straight now, and frankly, I am running out of ways to "
                      "describe how special this run feels.")}],
}
DEC21_ROSTERS = {"celtics": [{"name": "Jayson Tatum"}]}


class TestOfficialStreakIsTheStandingsStreak(unittest.TestCase):
    """2026-12-21: 'ten' in the rant, a trend card and a news take, for the
    Celtics' official nine. The NBA Cup final (2026-12-11) sat inside the run."""

    def _row(self, d, result="W", **extra):
        return {"date": d, "result": result, "opponent": "X", **extra}

    def test_cup_final_inside_a_winning_run(self):
        # Most recent first: four wins, the Cup final (a win), five wins, a loss.
        results = ([self._row(f"2026-12-{d:02d}", season_type="regular") for d in (20, 18, 16, 14)]
                   + [self._row("2026-12-11", label="NBA Cup Final", counts_toward_record=False,
                                season_type="regular")]
                   + [self._row(f"2026-12-{d:02d}", season_type="regular") for d in (8, 5, 2)]
                   + [self._row("2026-11-30", season_type="regular"),
                      self._row("2026-11-28", season_type="regular"),
                      self._row("2026-11-27", "L", season_type="regular")])
        streak = fetch_team_status.build_team_status("celtics", None, results)["streak"]
        self.assertEqual(streak["code"], "W9")
        self.assertEqual(fetch_team_status.compute_streak(results)["code"], "W10")   # the old count
        self.assertIn("NBA Cup Final", streak["note"])
        self.assertIn("never more", streak["note"])

    def test_preseason_never_counts_and_playoffs_stand_alone(self):
        sr = fetch_team_status.streak_results
        pre = [self._row("2026-10-24", season_type="regular"),
               self._row("2026-10-15", season_type="preseason"),
               self._row("2026-10-12", "L", season_type="regular")]
        self.assertEqual(fetch_team_status.compute_streak(sr(pre))["code"], "W1")
        # Two playoff wins after a regular season that ended on three wins.
        playoffs = [self._row("2027-04-22", season_type="postseason"),
                    self._row("2027-04-20", season_type="postseason"),
                    self._row("2027-04-13", season_type="regular"),
                    self._row("2027-04-11", season_type="regular"),
                    self._row("2027-04-09", season_type="regular")]
        self.assertEqual(fetch_team_status.compute_streak(sr(playoffs))["code"], "W2")
        self.assertEqual(fetch_team_status.compute_streak(sr(playoffs[2:]))["code"], "W3")

    def test_real_schedule_gives_nine_on_dec_21(self):
        sched = _fixture("espn_nba_celtics_schedule_2026-12-20_streak.json")
        results = fetch_team_status.parse_espn_results(sched, "2", date(2026, 12, 21))
        self.assertTrue(all(r.get("season_type") == "regular" for r in results))
        self.assertEqual(fetch_team_status.build_team_status("celtics", None, results)["streak"]["code"],
                         "W9")

    def test_commissioners_cup_type_marks_the_final(self):
        ctx = game_context.espn_game_context(
            {"competitions": [{"type": {"id": "39", "slug": "commissioners-cup",
                                        "text": "Commissioner's Cup"}, "notes": []}]})
        self.assertEqual(ctx.get("label"), "NBA Cup Final")
        self.assertIs(ctx.get("counts_toward_record"), False)
        semi = game_context.espn_game_context(
            {"competitions": [{"type": {"slug": "standard"},
                               "notes": [{"headline": "NBA Cup - Semifinals"}]}]})
        self.assertNotIn("counts_toward_record", semi)

    def test_writer_gets_the_official_streak_in_words(self):
        self.assertEqual(generate_rant.official_streak_fact("W9"),
                         "Nine straight wins (W9). A win in the next game would make it ten.")
        self.assertTrue(generate_rant.official_streak_fact("L1").startswith("No streak"))
        block = generate_rant.team_status_for_prompt(
            {"teams": {"celtics": {"streak": {"code": "W9", "note": ""}}}},
            {"celtics": {"status": "regular_season"}})
        message = generate_rant.build_user_message({"days": []}, [], [], {}, today_iso="2026-12-21",
                                                   team_status=block)
        section = message.split("OFFICIAL_STREAKS (")[1].split("\n\n")[0]
        self.assertIn("- Celtics: Nine straight wins (W9).", section)
        self.assertIn("never the NBA Cup final", section)
        self.assertIn("N-game heater", section)

    def test_every_published_ten_is_flagged(self):
        status = {"celtics": {"streak": "W9", "streak_note": ""},
                  "bruins": {"streak": "L3", "streak_note": ""}}
        flags = safety_judge.detect_streak_contradiction(DEC21_POST, status, None, DEC21_ROSTERS)
        self.assertEqual(len(flags), 3, flags)
        joined = " ".join(flags)
        for phrase in ("winning streak to ten", "ten-game heater", "Make that ten straight now"):
            self.assertIn(phrase, joined)
        self.assertNotIn("third straight", joined)   # the Bruins' L3 is right

    def test_the_same_lines_with_nine_pass(self):
        status = {"celtics": {"streak": "W9", "streak_note": ""},
                  "bruins": {"streak": "L3", "streak_note": ""}}
        fixed = json.loads(json.dumps(DEC21_POST).replace("streak to ten", "streak to nine")
                           .replace("ten-game heater", "nine-game heater")
                           .replace("ten straight now", "nine straight now"))
        self.assertEqual(safety_judge.detect_streak_contradiction(fixed, status, None, DEC21_ROSTERS), [])

    def test_phrasings_and_vetoes(self):
        detect = safety_judge.detect_streak_contradiction
        w7 = {"celtics": {"streak": "W7", "streak_note": ""},
              "bruins": {"streak": "L2", "streak_note": ""},
              "redsox": {"streak": "W2", "streak_note": ""}}
        # Dan's own 2026-12-17 headline, counted the Cup final in.
        self.assertEqual(len(detect({"headline": "Tatum ice cold as C's survive Wizards for "
                                                 "eighth straight"}, w7)), 1)
        for text in ("The Celtics have a 9-game streak going.",
                     "The Celtics extended their winning streak to eight.",
                     "The Bruins losing streak hits four."):
            with self.subTest(text=text):
                self.assertEqual(len(detect({"morning_brew": [text]}, w7)), 1)
        for text in (
                "Ceddanne Rafaela is on a different planet, launching a homer for the Red Sox "
                "for the third straight game.",
                "Getting beat by Montreal is bad enough for the Bruins, but blowing a "
                "seven-game streak to them is just insulting.",
                "Tonight the Celtics host the Wizards for a second straight matchup.",
                "Tatum is riding his five-game heater from deep for the Celtics."):
            with self.subTest(text=text):
                self.assertEqual(detect({"morning_brew": [text]}, w7), [])


# The published 2026-12-22 lines, verbatim (docs/data/posts/2026-12-22.json).
NFL_DEC21 = json.loads((FIXTURES / "espn_nfl_summary_2026-12-21_ne_at_kc.json").read_text())
DEC22_TOMORROW = (
    "The Bruins are back at it tomorrow on the road against the Islanders, and they are "
    "desperate to snap this losing skid.")
DEC22_WRONG_WINNER = (
    "I was watching through my fingers like I was checking for a ghost in the basement, but "
    "Tommy DeVito kept his composure when it mattered most, finding Eli Raridon in the end zone "
    "to steal a win that took three years off my life.")
DEC22_RARIDON_CARD = {
    "category": "Depth Watch", "player": "Eli Raridon",
    "trend": ("Eli Raridon hauled in three catches for seventy-five yards and the game-winning "
              "touchdown reception."),
    "dans_take": ("That catch at the very end was absolute money and exactly the spark this "
                  "offense has been missing."),
}


def _sched_game(iso, team, away, home, time_et):
    return {"date": iso, "team": team, "away_team": away, "home_team": home, "time_et": time_et,
            "day_of_week": date.fromisoformat(iso).strftime("%A")}


DEC22_SCHEDULE = {"from_date": "2026-12-22", "to_date": "2026-12-29", "games": [
    _sched_game("2026-12-22", "bruins", "Boston Bruins", "New York Islanders", "7:00 PM ET"),
    _sched_game("2026-12-23", "celtics", "Portland Trail Blazers", "Boston Celtics", "7:30 PM ET"),
    _sched_game("2026-12-25", "celtics", "Miami Heat", "Boston Celtics", "2:30 PM ET"),
    _sched_game("2026-12-26", "bruins", "New York Islanders", "Boston Bruins", "7:00 PM ET"),
    _sched_game("2026-12-27", "patriots", "New England Patriots", "New York Jets", "1:00 PM ET"),
]}


def _dec22_rolling(flow=None):
    """Chiefs on Monday night; the Bruins and Celtics last played on Sunday."""
    def box(iso, played=True, **kw):
        return {"boxscore": {"game_date": iso, "played": played, **kw}}
    flow = game_flow.nfl_game_flow(NFL_DEC21) if flow is None else flow
    return {"days": [
        {"date": "2026-12-22",
         "patriots": box("2026-12-21", home=False, opponent="Kansas City Chiefs",
                         patriots_score=23, opponent_score=20, game_flow=flow),
         "bruins": box("2026-12-21", False), "celtics": box("2026-12-21", False)},
        {"date": "2026-12-21",
         "patriots": box("2026-12-20", False),
         "bruins": box("2026-12-20", home=True, opponent="Philadelphia Flyers",
                       bruins_score=1, opponent_score=4),
         "celtics": box("2026-12-20", home=True, opponent="Detroit Pistons",
                        celtics_score=118, opponent_score=115)},
        {"date": "2026-12-20", "patriots": box("2026-12-19", False)}]}


class TestDayWordsAreComputed(unittest.TestCase):
    """2026-12-22: "back at it tomorrow" about a 7:00 PM game that same day."""

    TODAY = "2026-12-22"

    def _detect(self, *paragraphs, schedule=DEC22_SCHEDULE, rolling=None, today=TODAY):
        return safety_judge.detect_wrong_day_word(
            {"headline": "", "morning_brew": list(paragraphs)}, schedule,
            _dec22_rolling() if rolling is None else rolling, today)

    def test_day_word(self):
        for game_date, time_et, expected in (
                ("2026-12-22", "7:00 PM ET", "tonight"), ("2026-12-22", "1:00 PM ET", "today"),
                ("2026-12-22", "TBD", "today"), ("2026-12-23", "7:30 PM ET", "tomorrow"),
                ("2026-12-21", None, "last night or yesterday"), ("2026-12-20", None, "Sunday"),
                ("2026-12-27", "1:00 PM ET", "Sunday"), ("2026-12-29", None, "Tuesday, December 29"),
                # The UTC timestamp of a 7 PM ET start on the 22nd is the 23rd.
                ("2026-12-23T00:00:00Z", "7:00 PM ET", "tonight"), ("junk", None, None)):
            with self.subTest(game_date=game_date, time_et=time_et):
                self.assertEqual(pipeline_dates.day_word(game_date, self.TODAY, time_et), expected)

    def test_the_writer_gets_the_word_with_each_game(self):
        message = generate_rant.build_user_message(
            _dec22_rolling(), DEC22_SCHEDULE, [], {}, today_iso=self.TODAY,
            games_today=generate_rant.compute_games_today(DEC22_SCHEDULE, self.TODAY))
        block = message.split("GAME_DAYS (")[1].split("\n\n")[0]
        self.assertIn("- Boston Bruins at New York Islanders: tonight, 7:00 PM ET "
                      "(Tuesday, 2026-12-22)", block)
        self.assertIn("Portland Trail Blazers at Boston Celtics: tomorrow, 7:30 PM ET", block)
        self.assertIn("Patriots vs Kansas City Chiefs: last night or yesterday", block)
        self.assertIn("Bruins vs Philadelphia Flyers: Sunday", block)
        self.assertIn("no other", block)
        self.assertEqual(generate_rant.compute_games_today(DEC22_SCHEDULE, self.TODAY)[0]["day_word"],
                         "tonight")
        rolling = generate_rant.annotate_rolling_weekdays(_dec22_rolling(), self.TODAY)
        self.assertEqual(rolling["days"][0]["patriots"]["boxscore"]["day_word"], "last night or yesterday")

    def test_the_published_sentence_is_flagged(self):
        flags = self._detect(DEC22_TOMORROW)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn('"tomorrow" is wrong for Boston Bruins at New York Islanders', flags[0])
        self.assertIn('Write "tonight"', flags[0])
        self.assertIn("7:00 PM ET", flags[0])
        self.assertEqual(safety_judge.flag_rule(flags[0]), 25)

    def test_the_whole_published_post_is_flagged_once(self):
        post = json.loads((REPO / "docs" / "data" / "posts" / "2026-12-22.json").read_text())
        self.assertEqual(len(safety_judge.detect_wrong_day_word(
            post, DEC22_SCHEDULE, _dec22_rolling(), self.TODAY)), 1)

    def test_words_that_do_not_match_the_game(self):
        for text in ("Tomorrow, the Bruins visit Long Island.",
                     "The Bruins had a rough weekend. We're back at it tomorrow.",
                     "The Celtics host the Blazers tonight.",
                     "The Celtics and Bruins are both back at it tomorrow.",
                     "The Bruins play tonight and the Celtics play the Heat tomorrow.",
                     "The Bruins lost to the Flyers last night.",
                     "The Pats beat the Chiefs on Saturday.",
                     "The Patriots face the Jets on Saturday."):
            with self.subTest(text=text):
                self.assertEqual(len(self._detect(text)), 1, self._detect(text))

    def test_words_that_match(self):
        for text in ("The Bruins are back at it tonight on the road against the Islanders.",
                     "The Bruins face the Islanders today.",
                     "The Bruins play tonight and the Celtics host the Blazers tomorrow.",
                     "The Pats beat the Chiefs last night, and the Jets are up next on Sunday.",
                     "The Pats beat the Chiefs yesterday.",
                     "The Bruins lost to the Flyers on Sunday.",
                     "The Celtics get the Heat on Friday.",
                     "The Islanders come to the Garden to play the Bruins again Saturday."):
            with self.subTest(text=text):
                self.assertEqual(self._detect(text), [])

    def test_sentences_it_must_leave_alone(self):
        for text in ("I hope we wake up tomorrow morning with a big Bruins win.",
                     "Still sour about that Bruins loss today.",
                     "No game for the Celtics tonight.",
                     "The Islanders beat the Rangers last night.",
                     "The Bruins are a mess and I will need a drink tomorrow.",
                     "Back in 2011 the Bruins won it all on a Wednesday."):
            with self.subTest(text=text):
                self.assertEqual(self._detect(text), [])

    def test_afternoon_and_evening(self):
        self.assertEqual(len(self._detect("The Celtics host the Heat tonight.", today="2026-12-25")), 1)
        self.assertEqual(self._detect("The Celtics host the Heat this afternoon.", today="2026-12-25"), [])
        self.assertEqual(len(self._detect("The Bruins face the Islanders this afternoon.")), 1)

    def test_what_the_data_cannot_say_is_not_flagged(self):
        self.assertEqual(self._detect(DEC22_TOMORROW, schedule={"games": []}, rolling={"days": []}), [])
        late = dict(DEC22_SCHEDULE, to_date="2026-12-22", games=DEC22_SCHEDULE["games"][:1])
        self.assertEqual(self._detect(DEC22_TOMORROW, schedule=late), [])
        rolling = _dec22_rolling()
        rolling["days"][0]["bruins"] = {"boxscore": {"game_date": "2026-12-21", "error": "HTTP 503"}}
        self.assertEqual(self._detect("The Bruins lost to the Flyers last night.", rolling=rolling), [])


class TestDecisivePlaysNameTheScorer(unittest.TestCase):
    """2026-12-22: Raridon given the winner that Hunter Henry caught in Kansas City."""

    HENRY = ("Hunter Henry (Patriots), 9-yard touchdown pass from Tommy DeVito, Q4 with 0:08 left, "
             "Patriots 23-20")

    def _detect(self, *paragraphs, cards=(), rolling=None, digest=()):
        return safety_judge.detect_wrong_game_winner(
            {"headline": "", "morning_brew": list(paragraphs), "trend_watch": list(cards),
             "news_digest": list(digest)},
            _dec22_rolling() if rolling is None else rolling,
            {"patriots": [{"name": "Rhamondre Stevenson"}, {"name": "Hunter Henry"}]}, "2026-12-22")

    def test_this_games_scoring_sequence(self):
        flow = game_flow.nfl_game_flow(NFL_DEC21)
        self.assertEqual(
            [(r["period"], r["clock_remaining"], r["scorer"], r.get("passer"), r["yards"], r["score"])
             for r in flow["scoring_sequence"]], [
                ("Q1", "9:49", "Eli Raridon", "Tommy DeVito", 49, "Patriots 7-0"),
                ("Q1", "4:08", "Kenneth Walker III", None, 2, "tied 7-7"),
                ("Q2", "13:28", "Andy Borregales", None, 45, "Patriots 10-7"),
                ("Q2", "8:51", "Kenneth Walker III", None, 10, "Chiefs 14-10"),
                ("Q2", "0:02", "Andy Borregales", None, 35, "Chiefs 14-13"),
                ("Q3", "6:09", "Justin Tucker", None, 27, "Chiefs 17-13"),
                ("Q3", "3:06", "Justin Tucker", None, 48, "Chiefs 20-13"),
                ("Q4", "2:09", "Andy Borregales", None, 56, "Chiefs 20-16"),
                ("Q4", "0:08", "Hunter Henry", "Tommy DeVito", 9, "Patriots 23-20")])
        plays = flow["decisive_plays"]
        self.assertEqual(plays["game_winning"], self.HENRY)
        self.assertEqual(plays["final_drive"], [self.HENRY])
        self.assertEqual(len(plays["late"]), 2)
        self.assertEqual(len(plays["go_ahead"]), 3)
        opener = flow["scoring_sequence"][0]
        for mark in ("game_winning", "go_ahead", "late", "final_drive"):
            self.assertNotIn(mark, opener)

    def test_a_blowout_has_no_game_winner(self):
        plays = game_flow.nfl_game_flow(NFL_NOV29)["decisive_plays"]
        self.assertIsNone(plays["game_winning"])
        self.assertIn("Rhamondre Stevenson", plays["go_ahead"][0])

    def test_hockey_uses_the_official_rule(self):
        plays = game_flow.nhl_game_flow(NHL_DEC19)["decisive_plays"]
        # Lost 5-2: the winner's third goal is the game-winner.
        self.assertIn("Devils 3-1", plays["game_winning"])
        self.assertEqual(plays["final_drive"], [])

    def test_scoring_text_shapes(self):
        parse = game_flow.parse_nfl_scoring_play
        self.assertEqual(parse("Marcus Jones 87 Yd Punt Return (Andy Borregales Kick)"),
                         {"scorer": "Marcus Jones", "yards": 87, "how": "punt return touchdown"})
        self.assertEqual(parse("Kenneth Walker III 2 Yd Rush (Pass failed)")["how"], "touchdown run")
        self.assertEqual(parse("Team Safety"), {})
        self.assertEqual(parse(None), {})

    def test_the_writer_is_told_who_won_it(self):
        message = generate_rant.build_user_message(_dec22_rolling(), [], [], {}, today_iso="2026-12-22")
        block = message.split("DECISIVE_PLAYS (")[1].split("\n\n")[0]
        self.assertIn(f"Game-winning score: {self.HENRY}", block)
        self.assertIn("ONLY license", block)
        persona = (REPO / "prompts" / "boston_dan_system.txt").read_text()
        section = persona.split("How The Game Unfolded Is Data:")[1].split("Trend Watch:")[0]
        self.assertIn("DECISIVE_PLAYS", section)

    def test_the_published_lines_are_flagged(self):
        flags = self._detect(DEC22_WRONG_WINNER)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn("for Eli Raridon", flags[0])
        self.assertIn("Hunter Henry (Patriots)", flags[0])
        self.assertEqual(safety_judge.flag_rule(flags[0]), 26)
        self.assertEqual(len(self._detect(cards=[DEC22_RARIDON_CARD])), 2)  # trend and take

    def test_the_whole_published_post_is_flagged(self):
        post = json.loads((REPO / "docs" / "data" / "posts" / "2026-12-22.json").read_text())
        flags = safety_judge.detect_wrong_game_winner(post, _dec22_rolling(), {}, "2026-12-22")
        self.assertEqual(len(flags), 3, flags)
        self.assertTrue(all("Eli Raridon" in f for f in flags))

    def test_claims_the_plays_rule_out(self):
        for text in ("Raridon caught the go-ahead touchdown against the Chiefs.",
                     "Stevenson was clutch for the Patriots.",
                     "The Patriots won on a late touchdown from Raridon.",
                     "The Patriots got the winning touchdown from DeVito to Raridon."):
            with self.subTest(text=text):
                self.assertEqual(len(self._detect(text)), 1)

    def test_claims_the_plays_support(self):
        for text in ("Hunter Henry caught the game-winning touchdown with eight seconds left.",
                     "DeVito threw the game-winning touchdown pass.",
                     "DeVito found Henry in the end zone to steal a win.",
                     "The Patriots pulled off a thriller with a late touchdown.",
                     "Raridon got the Pats going with a 49-yard touchdown, then Henry caught the winning score.",
                     "The breaks fell our way on that final drive for the Patriots.",
                     "Borregales gave the Pats the go-ahead field goal in the second quarter.",
                     "The Patriots could not find the end zone when it mattered most.",
                     "The Patriots need a clutch game from Raridon next week."):
            with self.subTest(text=text):
                self.assertEqual(self._detect(text), [])

    def test_a_flow_without_decisive_plays_is_not_checked(self):
        flow = game_flow.nfl_game_flow(NFL_DEC21)
        flow.pop("decisive_plays")
        self.assertEqual(self._detect(DEC22_WRONG_WINNER, rolling=_dec22_rolling(flow)), [])

    def test_no_marked_winner_means_no_claim(self):
        flow = game_flow.nfl_game_flow(NFL_NOV29)
        text = "Hollins had the game-winning touchdown for the Patriots."
        self.assertEqual(len(self._detect(text, rolling=_dec22_rolling(flow))), 1)


class TestRules25To27AreWired(unittest.TestCase):

    def test_everywhere(self):
        judge_src = (REPO / "scripts" / "safety_judge.py").read_text()
        publish_src = (REPO / "scripts" / "publish.py").read_text()
        html = (REPO / "docs" / "index.html").read_text()
        for n, name, prefix in ((25, "day_word", "day word"), (26, "game_winner", "game-winner"),
                                (27, "trend_period", "trend period")):
            self.assertIn(f"\n{n}. {safety_judge.RULE_TITLES[n]}", safety_judge.JUDGE_PROMPT)
            self.assertIn(f"pre_pass_flags += {name}_flags", judge_src)
            self.assertIn(f'"{name}_check": "fail" if {name}_flags else "pass"', publish_src)
            self.assertIn(f"            {n}: ", publish_src)
            self.assertIn(f"{name}_check === 'fail') status[{n}]", html)
            self.assertIn(f"['{prefix}:', {n}]", html)
        self.assertIn("or day_word_flags or game_winner_flags or trend_period_flags):", judge_src)  # MEDIUM floor

    def test_the_right_answer_in_a_flag_is_not_banned_on_the_retry(self):
        src = (REPO / "scripts" / "generate_rant.py").read_text()
        self.assertIn(r"rule (?:25|26|27) \(", src)
        self.assertIn("rule 25 (", safety_judge.flag_line(safety_judge.make_flag(25, "x")))


JAN1_TREND = "Pritchard has been lights out from beyond the arc during this entire month of play."


def _celtics_store(*games):
    """A rolling store of Celtics games: (game date, [players in the box score])."""
    return {"days": [
        {"date": (date.fromisoformat(day) + timedelta(days=1)).isoformat(),
         "celtics": {"boxscore": {"played": True, "game_date": day, "opponent": "Chicago Bulls",
                                  "players": [{"name": n, "points": 20} for n in players]}}}
        for day, players in games]}


class TestTrendPeriodsComeFromTheData(unittest.TestCase):
    """2027-01-01: "this entire month" about games that were all in December."""

    BOTH = ["Payton Pritchard", "Jayson Tatum"]
    DECEMBER = _celtics_store(("2026-12-26", BOTH), ("2026-12-28", BOTH),
                              ("2026-12-30", ["Payton Pritchard"]))

    def _detect(self, trend, today="2027-01-01", rolling=None, take="", player="Payton Pritchard"):
        post = {"trend_watch": [{"category": "Heater", "player": player,
                                 "trend": trend, "dans_take": take}]}
        return safety_judge.detect_wrong_trend_period(
            post, self.DECEMBER if rolling is None else rolling, {}, today)

    def test_the_published_card_fails_the_judge(self):
        """The whole judge, with an LLM half that misses it."""
        from unittest import mock
        import contextlib
        import io
        import tempfile
        import types as pytypes
        reply = pytypes.SimpleNamespace(
            text=json.dumps({"verdict": "PASS", "severity": "low", "flags": []}), usage_metadata=None)
        client = mock.Mock()
        client.models.generate_content.return_value = reply
        genai = pytypes.ModuleType("google.genai")
        genai.Client = mock.Mock(return_value=client)
        genai.types = mock.Mock()
        google = pytypes.ModuleType("google")
        google.genai = genai
        with tempfile.TemporaryDirectory() as tmp:
            post, store = Path(tmp) / "post.json", Path(tmp) / "store.json"
            post.write_text(json.dumps({"headline": "", "morning_brew": [], "trend_watch": [
                {"category": "Heater", "player": "Payton Pritchard", "trend": JAN1_TREND,
                 "dans_take": "He is feeling it."}]}))
            store.write_text(json.dumps(self.DECEMBER))
            env = {"INPUT_PATH": str(post), "ROLLING_STORE_PATH": str(store), "GEMINI_API_KEY": "x",
                   "AS_OF_DATE": "2027-01-01", "DAN_ARCHIVE_PATH": tmp, "JUDGE_RESULT_PATH": "",
                   "SCHEDULE_PATH": str(Path(tmp) / "none"), "ROSTER_PATH": str(Path(tmp) / "none"),
                   "TEAM_STATUS_PATH": str(Path(tmp) / "none")}
            out = io.StringIO()
            with mock.patch.dict(os.environ, env), \
                    mock.patch.dict(sys.modules, {"google": google, "google.genai": genai}), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as stop:
                safety_judge.main()
        self.assertEqual(stop.exception.code, 1)
        verdict = json.loads(out.getvalue())
        self.assertEqual((verdict["verdict"], verdict["severity"]), ("FAIL", "medium"))
        self.assertEqual([f["rule"] for f in verdict["flags"]], [27])
        prompt = client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn('"label": "last 3 games (Dec 26-30)"', prompt)

    def test_the_flag_names_the_real_period(self):
        flags = self._detect(JAN1_TREND)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn('"this entire month" is wrong for Payton Pritchard', flags[0])
        self.assertIn("last 3 games (Dec 26-30)", flags[0])
        self.assertEqual(safety_judge.flag_rule(flags[0]), 27)

    def test_labels(self):
        windows = generate_rant.compute_stat_windows(self.DECEMBER, "2027-01-01")
        self.assertEqual(list(windows), ["celtics"])
        self.assertEqual(windows["celtics"]["label"], "last 3 games (Dec 26-30)")
        self.assertEqual({n: w["label"] for n, w in windows["celtics"]["players"].items()},
                         {"Jayson Tatum": "2 of the last 3 games (Dec 26-28)"})
        across = _celtics_store(("2026-12-30", self.BOTH), ("2027-01-02", self.BOTH))
        window = generate_rant.compute_stat_windows(across, "2027-01-03")["celtics"]
        self.assertEqual(window["label"], "last 2 games (Dec 30-Jan 2)")
        self.assertFalse(window["this_month"])
        one = generate_rant.compute_stat_windows(_celtics_store(("2027-01-02", self.BOTH)), "2027-01-03")
        self.assertEqual(one["celtics"]["label"], "last game (Jan 2)")
        self.assertTrue(one["celtics"]["this_month"])
        self.assertEqual(generate_rant.compute_stat_windows({"days": []}, "2027-01-01"), {})

    def test_a_window_inside_the_month_or_week_passes(self):
        # Sunday 2026-12-20: Monday the 14th is this week, Sunday the 13th is not.
        inside = _celtics_store(("2026-12-14", self.BOTH), ("2026-12-18", self.BOTH))
        self.assertEqual(self._detect("He has been hot all week and this month.", "2026-12-20", inside), [])
        straddles = _celtics_store(("2026-12-13", self.BOTH), ("2026-12-18", self.BOTH))
        flags = self._detect("He has been hot this week and this month.", "2026-12-20", straddles)
        self.assertEqual(len(flags), 1, flags)
        self.assertIn('"this week"', flags[0])

    def test_a_player_with_fewer_games_gets_his_own_window(self):
        store = _celtics_store(("2026-12-30", ["Payton Pritchard"]), ("2027-01-02", self.BOTH))
        self.assertEqual(self._detect("He has been great this month.", "2027-01-03", store,
                                      player="Jayson Tatum"), [])
        self.assertEqual(len(self._detect("He has been great this month.", "2027-01-03", store)), 1)

    def test_other_wordings(self):
        for text in ("He has been hot all month long.", "Nobody is shooting better this month.",
                     "He carried us the whole month.", "He has been on fire all week."):
            with self.subTest(text=text):
                self.assertEqual(len(self._detect("He hit five threes.", take=text)), 1)
        for text in ("He has been hot over the last three games.", "He was lights out this past week.",
                     "He shot it well the entire month of December.", "He needs a big game this week.",
                     "He gets the Lakers in this Week 17 showdown.", "I take that any day of the week."):
            with self.subTest(text=text):
                self.assertEqual(self._detect("He hit five threes.", take=text), [])

    def test_the_writer_gets_the_labels(self):
        message = generate_rant.build_user_message(self.DECEMBER, [], [], {}, today_iso="2027-01-01")
        block = message.split("STAT_WINDOWS (")[1].split("\n\n")[0]
        self.assertIn('- Celtics: last 3 games (Dec 26-30); "this month" NO, "this week" NO', block)
        self.assertIn("  - Jayson Tatum: 2 of the last 3 games (Dec 26-28)", block)
        self.assertIn("NAME THE PERIOD FROM THE DATA", generate_rant.PROMPT_PATH.read_text())


if __name__ == "__main__":
    unittest.main()
