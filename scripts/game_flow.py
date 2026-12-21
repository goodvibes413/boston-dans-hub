#!/usr/bin/env python3
"""game_flow.py — how a game unfolded, worked out in Python so Dan never has to.

The boxscores used to carry only per-period goal or point COUNTS
(`period_scores` for the Bruins, `quarter_scores` for the Patriots): "2nd: Bruins
1, opponent 2" means two Colorado goals in the second period, not a 2-1 score.
Turning that into "were we ever tied in the third?" is a running sum the model
has to do in its head, and on 2026-12-02 it did not. Dan wrote that the Bruins
"clawed our way back to a tie" before Colorado pulled away in the third. The
real game was 1-1 after one, 3-2 Colorado after two, never tied in the third,
and 6-3 only because of two late empty-netters.

So every fact a recap leans on (score after each period, who ever led, when it
was tied, the biggest deficit, how many empty-net goals, the order of the
scoring and the longest run of unanswered goals or points) is computed here
from the scoring events themselves and written onto the boxscore as `game_flow`,
with a plain-English `summary` Dan can copy. That is the project's derivation
rule: if a fact needs a second step to be useful, take the step in Python.

2026-12-20: the brew said the Devils took control "with three unanswered goals"
after the Bruins led 1-0. The real sequence was BOS 1-0, then four straight New
Jersey goals (4-1), a Bruins goal (4-2) and an empty-netter (5-2). Period
totals cannot tell three from four, so the sequence and its runs are now facts
here too (`scoring_sequence`, `scoring_runs`, `longest_unanswered_run`).

Sources, both exact (they list every score in order):
    NHL  — the scoreboard's `goals` list (fetch_nhl.py), each carrying period,
           team, empty-net modifier and the running homeScore/awayScore.
    NFL  — the ESPN summary's `scoringPlays` (fetch_nfl.py), each carrying
           period and the running homeScore/awayScore.
The NBA fetcher stores no period or play data at all, so the Celtics have no
game_flow and no flow claim of theirs can be checked; the persona tells Dan to
stay qualitative there.

Stdlib only, per the project's dependency rule.
"""

NHL_PERIOD_LABELS = {1: "1st", 2: "2nd", 3: "3rd", 4: "OT", 5: "SO"}
NFL_PERIOD_LABELS = {1: "Q1", 2: "Q2", 3: "Q3", 4: "Q4"}


def _ordinal_period(label: str, sport: str) -> str:
    """'the 2nd period', 'the 4th quarter', 'overtime' for summary prose."""
    if label in ("OT", "SO") or label.startswith("OT"):
        return "overtime" if label != "SO" else "the shootout"
    if sport == "NFL":
        return f"the {label[1:]}{_suffix(int(label[1:]))} quarter" if label[1:].isdigit() else label
    return f"the {label} period"


def _join(items: list) -> str:
    """'a', 'a and b', 'a, b and c'."""
    items = [i for i in items if i]
    if len(items) <= 1:
        return items[0] if items else ""
    return ", ".join(items[:-1]) + " and " + items[-1]


def _suffix(n: int) -> str:
    return {1: "st", 2: "nd", 3: "rd"}.get(n if n < 20 else n % 10, "th")


