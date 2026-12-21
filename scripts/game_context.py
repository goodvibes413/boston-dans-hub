#!/usr/bin/env python3
"""
game_context.py — neutral sites and special games, read off ESPN events.

2026-12-10: the brew listed Friday's NBA Cup final as "San Antonio Spurs at
Boston Celtics" and the scoreboard said "vs Spurs". It was the Cup final, at a
neutral site in Indianapolis, which the Celtics reached by beating the Hawks
111-97 in Tuesday's semifinal, and the rant never mentioned it. ESPN's event
says all of that: competitions[0] carries `neutralSite`, a `venue` with an
address, and `notes` whose headline names the round. The fetchers kept only
homeAway and venue.fullName, so a final looked like any December home game.

The fetchers call espn_game_context() and store what it returns on each game;
fetch_schedule.py carries it into upcoming_schedule.json, and the site, the
scoreboard and the writer read it from there.
"""

import re

# A note only counts as an NBA Cup note when it names the Cup. "Championship"
# alone could be anything.
_CUP = re.compile(r"\b(?:nba cup|in-season tournament)\b", re.IGNORECASE)
# Knockout rounds only: group-stage games ("NBA Cup - East Group B") are
# ordinary regular-season games and get no label. Semifinal is tried before
# final; \b keeps "final" from matching inside "semifinal" anyway.
_CUP_ROUNDS = (
    (re.compile(r"\bquarter-?finals?\b", re.IGNORECASE), "NBA Cup Quarterfinal"),
    (re.compile(r"\bsemi-?finals?\b", re.IGNORECASE), "NBA Cup Semifinal"),
    (re.compile(r"\b(?:championship|finals?|title game)\b", re.IGNORECASE), "NBA Cup Final"),
)
# Labels whose game does not count toward the regular-season record. Every
# other Cup game, quarterfinals and semifinals included, is a regular-season game.
UNCOUNTED_LABELS = frozenset({"NBA Cup Final"})

# season_type values the fetchers write for a postseason game.
PLAYOFF_SEASON_TYPES = frozenset({"playoff", "playoffs", "postseason"})

BOSTON_SHORT = {"celtics": "Celtics", "bruins": "Bruins",
                "redsox": "Red Sox", "patriots": "Patriots"}
# Same list as pulseNick() in docs/index.html.
_TWO_WORD_NICKS = {"red sox", "white sox", "blue jays", "maple leafs", "golden knights",
                   "blue jackets", "red wings", "trail blazers"}


def _note_texts(*holders) -> list[str]:
    """Every note headline on an ESPN event, competition or summary header."""
    texts = []
    for holder in holders:
        if not isinstance(holder, dict):
            continue
        for note in holder.get("notes") or []:
            if isinstance(note, dict):
                texts += [str(note[k]) for k in ("headline", "text") if note.get(k)]
            elif isinstance(note, str):
                texts.append(note)
        if holder.get("gameNote"):               # the summary endpoint's header
            texts.append(str(holder["gameNote"]))
    return texts


def cup_label(texts) -> str:
    """'NBA Cup Final' / 'NBA Cup Semifinal' / 'NBA Cup Quarterfinal', or ''."""
    for text in texts or []:
        if not _CUP.search(str(text)):
            continue
        for rx, label in _CUP_ROUNDS:
            if rx.search(str(text)):
                return label
    return ""


def venue_site(venue) -> str:
    """The venue's city ('Indianapolis'), or '' when ESPN sent no address."""
    if not isinstance(venue, dict):
        return ""
    address = venue.get("address") if isinstance(venue.get("address"), dict) else {}
    return str(address.get("city") or "").strip()


def espn_game_context(event, comp=None, *extra) -> dict:
    """
    What makes an ESPN game more than a regular one, as fields to store on it:
      neutral_site          True when ESPN flags the competition neutralSite
      site                  the venue's city, when ESPN sends an address
      label                 an NBA Cup knockout round, when a note names one
      counts_toward_record  False for a game that is not in the standings
    Keys that do not apply are left out. `extra` takes more note holders, such
    as a summary payload's header.
    """
    event = event if isinstance(event, dict) else {}
    if comp is None:
        comps = event.get("competitions") or [{}]
        comp = comps[0] if isinstance(comps[0], dict) else {}
    comp = comp if isinstance(comp, dict) else {}
    ctx = {}
    if comp.get("neutralSite") is True or event.get("neutralSite") is True:
        ctx["neutral_site"] = True
    site = venue_site(comp.get("venue") or event.get("venue"))
    if site:
        ctx["site"] = site
    label = cup_label(_note_texts(comp, event, *extra))
    # ESPN types the Cup final's competition "Commissioner's Cup" (slug
    # commissioners-cup) while its seasonType still says Regular Season, so a
    # season-type filter alone keeps it. The quarterfinals and semifinals are
    # typed "standard". A second signal for the day the note wording changes.
    ctype = comp.get("type") if isinstance(comp.get("type"), dict) else {}
    if not label and str(ctype.get("slug") or "").lower() == "commissioners-cup":
        label = "NBA Cup Final"
    if label:
        ctx["label"] = label
        if label in UNCOUNTED_LABELS:
            ctx["counts_toward_record"] = False
    return ctx


def nickname(full_name) -> str:
    """'San Antonio Spurs' -> 'Spurs'; 'Portland Trail Blazers' -> 'Trail Blazers'."""
    words = str(full_name or "").split()
    if not words:
        return ""
    last_two = " ".join(words[-2:])
    return last_two if last_two.lower() in _TWO_WORD_NICKS else words[-1]


def neutral_matchup(team_key: str, opponent: str, site: str = "") -> str:
    """'Celtics vs Spurs · Indianapolis': neither team is home."""
    text = f"{BOSTON_SHORT.get(team_key, team_key)} vs {nickname(opponent) or opponent}"
    return f"{text} · {site}" if site else f"{text} · neutral site"


def special_reason(game: dict) -> str:
    """Why a schedule game is bigger than a regular-season one, or ''."""
    if not isinstance(game, dict):
        return ""
    if game.get("label"):
        return str(game["label"])
    if str(game.get("season_type") or "").lower() in PLAYOFF_SEASON_TYPES:
        return "Playoff game"
    if game.get("neutral_site"):
        return "Neutral-site game"
    return ""
