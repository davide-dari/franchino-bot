"""
sports_live_hub.py - Risultati Live, Loghi Squadre, Statistiche, Marcatori & Classifiche
=======================================================================================
Usa l'API pubblica JSON di LiveScore (zero auth, HTTP 200 diretto) + CDN loghi PNG:
  - GET /api/sports/scores?sport=soccer|basketball&date=YYYYMMDD&live_only=0|1
  - GET /api/sports/match?sport=soccer|basketball&eid=<event_id>
  - GET /api/sports/standings?league=serie-a|premier-league|laliga|bundesliga|ligue-1|serie-b
Fornisce anche enrichment automatico (loghi + punteggio live) per le partite in streaming.
"""

from datetime import datetime, timedelta
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import aiohttp
from aiohttp import web

logger = logging.getLogger("Franchino.SportsLive")

ROME_TZ = ZoneInfo("Europe/Rome")
LIVESCORE_API = "https://prod-public-api.livescore.com/v1/api/app"
LIVESCORE_BADGE_BASE = "https://lsm-static-prod.livescore.com/medium/"

SUPPORTED_LEAGUES: Dict[str, Dict[str, str]] = {
    "serie-a": {"country": "italy", "slug": "serie-a", "label": "🇮🇹 Serie A", "ucl": "4", "uel": "6", "rel": "18"},
    "serie-b": {"country": "italy", "slug": "serie-b", "label": "🇮🇹 Serie B", "ucl": "2", "uel": "8", "rel": "18"},
    "premier-league": {"country": "england", "slug": "premier-league", "label": "🏴󠁧󠁢󠁥󠁮󠁧󠁿 Premier League", "ucl": "4", "uel": "6", "rel": "18"},
    "laliga": {"country": "spain", "slug": "laliga", "label": "🇪🇸 La Liga", "ucl": "4", "uel": "6", "rel": "18"},
    "bundesliga": {"country": "germany", "slug": "bundesliga", "label": "🇩🇪 Bundesliga", "ucl": "4", "uel": "6", "rel": "16"},
    "ligue-1": {"country": "france", "slug": "ligue-1", "label": "🇫🇷 Ligue 1", "ucl": "3", "uel": "6", "rel": "16"},
}

# Priorità competizioni per mettere subito in cima i campionati italiani ed europei più seguiti
_PRIORITY_STAGES: List[Tuple[str, str]] = [
    ("italy", "serie-a"),
    ("italy", "coppa-italia"),
    ("champions-league", ""),
    ("europa-league", ""),
    ("conference-league", ""),
    ("england", "premier-league"),
    ("spain", "laliga"),
    ("germany", "bundesliga"),
    ("france", "ligue-1"),
    ("italy", "serie-b"),
    ("nba", ""),
    ("euroleague", ""),
]

# Mappatura tipi incidente LiveScore -> etichetta / emoji
_INCIDENT_TYPES: Dict[int, Tuple[str, str]] = {
    36: ("goal", "⚽"),
    37: ("penalty", "⚽ (Rig.)"),
    38: ("missed_pen", "❌ Rig. sbagliato"),
    39: ("owngoal", "⚽ (Aut.)"),
    43: ("yellow", "🟨"),
    44: ("yellow_red", "🟨🟥"),
    45: ("red", "🟥"),
    47: ("sub", "🔁"),
    62: ("var", "📺 VAR"),
    63: ("goal", "⚽"),
}

_STAT_FIELDS: List[Tuple[str, str, bool]] = [
    ("Pss", "Possesso palla", True),
    ("Xg", "Expected Goals (xG)", False),
    ("Shon", "Tiri in porta", False),
    ("Shof", "Tiri fuori", False),
    ("Shbl", "Tiri bloccati", False),
    ("Cos", "Calci d'angolo", False),
    ("Fls", "Falli commessi", False),
    ("Ofs", "Fuorigioco", False),
    ("Gks", "Parate portiere", False),
    ("Ycs", "Cartellini gialli", False),
    ("Rcs", "Cartellini rossi", False),
]

_cache: Dict[str, Tuple[float, Any]] = {}


def _badge_url(img_path: Optional[str]) -> str:
    p = (img_path or "").strip().lstrip("/")
    if not p:
        return ""
    if p.startswith("http"):
        return p
    return f"{LIVESCORE_BADGE_BASE}{p}"