def build_game_flow(events: list, *, team_key: str, team_name: str, opponent_name: str,
                    periods_played: int, period_labels: dict, sport: str,
                    final_boston: int | None = None, final_opponent: int | None = None,
                    decided_in: str = "regulation", track_empty_net: bool = False) -> dict | None:
    """
    The game_flow block for one game.

    events: chronological scoring events, each {"period": int, "boston": int,
    "opponent": int, "empty_net": bool}, where boston/opponent are the RUNNING
    score after the event. Optional per event: "time" (NHL: elapsed in the
    period; NFL: clock left), "strength" (NHL "pp" / "sh" / "ev") and "kind"
    (NFL scoring type, "Touchdown"). Returns None when there is nothing to work
    from, so a caller can simply leave the key off.
    """
    events = [e for e in events if isinstance(e, dict) and isinstance(e.get("period"), int)]
    if not events and not (final_boston == 0 and final_opponent == 0):
        return None
    periods_played = max([periods_played or 0] + [e["period"] for e in events])

    boston, opp = 0, 0
    ever_led = ever_trailed = ever_tied = False
    largest_lead = largest_deficit = 0
    lead_changes = 0
    last_leader = None           # "boston" | "opponent"
    tied_periods: set = set()
    last_tied_score = None
    empty_net = {"boston": 0, "opponent": 0}
    end_of_period: dict = {}
    first_scorer = None
    sequence: list = []          # (scorer, event, before_b, before_o)

    def note_state(period: int):
        nonlocal ever_led, ever_trailed, ever_tied, largest_lead, largest_deficit
        nonlocal lead_changes, last_leader, last_tied_score
        if boston > opp:
            ever_led = True
            largest_lead = max(largest_lead, boston - opp)
            if last_leader == "opponent":
                lead_changes += 1
            last_leader = "boston"
        elif opp > boston:
            ever_trailed = True
            largest_deficit = max(largest_deficit, opp - boston)
            if last_leader == "boston":
                lead_changes += 1
            last_leader = "opponent"
        elif boston + opp > 0:
            ever_tied = True
            tied_periods.add(period)
            last_tied_score = boston

    final_period = periods_played
    if decided_in == "shootout":
        final_period = max(periods_played - 1, 1)   # the shootout is not a period of play

    idx = 0
    for period in range(1, final_period + 1):
        # Level going INTO a period (after a score) means tied during it.
        if boston == opp and boston + opp > 0:
            tied_periods.add(period)
        while idx < len(events) and events[idx]["period"] == period:
            e = events[idx]
            scorer = "boston" if e["boston"] > boston else "opponent"
            if first_scorer is None:
                first_scorer = scorer
            if e.get("empty_net"):
                empty_net[scorer] += 1
            sequence.append((scorer, e, boston, opp))
            boston, opp = e["boston"], e["opponent"]
            note_state(period)
            idx += 1
        end_of_period[period] = (boston, opp)
    # Anything left (a period number past periods_played) still counts.
    for e in events[idx:]:
        scorer = "boston" if e["boston"] > boston else "opponent"
        sequence.append((scorer, e, boston, opp))
        boston, opp = e["boston"], e["opponent"]
        note_state(e["period"])

    if final_boston is None:
        final_boston = boston
    if final_opponent is None:
        final_opponent = opp

    score_after = []
    for period in range(1, final_period + 1):
        b, o = end_of_period.get(period, (boston, opp))
        score_after.append({"period": period,
                            "label": period_labels.get(period, f"P{period}"),
                            team_key: b, "opponent": o})

    flow = {
        "score_after_period": score_after,
        "final": {team_key: final_boston, "opponent": final_opponent},
        "decided_in": decided_in,
        "first_score_by":
            (team_name if first_scorer == "boston" else opponent_name) if first_scorer else None,
        "boston_ever_led": ever_led,
        "boston_ever_trailed": ever_trailed,
        "ever_tied_after_first_score": ever_tied,
        "periods_tied": [period_labels.get(p, f"P{p}") for p in sorted(tied_periods)],
        "tied_in_final_period": final_period in tied_periods,
        "lead_changes": lead_changes,
        "largest_boston_lead": largest_lead,
        "largest_deficit": largest_deficit,
    }
    names = {"boston": team_name, "opponent": opponent_name}
    flow["scoring_sequence"] = _scoring_sequence(sequence, team_key, names, period_labels, sport)
    flow.update(_scoring_runs(sequence, team_key, names, sport))
    longest_rows = flow.pop("_longest_rows")
    if track_empty_net:
        flow["empty_net_goals"] = {team_key: empty_net["boston"], "opponent": empty_net["opponent"]}
        flow["score_without_empty_net_goals"] = {
            team_key: final_boston - empty_net["boston"],
            "opponent": final_opponent - empty_net["opponent"],
        }
    flow["summary"] = _summary(flow, team_key, team_name, opponent_name, sport,
                               final_period, period_labels, last_tied_score, longest_rows)
    return flow


