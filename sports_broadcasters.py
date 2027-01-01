"""
sports_broadcasters.py - «Dove vederla»: link ufficiali delle emittenti.

Nessuno streaming incorporato e nessuna fonte non autorizzata: per ogni partita
del palinsesto si restituiscono solo i link ai servizi che detengono i diritti in
Italia (DAZN, Sky/NOW, Prime Video, Mediaset Infinity, RaiPlay, TV8, Eurosport,
NBA League Pass, SuperTennis). I canali sono già descritti per lega in
`sports_scraper.ESPN_LEAGUES[...]["tv_channels"]`.

Se per uno sport non ci sono diritti noti, resta la Guida TV di Sky come
riferimento per trovare il canale.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

# Servizi ufficiali (pagina principale; i link alle app si aprono da qui)
PROVIDERS: Dict[str, Dict[str, str]] = {
    "dazn": {"name": "DAZN", "url": "https://www.dazn.com/it-IT/"},
    "sky": {"name": "Sky Sport / NOW", "url": "https://www.nowtv.it/"},
    "prime": {"name": "Prime Video", "url": "https://www.primevideo.com/"},
    "mediaset": {"name": "Mediaset Infinity", "url": "https://www.mediasetinfinity.mediaset.it/"},
    "rai": {"name": "RaiPlay", "url": "https://www.raiplay.it/"},
    "tv8": {"name": "TV8 (in chiaro)", "url": "https://www.tv8.it/"},
    "eurosport": {"name": "Eurosport / discovery+", "url": "https://www.discoveryplus.com/it"},
    "nba": {"name": "NBA League Pass", "url": "https://www.nba.com/leaguepass"},
    "supertennis": {"name": "SuperTennis", "url": "https://www.supertennis.tv/"},
}

GUIDA_TV: Dict[str, str] = {"name": "Guida TV Sky", "url": "https://sport.sky.it/guida-tv"}

# (chiave provider, regex sul testo canali/lega/titolo)
_RULES = [
    ("dazn", r"\bdazn\b"),
    ("sky", r"\bsky\b"),
    ("prime", r"\bprime\b"),
    ("mediaset", r"\bmediaset\b|canale 5|italia 1"),
    ("tv8", r"\btv8\b"),
    ("rai", r"\brai\b|\braiplay\b"),
    ("eurosport", r"\beurosport\b|\bdmax\b|\bdiscovery\b"),
    ("nba", r"league pass"),
    ("supertennis", r"\bsupertennis\b"),
]


def _source_text(match: Dict[str, Any]) -> str:
    return " ".join(
        str(match.get(key) or "") for key in ("tv_channels", "league", "sport_name", "title")
    ).lower()


def watch_links(match: Dict[str, Any]) -> List[Dict[str, str]]:
    """Link «dove vederla» per una partita: prima le emittenti, poi guida TV.

    Ritorna una lista di dizionari {name, url, label}; il primo è il link
    principale che il tasto «Guarda» della dashboard apre.
    """
    text = _source_text(match)
    links: List[Dict[str, str]] = []

    for key, pattern in _RULES:
        if not re.search(pattern, text):
            continue
        info = PROVIDERS[key]
        links.append({
            "name": info["name"],
            "url": info["url"],
            "label": f"Guarda su {info['name']}",
        })

    # Calendario ufficiale della competizione (se non è una fonte non autorizzata)
    palinsesto = str(match.get("palinsesto_url") or "").strip()
    if palinsesto.startswith("http") and "madplay" not in palinsesto.lower():
        if all(link["url"] != palinsesto for link in links):
            links.append({
                "name": "Calendario ufficiale",
                "url": palinsesto,
                "label": "Calendario ufficiale",
            })

    if all(link["url"] != GUIDA_TV["url"] for link in links):
        links.append({
            "name": GUIDA_TV["name"],
            "url": GUIDA_TV["url"],
            "label": GUIDA_TV["name"],
        })

    return links


# (regex sul testo «paese • competizione» del feed LiveScore, chiave in ESPN_LEAGUES)
_LEAGUE_MATCHERS = [
    (r"serie a\b.*\bbasket|\blega\b", "serie_a_basket"),
    (r"italy\b.*\bserie a\b", "serie_a"),
    (r"italy\b.*\bserie b\b", "serie_b"),
    (r"italy\b.*\bcoppa italia\b", "coppa_italia"),
    (r"\bchampions league\b", "champions_league"),
    (r"\beuropa league\b", "europa_league"),
    (r"\bconference league\b", "conference_league"),
    (r"england\b.*\bpremier league\b", "premier_league"),
    (r"spain\b.*\b(la ?liga|primera divisi[oó]n)\b", "la_liga"),
    (r"germany\b.*\bbundesliga\b", "bundesliga"),
    (r"france\b.*\bligue 1\b", "ligue_1"),
    (r"\bnba\b", "nba"),
    (r"\beuroleague\b", "euroleague"),
    (r"\batp\b", "tennis_atp"),
    (r"\bwta\b", "tennis_wta"),
    (r"\bformula 1\b|\bf1\b", "f1"),
]


def channels_for_league(league_text: str, sport: str = "") -> str:
    """Canali TV ufficiali di una competizione italiana/internazionale nota.

    Il testo arriva dal feed LiveScore (es. "Italy • Serie A", "England • Premier
    League"): si confronta con una tabella precisa paese+competizione per evitare
    falsi positivi (es. "Israel • Liga Leumit" non è la Liga spagnola).
    Stringa vuota se la competizione non è riconosciuta.
    """
    text = (league_text or "").lower().strip()
    if not text:
        return ""
    try:
        from sports_scraper import ESPN_LEAGUES
    except Exception:
        return ""

    for pattern, key in _LEAGUE_MATCHERS:
        config = ESPN_LEAGUES.get(key)
        if config and re.search(pattern, text):
            return str(config.get("tv_channels") or "")
    return ""


def watch_links_for_league(league_text: str, sport: str = "") -> List[Dict[str, str]]:
    """Link «dove vederla» a partire dal solo nome della competizione (feed LiveScore)."""
    channels = channels_for_league(league_text, sport)
    return watch_links({
        "tv_channels": channels,
        "league": league_text,
        "sport_name": sport,
    })