def _norm_team(name: str) -> str:
    s = (name or "").lower().strip()
    s = re.sub(r"\b(fc|ac|as|ssc|ss|us|sc|cf|afc|calcio|club|united|city)\b", "", s)
    s = re.sub(r"[^a-z0-9]", "", s)
    return s


def _stage_priority(ccd: str, scd: str, cnm: str) -> int:
    c = (ccd or "").lower().strip()
    s = (scd or "").lower().strip()
    n = (cnm or "").lower().strip()
    for idx, (pc, ps) in enumerate(_PRIORITY_STAGES):
        if ps:
            if c == pc and (s == ps or s.startswith(f"{ps}-20") or s.startswith(f"{ps}-group")):
                return idx
        else:
            if pc in c or pc in s or pc in n:
                return idx
    return 999


def _parse_esd_time(esd: Any) -> str:
    raw = str(esd or "")
    if len(raw) >= 12 and raw[:12].isdigit():
        return f"{raw[8:10]}:{raw[10:12]}"
    return ""


def _parse_event_status(eps: str, esd: Any) -> Tuple[str, bool, bool]:
    """Restituisce (status_label, is_live, is_finished)."""
    code = (eps or "").strip()
    low = code.lower()
    if low in ("ns", "tbd", ""):
        return _parse_esd_time(esd) or "In arrivo", False, False
    if low in ("ft", "aet", "ap", "fin", "ended"):
        label = {"ft": "Finale", "aet": "DTS", "ap": "DCR"}.get(low, "Finale")
        return label, False, True
    if low in ("postp", "pst", "canc", "abd", "susp"):
        return {"postp": "Rinviata", "pst": "Rinviata", "canc": "Annullata", "abd": "Sospesa", "susp": "Sospesa"}.get(low, code), False, False
    # Altrimenti è live (es. "34'", "HT", "Q2", "OT")
    label = "Intervallo" if low == "ht" else code
    return label, True, False


def _format_event(ev: Dict[str, Any], stage: Dict[str, Any], sport: str) -> Dict[str, Any]:
    t1 = (ev.get("T1") or [{}])[0]
    t2 = (ev.get("T2") or [{}])[0]
    eps = str(ev.get("Eps") or "")
    status_lbl, is_live, is_finished = _parse_event_status(eps, ev.get("Esd"))
    tr1 = ev.get("Tr1")
    tr2 = ev.get("Tr2")
    has_score = tr1 is not None and tr2 is not None and str(tr1) != "" and str(tr2) != ""
    home_score = str(tr1) if has_score else ""
    away_score = str(tr2) if has_score else ""

    quarters: List[Dict[str, str]] = []
    if sport == "basketball":
        for q in ("Q1", "Q2", "Q3", "Q4"):
            a, b = ev.get(f"Tr1{q}"), ev.get(f"Tr2{q}")
            if a is not None or b is not None:
                quarters.append({"label": q, "home": str(a if a is not None else "-"), "away": str(b if b is not None else "-")})

    cnm = str(stage.get("Cnm") or "")
    snm = str(stage.get("Snm") or "")
    league_title = f"{cnm} • {snm}".strip(" •") if cnm and cnm.lower() != snm.lower() else (snm or cnm or sport.title())

    return {
        "eid": str(ev.get("Eid") or ""),
        "sport": sport,
        "country": cnm,
        "country_code": str(stage.get("Ccd") or ""),
        "stage_slug": str(stage.get("Scd") or ""),
        "league": league_title,
        "home": str(t1.get("Nm") or "Casa"),
        "away": str(t2.get("Nm") or "Ospite"),
        "home_abbr": str(t1.get("Abr") or ""),
        "away_abbr": str(t2.get("Abr") or ""),
        "home_logo": _badge_url(t1.get("Img")),
        "away_logo": _badge_url(t2.get("Img")),
        "home_color": f"#{t1['Fc']}" if t1.get("Fc") else "",
        "away_color": f"#{t2['Fc']}" if t2.get("Fc") else "",
        "home_score": home_score,
        "away_score": away_score,
        "score": f"{home_score} - {away_score}" if has_score else "",
        "time": _parse_esd_time(ev.get("Esd")),
        "status": status_lbl,
        "raw_eps": eps,
        "is_live": is_live,
        "is_finished": is_finished,
        "quarters": quarters,
        "priority": _stage_priority(stage.get("Ccd", ""), stage.get("Scd", ""), cnm),
    }