def _state(b: int, o: int, names: dict) -> str:
    """'Bruins 1-0', 'Devils 4-1', 'tied 1-1', '0-0': the score as a fan says it."""
    if b == o:
        return f"tied {b}-{o}" if b else "0-0"
    lead = names["boston"] if b > o else names["opponent"]
    return f"{lead} {max(b, o)}-{min(b, o)}"


def _clock(value) -> str:
    """'04:24' → '4:24'. Empty when absent."""
    text = str(value or "").strip()
    return text[1:] if len(text) == 5 and text.startswith("0") else text


def _scoring_sequence(sequence: list, team_key: str, names: dict, labels: dict,
                      sport: str) -> list:
    """Every score in order: who, when, how, and the score after it."""
    out = []
    for scorer, e, b0, o0 in sequence:
        b, o = e["boston"], e["opponent"]
        row = {"period": labels.get(e["period"], f"P{e['period']}")}
        time = _clock(e.get("time"))
        if time:
            row["time_in_period" if sport == "NHL" else "clock_remaining"] = time
        row["team"] = names[scorer]
        if sport == "NHL":
            row["power_play"] = e.get("strength") == "pp"
            if e.get("strength") == "sh":
                row["shorthanded"] = True
            row["empty_net"] = bool(e.get("empty_net"))
        else:
            row["points"] = (b - b0) + (o - o0)
            if e.get("kind"):
                row["play"] = e["kind"]
        row[team_key] = b
        row["opponent"] = o
        row["score"] = _state(b, o, names)
        out.append(row)
    return out


def _scoring_runs(sequence: list, team_key: str, names: dict, sport: str) -> dict:
    """
    Unanswered runs: each stretch of consecutive scores by one side. Hockey
    counts goals ("four unanswered goals"), football counts points ("21
    unanswered points"), so `unit` says which number `longest_unanswered_run`
    holds. Each side's longest is 0 when it never scored.
    """
    unit = "goals" if sport == "NHL" else "points"
    runs: list = []
    for scorer, e, b0, o0 in sequence:
        pts = (e["boston"] - b0) + (e["opponent"] - o0)
        if runs and runs[-1]["_side"] == scorer:
            run = runs[-1]
            run["scores"] += 1
            run["points"] += pts
            run["_to"] = (e["boston"], e["opponent"])
            run["_periods"].append(e["period"])
        else:
            runs.append({"_side": scorer, "scores": 1, "points": pts,
                         "_from": (b0, o0), "_to": (e["boston"], e["opponent"]),
                         "_periods": [e["period"]]})
    out_runs = []
    longest = {"boston": None, "opponent": None}
    for run in runs:
        size = run["scores"] if unit == "goals" else run["points"]
        row = {"team": names[run["_side"]], unit: size}
        if unit == "points":
            row["scores"] = run["scores"]
        row["from"] = _state(*run["_from"], names)
        row["to"] = _state(*run["_to"], names)
        out_runs.append(row)
        best = longest[run["_side"]]
        if best is None or size > best[0]:
            longest[run["_side"]] = (size, row)
    return {
        "scoring_runs": out_runs,
        "longest_unanswered_run": {
            team_key: longest["boston"][0] if longest["boston"] else 0,
            "opponent": longest["opponent"][0] if longest["opponent"] else 0,
            "unit": unit,
        },
        "_longest_rows": {side: (v[1] if v else None) for side, v in longest.items()},
    }


