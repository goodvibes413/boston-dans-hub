#!/usr/bin/env python3
"""
goalie_stats.py — Bruins goalie lines as explicit fields, and the arithmetic
that has to hold before any of them reaches the writer.

2026-12-11: the brew said Michael DiPietro "turned away 34 shots" in the 5-1 win
at Tampa Bay, and the Heater card said he "stopped 34 of 35 shots". ESPN's
recap, and the News headline in the same post, said 33 saves. The goalie line
the writer got was {saves, shots_against, save_pct}: two counts that differ by
one, with no goals against and nothing saying which count was the saves. "X of
Y" was left to the writer to put together.

Every line now carries four explicit fields from the NHL box score: saves,
shots_against, goals_against and save_pct. It also carries `write_as`, the one
phrasing the writer may copy ("33 saves on 34 shots"). Two checks run before a
line is written:

  - per goalie: saves + goals_against == shots_against
  - per game:   the goalies' goals_against, plus the opponent's empty-net goals,
                plus one for an opponent shootout win, == the opponent's final
                score. Empty-net goals are charged to no goalie: on 2026-12-01
                Swayman was charged with 4 and the Avalanche scored 6, two of
                them into an empty net.

A line that fails keeps its name and decision and loses its numbers, so there
is nothing wrong left to quote. A failed game check withholds every line in
that game, because the numbers alone can't show which line is wrong.

fetch_nhl.py builds the lines (goalie_line + check_game_goalies). generate_rant.py
and safety_judge.py re-run the same checks on what the rolling store holds
(checked_game_goalies), which also covers lines stored before these fields
existed.
"""

# "awarded-empty-net" is a goal awarded when a pulled goalie's team fouls a
# player on a breakaway. It is charged to no goalie either. On 2026-12-10
# Khusnutdinov's third-period goal was one: Vasilevskiy was charged with 4 of
# the Bruins' 5.
EMPTY_NET_MODIFIERS = frozenset({"empty-net", "awarded-empty-net"})

# The fields a goalie line carries when its numbers passed the checks.
NUMBER_FIELDS = ("saves", "shots_against", "goals_against", "save_pct", "write_as")

# How far a box score's save percentage may sit from saves / shots_against.
# The API sends six decimals (0.970588); the store keeps three.
SAVE_PCT_TOLERANCE = 0.001


def is_empty_net(goal_modifier) -> bool:
    """Is an NHL goalModifier an empty-net goal (charged to no goalie)?"""
    return str(goal_modifier or "").strip().lower() in EMPTY_NET_MODIFIERS