async def _fetch_json(url: str, ttl: int = 30) -> Optional[Dict[str, Any]]:
    now = time.time()
    cached = _cache.get(url)
    if cached and (now - cached[0]) < ttl:
        return cached[1]
    try:
        async with aiohttp.ClientSession(headers={"User-Agent": "Mozilla/5.0"}) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=9)) as resp:
                if resp.status != 200:
                    logger.debug(f"LiveScore HTTP {resp.status} per {url}")
                    return None
                data = await resp.json(content_type=None)
                if isinstance(data, dict):
                    _cache[url] = (now, data)
                    return data
    except Exception as e:
        logger.debug(f"Errore fetch LiveScore {url}: {e}")
    return None


async def fetch_scores(sport: str = "soccer", date_str: str = "", live_only: bool = False) -> Dict[str, Any]:
    sp = "basketball" if sport == "basketball" else "soccer"
    rome_now = datetime.now(ROME_TZ)
    dstr = date_str if (len(date_str) == 8 and date_str.isdigit()) else rome_now.strftime("%Y%m%d")

    url = f"{LIVESCORE_API}/live/{sp}/1?countryCode=IT" if live_only else f"{LIVESCORE_API}/date/{sp}/{dstr}/1?countryCode=IT"
    ttl = 15 if live_only else 35
    data = await _fetch_json(url, ttl=ttl)
    if not data:
        return {"ok": False, "sport": sp, "date": dstr, "stages": [], "total_matches": 0, "live_count": 0}

    stages_out: List[Dict[str, Any]] = []
    total = 0
    live_count = 0
    for st in data.get("Stages") or []:
        evs = [_format_event(ev, st, sp) for ev in (st.get("Events") or [])]
        if live_only:
            evs = [e for e in evs if e["is_live"]]
        if not evs:
            continue
        cnm = str(st.get("Cnm") or "")
        snm = str(st.get("Snm") or "")
        prio = _stage_priority(st.get("Ccd", ""), st.get("Scd", ""), cnm)
        lv = sum(1 for e in evs if e["is_live"])
        total += len(evs)
        live_count += lv
        stages_out.append({
            "sid": str(st.get("Sid") or ""),
            "country": cnm,
            "country_code": str(st.get("Ccd") or ""),
            "name": snm,
            "slug": str(st.get("Scd") or ""),
            "title": f"{cnm} • {snm}".strip(" •") if cnm and cnm.lower() != snm.lower() else (snm or cnm),
            "priority": prio,
            "live_count": lv,
            "matches": evs,
        })

    # Prima le leghe live prioritarie, poi Serie A / top Europa, poi il resto
    stages_out.sort(key=lambda s: (0 if s["live_count"] > 0 and s["priority"] < 15 else 1, s["priority"], s["title"]))
    return {
        "ok": True,
        "sport": sp,
        "date": dstr,
        "live_count": live_count,
        "total_matches": total,
        "stages": stages_out[:28],
    }