def _summary(flow: dict, team_key: str, team: str, opponent: str, sport: str,
             final_period: int, labels: dict, last_tied_score,
             longest_rows: dict | None = None) -> str:
    """Plain sentences, each one a fact Dan may restate. Nothing interpretive."""
    unit = "goal" if sport == "NHL" else "point"
    parts = []
    marks = []
    for row in flow["score_after_period"]:
        b, o = row[team_key], row["opponent"]
        if b == o:
            marks.append(f"{row['label']} {b}-{o}")
        else:
            lead = team if b > o else opponent
            marks.append(f"{row['label']} {lead} {max(b, o)}-{min(b, o)}")
    if marks:
        parts.append("Score after each period: " + "; ".join(marks) + ".")
    fb, fo = flow["final"][team_key], flow["final"]["opponent"]
    if flow["decided_in"] != "regulation":
        parts.append(f"Decided in {flow['decided_in']}.")
    parts.append(f"The {team} {'led at some point' if flow['boston_ever_led'] else 'never led'}.")
    parts.append(f"The {team} {'trailed at some point' if flow['boston_ever_trailed'] else 'never trailed'}.")
    if not flow["ever_tied_after_first_score"]:
        parts.append("The game was never tied after the first score.")
    else:
        final_label = labels.get(final_period, f"P{final_period}")
        where = _join([_ordinal_period(lbl, sport) for lbl in flow["periods_tied"]])
        last = f" (last at {last_tied_score}-{last_tied_score})" if last_tied_score is not None else ""
        if flow["tied_in_final_period"]:
            parts.append(f"It was tied at some point in {where}{last}.")
        else:
            parts.append(f"It was tied at some point in {where}{last}, and was NOT tied at "
                         f"any point in {_ordinal_period(final_label, sport)}.")
    if flow["lead_changes"]:
        parts.append(f"Lead changes: {flow['lead_changes']}.")
    if flow["largest_deficit"]:
        parts.append(f"Largest {team} deficit: {flow['largest_deficit']} {unit}"
                     f"{'s' if flow['largest_deficit'] != 1 else ''}.")
    if flow["largest_boston_lead"]:
        parts.append(f"Largest {team} lead: {flow['largest_boston_lead']} {unit}"
                     f"{'s' if flow['largest_boston_lead'] != 1 else ''}.")
    seq = flow.get("scoring_sequence") or []
    if seq:
        bits = []
        for row in seq:
            when = " ".join(x for x in (row["period"], row.get("time_in_period"),
                                         f"{row['clock_remaining']} left"
                                         if row.get("clock_remaining") else "") if x)
            how = [x for x, on in (("power play", row.get("power_play")),
                                   ("shorthanded", row.get("shorthanded")),
                                   ("empty net", row.get("empty_net"))) if on]
            what = (row.get("play") or f"{row['points']} points").lower() if sport != "NHL" else "goal"
            bits.append(f"{row['team']} {what} ({when}{', ' + ', '.join(how) if how else ''}), "
                        f"{row['score']}")
        parts.append("Scoring order: " + "; ".join(bits) + ".")
        runs = flow["longest_unanswered_run"]
        rows = longest_rows or {}
        noun = "goals" if sport == "NHL" else "points"
        for side, name in (("opponent", opponent), ("boston", team)):
            n = runs[team_key if side == "boston" else "opponent"]
            row = rows.get(side)
            if n and row:
                parts.append(f"Longest run of unanswered {noun} by the {name}: {n} "
                             f"(from {row['from']} to {row['to']}).")
            else:
                parts.append(f"Longest run of unanswered {noun} by the {name}: 0.")
    en = flow.get("empty_net_goals")
    if en and (en[team_key] or en["opponent"]):
        wo = flow["score_without_empty_net_goals"]
        bits = []
        if en["opponent"]:
            bits.append(f"the {opponent} scored {en['opponent']} empty-net goal"
                        f"{'s' if en['opponent'] != 1 else ''}")
        if en[team_key]:
            bits.append(f"the {team} scored {en[team_key]} empty-net goal"
                        f"{'s' if en[team_key] != 1 else ''}")
        margin = abs(wo[team_key] - wo["opponent"])
        parts.append(f"Late, {' and '.join(bits)}; without them the score was "
                     f"{max(wo[team_key], wo['opponent'])}-{min(wo[team_key], wo['opponent'])}, "
                     f"a {margin}-goal game." if margin else
                     f"Late, {' and '.join(bits)}; without them the game was level.")
    return " ".join(parts)


def _clock_seconds(value: str) -> int:
    """'09:51' → 591. Unparseable → 0, which keeps the API's own order."""
    try:
        m, s = str(value).split(":")
        return int(m) * 60 + int(s)
    except (ValueError, AttributeError):
        return 0