def _count(value):
    """A non-negative whole number, or None. True/False are not counts."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != int(number) or number < 0:
        return None
    return int(number)


def _pct(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def write_as(saves: int, shots_against: int) -> str:
    """The phrasing the writer copies: "33 saves on 34 shots"."""
    return (f"{saves} save{'' if saves == 1 else 's'} on "
            f"{shots_against} shot{'' if shots_against == 1 else 's'}")


def goalie_line(raw: dict, name: str) -> dict:
    """
    One goalie from an NHL gamecenter boxscore (playerByGameStats.<side>.goalies[])
    as explicit fields. Every number is copied from the box score; none is worked
    out from another, so the checks below compare independent counts.
    """
    raw = raw if isinstance(raw, dict) else {}
    pct = _pct(raw.get("savePctg"))
    return {
        "name":          name,
        "decision":      raw.get("decision", ""),       # "W", "L", "OTL", ""
        "starter":       bool(raw.get("starter")),
        "toi":           raw.get("toi", ""),
        "saves":         _count(raw.get("saves")),
        "shots_against": _count(raw.get("shotsAgainst")),
        "goals_against": _count(raw.get("goalsAgainst")),
        "save_pct":      round(pct, 3) if pct is not None else None,
        "_save_pct_raw": pct,
    }


def stored_goalie_line(stored: dict) -> dict:
    """
    A goalie line as the rolling store holds it, in the shape goalie_line()
    returns. Lines stored before 2026-12-11 have no goals_against: for those it
    is shots_against - saves, which the per-goalie check cannot test, so only
    the per-game check against the final score can catch a bad one.
    """
    stored = stored if isinstance(stored, dict) else {}
    if "stats_withheld" in stored:
        return dict(stored)
    saves = _count(stored.get("saves"))
    shots = _count(stored.get("shots_against"))
    ga = _count(stored.get("goals_against"))
    if "goals_against" not in stored and saves is not None and shots is not None:
        ga = shots - saves if shots >= saves else None
    pct = _pct(stored.get("save_pct"))
    line = {k: stored[k] for k in ("name", "decision", "starter", "toi") if k in stored}
    line.update({"saves": saves, "shots_against": shots, "goals_against": ga,
                 "save_pct": pct, "_save_pct_raw": pct})
    return line


def line_problems(line: dict) -> list[str]:
    """Why a goalie line's numbers can't be quoted. Empty when they can."""
    name = line.get("name") or "a goalie"
    saves, shots, ga = line.get("saves"), line.get("shots_against"), line.get("goals_against")
    missing = [f for f, v in (("saves", saves), ("shots_against", shots),
                              ("goals_against", ga)) if v is None]
    if missing:
        return [f"{name}: the box score has no usable {', '.join(missing)}"]
    if saves + ga != shots:
        return [f"{name}: {saves} saves + {ga} goals against = {saves + ga}, "
                f"not the {shots} shots against the box score lists"]
    pct = line.get("_save_pct_raw", line.get("save_pct"))
    if shots and pct is not None and abs(pct - saves / shots) > SAVE_PCT_TOLERANCE:
        return [f"{name}: save percentage {pct:.3f} is not {saves}/{shots} "
                f"({saves / shots:.3f})"]
    return []


def withheld(line: dict, reason: str) -> dict:
    """The line with its numbers removed and the reason in their place."""
    out = {k: line[k] for k in ("name", "decision", "starter", "toi") if k in line}
    out["stats_withheld"] = reason
    return out


def _finished(line: dict) -> dict:
    """A line that passed: the box score's save percentage (or saves / shots
    when it sent none, None for a goalie who faced no shots) and write_as."""
    out = {k: v for k, v in line.items() if not k.startswith("_")}
    saves, shots = out["saves"], out["shots_against"]
    if not shots:
        out["save_pct"] = None
    elif out.get("save_pct") is None:
        out["save_pct"] = round(saves / shots, 3)
    else:
        out["save_pct"] = round(float(out["save_pct"]), 3)
    out["write_as"] = write_as(saves, shots)
    return out


def check_game_goalies(lines: list, opponent_score, empty_net_against: int = 0,
                       opponent_won_shootout: bool = False) -> tuple[list[dict], list[str]]:
    """
    Run both checks over one game's Boston goalie lines.

    Returns (lines, problems). A line that passed carries saves, shots_against,
    goals_against, save_pct and write_as. A line that failed, or every line when
    the game total does not reach the opponent's score, carries stats_withheld
    instead. A line that was already withheld stays withheld.
    """
    lines = [l for l in lines or [] if isinstance(l, dict)]
    problems: list[str] = []
    per_line = []
    for line in lines:
        if "stats_withheld" in line:
            per_line.append(([str(line["stats_withheld"])], line))
            continue
        per_line.append((line_problems(line), line))
        problems += per_line[-1][0]

    opp = _count(opponent_score)
    game_problem = None
    countable = [l for p, l in per_line if not p]
    if lines and opp is not None and len(countable) == len(lines):
        charged = sum(l["goals_against"] for l in countable)
        expected = opp - int(empty_net_against or 0) - (1 if opponent_won_shootout else 0)
        if charged != expected:
            extras = []
            if empty_net_against:
                extras.append(f"{empty_net_against} into an empty net")
            if opponent_won_shootout:
                extras.append("one for the shootout win")
            game_problem = (
                f"the Boston goalies were charged with {charged} goals against, but the "
                f"opponent scored {opp}" + (f" ({', '.join(extras)})" if extras else "")
                + f", which leaves {expected} for the goalies")
            problems.append(game_problem)

    out = []
    for line_probs, line in per_line:
        if "stats_withheld" in line:
            out.append({k: v for k, v in line.items() if not k.startswith("_")})
        elif line_probs:
            out.append(withheld(line, "; ".join(line_probs)))
        elif game_problem:
            out.append(withheld(line, game_problem))
        else:
            out.append(_finished(line))
    return out, problems


def opponent_empty_net_goals(goal_scorers, boston_abbrev: str = "BOS") -> int:
    """Empty-net goals against Boston in a stored game's goal_scorers."""
    return sum(1 for g in goal_scorers or []
               if isinstance(g, dict) and g.get("team") and g.get("team") != boston_abbrev
               and g.get("empty_net"))


def checked_game_goalies(game: dict) -> tuple[list[dict], list[str]]:
    """
    check_game_goalies for one stored Bruins boxscore (fetch_nhl.py's flat
    shape, as the rolling store keeps it).
    """
    if not isinstance(game, dict):
        return [], []
    lines = [stored_goalie_line(g) for g in game.get("goalies") or [] if isinstance(g, dict)]
    opp = _count(game.get("opponent_score"))
    bos = _count(game.get("bruins_score"))
    shootout = str(game.get("status") or "").upper().endswith("/SO")
    return check_game_goalies(
        lines, opp, opponent_empty_net_goals(game.get("goal_scorers")),
        opponent_won_shootout=bool(shootout and opp is not None and bos is not None and opp > bos))


def did_not_play(line: dict) -> bool:
    """A dressed backup who never got in: no time on ice, no shots, no decision."""
    toi = str(line.get("toi") or "").strip()
    return (toi in ("", "00:00", "0:00") and not line.get("shots_against")
            and not line.get("decision") and "stats_withheld" not in line)