def parse_match_stats(raw_stats: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    stats_list = (raw_stats or {}).get("Stat") or []
    home = next((x for x in stats_list if x.get("Tnb") == 1), {})
    away = next((x for x in stats_list if x.get("Tnb") == 2), {})
    rows: List[Dict[str, Any]] = []
    if not home and not away:
        return rows
    for key, label, is_pct in _STAT_FIELDS:
        hv = home.get(key)
        av = away.get(key)
        if hv is None and av is None:
            continue
        hf = float(hv or 0)
        af = float(av or 0)
        tot = hf + af
        pct_home = round((hf / tot) * 100) if tot > 0 else 50
        def _fmt(v: Any) -> str:
            if v is None:
                return "0"
            if key == "Xg":
                return f"{float(v):.2f}"
            if is_pct:
                return f"{int(round(float(v)))}%"
            return str(int(round(float(v)))) if isinstance(v, (int, float)) else str(v)
        rows.append({
            "key": key,
            "label": label,
            "home": _fmt(hv),
            "away": _fmt(av),
            "home_pct": pct_home,
        })
    return rows


def parse_match_incidents(raw_incs: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    incs = (raw_incs or {}).get("Incs") or {}
    events: List[Dict[str, Any]] = []
    for half in ("1", "2", "3", "4"):
        for item in incs.get(half) or []:
            it_code = int(item.get("IT") or 0)
            kind, ico = _INCIDENT_TYPES.get(it_code, ("event", "•"))
            if kind == "event" and not item.get("Pn"):
                continue
            sc = item.get("Sc")
            events.append({
                "half": half,
                "min": f"{item.get('Min', '')}'",
                "team": int(item.get("Nm") or 0),  # 1 = casa, 2 = trasferta
                "player": str(item.get("Pn") or f"{item.get('Fn', '')} {item.get('Ln', '')}").strip(),
                "kind": kind,
                "icon": ico,
                "score": f"{sc[0]}-{sc[1]}" if isinstance(sc, list) and len(sc) == 2 else "",
            })
    trh1 = (raw_incs or {}).get("Trh1")
    trh2 = (raw_incs or {}).get("Trh2")
    ht = f"{trh1} - {trh2}" if (trh1 is not None and trh2 is not None) else ""
    return {"halftime": ht, "events": events}


def parse_match_lineups(raw_lu: Optional[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    lu_list = (raw_lu or {}).get("Lu") or []
    out: Dict[str, List[Dict[str, Any]]] = {"home": [], "away": []}
    for side in lu_list:
        key = "home" if side.get("Tnb") == 1 else "away"
        players = []
        for p in (side.get("Ps") or [])[:11]:
            players.append({
                "name": f"{p.get('Fn', '')} {p.get('Ln', '')}".strip() or str(p.get("Pn") or ""),
                "num": str(p.get("Snu") or ""),
                "pos": str(p.get("Pon") or ""),
            })
        out[key] = players
    return out


async def fetch_match_details(sport: str, eid: str) -> Dict[str, Any]:
    sp = "basketball" if sport == "basketball" else "soccer"
    clean_eid = re.sub(r"[^0-9A-Za-z_-]", "", str(eid or ""))
    if not clean_eid:
        return {"ok": False, "error": "ID partita non valido"}
    import asyncio
    raw_stats, raw_incs, raw_lu = await asyncio.gather(
        _fetch_json(f"{LIVESCORE_API}/statistics/{sp}/{clean_eid}", ttl=20),
        _fetch_json(f"{LIVESCORE_API}/incidents/{sp}/{clean_eid}", ttl=20),
        _fetch_json(f"{LIVESCORE_API}/lineups/{sp}/{clean_eid}", ttl=60),
    )
    return {
        "ok": True,
        "eid": clean_eid,
        "sport": sp,
        "stats": parse_match_stats(raw_stats),
        "incidents": parse_match_incidents(raw_incs),
        "lineups": parse_match_lineups(raw_lu),
    }


async def fetch_standings(league_key: str = "serie-a") -> Dict[str, Any]:
    cfg = SUPPORTED_LEAGUES.get(league_key) or SUPPORTED_LEAGUES["serie-a"]
    url = f"{LIVESCORE_API}/stage/soccer/{cfg['country']}/{cfg['slug']}/1"
    data = await _fetch_json(url, ttl=180)
    if not data:
        return {"ok": False, "league": league_key, "label": cfg["label"], "rows": []}
    stages = data.get("Stages") or []
    st = stages[0] if stages else {}
    lt = st.get("LeagueTable") or {}
    tables = ((lt.get("L") or [{}])[0].get("Tables") or [{}])[0]
    raw_rows = tables.get("team") or []
    rows = []
    for r in raw_rows:
        rows.append({
            "rank": int(r.get("rnk") or 0),
            "team": str(r.get("Tnm") or ""),
            "logo": _badge_url(r.get("Img")),
            "played": int(r.get("pld") or 0),
            "won": int(r.get("win") or 0),
            "drawn": int(r.get("drw") or 0),
            "lost": int(r.get("lst") or 0),
            "gf": int(r.get("gf") or 0),
            "ga": int(r.get("ga") or 0),
            "gd": int(r.get("gd") or 0),
            "pts": int(r.get("pts") or 0),
        })
    return {
        "ok": True,
        "league": league_key,
        "label": cfg["label"],
        "zones": {"ucl": int(cfg["ucl"]), "uel": int(cfg["uel"]), "rel": int(cfg["rel"])},
        "available_leagues": [{"key": k, "label": v["label"]} for k, v in SUPPORTED_LEAGUES.items()],
        "rows": rows,
    }


async def enrich_streaming_matches_with_logos(matches: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Abbina loghi squadre e punteggio live ai match streaming di /api/sports."""
    if not matches:
        return matches
    today = datetime.now(ROME_TZ).strftime("%Y%m%d")
    import asyncio
    soc, bsk = await asyncio.gather(
        fetch_scores("soccer", today, live_only=False),
        fetch_scores("basketball", today, live_only=False),
    )
    pool: List[Dict[str, Any]] = []
    for payload in (soc, bsk):
        for st in payload.get("stages") or []:
            pool.extend(st.get("matches") or [])
    if not pool:
        return matches

    for m in matches:
        title = str(m.get("title") or "")
        parts = re.split(r"\s+vs\.?\s+|\s+-\s+", title, maxsplit=1, flags=re.IGNORECASE)
        if len(parts) != 2:
            continue
        nh, na = _norm_team(parts[0]), _norm_team(parts[1])
        if len(nh) < 3 or len(na) < 3:
            continue
        for ev in pool:
            eh, ea = _norm_team(ev["home"]), _norm_team(ev["away"])
            if ((nh in eh or eh in nh) and (na in ea or ea in na)) or ((nh in ea or ea in nh) and (na in eh or eh in na)):
                m["home_logo"] = ev["home_logo"]
                m["away_logo"] = ev["away_logo"]
                m["eid"] = ev["eid"]
                m["ls_sport"] = ev["sport"]
                m["is_finished"] = bool(ev.get("is_finished", False))
                m["kickoff_time"] = ev.get("time") or ""
                if ev["score"]:
                    m["score"] = ev["score"]
                if ev["is_finished"]:
                    m["is_live"] = False
                    m["live_minute"] = ""
                    m["status"] = ev.get("status") or "Finale"
                elif ev["is_live"] and ev["status"]:
                    m["live_minute"] = ev["status"]
                    m["status"] = f"🔴 {ev['status']}"
                elif ev.get("time"):
                    m["live_minute"] = ""
                    m["status"] = ev["time"]
                break
    return matches


def attach_watch_links(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Aggancia a ogni partita del feed LiveScore il link ufficiale «dove vederla».

    Il feed LiveScore riporta solo il nome della competizione (es. "Italy • Serie A"):
    da lì si ricavano le emittenti ufficiali italiane (DAZN, Sky/NOW, Mediaset, ...)
    così il tasto «Guarda» della dashboard porta sempre a un link ufficiale, anche
    quando il feed ESPN non ha eventi.
    """
    try:
        from sports_broadcasters import watch_links_for_league
    except Exception:
        return payload

    for stage in payload.get("stages") or []:
        stage_title = str(stage.get("title") or "")
        for match in stage.get("matches") or []:
            if not isinstance(match, dict):
                continue
            league_text = str(match.get("league") or stage_title)
            sport = str(match.get("sport") or "")
            links = watch_links_for_league(league_text, sport)
            match["watch"] = links
            match["watch_url"] = links[0]["url"] if links else ""
            match["watch_label"] = links[0]["label"] if links else ""
    return payload


def register_sports_live_routes(app: web.Application) -> None:
    async def api_sports_scores(request: web.Request):
        sport = (request.query.get("sport") or "soccer").strip().lower()
        date_str = (request.query.get("date") or "").strip()
        live_only = (request.query.get("live_only") or "0") in ("1", "true", "yes")
        payload = await fetch_scores(sport=sport, date_str=date_str, live_only=live_only)
        payload = attach_watch_links(payload)
        return web.json_response(payload)

    async def api_sports_match(request: web.Request):
        sport = (request.query.get("sport") or "soccer").strip().lower()
        eid = (request.query.get("eid") or "").strip()
        payload = await fetch_match_details(sport=sport, eid=eid)
        return web.json_response(payload, status=200 if payload.get("ok") else 400)

    async def api_sports_standings(request: web.Request):
        league = (request.query.get("league") or "serie-a").strip().lower()
        payload = await fetch_standings(league_key=league)
        return web.json_response(payload)

    app.router.add_get("/api/sports/scores", api_sports_scores)
    app.router.add_get("/api/sports/match", api_sports_match)
    app.router.add_get("/api/sports/standings", api_sports_standings)