def nhl_game_flow(game: dict, boston_abbrev: str = "BOS") -> dict | None:
    """game_flow from one game object of api-web.nhle.com/v1/score/<date>."""
    if not isinstance(game, dict):
        return None
    home, away = game.get("homeTeam", {}) or {}, game.get("awayTeam", {}) or {}
    boston_home = home.get("abbrev") == boston_abbrev
    boston_side, opp_side = (home, away) if boston_home else (away, home)
    opponent = ((opp_side.get("commonName") or {}).get("default")
                or (opp_side.get("name") or {}).get("default") or opp_side.get("abbrev") or "opponent")

    goals = [g for g in game.get("goals", []) or [] if isinstance(g, dict)]
    goals = sorted(goals, key=lambda g: (int(g.get("period", 0) or 0),
                                         _clock_seconds(g.get("timeInPeriod", ""))))
    events, b, o = [], 0, 0
    for g in goals:
        period = int(g.get("period", 0) or 0)
        if period >= 5:
            continue  # shootout attempts are not goals in the running score
        if "homeScore" in g and "awayScore" in g:
            hs, as_ = int(g["homeScore"]), int(g["awayScore"])
            b, o = (hs, as_) if boston_home else (as_, hs)
        elif g.get("teamAbbrev") == boston_abbrev:
            b += 1
        else:
            o += 1
        events.append({"period": period, "boston": b, "opponent": o,
                       "empty_net": g.get("goalModifier") == "empty-net",
                       "time": g.get("timeInPeriod", ""),
                       "strength": str(g.get("strength") or "").lower()})

    desc = game.get("periodDescriptor", {}) or {}
    period_type = desc.get("periodType", "REG")
    decided_in = {"OT": "overtime", "SO": "shootout"}.get(period_type, "regulation")
    return build_game_flow(
        events, team_key="bruins", team_name="Bruins", opponent_name=opponent,
        periods_played=int(desc.get("number", 3) or 3), period_labels=NHL_PERIOD_LABELS,
        sport="NHL", final_boston=boston_side.get("score"), final_opponent=opp_side.get("score"),
        decided_in=decided_in, track_empty_net=True,
    )


def nfl_game_flow(summary: dict, boston_abbrev: str = "NE",
                  periods_played: int | None = None) -> dict | None:
    """game_flow from an ESPN NFL summary's header + scoringPlays."""
    if not isinstance(summary, dict):
        return None
    try:
        competitors = summary["header"]["competitions"][0]["competitors"]
    except (KeyError, IndexError, TypeError):
        return None
    boston_home = None
    opponent = "opponent"
    final_b = final_o = None
    for c in competitors:
        team = c.get("team", {}) or {}
        is_boston = team.get("abbreviation") == boston_abbrev
        try:
            score = int(c.get("score")) if c.get("score") not in (None, "") else None
        except (TypeError, ValueError):
            score = None
        if is_boston:
            boston_home = c.get("homeAway") == "home"
            final_b = score
        else:
            opponent = (team.get("displayName") or team.get("abbreviation") or "opponent").split()[-1]
            final_o = score
        if periods_played is None and isinstance(c.get("linescores"), list):
            periods_played = max(periods_played or 0, len(c["linescores"]))
    if boston_home is None:
        return None

    plays = [p for p in summary.get("scoringPlays", []) or [] if isinstance(p, dict)]
    events = []
    for p in plays:
        try:
            period = int((p.get("period") or {}).get("number"))
            hs, as_ = int(p["homeScore"]), int(p["awayScore"])
        except (KeyError, TypeError, ValueError):
            return None  # a gap in the running score means no flow, not a guess
        b, o = (hs, as_) if boston_home else (as_, hs)
        kind = ((p.get("scoringType") or {}).get("displayName")
                or (p.get("type") or {}).get("text") or "")
        events.append({"period": period, "boston": b, "opponent": o, "empty_net": False,
                       "time": (p.get("clock") or {}).get("displayValue", ""), "kind": kind})
    labels = dict(NFL_PERIOD_LABELS)
    for n in range(5, (periods_played or 4) + 1):
        labels[n] = "OT" if n == 5 else f"OT{n - 4}"
    return build_game_flow(
        events, team_key="patriots", team_name="Patriots", opponent_name=opponent,
        periods_played=periods_played or 4, period_labels=labels, sport="NFL",
        final_boston=final_b, final_opponent=final_o,
        decided_in="overtime" if (periods_played or 4) > 4 else "regulation",
    )
