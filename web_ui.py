"""
web_ui.py - Backend Web UI (Spotify-style Smartphone Dashboard) di Franchino
=============================================================================
Server `aiohttp.web` integrato nel loop asyncio del bot (zero container extra):
- Serve la Web App smartphone-style da `web/index.html`
- Espone API JSON complete per controllare musica (YouTube via WARP), radio,
  soundboard, DJ personale, Top/Wrapped, Sport, UO Outlands, Feste, Dove Sei e AI.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
import uuid
from html import escape as html_escape
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from aiohttp import web

logger = logging.getLogger("Franchino.WebUI")

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
WEB_UI_PORT = int(os.getenv("WEB_UI_PORT", "8090") or 8090)
WEB_UI_HOST = os.getenv("WEB_UI_HOST", "0.0.0.0")


WEB_UI_URL_FILE = os.path.join(
    os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")),
    "web_ui_url.txt",
)
CUSTOM_SFX_DIR = os.path.join(
    os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")),
    "custom_sfx",
)
CUSTOM_SFX_META = os.path.join(CUSTOM_SFX_DIR, "index.json")


def _load_custom_sfx() -> List[Dict[str, Any]]:
    try:
        if os.path.isfile(CUSTOM_SFX_META):
            with open(CUSTOM_SFX_META, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def _save_custom_sfx(items: List[Dict[str, Any]]) -> None:
    os.makedirs(CUSTOM_SFX_DIR, exist_ok=True)
    with open(CUSTOM_SFX_META, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


async def find_and_play_sfx(player, query: str) -> Optional[str]:
    """
    Cerca un suono nella Soundboard (prima i suoni custom registrati/caricati,
    poi 'spumante', poi gli effetti built-in) con match esatto o fuzzy e lo riproduce.
    Ritorna l'etichetta del suono avviato oppure None se non trovato.
    """
    from difflib import SequenceMatcher
    from player import play_custom_audio_file
    from sound_effects import soundboard_effects

    q_norm = re.sub(r"[^a-z0-9àèéìòùáéíóú\s]", " ", (query or "").lower())
    q_norm = re.sub(r"\s+", " ", q_norm).strip()
    if not q_norm:
        return None

    # 1. Suoni personalizzati registrati/caricati dalla Web App
    customs = _load_custom_sfx()
    best_custom = None
    best_score = 0.0
    for c in customs:
        lbl = re.sub(r"[^a-z0-9àèéìòùáéíóú\s]", " ", (c.get("label") or "").lower())
        lbl = re.sub(r"\s+", " ", lbl).strip()
        if not lbl:
            continue
        if lbl == q_norm:
            score = 1.0
        elif q_norm in lbl or lbl in q_norm:
            score = 0.9
        else:
            score = SequenceMatcher(None, q_norm, lbl).ratio()
        if score > best_score:
            best_score = score
            best_custom = c

    if best_custom and best_score >= 0.58:
        path = os.path.join(CUSTOM_SFX_DIR, best_custom.get("filename", ""))
        if os.path.isfile(path):
            await play_custom_audio_file(player, path, interrupt_music=False)
            return best_custom.get("label") or "Suono custom"

    # 2. Stappo spumante realistico
    if any(w in q_norm for w in ("spumante", "stappo", "tappo", "champagne", "bollicine")):
        from christmas_utils import generate_champagne_pop_wav
        wav_path = await asyncio.to_thread(generate_champagne_pop_wav)
        await play_custom_audio_file(player, wav_path, interrupt_music=False)
        return "Stappo Spumante"

    # 3. Effetti built-in
    all_fx = soundboard_effects()
    best_key = None
    best_fx_score = 0.0
    for k, v in all_fx.items():
        lbl = re.sub(r"[^a-z0-9àèéìòùáéíóú\s]", " ", (v.get("label") or k).lower())
        lbl = re.sub(r"\s+", " ", lbl).strip()
        for cand in (k.replace("_", " "), lbl):
            if cand == q_norm:
                sc = 1.0
            elif q_norm in cand or cand in q_norm:
                sc = 0.88
            else:
                sc = SequenceMatcher(None, q_norm, cand).ratio()
            if sc > best_fx_score:
                best_fx_score = sc
                best_key = k

    if best_key and best_fx_score >= 0.62:
        return await player.play_sound_effect(best_key, resume=True)
    return None


_UO_MAGIC_ALIASES: Dict[str, str] = {
    "fireball": "uo:magic_fyrbal", "palla di fuoco": "uo:magic_fyrbal", "fyrbal": "uo:magic_fyrbal",
    "flamestrike": "uo:flamstrk", "flame strike": "uo:flamstrk", "flamstrk": "uo:flamstrk", "fiamma": "uo:flamstrk",
    "energy bolt": "uo:nrgybolt", "ebolt": "uo:nrgybolt", "nrgybolt": "uo:nrgybolt", "dardo energia": "uo:nrgybolt",
    "lightning": "uo:lightningstrike", "fulmine": "uo:lightningstrike", "saetta": "uo:lightningstrike",
    "thunderstorm": "uo:thunderstorm", "temporale": "uo:thunderstorm", "tuono": "uo:thunderstorm",
    "earthquake": "uo:earthquake", "terremoto": "uo:earthquake",
    "heal": "uo:heal", "cura": "uo:heal", "curami": "uo:heal", "mini heal": "uo:heal",
    "greater heal": "uo:gratheal", "cura grande": "uo:gratheal", "mega cura": "uo:gratheal", "gheal": "uo:gratheal",
    "cure": "uo:cure", "antidoto": "uo:cure", "cura veleno": "uo:cure",
    "arch cure": "uo:archcure", "archcure": "uo:archcure",
    "bless": "uo:bless", "benedizione": "uo:bless",
    "curse": "uo:curse", "maledizione": "uo:curse",
    "mass curse": "uo:masscurs", "maledizione di massa": "uo:masscurs",
    "mass dispel": "uo:massdisp", "dispel": "uo:massdisp", "dissolvi": "uo:massdisp",
    "paralyze": "uo:paralyze", "paralisi": "uo:paralyze", "para": "uo:paralyze",
    "paralyze field": "uo:parafild", "campo paralisi": "uo:parafild", "parafield": "uo:parafild",
    "poison": "uo:poison", "veleno": "uo:poison", "avvelena": "uo:poison",
    "harm": "uo:harm", "danno": "uo:harm",
    "mind blast": "uo:mindblst", "mindblast": "uo:mindblst",
    "mana drain": "uo:manadran", "drena mana": "uo:manadran",
    "mana vampire": "uo:manavamp", "vampiro mana": "uo:manavamp",
    "mark": "uo:mark", "segna": "uo:mark", "marchia": "uo:mark",
    "recall": "uo:recall", "teletrasporto": "uo:recall", "richiama": "uo:recall",
    "gate": "uo:gatetrvl", "gate travel": "uo:gatetrvl", "portale": "uo:gatetrvl",
    "teleport": "uo:teleport",
    "invisibility": "uo:invisibl", "invisibile": "uo:invisibl", "invis": "uo:invisibl",
    "reveal": "uo:reveal", "rivela": "uo:reveal",
    "resurrect": "uo:resurect", "res": "uo:resurect", "rianima": "uo:resurect", "resurrezione": "uo:resurect",
    "blade spirit": "uo:bladesprt", "bladespirit": "uo:bladesprt", "spirito lama": "uo:bladesprt", "lame": "uo:bladesprt",
    "energy field": "uo:nergyfld", "campo energia": "uo:nergyfld",
    "explosion": "uo:explode", "explode": "uo:explode", "esplosione": "uo:explode", "bomba": "uo:explode",
    "feeblemind": "uo:feblmind",
    "clumsy": "uo:clumsy",
    "weaken": "uo:weaken", "indebolisci": "uo:weaken",
    "protection": "uo:protect", "protezione": "uo:protect",
    "arch protection": "uo:aprotect", "aprotect": "uo:aprotect",
    "hailstorm": "uo:hailstorm", "grandine": "uo:hailstorm",
    "whirlwind": "uo:whirlwind", "vortice": "uo:whirlwind",
    "nether bolt": "uo:netherbolt", "netherbolt": "uo:netherbolt",
    "flame": "uo:flame", "fuoco": "uo:flame",
    "wind": "uo:wind", "vento": "uo:wind",
    "wisp": "uo:wisp",
    "arcane circle": "uo:arcanecircle",
    "cleansing winds": "uo:cleansingwinds",
    "spell plague": "uo:spellplague",
    "mass sleep": "uo:masssleep",
    "purge magic": "uo:purgemagic",
}
_uo_magic_rr: Dict[str, int] = {}


async def find_and_play_uo_magic(player, query: str) -> Optional[str]:
    """
    Cerca e lancia un suono di magia reale di Ultima Online (categoria 'magie')
    con alias italiani/inglesi, match fuzzy e rotazione round-robin delle varianti.
    Ritorna l'etichetta della magia lanciata oppure None se non trovata.
    """
    from difflib import SequenceMatcher
    from player import play_custom_audio_file

    base_dir = os.path.dirname(os.path.abspath(__file__))
    uo_dir = os.path.join(base_dir, "sounds", "uo")
    cat_path = os.path.join(base_dir, "data", "uo_sounds_catalog.json")
    try:
        with open(cat_path, "r", encoding="utf-8") as fh:
            groups = json.load(fh).get("groups") or []
    except Exception:
        return None
    magie = [g for g in groups if g.get("category") == "magie"]
    if not magie:
        return None
    by_key = {g["key"]: g for g in magie}

    q_norm = re.sub(r"[^a-z0-9àèéìòùáéíóú\s]", " ", (query or "").lower())
    q_norm = re.sub(r"^(?:una?|la|lo|il|l|magia|incantesimo|spell|di|del|della|dello)\s+", "", q_norm).strip()
    q_norm = re.sub(r"\s+", " ", q_norm).strip()
    if not q_norm:
        return None

    chosen = None
    # 1. Alias esatto o contenuto
    if q_norm in _UO_MAGIC_ALIASES:
        chosen = by_key.get(_UO_MAGIC_ALIASES[q_norm])
    if not chosen:
        for alias, key in sorted(_UO_MAGIC_ALIASES.items(), key=lambda x: -len(x[0])):
            if alias in q_norm or (len(q_norm) >= 4 and q_norm in alias):
                chosen = by_key.get(key)
                if chosen:
                    break
    # 2. Match fuzzy sul catalogo delle 71 magie
    if not chosen:
        best_score = 0.0
        for g in magie:
            for cand in (g.get("id", "").replace("_", " "), (g.get("label") or "").lower()):
                if not cand:
                    continue
                if cand == q_norm:
                    sc = 1.0
                elif q_norm in cand or cand in q_norm:
                    sc = 0.88
                else:
                    sc = SequenceMatcher(None, q_norm, cand).ratio()
                if sc > best_score:
                    best_score = sc
                    chosen = g
        if best_score < 0.62:
            chosen = None

    if not chosen or not chosen.get("files"):
        return None
    files = chosen["files"]
    key = chosen["key"]
    cur_idx = int(_uo_magic_rr.get(key, 0)) % len(files)
    _uo_magic_rr[key] = (cur_idx + 1) % len(files)
    path = os.path.join(uo_dir, os.path.basename(files[cur_idx]))
    if not os.path.isfile(path):
        return None
    ok = await play_custom_audio_file(player, path, interrupt_music=True, resume=True)
    if not ok:
        return None
    if len(files) > 1:
        return f"{chosen['label']} ({cur_idx + 1}/{len(files)})"
    return chosen["label"]
TUNNEL_METRICS_URL = os.getenv(
    "TUNNEL_METRICS_URL",
    "http://franchino-tunnel:20241/quicktunnel",
)
_cached_tunnel_url: Optional[str] = None
_cached_tunnel_ts: float = 0.0
_TUNNEL_CACHE_TTL = 15.0


def _fetch_cloudflared_quicktunnel_url() -> Optional[str]:
    """Interroga l'endpoint locale `/quicktunnel` di cloudflared per l'URL HTTPS attivo."""
    global _cached_tunnel_url, _cached_tunnel_ts
    now = time.monotonic()
    if _cached_tunnel_url and (now - _cached_tunnel_ts) < _TUNNEL_CACHE_TTL:
        return _cached_tunnel_url
    endpoint = (os.getenv("TUNNEL_METRICS_URL", TUNNEL_METRICS_URL) or "").strip()
    if not endpoint:
        return None
    try:
        req = urllib.request.Request(endpoint, method="GET")
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        hostname = (data.get("hostname") or "").strip().strip("/")
        if hostname:
            url = hostname if hostname.startswith("http") else f"https://{hostname}"
            _cached_tunnel_url = url.rstrip("/")
            _cached_tunnel_ts = now
            return _cached_tunnel_url
    except Exception:
        pass
    return _cached_tunnel_url


def get_web_ui_url() -> str:
    """Restituisce l'URL pubblico HTTPS della Web UI (env WEB_UI_URL o tunnel cloudflared)."""
    explicit = (os.getenv("WEB_UI_URL", "") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    tunnel_url = _fetch_cloudflared_quicktunnel_url()
    if tunnel_url:
        return tunnel_url
    try:
        if os.path.isfile(WEB_UI_URL_FILE):
            with open(WEB_UI_URL_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
            if val.startswith("http"):
                return val.rstrip("/")
    except OSError:
        pass
    return f"http://10.8.0.1:{WEB_UI_PORT}"


# Loghi ufficiali delle radio italiane da Wikimedia Commons (Category:Radio_station_logos_of_Italy)
RADIO_LOGOS: Dict[str, str] = {
    "m2o": "https://upload.wikimedia.org/wikipedia/commons/3/34/Radio_m2o_-_Logo_2019.svg",
    "deejay": "https://upload.wikimedia.org/wikipedia/commons/9/93/Logo_Deejay.svg",
    "rtl1025": "https://upload.wikimedia.org/wikipedia/commons/0/0e/RTL_102.5_logo.svg",
    "radioitalia": "https://upload.wikimedia.org/wikipedia/commons/0/06/Radio_Italia_logo_%282020%29.svg",
    "radio105": "https://upload.wikimedia.org/wikipedia/commons/5/50/Radio_105_logo.svg",
    "virgin": "https://upload.wikimedia.org/wikipedia/commons/c/ce/Virgin_Radio_Italy_logo.svg",
    "capital": "https://upload.wikimedia.org/wikipedia/commons/5/55/Radio_Capital_logo.svg",
    "kisskiss": "https://upload.wikimedia.org/wikipedia/commons/e/e7/Logo_Radio_Kiss_Kiss.png",
    "rds": "https://upload.wikimedia.org/wikipedia/commons/7/73/RDS-Logo.png",
    "rmc": "https://upload.wikimedia.org/wikipedia/it/4/4e/RMC1_Logo.png",
    "r101": "https://upload.wikimedia.org/wikipedia/commons/e/e9/R101_-_Logo_2015.svg",
    "zeta": "https://upload.wikimedia.org/wikipedia/commons/c/c4/Radio_Zeta_-_Logo_2020.svg",
    "discoradio": "https://upload.wikimedia.org/wikipedia/it/3/39/Discoradio_Logo_Slogan.png",
    "norba": "https://upload.wikimedia.org/wikipedia/commons/c/c4/Radionorba_logo_2021.png",
    "subasio": "https://upload.wikimedia.org/wikipedia/it/1/10/Logo-RSubasio.png",
    "rairadio1": "https://upload.wikimedia.org/wikipedia/commons/0/0b/Rai_Radio_1_-_Logo_2017.svg",
    "radiomaria": "https://upload.wikimedia.org/wikipedia/it/2/2a/Radiomaria.jpg",
}


def build_web_ui_url_for_user(user_id: Any = None, user_name: Optional[str] = None) -> str:
    """Costruisce l'URL della Web App includendo l'identità utente Discord per tracciarne i gusti."""
    base = get_web_ui_url()
    params: Dict[str, str] = {}
    if user_id and str(user_id) not in ("0", "web_ui"):
        params["uid"] = str(user_id)
    if user_name:
        params["u"] = str(user_name).strip()[:64]
    if not params:
        return base
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}{urllib.parse.urlencode(params)}"


def make_web_app_launcher_view():
    """
    Crea una View persistente Discord con bottone interattivo:
    chiunque la clicchi viene riconosciuto AUTOMATICAMENTE come sé stesso
    (e riceve in risposta effimera/privata il proprio pulsante diretto).
    """
    import discord

    class WebAppLauncherView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=None)

        @discord.ui.button(
            label="📱 Apri Franchino App",
            style=discord.ButtonStyle.success,
            custom_id="franchino:open_web_app",
        )
        async def open_app_cb(self, interaction: discord.Interaction, _button: discord.ui.Button):
            u = interaction.user
            uname = getattr(u, "display_name", None) or getattr(u, "name", None) or "Utente"
            personal_url = build_web_ui_url_for_user(user_id=getattr(u, "id", None), user_name=uname)
            personal_view = discord.ui.View()
            personal_view.add_item(
                discord.ui.Button(
                    label=f"📱 Entra come {uname[:40]}",
                    url=personal_url,
                    style=discord.ButtonStyle.link,
                )
            )
            await interaction.response.send_message(
                f"Ciao **{uname}**! Premi qui sotto per entrare già riconosciuto con i tuoi gusti e la tua Top:",
                view=personal_view,
                ephemeral=True,
            )

    return WebAppLauncherView()


MUSIC_CATEGORIES: List[Dict[str, str]] = [
    {"key": "pop", "label": "Pop", "emoji": "🎤", "query": "top pop hits playlist"},
    {"key": "rock", "label": "Rock", "emoji": "🎸", "query": "best rock classics"},
    {"key": "rap_ita", "label": "Rap Italiano", "emoji": "🔥", "query": "rap italiano hits"},
    {"key": "techno", "label": "Techno", "emoji": "⚡", "query": "techno dance hits"},
    {"key": "90s", "label": "Anni 90", "emoji": "📼", "query": "migliori canzoni anni 90"},
    {"key": "house", "label": "House", "emoji": "🪩", "query": "house music party mix"},
    {"key": "lofi", "label": "Lo-Fi", "emoji": "☕", "query": "lofi chill beats"},
    {"key": "metal", "label": "Metal", "emoji": "🤘", "query": "best metal songs"},
    {"key": "chill", "label": "Chill", "emoji": "🌙", "query": "chill relaxing music"},
    {"key": "party", "label": "Party", "emoji": "🎉", "query": "party dance hits"},
]

CURATED_PLAYLISTS: List[Dict[str, str]] = [
    {"key": "top_italia", "title": "Top Hits Italia", "desc": "Le più ascoltate del momento", "emoji": "🇮🇹", "query": "top hits italia 2026"},
    {"key": "techno_night", "title": "Serata Techno", "desc": "Cassa dritta & energy", "emoji": "⚡", "query": "techno rave mix"},
    {"key": "anni90", "title": "Classici Anni 90", "desc": "Dance & nostalgia", "emoji": "📼", "query": "eurodance anni 90 hits"},
    {"key": "aperitivo", "title": "Aperitivo Chill", "desc": "Soft groove & lounge", "emoji": "🍹", "query": "aperitivo lounge music"},
    {"key": "workout", "title": "Carica / Workout", "desc": "BPM alti per spingere", "emoji": "💪", "query": "workout gym motivation music"},
    {"key": "rock_gold", "title": "Rock Legend", "desc": "I grandi classici immortali", "emoji": "🎸", "query": "classic rock legends greatest hits"},
]


def _make_requester(data: Dict[str, Any]):
    uname = (str(data.get("user_name") or "").strip()[:64]) or "Web App"
    uid = str(data.get("user_id") or "").strip() or "0"
    return SimpleNamespace(id=uid, display_name=uname, name=uname)


def _search_youtube_flat(query: str, limit: int = 6) -> List[Dict[str, Any]]:
    """Ricerca rapida YouTube via yt-dlp (`extract_flat`) usando lo stesso proxy di `sources.py`."""
    import yt_dlp

    opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "default_search": f"ytsearch{limit}",
        "noplaylist": True,
        "socket_timeout": 8,
    }
    proxy = (os.getenv("YOUTUBE_PROXY") or "").strip()
    if proxy:
        opts["proxy"] = proxy
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    entries = (info or {}).get("entries") or []
    results: List[Dict[str, Any]] = []
    for e in entries[:limit]:
        if not e:
            continue
        vid = e.get("id") or ""
        url = e.get("url") or ""
        if url and not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={vid or url}"
        elif not url and vid:
            url = f"https://www.youtube.com/watch?v={vid}"
        thumb = e.get("thumbnail") or (f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else "")
        results.append({
            "title": e.get("title") or "Senza titolo",
            "url": url,
            "duration": int(e.get("duration") or 0),
            "uploader": e.get("uploader") or e.get("channel") or "YouTube",
            "thumbnail": thumb,
        })
    return results


async def _notify_discord(player, content: Optional[str] = None, embed: Any = None, view: Any = None) -> None:
    """Inoltra un feedback al canale testuale Discord di Franchino senza bloccare le API Web."""
    ch = getattr(player, "text_channel", None) if player else None
    if not ch or not hasattr(ch, "send"):
        return
    try:
        kwargs: Dict[str, Any] = {}
        if content:
            kwargs["content"] = content
        if embed is not None:
            kwargs["embed"] = embed
        if view is not None:
            kwargs["view"] = view
        if kwargs:
            await ch.send(**kwargs)
    except Exception as exc:
        logger.debug("Impossibile inviare notifica Discord dalla Web UI: %s", exc)


def _pick_guild_and_player(bot, player_manager, guild_id: Optional[str] = None):
    guilds = list(getattr(bot, "guilds", []) or [])
    if not guilds:
        return None, None
    target = None
    if guild_id:
        for g in guilds:
            if str(g.id) == str(guild_id):
                target = g
                break
    if target is None:
        # Preferisci un server in cui Franchino è connesso in vocale
        for g in guilds:
            vc = getattr(g, "voice_client", None)
            if vc and vc.is_connected():
                target = g
                break
    if target is None:
        target = guilds[0]
    player = player_manager.get_player(target)
    return target, player


def _serialize_song(song: Any) -> Optional[Dict[str, Any]]:
    if song is None:
        return None
    cover = getattr(song, "cover_url", None) or getattr(song, "thumbnail", None)
    return {
        "title": getattr(song, "title", ""),
        "url": getattr(song, "webpage_url", "") or "",
        "duration": int(getattr(song, "duration", 0) or 0),
        "cover": cover,
        "uploader": getattr(song, "uploader", "") or "",
        "source_type": getattr(song, "source_type", "youtube") or "youtube",
        "requester": str(getattr(song, "requester", "") or "Console"),
    }


def _build_state_payload(bot, player_manager, guild_id: Optional[str] = None) -> Dict[str, Any]:
    from player import DJ_EFFECTS

    guild, player = _pick_guild_and_player(bot, player_manager, guild_id)
    guilds_list = [{"id": str(g.id), "name": g.name} for g in (getattr(bot, "guilds", []) or [])]
    if not guild or not player:
        return {"connected": False, "guilds": guilds_list, "effects": []}

    vc = getattr(player, "voice_client", None) or getattr(guild, "voice_client", None)
    is_conn = bool(vc and vc.is_connected())
    is_playing = bool(player.is_playing())
    is_paused = bool(player.is_paused())
    current = getattr(player, "current", None)
    elapsed = 0.0
    if current and (is_playing or is_paused):
        elapsed = max(0.0, time.monotonic() - getattr(player, "_track_start_monotonic", time.monotonic()))
        dur = int(getattr(current, "duration", 0) or 0)
        if dur > 0 and elapsed > dur:
            elapsed = float(dur)

    queue_list = [_serialize_song(s) for s in list(getattr(player, "queue", []))[:30]]
    effects = [
        {"key": k, "label": v.get("label", k), "emoji": v.get("emoji", "🎛️")}
        for k, v in DJ_EFFECTS.items()
    ]

    def _member_avatar(m) -> str:
        da = getattr(m, "display_avatar", None)
        url = getattr(da, "url", None) if da else None
        if url:
            return str(url)
        try:
            from discord_auth import build_discord_avatar_url
            return build_discord_avatar_url(str(getattr(m, "id", "0")), getattr(m, "avatar", None))
        except Exception:
            return ""

    members_list = [
        {
            "id": str(m.id),
            "name": getattr(m, "display_name", None) or getattr(m, "name", ""),
            "avatar": _member_avatar(m),
        }
        for m in list(getattr(guild, "members", []) or [])
        if not getattr(m, "bot", False)
    ][:60]

    def _serialize_voice_member(vm, ch_id: str = "", ch_name: str = ""):
        vs = getattr(vm, "voice", None)
        return {
            "id": str(getattr(vm, "id", "")),
            "name": getattr(vm, "display_name", None) or getattr(vm, "name", ""),
            "avatar": _member_avatar(vm),
            "is_bot": bool(getattr(vm, "bot", False)),
            "muted": bool(getattr(vs, "mute", False) or getattr(vs, "self_mute", False)) if vs else False,
            "deafened": bool(getattr(vs, "deaf", False) or getattr(vs, "self_deaf", False)) if vs else False,
            "channel_id": ch_id,
            "channel_name": ch_name,
        }

    bot_ch = getattr(vc, "channel", None) if is_conn else None
    bot_ch_id = str(getattr(bot_ch, "id", "")) if bot_ch else ""

    voice_members = []
    if bot_ch:
        voice_members = [
            _serialize_voice_member(vm, bot_ch_id, getattr(bot_ch, "name", ""))
            for vm in list(getattr(bot_ch, "members", []) or [])
        ]

    # Tutti i canali vocali (e stage) che hanno almeno 1 utente online (esclude canali vuoti)
    all_v_chans = list(getattr(guild, "voice_channels", []) or []) + list(getattr(guild, "stage_channels", []) or [])
    active_voice_channels = []
    total_voice_online = 0
    seen_ch_ids = set()
    for ch in all_v_chans:
        ch_id = str(getattr(ch, "id", ""))
        if not ch_id or ch_id in seen_ch_ids:
            continue
        seen_ch_ids.add(ch_id)
        ch_mems_raw = list(getattr(ch, "members", []) or [])
        if not ch_mems_raw:
            continue
        ch_name = getattr(ch, "name", "")
        ch_mems = [_serialize_voice_member(vm, ch_id, ch_name) for vm in ch_mems_raw]
        humans_cnt = sum(1 for m in ch_mems if not m["is_bot"])
        total_voice_online += humans_cnt
        active_voice_channels.append({
            "id": ch_id,
            "name": ch_name,
            "is_bot_here": bool(bot_ch_id and ch_id == bot_ch_id),
            "humans_count": humans_cnt,
            "members": ch_mems,
        })
    # Ordina: prima il canale dove si trova Franchino, poi per numero utenti decrescente
    active_voice_channels.sort(key=lambda c: (0 if c["is_bot_here"] else 1, -c["humans_count"], c["name"].lower()))

    try:
        from smart_features import update_live_context
        update_live_context(guild, player)
    except Exception:
        pass

    return {
        "guild_id": str(guild.id),
        "guild_name": guild.name,
        "guilds": guilds_list,
        "members": members_list,
        "voice_members": voice_members,
        "active_voice_channels": active_voice_channels,
        "total_voice_online": total_voice_online,
        "voice_channels": [
            {"id": str(c.id), "name": getattr(c, "name", "")}
            for c in list(getattr(guild, "voice_channels", []) or [])
        ],
        "connected": is_conn,
        "channel_name": getattr(getattr(vc, "channel", None), "name", "") if is_conn else "",
        "is_playing": is_playing,
        "is_paused": is_paused,
        "volume": int(round(float(getattr(player, "volume", 0.5)) * 100)),
        "loop_mode": getattr(player, "loop_mode", "off"),
        "autoplay": bool(getattr(player, "autoplay", False)),
        "effect": getattr(player, "audio_effect", "off"),
        "effects": effects,
        "current": _serialize_song(current),
        "elapsed": round(elapsed, 1),
        "queue": queue_list,
        "favorites_count": len(player.get_favorites()) if hasattr(player, "get_favorites") else 0,
    }


# ============================================================================
# Accesso con PIN, PWA e OpenGraph
# ============================================================================

AUTH_COOKIE = "franchino_pin"
AUTH_MAX_AGE = 30 * 24 * 3600  # 30 giorni

# Titoli/descrizioni per l'anteprima OpenGraph quando si condivide un link
_OG_SECTIONS: Dict[str, tuple] = {
    "home": ("🏠 Franchino — Dashboard", "Musica, radio, soundboard, sport live e UO Outlands."),
    "music": ("🎵 Musica — Franchino", "Ascolta e gestisci la coda musicale in diretta."),
    "sfx": ("🔊 Soundboard — Franchino", "Effetti sonori e suoni registrati."),
    "sport": ("⚽ Sport Live — Franchino", "Partite di stasera e squadre seguite."),
    "uo": ("⚔️ UO Outlands — Franchino", "Wiki, build, script e calcolatori di Ultima Online Outlands."),
    "dove": ("🕵️ Dove Sei? — Franchino", "Trova una persona nei canali vocali."),
    "ai": ("🧠 Franchino AI", "Chiedi qualsiasi cosa alla console AI di Franchino."),
}

LOGIN_HTML = """<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0b0b0d">
<meta name="robots" content="noindex,nofollow">
<title>Franchino — Accesso</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    background: radial-gradient(circle at 50% 0%, #1a1a22 0%, #0b0b0d 60%);
    color: #f4f4f6; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    padding: 24px;
  }
  form {
    width: 100%; max-width: 360px; background: #15151b; border: 1px solid rgba(255,255,255,.08);
    border-radius: 22px; padding: 28px 22px; text-align: center;
    box-shadow: 0 24px 60px rgba(0,0,0,.6);
  }
  img { width: 84px; height: 84px; border-radius: 22px; object-fit: cover; border: 2px solid rgba(29,185,84,.5); }
  h1 { margin: 14px 0 4px; font-size: 22px; }
  p { margin: 0 0 18px; color: #9aa0ad; font-size: 14px; line-height: 1.45; }
  input[type="password"] {
    width: 100%; padding: 16px; border-radius: 14px; border: 2px solid rgba(255,255,255,.16);
    background: #0f0f14; color: #fff; font-size: 26px; text-align: center; letter-spacing: 8px;
    outline: none; margin-bottom: 14px;
  }
  input[type="password"]:focus { border-color: #1db954; }
  button {
    width: 100%; padding: 16px; border: none; border-radius: 14px; background: #1db954; color: #04150a;
    font-size: 17px; font-weight: 800; cursor: pointer;
  }
  button:active { transform: scale(.98); }
  .err { color: #ff6b6b; font-weight: 700; margin: 12px 0 0; font-size: 14px; }
</style>
</head>
<body>
<form method="post" action="/auth">
  <img src="/assets/franchino.jpg" alt="Franchino">
  <h1>Franchino</h1>
  <p>La console è protetta: inserisci il PIN per entrare.</p>
  <input type="password" name="pin" inputmode="numeric" autocomplete="off" autofocus placeholder="PIN">
  <button type="submit">Entra</button>
  {error}
</form>
</body>
</html>
"""


def _web_pin() -> str:
    return (os.getenv("WEB_UI_PIN") or "").strip()


def _pin_token(pin: str) -> str:
    return hashlib.sha256(("franchino-web-ui:" + pin).encode("utf-8")).hexdigest()


def _build_og_meta(request: web.Request) -> str:
    """Meta tag OpenGraph/Twitter per l'anteprima dei link condivisi."""
    query = request.query
    app_key = (query.get("app") or "").lower()
    default_title, default_desc = _OG_SECTIONS.get(
        app_key, ("Franchino — Dashboard", "La console di Franchino: musica, sport, UO Outlands e AI.")
    )
    title = (query.get("title") or "").strip() or default_title
    desc = (query.get("desc") or "").strip() or default_desc
    image = (query.get("image") or "").strip()

    base = f"{request.scheme}://{request.host}"
    if not image:
        image = f"{base}/assets/franchino.jpg"
    elif image.startswith("/"):
        image = base + image
    elif not image.startswith("http"):
        image = f"{base}/{image}"

    page_url = f"{base}{request.path_qs}"
    tags = [
        ("property", "og:type", "website"),
        ("property", "og:site_name", "Franchino"),
        ("property", "og:locale", "it_IT"),
        ("property", "og:title", title),
        ("property", "og:description", desc[:300]),
        ("property", "og:image", image),
        ("property", "og:url", page_url),
        ("name", "twitter:card", "summary_large_image"),
        ("name", "twitter:title", title),
        ("name", "twitter:description", desc[:300]),
        ("name", "twitter:image", image),
    ]
    return "\n".join(
        f'<meta {attr}="{html_escape(key)}" content="{html_escape(str(value))}">' for attr, key, value in tags
    )


def create_web_app(bot, player_manager) -> web.Application:
    pin_required = _web_pin()

    @web.middleware
    async def pin_middleware(request: web.Request, handler):
        """Se WEB_UI_PIN è impostato, tutto passa da un PIN (cookie 30 giorni)."""
        if not pin_required:
            return await handler(request)
        path = request.path
        if (
            path in ("/auth", "/auth/discord", "/auth/discord/callback", "/auth/logout", "/api/me")
            or path.startswith("/icons/")
            or path.startswith("/assets/cursors/")
            or path in ("/manifest.webmanifest", "/sw.js", "/assets/franchino.jpg", "/assets/uo_outlands.png", "/assets/default_cover.jpg", "/assets/uo_outlands_map.jpg", "/assets/dj_vinyl.png")
        ):
            return await handler(request)
        cookie = request.cookies.get(AUTH_COOKIE, "")
        if cookie and hmac.compare_digest(cookie, _pin_token(pin_required)):
            return await handler(request)
        if path.startswith("/api/"):
            return web.json_response({"ok": False, "error": "PIN richiesto"}, status=401)
        return web.Response(
            text=LOGIN_HTML.replace("{error}", ""),
            content_type="text/html",
            status=401,
        )

    from discord_auth import discord_auth_middleware
    app = web.Application(middlewares=[pin_middleware, discord_auth_middleware])

    async def auth_submit(request: web.Request):
        try:
            data = await request.post()
        except Exception:
            data = {}
        candidate = str(data.get("pin") or "").strip()
        if not pin_required:
            raise web.HTTPFound("/")
        if candidate and hmac.compare_digest(candidate, pin_required):
            response = web.HTTPFound("/")
            response.set_cookie(
                AUTH_COOKIE,
                _pin_token(pin_required),
                max_age=AUTH_MAX_AGE,
                httponly=True,
                samesite="Lax",
            )
            raise response
        return web.Response(
            text=LOGIN_HTML.replace("{error}", '<p class="err">PIN sbagliato, riprova.</p>'),
            content_type="text/html",
            status=401,
        )

    async def auth_page(_request: web.Request):
        if not pin_required:
            raise web.HTTPFound("/")
        return web.Response(text=LOGIN_HTML.replace("{error}", ""), content_type="text/html")

    async def index(request: web.Request):
        idx = os.path.join(WEB_DIR, "index.html")
        if not os.path.isfile(idx):
            return web.Response(text="Franchino Web UI file missing", status=404)
        with open(idx, "r", encoding="utf-8") as fh:
            content = fh.read()
        meta = _build_og_meta(request)
        if "<!-- OG_META -->" in content:
            content = content.replace("<!-- OG_META -->", meta)
        else:
            content = content.replace("</head>", meta + "\n</head>", 1)
        return web.Response(
            text=content,
            content_type="text/html",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    async def manifest_asset(_request: web.Request):
        path = os.path.join(WEB_DIR, "manifest.webmanifest")
        if os.path.isfile(path):
            return web.FileResponse(
                path,
                headers={
                    "Content-Type": "application/manifest+json",
                    "Cache-Control": "no-cache",
                },
            )
        return web.Response(status=404)

    async def sw_asset(_request: web.Request):
        path = os.path.join(WEB_DIR, "sw.js")
        if os.path.isfile(path):
            return web.FileResponse(
                path,
                headers={
                    "Content-Type": "application/javascript",
                    "Cache-Control": "no-cache",
                    "Service-Worker-Allowed": "/",
                },
            )
        return web.Response(status=404)

    async def icon_asset(request: web.Request):
        name = os.path.basename(request.match_info.get("name", ""))
        path = os.path.join(WEB_DIR, "icons", name)
        if name and os.path.isfile(path):
            return web.FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})
        return web.Response(status=404)

    async def logo_asset(_request: web.Request):
        logo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "franchino.jpg")
        if os.path.isfile(logo_path):
            return web.FileResponse(logo_path, headers={"Cache-Control": "public, max-age=86400"})
        return web.Response(status=404)

    async def uo_logo_asset(_request: web.Request):
        logo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "uo_outlands.png")
        if os.path.isfile(logo_path):
            return web.FileResponse(logo_path, headers={"Cache-Control": "public, max-age=86400"})
        return web.Response(status=404)

    async def default_cover_asset(_request: web.Request):
        cover_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "default_cover.jpg")
        if os.path.isfile(cover_path):
            return web.FileResponse(cover_path, headers={"Cache-Control": "public, max-age=86400"})
        return web.Response(status=404)

    async def uo_map_asset(_request: web.Request):
        map_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "uo_outlands_map.jpg")
        if os.path.isfile(map_path):
            return web.FileResponse(map_path, headers={"Cache-Control": "public, max-age=604800, immutable"})
        return web.Response(status=404)

    async def dj_vinyl_asset(_request: web.Request):
        v_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "dj_vinyl.png")
        if os.path.isfile(v_path):
            return web.FileResponse(v_path, headers={"Content-Type": "image/png", "Cache-Control": "public, max-age=2592000, immutable"})
        return web.Response(status=404)

    _ALLOWED_CURSORS = {"uo_normal.png", "uo_link.png", "uo_text.png", "uo_busy.png", "uo_wib.png"}

    async def uo_cursor_asset(request: web.Request):
        name = request.match_info.get("name", "")
        if name not in _ALLOWED_CURSORS:
            return web.Response(status=404)
        cur_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "cursors", name)
        if os.path.isfile(cur_path):
            return web.FileResponse(
                cur_path,
                headers={"Content-Type": "image/png", "Cache-Control": "public, max-age=2592000, immutable"},
            )
        return web.Response(status=404)

    _MAP_TILE_CACHE_DIR = os.path.join("/tmp", "franchino_map_tiles")
    _OCEAN_TILE_1X1_PNG = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\x60(\x15\x00"
        b"\x00\x00\x9e\x00N\xe7\xc1\x1e\xa9\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    _map_tile_state: dict = {"session": None}

    async def _get_map_tile_session():
        import aiohttp as _aio
        sess = _map_tile_state.get("session")
        if sess is None or sess.closed:
            connector = _aio.TCPConnector(limit=24, limit_per_host=16, ttl_dns_cache=300, enable_cleanup_closed=True)
            sess = _aio.ClientSession(
                connector=connector,
                timeout=_aio.ClientTimeout(total=6),
                headers={"User-Agent": "Mozilla/5.0"},
            )
            _map_tile_state["session"] = sess
        return sess

    async def uo_map_tile_proxy(request: web.Request):
        """Proxy ad alte prestazioni con connection pooling e cache disco per exploreoutlands.com (zoom 0..11)."""
        try:
            z = int(request.match_info["z"])
            x = int(request.match_info["x"])
            y = int(request.match_info["y"])
        except (KeyError, ValueError):
            return web.Response(status=400, text="Invalid tile coords")
        if not (0 <= z <= 11 and 0 <= x <= 4096 and 0 <= y <= 4096):
            return web.Response(status=404)

        cache_path = os.path.join(_MAP_TILE_CACHE_DIR, str(z), str(x), f"{y}.png")
        if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 0:
            return web.FileResponse(
                cache_path,
                headers={
                    "Content-Type": "image/png",
                    "Cache-Control": "public, max-age=2592000, immutable",
                },
            )

        url = f"https://exploreoutlands.com/outlands_newCav/{z}/{x}/{y}.png"
        try:
            sess = await _get_map_tile_session()
            async with sess.get(url) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    if data:
                        try:
                            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                            with open(cache_path, "wb") as fh:
                                fh.write(data)
                        except Exception:
                            pass
                        return web.Response(
                            body=data,
                            content_type="image/png",
                            headers={"Cache-Control": "public, max-age=2592000, immutable"},
                        )
                if resp.status == 404:
                    return web.Response(
                        body=_OCEAN_TILE_1X1_PNG,
                        content_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"},
                    )
        except Exception:
            pass
        return web.Response(
            body=_OCEAN_TILE_1X1_PNG,
            content_type="image/png",
            headers={"Cache-Control": "public, max-age=300"},
        )

    async def _close_map_tile_session(_app):
        sess = _map_tile_state.get("session")
        if sess is not None and not sess.closed:
            await sess.close()
            _map_tile_state["session"] = None

    app.on_cleanup.append(_close_map_tile_session)

    async def api_state(request: web.Request):
        gid = request.query.get("guild_id")
        return web.json_response(_build_state_payload(bot, player_manager, gid))

    async def api_play(request: web.Request):
        data = await request.json()
        query = (data.get("query") or "").strip()
        if not query:
            return web.json_response({"ok": False, "error": "Query vuota"}, status=400)
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not player:
            return web.json_response({"ok": False, "error": "Nessun server disponibile"}, status=404)
        if not player.voice_client or not player.voice_client.is_connected():
            return web.json_response({"ok": False, "error": "Franchino non è in un canale vocale al momento"}, status=400)
        req_user = _make_requester(data)
        try:
            songs = await player.source_manager.resolve_url_or_query(query, requester=req_user)
            if not songs:
                return web.json_response({"ok": False, "error": "Nessun brano trovato"}, status=404)
            cur = getattr(player, "current", None)
            was_radio = bool(
                cur and (
                    getattr(cur, "source_type", "") == "radio"
                    or getattr(cur, "uploader", "") == "Radio Live"
                )
            )
            text_ch = getattr(player, "text_channel", None)
            if was_radio and hasattr(player, "play_now"):
                await player.play_now(songs, text_channel=text_ch)
            else:
                await player.add_songs(songs, text_channel=text_ch)
            return web.json_response({
                "ok": True,
                "added": len(songs),
                "replaced_radio": was_radio,
                "first": _serialize_song(songs[0]),
            })
        except Exception as e:
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    async def api_search(request: web.Request):
        q = (request.query.get("q") or "").strip()
        if not q:
            return web.json_response({"ok": False, "results": [], "error": "Inserisci un titolo o un artista"}, status=400)
        try:
            limit = max(1, min(10, int(request.query.get("limit", "6"))))
        except ValueError:
            limit = 6
        try:
            results = await asyncio.to_thread(_search_youtube_flat, q, limit)
            return web.json_response({"ok": True, "query": q, "results": results})
        except Exception as e:
            logger.debug("Errore /api/search: %s", e)
            return web.json_response({"ok": False, "results": [], "error": str(e)}, status=500)

    async def api_music_insights(request: web.Request):
        from central_hub import hub
        guild, player = _pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        uid = (request.query.get("user_id") or "").strip()
        if not guild:
            return web.json_response({
                "last_song": None,
                "top_songs": [],
                "user_top_songs": [],
                "categories": MUSIC_CATEGORIES,
                "playlists": CURATED_PLAYLISTS,
            })
        gid = str(guild.id)
        top_songs = await hub.get_top_songs(gid, limit=8)
        recent = await hub.get_user_song_history(gid, user_id=None, limit=3)
        last_song = recent[0] if recent else None
        if not last_song and player and getattr(player, "current", None):
            cur = player.current
            last_song = {
                "title": getattr(cur, "title", ""),
                "webpage_url": getattr(cur, "webpage_url", "") or "",
                "user_name": getattr(getattr(cur, "requester", None), "display_name", "") or "Console",
            }
        user_top_songs: List[Dict[str, Any]] = []
        if uid and uid not in ("0", "web_ui"):
            uhist = await hub.get_user_song_history(gid, user_id=uid, limit=40)
            counts: Dict[str, Dict[str, Any]] = {}
            for row in uhist:
                t = row.get("title") or ""
                if not t:
                    continue
                if t not in counts:
                    counts[t] = {"title": t, "webpage_url": row.get("webpage_url") or "", "plays": 0}
                counts[t]["plays"] += 1
            user_top_songs = sorted(counts.values(), key=lambda x: x["plays"], reverse=True)[:5]

        # Pre-riscalda in background le top tracce nella cache in memoria di source_manager
        # così il clic su una canzone parte in 0 ms senza attendere yt-dlp!
        if player and getattr(player, "source_manager", None):
            _prewarm_targets = []
            for _row in ([last_song] if last_song else []) + list(top_songs[:5]) + list(user_top_songs[:3]):
                if not _row:
                    continue
                _u = (_row.get("webpage_url") or _row.get("title") or "").strip()
                if _u and _u not in _prewarm_targets:
                    _prewarm_targets.append(_u)
            if _prewarm_targets:
                async def _prewarm_bg(_sm, _urls):
                    for _t in _urls[:6]:
                        try:
                            await _sm.resolve_url_or_query(_t, requester=None)
                        except Exception:
                            pass
                asyncio.create_task(_prewarm_bg(player.source_manager, _prewarm_targets))

        return web.json_response({
            "last_song": last_song,
            "top_songs": top_songs,
            "user_top_songs": user_top_songs,
            "categories": MUSIC_CATEGORIES,
            "playlists": CURATED_PLAYLISTS,
        })

    async def api_control(request: web.Request):
        data = await request.json()
        action = (data.get("action") or "").strip().lower()
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not player:
            return web.json_response({"ok": False, "error": "Nessun server"}, status=404)
        vc = getattr(player, "voice_client", None)

        if action == "toggle":
            if player.is_playing() and vc:
                vc.pause()
                await _notify_discord(player, "⏸️ Playback messo in pausa dalla **Web App**.")
            elif player.is_paused() and vc:
                vc.resume()
                await _notify_discord(player, "▶️ Playback ripreso dalla **Web App**.")
        elif action == "pause" and vc and player.is_playing():
            vc.pause()
            await _notify_discord(player, "⏸️ Playback messo in pausa dalla **Web App**.")
        elif action == "resume" and vc and player.is_paused():
            vc.resume()
            await _notify_discord(player, "▶️ Playback ripreso dalla **Web App**.")
        elif action == "skip":
            import inspect as _insp
            _r = player.skip()
            if _insp.isawaitable(_r):
                await _r
            await _notify_discord(player, "⏭️ Brano saltato dalla **Web App**.")
        elif action == "stop":
            import inspect as _insp
            _r = player.stop()
            if _insp.isawaitable(_r):
                await _r
            await _notify_discord(player, "⏹️ Riproduzione fermata e coda svuotata dalla **Web App**.")
        elif action == "shuffle":
            player.shuffle_queue()
            await _notify_discord(player, "🔀 Coda mescolata dalla **Web App**.")
        elif action == "clear_queue":
            player.queue.clear()
            await _notify_discord(player, "🗑️ Coda svuotata dalla **Web App**.")
        elif action == "remove_queue":
            idx = int(data.get("index", -1))
            if 0 <= idx < len(player.queue):
                q = list(player.queue)
                q.pop(idx)
                player.queue.clear()
                player.queue.extend(q)
        elif action == "loop":
            order = ["off", "song", "queue"]
            cur = getattr(player, "loop_mode", "off")
            player.loop_mode = data.get("value") or order[(order.index(cur) + 1) % len(order)]
            await _notify_discord(player, f"🔁 Modalità loop impostata su **`{player.loop_mode}`** dalla **Web App**.")
        elif action == "autoplay":
            player.autoplay = not bool(getattr(player, "autoplay", False))
            await _notify_discord(player, f"📻 AutoPlay **{'attivo' if player.autoplay else 'disattivo'}** (Web App).")
        elif action == "volume":
            import inspect as _insp
            vol = max(0, min(150, int(data.get("value", 50))))
            _r = player.set_volume(vol / 100.0)
            if _insp.isawaitable(_r):
                await _r
            await _notify_discord(player, f"🔊 Volume impostato a **{vol}%** dalla **Web App**.")
        elif action == "effect":
            import inspect as _insp
            eff = (data.get("value") or "off").strip().lower()
            _r = player.set_effect(eff)
            if _insp.isawaitable(_r):
                await _r
            await _notify_discord(player, f"🎛️ Effetto DJ impostato su **`{eff}`** dalla **Web App**.")
        elif action == "scratch":
            rate = float(data.get("value") or 0.0)
            ok = bool(player.set_scratch_rate(rate, hold_sec=0.42)) if hasattr(player, "set_scratch_rate") else False
            return web.json_response({"ok": ok})
        elif action == "backspin":
            ok = bool(player.trigger_backspin()) if hasattr(player, "trigger_backspin") else False
            return web.json_response({"ok": ok})
        elif action == "brake":
            braking = bool(player.toggle_brake()) if hasattr(player, "toggle_brake") else False
            return web.json_response({"ok": True, "braking": braking})
        elif action == "dj_pad":
            kind = (data.get("value") or "").strip().lower()
            ok = bool(await player.play_dj_pad(kind)) if hasattr(player, "play_dj_pad") else False
            return web.json_response({"ok": ok, "kind": kind})
        else:
            return web.json_response({"ok": False, "error": f"Azione sconosciuta: {action}"}, status=400)

        return web.json_response({"ok": True, "state": _build_state_payload(bot, player_manager, str(guild.id))})

    async def api_perme(request: web.Request):
        from personal_dj import play_personalized_music
        data = await request.json()
        mode = data.get("mode", "song")
        if mode not in ("song", "genre", "playlist"):
            mode = "song"
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not guild or not player:
            return web.json_response({"ok": False, "error": "Nessun server"}, status=404)
        async def _notify_perme(content=None, embed=None, view=None):
            await _notify_discord(player, content=content, embed=embed, view=view)

        req_user = _make_requester(data)
        res = await play_personalized_music(
            player=player,
            guild_id=guild.id,
            user_id=req_user.id,
            user_name=req_user.display_name,
            mode=mode,
            requester=req_user,
            notify_coro=_notify_perme,
        )
        return web.json_response({
            "ok": bool(res.get("ok")),
            "query": res.get("query", ""),
            "explanation": res.get("explanation", ""),
            "title": getattr(res["songs"][0], "title", "") if res.get("songs") else "",
        })

    async def api_radios(_request: web.Request):
        from radio import RADIO_CATALOG
        items = [
            {
                "key": r.key,
                "name": r.name,
                "genre": r.genre,
                "emoji": r.emoji,
                "logo": RADIO_LOGOS.get(r.key, ""),
            }
            for r in RADIO_CATALOG
        ]
        return web.json_response({"radios": items})

    async def api_radio_play(request: web.Request):
        from radio import CATALOG_BY_KEY, find_radio, resolve_stream
        from sources import SongInfo
        data = await request.json()
        key = (data.get("key") or "").strip()
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not player or not player.voice_client or not player.voice_client.is_connected():
            return web.json_response({"ok": False, "error": "Franchino non è in vocale"}, status=400)
        station = CATALOG_BY_KEY.get(key) or find_radio(key)
        stream = await resolve_stream(station=station, name=None if station else key)
        if not stream:
            return web.json_response({"ok": False, "error": "Radio non trovata o offline"}, status=404)
        req_user = _make_requester(data)
        st_key = station.key if station else key
        logo = RADIO_LOGOS.get(st_key) or stream.favicon or None
        song = SongInfo(
            title=f"📻 {stream.station} — Live",
            webpage_url=stream.homepage or "",
            stream_url=stream.url,
            duration=0,
            thumbnail=logo,
            uploader=f"Radio Live • {stream.quality}",
            requester=req_user,
            source_type="radio",
            search_query=st_key,
            is_direct_stream=True,
        )
        player._manual_stop = False
        text_ch = getattr(player, "text_channel", None)
        if hasattr(player, "play_now"):
            await player.play_now([song], text_channel=text_ch)
        else:
            await player.add_songs([song], text_channel=text_ch)
        return web.json_response({"ok": True, "name": stream.station, "logo": logo or ""})

    _UO_SOUNDS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds", "uo")
    _UO_SOUNDS_CATALOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "uo_sounds_catalog.json")
    _uo_sfx_state: dict = {"catalog": None, "by_key": {}, "idx": {}}

    def _get_uo_sfx_catalog():
        if _uo_sfx_state["catalog"] is None:
            try:
                with open(_UO_SOUNDS_CATALOG, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                groups = data.get("groups") or []
                _uo_sfx_state["catalog"] = groups
                _uo_sfx_state["by_key"] = {g["key"]: g for g in groups}
            except Exception:
                _uo_sfx_state["catalog"] = []
                _uo_sfx_state["by_key"] = {}
        return _uo_sfx_state["catalog"]

    def _req_user_meta(request: web.Request, data: Optional[Dict[str, Any]] = None):
        auth_u = None
        try:
            from discord_auth import get_authenticated_user
            auth_u = get_authenticated_user(request)
        except Exception:
            auth_u = None
        d = data or {}
        if auth_u:
            uid = str(auth_u.get("id") or "").strip() or None
            uname = (auth_u.get("global_name") or auth_u.get("username") or d.get("user_name") or "").strip() or None
            return uname, uid
        uid = str(d.get("user_id") or "").strip() or None
        uname = str(d.get("user_name") or request.query.get("user_name") or "").strip() or None
        return uname, uid

    async def api_sfx_list(request: web.Request):
        from sfx_cooldown import get_sfx_cooldown_state
        guild, _ = _pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        req_uname, req_uid = _req_user_meta(request)
        custom_items = _load_custom_sfx()
        items = [
            {
                "key": c["key"],
                "label": c["label"],
                "emoji": c.get("emoji", "🎙️"),
                "custom": True,
                "category": "custom",
                "count": 1,
                "description": "Suono personalizzato",
            }
            for c in custom_items
        ]
        # Sostituisci i suoni di base con i veri suoni categorizzati di Ultima Online
        uo_groups = _get_uo_sfx_catalog()
        for g in uo_groups:
            items.append({
                "key": g["key"],
                "label": g["label"],
                "emoji": g.get("emoji", "🔊"),
                "custom": False,
                "category": g.get("category", "gioco"),
                "count": int(g.get("count", 1)),
                "description": f"{g.get('category', 'gioco').title()} • {g.get('count', 1)} varianti",
            })
        return web.json_response({
            "effects": items,
            "custom_count": len(custom_items),
            "uo_count": len(uo_groups),
            "cooldown": get_sfx_cooldown_state(gid, user_name=req_uname, user_id=req_uid),
        })

    async def api_sfx_play(request: web.Request):
        from sfx_cooldown import check_sfx_cooldown, format_cooldown_message, mark_sfx_used
        data = await request.json()
        key = (data.get("key") or "").strip()
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        req_uname, req_uid = _req_user_meta(request, data)
        if not player or not player.voice_client or not player.voice_client.is_connected():
            return web.json_response({"ok": False, "error": "Franchino non è in vocale"}, status=400)
        allowed, rem_s, cd_state = check_sfx_cooldown(gid, user_name=req_uname, user_id=req_uid)
        if not allowed:
            return web.json_response(
                {"ok": False, "error": format_cooldown_message(rem_s), "cooldown": cd_state},
                status=429,
            )
        if key.startswith("uo:"):
            from player import play_custom_audio_file
            _get_uo_sfx_catalog()
            g = _uo_sfx_state["by_key"].get(key)
            if not g or not g.get("files"):
                return web.json_response({"ok": False, "error": "Suono UO non trovato"}, status=404)
            files = g["files"]
            # Rotazione automatica round-robin: cliccando più volte cambia il suono!
            cur_idx = int(_uo_sfx_state["idx"].get(key, 0)) % len(files)
            _uo_sfx_state["idx"][key] = (cur_idx + 1) % len(files)
            fname = os.path.basename(files[cur_idx])
            path = os.path.join(_UO_SOUNDS_DIR, fname)
            if not os.path.isfile(path):
                return web.json_response({"ok": False, "error": "File audio UO mancante sul server"}, status=404)
            ok = await play_custom_audio_file(player, path, interrupt_music=True, resume=True)
            if not ok:
                return web.json_response({"ok": False, "error": "Impossibile riprodurre il suono in vocale"}, status=500)
            label = f"{g['label']} ({cur_idx + 1}/{len(files)})" if len(files) > 1 else g["label"]
            new_cd = mark_sfx_used(gid, user_name=req_uname, user_id=req_uid)
            await _notify_discord(player, f"{g.get('emoji', '⚔️')} **{label}** lanciato dalla **Web App**!")
            return web.json_response({"ok": True, "label": label, "variant": cur_idx + 1, "total": len(files), "cooldown": new_cd})
        if key.startswith("custom:"):
            from player import play_custom_audio_file
            cid = key.split("custom:", 1)[1]
            meta = next((c for c in _load_custom_sfx() if c.get("id") == cid), None)
            if not meta:
                return web.json_response({"ok": False, "error": "Suono personalizzato non trovato"}, status=404)
            path = os.path.join(CUSTOM_SFX_DIR, meta["filename"])
            if not os.path.isfile(path):
                return web.json_response({"ok": False, "error": "File audio mancante"}, status=404)
            ok = await play_custom_audio_file(player, path, interrupt_music=True, resume=True)
            if not ok:
                return web.json_response({"ok": False, "error": "Impossibile riprodurre il suono in vocale"}, status=500)
            label = meta["label"]
            new_cd = mark_sfx_used(gid, user_name=req_uname, user_id=req_uid)
            await _notify_discord(player, f"🎙️ Suono custom **{label}** lanciato dalla **Web App**!")
            return web.json_response({"ok": True, "label": label, "cooldown": new_cd})
        if key == "spumante_pop":
            from christmas_utils import generate_champagne_pop_wav
            from player import play_custom_audio_file
            wav_path = await asyncio.to_thread(generate_champagne_pop_wav)
            ok = await play_custom_audio_file(player, wav_path, interrupt_music=True, resume=True)
            if not ok:
                return web.json_response({"ok": False, "error": "Impossibile riprodurre lo spumante in vocale"}, status=500)
            new_cd = mark_sfx_used(gid, user_name=req_uname, user_id=req_uid)
            await _notify_discord(player, "🍾 **Stappo Spumante** lanciato dalla **Web App**!")
            return web.json_response({"ok": True, "label": "Stappo Spumante", "cooldown": new_cd})
        label = await player.play_sound_effect(key, resume=True)
        new_cd = mark_sfx_used(gid, user_name=req_uname, user_id=req_uid)
        await _notify_discord(player, f"🔊 Effetto **{label}** lanciato dalla **Web App**!")
        return web.json_response({"ok": True, "label": label, "cooldown": new_cd})

    async def api_sfx_upload(request: web.Request):
        reader = await request.multipart()
        label = ""
        emoji = "🎙️"
        file_bytes = b""
        orig_name = "suono.webm"
        max_bytes = 3 * 1024 * 1024
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "label":
                label = (await part.text()).strip()[:40]
            elif part.name == "emoji":
                val = (await part.text()).strip()[:4]
                if val:
                    emoji = val
            elif part.name == "file":
                orig_name = part.filename or orig_name
                chunks = []
                total = 0
                while True:
                    chunk = await part.read_chunk(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        return web.json_response({"ok": False, "error": "File troppo grande (max 3 MB)"}, status=400)
                    chunks.append(chunk)
                file_bytes = b"".join(chunks)
        if not file_bytes:
            return web.json_response({"ok": False, "error": "Nessun file audio ricevuto"}, status=400)
        ext = os.path.splitext(orig_name)[1].lower()
        if ext not in (".mp3", ".wav", ".ogg", ".m4a", ".webm", ".opus"):
            ext = ".webm"
        if not label:
            base = os.path.splitext(orig_name)[0]
            label = re.sub(r"[_-]+", " ", base).strip()[:40] or "Suono Custom"
        os.makedirs(CUSTOM_SFX_DIR, exist_ok=True)
        cid = uuid.uuid4().hex[:10]
        fname = f"sfx_{cid}{ext}"
        fpath = os.path.join(CUSTOM_SFX_DIR, fname)
        with open(fpath, "wb") as f:
            f.write(file_bytes)
        items = _load_custom_sfx()
        entry = {"id": cid, "key": f"custom:{cid}", "label": label, "emoji": emoji, "filename": fname, "size": len(file_bytes)}
        items.insert(0, entry)
        _save_custom_sfx(items)
        return web.json_response({"ok": True, "effect": entry})

    async def api_sfx_edit(request: web.Request):
        ctype = (request.content_type or "").lower()
        key = ""
        new_label = None
        new_emoji = None
        new_bytes = b""
        orig_name = ""
        max_bytes = 3 * 1024 * 1024

        if "multipart" in ctype:
            reader = await request.multipart()
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name == "key":
                    key = (await part.text()).strip()
                elif part.name == "label":
                    new_label = (await part.text()).strip()[:40]
                elif part.name == "emoji":
                    new_emoji = (await part.text()).strip()[:4]
                elif part.name == "file":
                    orig_name = part.filename or "suono.webm"
                    chunks = []
                    total = 0
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            return web.json_response({"ok": False, "error": "File troppo grande (max 3 MB)"}, status=400)
                        chunks.append(chunk)
                    new_bytes = b"".join(chunks)
        else:
            data = await request.json()
            key = (data.get("key") or "").strip()
            if "label" in data:
                new_label = (str(data.get("label") or "")).strip()[:40]
            if "emoji" in data:
                new_emoji = (str(data.get("emoji") or "")).strip()[:4]

        if not key.startswith("custom:"):
            return web.json_response({"ok": False, "error": "Solo i suoni personalizzati possono essere modificati"}, status=400)
        cid = key.split("custom:", 1)[1]
        items = _load_custom_sfx()
        target = next((it for it in items if it.get("id") == cid), None)
        if not target:
            return web.json_response({"ok": False, "error": "Suono non trovato"}, status=404)

        if new_label:
            target["label"] = new_label
        if new_emoji:
            target["emoji"] = new_emoji
        if new_bytes:
            ext = os.path.splitext(orig_name)[1].lower()
            if ext not in (".mp3", ".wav", ".ogg", ".m4a", ".webm", ".opus"):
                ext = ".webm"
            os.makedirs(CUSTOM_SFX_DIR, exist_ok=True)
            old_path = os.path.join(CUSTOM_SFX_DIR, target.get("filename", ""))
            new_fname = f"sfx_{cid}_{int(time.time())}{ext}"
            new_path = os.path.join(CUSTOM_SFX_DIR, new_fname)
            with open(new_path, "wb") as f:
                f.write(new_bytes)
            if old_path != new_path and os.path.isfile(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    pass
            target["filename"] = new_fname
            target["size"] = len(new_bytes)

        _save_custom_sfx(items)
        return web.json_response({"ok": True, "effect": target})

    async def api_sfx_delete(request: web.Request):
        data = await request.json()
        key = (data.get("key") or "").strip()
        if not key.startswith("custom:"):
            return web.json_response({"ok": False, "error": "Solo i suoni personalizzati possono essere eliminati"}, status=400)
        cid = key.split("custom:", 1)[1]
        items = _load_custom_sfx()
        kept = []
        removed = None
        for it in items:
            if it.get("id") == cid:
                removed = it
            else:
                kept.append(it)
        if not removed:
            return web.json_response({"ok": False, "error": "Non trovato"}, status=404)
        fpath = os.path.join(CUSTOM_SFX_DIR, removed.get("filename", ""))
        try:
            if os.path.isfile(fpath):
                os.remove(fpath)
        except OSError:
            pass
        _save_custom_sfx(kept)
        return web.json_response({"ok": True})

    async def api_top(request: web.Request):
        from central_hub import hub
        from wrapped_utils import resolve_wrapped_year
        guild, _ = _pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        if not guild:
            return web.json_response({"songs": [], "djs": [], "wrapped": None})
        gid = str(guild.id)
        year = resolve_wrapped_year(int(request.query["year"]) if request.query.get("year", "").isdigit() else None)
        songs = await hub.get_top_songs(gid, limit=10)
        djs = await hub.get_top_djs(gid, limit=5)
        wrapped = await hub.get_wrapped_stats(gid, year=year, user_id=None)
        return web.json_response({"songs": songs, "djs": djs, "wrapped": wrapped, "guild_name": guild.name})

    async def api_sports(request: web.Request):
        from community_features import match_tracker
        from sports_scraper import MADPLAY_FOOTBALL_PAGE, _build_madplay_iframe_url, sports_scraper
        guild, _ = _pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        followed = match_tracker.list_followed(guild.id) if guild else []
        res = await sports_scraper.get_tonight_matches()
        matches = []
        for m in (res.get("matches") or [])[:60]:
            is_live = bool(m.get("is_live", False))
            raw_link = (m.get("url") or "").strip()
            is_generic = (not raw_link) or (raw_link.rstrip("/") == MADPLAY_FOOTBALL_PAGE.rstrip("/"))
            match_id = m.get("id")
            sport_type = m.get("sport_type", 1)
            # Quando la partita è LIVE, il tasto apre direttamente il player video della partita su MadPlay77
            if is_live and match_id:
                direct_url = _build_madplay_iframe_url(match_id, sport_type)
            elif not is_generic:
                direct_url = raw_link
            else:
                direct_url = ""
            sport_label = (m.get("sport_name") or m.get("sport") or "🏆 Sport").strip()
            matches.append({
                "id": str(match_id or ""),
                "sport_type": sport_type,
                "sport_name": sport_label,
                "title": m.get("title", ""),
                "league": m.get("league") or sport_label,
                "status": m.get("status") or m.get("time") or "",
                "is_live": is_live,
                "url": direct_url,
                "match_url": "" if is_generic else raw_link,
                "is_madplay": bool(match_id) or ("madplay" in raw_link.lower()),
            })
        try:
            from sports_live_hub import enrich_streaming_matches_with_logos
            matches = await enrich_streaming_matches_with_logos(matches)
        except Exception:
            pass
        return web.json_response({
            "followed": followed,
            "matches": matches,
            "stream_page": MADPLAY_FOOTBALL_PAGE,
        })

    async def api_sports_sources(request: web.Request):
        from sports_scraper import sports_scraper
        match_id = (request.query.get("match_id") or "").strip()
        sport_type = request.query.get("sport_type") or "1"
        match_url = (request.query.get("match_url") or "").strip()
        if not match_id:
            return web.json_response({"sources": []})
        sources = await sports_scraper.get_match_sources(match_id, sport_type=int(sport_type) if sport_type.isdigit() else 1, match_url=match_url)
        return web.json_response({"sources": sources})

    async def api_follow(request: web.Request):
        from community_features import match_tracker
        data = await request.json()
        team = (data.get("team") or "").strip()
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not guild or not team:
            return web.json_response({"ok": False}, status=400)
        ch_id = getattr(getattr(player, "text_channel", None), "id", 0)
        added, teams = match_tracker.follow_team(guild.id, ch_id, team)
        if added:
            await _notify_discord(player, f"🔔 Dalla **Web App**: ora seguo i gol di **{team}**!")
        return web.json_response({"ok": True, "added": added, "followed": teams})

    async def api_unfollow(request: web.Request):
        from community_features import match_tracker
        data = await request.json()
        team = (data.get("team") or "").strip()
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not guild or not team:
            return web.json_response({"ok": False}, status=400)
        removed, teams = match_tracker.unfollow_team(guild.id, team)
        if removed:
            await _notify_discord(player, f"🔕 Dalla **Web App**: non seguo più **{team}**.")
        return web.json_response({"ok": True, "removed": removed, "followed": teams})

    async def api_uo_alerts(request: web.Request):
        from uo_guild_utils import guild_alerts
        guild, _ = _pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        if not guild:
            return web.json_response({"alerts": []})
        return web.json_response({"alerts": guild_alerts.list_alerts(guild.id)})

    async def api_uo_add_alert(request: web.Request):
        from uo_guild_utils import guild_alerts
        data = await request.json()
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not guild:
            return web.json_response({"ok": False}, status=404)
        ch_id = getattr(getattr(player, "text_channel", None), "id", 0)
        if data.get("society_reset"):
            entry = guild_alerts.add_weekly_society_reset(guild.id, ch_id, created_by="Web App")
            await _notify_discord(player, "🔁 Dalla **Web App**: attivato alert **Reset Settimanale Society**!")
        else:
            mins = max(1, int(data.get("minutes", 30)))
            label = (data.get("label") or "Evento Gilda").strip()
            entry = guild_alerts.add_alert(guild.id, ch_id, label, delay_seconds=mins * 60, created_by="Web App")
            await _notify_discord(player, f"⏰ Dalla **Web App**: nuovo alert gilda **{label}** tra **{mins} min**.")
        return web.json_response({"ok": True, "alert": entry, "alerts": guild_alerts.list_alerts(guild.id)})

    async def api_uo_del_alert(request: web.Request):
        from uo_guild_utils import guild_alerts
        data = await request.json()
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not guild:
            return web.json_response({"ok": False}, status=404)
        ok = guild_alerts.remove_alert(guild.id, int(data.get("id", 0)))
        if ok:
            await _notify_discord(player, f"🗑️ Dalla **Web App**: rimosso alert gilda `#{data.get('id')}`.")
        return web.json_response({"ok": ok, "alerts": guild_alerts.list_alerts(guild.id)})

    async def api_uo_calc(request: web.Request):
        from uo_guild_utils import calculate_aspect_upgrade, calculate_dps_estimate, calculate_echo_upgrade
        data = await request.json()
        kind = data.get("kind", "aspect")
        if kind == "dps":
            return web.json_response(calculate_dps_estimate(
                base_dps=float(data.get("base_dps", 100)),
                aspect_tier=int(data.get("aspect_tier", 0)),
                link_count=int(data.get("links", 0)),
                slayer_pct=float(data.get("slayer_pct", 0)),
            ))
        if kind == "echo":
            return web.json_response(calculate_echo_upgrade(int(data.get("owned", 1))))
        return web.json_response(calculate_aspect_upgrade(int(data.get("from_tier", 0)), int(data.get("to_tier", 10))))

    async def api_uo_status(_request: web.Request):
        from uo_outlands_service import check_uo_server_status, get_latest_patch, news_service
        status_info: Dict[str, Any] = {}
        patch_info: Dict[str, Any] = {}
        news_items: List[Dict[str, Any]] = []
        try:
            st = await check_uo_server_status()
            if isinstance(st, dict):
                status_info = {
                    "online": bool(st.get("online", st.get("server_online", False))),
                    "players": st.get("players") or st.get("online_players") or "",
                    "latency_ms": st.get("latency_ms"),
                    "portal_online": st.get("portal_online"),
                    "site_online": st.get("site_online"),
                    "api_online": st.get("api_online"),
                    "tcp_online": st.get("tcp_online"),
                    "source": st.get("source") or "",
                    "location": st.get("location") or "",
                    "portal_url": st.get("portal_url") or "https://portal.uooutlands.com/server/status",
                    "summary": st.get("summary") or st.get("message") or "",
                }
            else:
                status_info = {
                    "online": bool(getattr(st, "online", False)),
                    "latency_ms": getattr(st, "latency_ms", None),
                    "portal_online": getattr(st, "portal_online", None),
                    "site_online": getattr(st, "site_online", None),
                    "api_online": getattr(st, "api_online", None),
                    "tcp_online": getattr(st, "tcp_online", None),
                    "source": getattr(st, "source", "") or "",
                    "location": getattr(st, "location", "") or "",
                    "portal_url": getattr(st, "portal_url", "https://portal.uooutlands.com/server/status"),
                    "summary": str(getattr(st, "summary", "") or getattr(st, "error", "") or ""),
                }
        except Exception as e:
            status_info = {"online": False, "summary": str(e)}
        try:
            p = await get_latest_patch()
            if p:
                patch_info = {
                    "title": getattr(p, "title", "") or "",
                    "date": str(getattr(p, "date", "") or getattr(p, "published_at", "") or ""),
                    "url": getattr(p, "url", "") or "",
                    "summary": (getattr(p, "summary", "") or getattr(p, "content", "") or "")[:360],
                }
        except Exception:
            pass
        try:
            ns = await news_service.fetch_latest_news(limit=5)
            for n in (ns or []):
                news_items.append({
                    "title": getattr(n, "title", "") or "",
                    "url": getattr(n, "url", "") or "",
                    "date": str(getattr(n, "date", "") or getattr(n, "published_at", "") or ""),
                })
        except Exception:
            pass
        return web.json_response({"status": status_info, "patch": patch_info, "news": news_items})

    async def api_uo_wiki(request: web.Request):
        from outlands_wiki import query_outlands_wiki
        q = (request.query.get("q") or "").strip()
        if not q:
            return web.json_response({"ok": False, "error": "Inserisci una domanda o un termine Wiki"}, status=400)
        res = await query_outlands_wiki(q)
        if not res:
            return web.json_response({"ok": False, "error": f"Nessun risultato trovato per '{q}'"})
        return web.json_response({
            "ok": True,
            "title": res.get("page_title") or res.get("title") or q,
            "section": res.get("section_title") or "",
            "text": (res.get("translated_body") or res.get("summary") or res.get("text") or res.get("voice_summary") or "")[:1800],
            "url": res.get("section_url") or res.get("url") or res.get("page_url") or "",
        })

    async def api_uo_builds(request: web.Request):
        from uo_outlands_service import builds_service
        q = (request.query.get("q") or "").strip()
        try:
            items = await (builds_service.search_builds(q) if q else builds_service.fetch_builds(category="popular"))
        except Exception as e:
            return web.json_response({"builds": [], "error": str(e)})
        out = []
        for b in (items or [])[:12]:
            out.append({
                "title": getattr(b, "title", "") or getattr(b, "name", "") or "",
                "author": getattr(b, "author", "") or "",
                "skills": str(getattr(b, "skills", "") or "")[:160],
                "url": getattr(b, "url", "") or "",
            })
        return web.json_response({"builds": out})

    async def api_uo_scripts(request: web.Request):
        import sqlite3
        from razor_scripts import get_db_connection
        q = (request.query.get("q") or "").strip()
        def _query():
            conn = get_db_connection()
            if not conn:
                return []
            try:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                if q:
                    like = f"%{q}%"
                    cur.execute(
                        "SELECT * FROM razor_scripts WHERE title LIKE ? OR skill LIKE ? OR description LIKE ? OR code LIKE ? OR tags LIKE ? LIMIT 15",
                        (like, like, like, like, like),
                    )
                else:
                    cur.execute("SELECT * FROM razor_scripts LIMIT 15")
                rows = cur.fetchall()
                out = []
                for r in rows:
                    d = dict(r)
                    out.append({
                        "id": str(d.get("script_id") or d.get("id") or ""),
                        "title": d.get("title") or d.get("name") or "Script Razor",
                        "skill": d.get("skill") or d.get("category") or "",
                        "description": (d.get("description") or "")[:180],
                        "url": d.get("url") or d.get("source_url") or "",
                        "code": (d.get("script_code") or d.get("code") or "")[:900],
                    })
                return out
            finally:
                conn.close()
        try:
            scripts = await asyncio.to_thread(_query)
            return web.json_response({"scripts": scripts})
        except Exception as e:
            return web.json_response({"scripts": [], "error": str(e)})

    async def api_uo_vendor(request: web.Request):
        from uo_outlands_service import search_vendor
        from wiki_hub import resolve_item_image_url
        q = (request.query.get("q") or "").strip()
        if not q:
            return web.json_response({"items": [], "error": "Inserisci il nome di un oggetto"}, status=400)
        try:
            res = await search_vendor(q, max_results=12)
            items = []
            for it in (getattr(res, "items", None) or []):
                lx = getattr(it, "location_x", None)
                ly = getattr(it, "location_y", None)
                loc = f"({lx}, {ly})" if lx is not None and ly is not None else ""
                nm = getattr(it, "item_name", "") or str(it)
                items.append({
                    "name": nm,
                    "price": int(getattr(it, "price", 0) or 0),
                    "amount": int(getattr(it, "amount", 1) or 1),
                    "vendor": getattr(it, "vendor_name", "") or "",
                    "owner": getattr(it, "owner_name", "") or "",
                    "location": loc,
                    "image_url": resolve_item_image_url(nm),
                })
            summary = getattr(res, "error_message", None) or ""
            return web.json_response({
                "items": items,
                "total": int(getattr(res, "total_found", len(items)) or 0),
                "summary": summary,
                "portal_url": getattr(res, "portal_url", "https://portal.uooutlands.com/vendor-search"),
            })
        except Exception as e:
            return web.json_response({"items": [], "error": str(e)})

    _uo_suggest_cache: dict = {"loaded": False, "items": []}
    _UO_MARKET_ITEMS = [
        "Aspect Core", "Aspect Extract", "Aspect Distillate", "Aspect Mould",
        "Arcane Essence", "Arcane Scroll", "Arcane Rune",
        "Skill Orb", "Skill Mastery Scroll", "Mastery Chain Link", "Corrupted Chain Link",
        "Research Material", "Redline", "Black Market Coin", "Prevalia Coin",
        "Treasure Map", "Level 1 Treasure Map", "Level 2 Treasure Map", "Level 3 Treasure Map",
        "Level 4 Treasure Map", "Level 5 Treasure Map", "Level 6 Treasure Map",
        "Level 7 Treasure Map", "Level 8 Treasure Map",
        "Resource Map", "Lumber Map", "Ore Map", "Skinning Map", "Fishing Map",
        "Air Aspect Core", "Air Aspect Extract", "Air Aspect Distillate",
        "Artisan Aspect Core", "Artisan Aspect Extract", "Artisan Aspect Distillate",
        "Blood Aspect Core", "Blood Aspect Extract", "Blood Aspect Distillate",
        "Command Aspect Core", "Command Aspect Extract", "Command Aspect Distillate",
        "Death Aspect Core", "Death Aspect Extract", "Death Aspect Distillate",
        "Discipline Aspect Core", "Discipline Aspect Extract", "Discipline Aspect Distillate",
        "Earth Aspect Core", "Earth Aspect Extract", "Earth Aspect Distillate",
        "Eldritch Aspect Core", "Eldritch Aspect Extract", "Eldritch Aspect Distillate",
        "Fire Aspect Core", "Fire Aspect Extract", "Fire Aspect Distillate",
        "Fortune Aspect Core", "Fortune Aspect Extract", "Fortune Aspect Distillate",
        "Frost Aspect Core", "Frost Aspect Extract", "Frost Aspect Distillate",
        "Harvest Aspect Core", "Harvest Aspect Extract", "Harvest Aspect Distillate",
        "Holy Aspect Core", "Holy Aspect Extract", "Holy Aspect Distillate",
        "Lightning Aspect Core", "Lightning Aspect Extract", "Lightning Aspect Distillate",
        "Lyric Aspect Core", "Lyric Aspect Extract", "Lyric Aspect Distillate",
        "Poison Aspect Core", "Poison Aspect Extract", "Poison Aspect Distillate",
        "Shadow Aspect Core", "Shadow Aspect Extract", "Shadow Aspect Distillate",
        "Void Aspect Core", "Void Aspect Extract", "Void Aspect Distillate",
        "War Aspect Core", "War Aspect Extract", "War Aspect Distillate",
        "Water Aspect Core", "Water Aspect Extract", "Water Aspect Distillate",
        "Skill Mastery Tome", "Aspect Core Tome", "Aspect Extract Tome",
        "Mastery Chain Link Tome", "Treasure Map Tome", "Resource Map Tome",
        "Dye Tome", "Rare Cloth Tome", "Carpet Dye", "Furniture Dye", "Backpack Dye",
        "House Placement Tool", "Vendor Contract", "Storage Shelf", "Resource Stockpile",
        "Repair Bench", "Crafting Queue", "Society Job Contract",
        "Avarite Ingot", "Dull Copper Ingot", "Shadow Iron Ingot", "Copper Ingot",
        "Bronze Ingot", "Gold Ingot", "Agapite Ingot", "Verite Ingot", "Valorite Ingot",
        "Black Pearl", "Bloodmoss", "Garlic", "Ginseng", "Mandrake Root",
        "Nightshade", "Spider's Silk", "Sulfurous Ash",
        "Recall Scroll", "Gate Travel Scroll", "Greater Heal Scroll", "Energy Bolt Scroll",
        "Flamestrike Scroll", "Blade Spirits Scroll", "Summon Daemon Scroll",
        "Bandage", "Greater Heal Potion", "Greater Cure Potion", "Total Refresh Potion",
        "Greater Explosion Potion", "Greater Strength Potion", "Greater Agility Potion",
        "Blacksmithy", "Tailoring", "Carpentry", "Alchemy", "Inscription",
        "Tinkering", "Magery", "Necromancy", "Chivalry", "Provocation",
        "Peacemaking", "Discordance", "Taming", "Lockpicking", "Stealing",
        "Echo", "Codex", "Wizardry Grimoire", "Bard Codex", "Taming Codex",
        "Fencing Codex", "Mace Codex", "Swordsmanship Codex", "Archery Codex",
        "Wrestling Codex", "Parrying Codex", "Summoner's Tome", "Tome of Heroism",
    ]

    def _load_uo_suggest_catalog():
        if _uo_suggest_cache["loaded"]:
            return _uo_suggest_cache["items"]
        seen = set()
        items = []
        base_dir = os.path.dirname(os.path.abspath(__file__))
        for nm in _UO_MARKET_ITEMS:
            k = nm.lower()
            if k not in seen:
                seen.add(k)
                items.append((nm, "market"))
        # Oggetti reali appresi dal portale Vendor Search
        try:
            from uo_outlands_service import get_known_vendor_items
            for nm in get_known_vendor_items():
                k = nm.lower()
                if nm and k not in seen:
                    seen.add(k)
                    items.append((nm, "live"))
        except Exception:
            pass
        # Tutti i titoli e redirect da outlands_knowledge.db
        try:
            import sqlite3
            db_path = os.path.join(base_dir, "data", "outlands_knowledge.db")
            if os.path.isfile(db_path):
                conn = sqlite3.connect(db_path)
                cur = conn.cursor()
                for (nm,) in cur.execute("SELECT title FROM pages").fetchall():
                    if isinstance(nm, str):
                        nc = nm.strip()
                        k = nc.lower()
                        if nc and len(nc) <= 72 and k not in seen:
                            seen.add(k)
                            items.append((nc, "wiki"))
                for (nm,) in cur.execute("SELECT from_title FROM redirects").fetchall():
                    if isinstance(nm, str):
                        nc = nm.strip()
                        k = nc.lower()
                        if nc and len(nc) <= 72 and k not in seen:
                            seen.add(k)
                            items.append((nc, "wiki"))
                conn.close()
        except Exception:
            pass
        # Eventuali altre voci dall'indice wiki JSON
        try:
            wiki_path = os.path.join(base_dir, "data", "outlands_wiki_index.json")
            if os.path.isfile(wiki_path):
                with open(wiki_path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                if isinstance(raw, list):
                    for nm in raw:
                        if not isinstance(nm, str):
                            continue
                        nm_clean = nm.strip()
                        k = nm_clean.lower()
                        if nm_clean and len(nm_clean) <= 72 and k not in seen:
                            seen.add(k)
                            items.append((nm_clean, "wiki"))
        except Exception:
            pass
        _uo_suggest_cache["items"] = items
        _uo_suggest_cache["loaded"] = True
        return items

    async def api_uo_vendor_suggest(request: web.Request):
        q = (request.query.get("q") or "").strip().lower()
        want_live = (request.query.get("live") or "1").strip() != "0"
        try:
            limit = max(1, min(30, int(request.query.get("limit") or "15")))
        except ValueError:
            limit = 15
        catalog = _load_uo_suggest_catalog()
        if not q:
            picks = [{"name": nm, "source": src} for nm, src in catalog if src == "market"][:limit]
            return web.json_response({"suggestions": picks})

        # Unisce i suggerimenti live da portal.uooutlands.com (TUTTI gli oggetti in vendita)
        merged: list[tuple[str, str]] = []
        seen_keys: set[str] = set()
        if want_live and len(q) >= 2:
            try:
                from uo_outlands_service import suggest_vendor_items
                live_names = await suggest_vendor_items(q, limit=limit)
                for nm in live_names:
                    k = nm.lower()
                    if k not in seen_keys:
                        seen_keys.add(k)
                        merged.append((nm, "live"))
                        # Aggiungi al volo anche alla cache locale in RAM
                        if _uo_suggest_cache["loaded"] and all(x[0].lower() != k for x in _uo_suggest_cache["items"]):
                            _uo_suggest_cache["items"].append((nm, "live"))
            except Exception:
                pass

        scored = []
        for nm, src in catalog:
            nl = nm.lower()
            if q not in nl or nl in seen_keys:
                continue
            prio = 0 if src == "live" else (1 if src == "market" else 2)
            if nl == q and prio <= 1:
                rank = (0, prio, len(nm))
            elif nl.startswith(q):
                rank = (1, prio, len(nm))
            elif f" {q}" in nl:
                rank = (2, prio, len(nm))
            elif nl == q:
                rank = (3, prio, len(nm))
            else:
                rank = (4, prio, len(nm))
            scored.append((rank, nm, src))
        scored.sort(key=lambda x: x[0])

        out = [{"name": nm, "source": src} for nm, src in merged]
        for _, nm, src in scored:
            if len(out) >= limit:
                break
            out.append({"name": nm, "source": src})
        return web.json_response({"suggestions": out[:limit]})

    async def api_holiday(request: web.Request):
        from christmas_utils import play_holiday_response
        data = await request.json()
        kind = data.get("kind", "christmas")
        if kind not in ("vigilia", "christmas", "newyear"):
            kind = "christmas"
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        async def _notify_holiday(content=None, embed=None, view=None):
            await _notify_discord(player, content=content, embed=embed, view=view)

        res = await play_holiday_response(player, user_name="Console Web", kind=kind, notify_coro=_notify_holiday)
        return web.json_response({"ok": True, "greeting": res["greeting"], "title": res["title"]})

    async def api_where(request: web.Request):
        from user_tracker import user_tracker
        name = (request.query.get("name") or "").strip()
        guild, player = _pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        if not guild or not name:
            return web.json_response({"found": False, "chat_reply": "Inserisci il nome di un utente."})
        res = user_tracker.answer_where_is(guild.id, name, guild_members=getattr(guild, "members", None))
        if res.get("chat_reply"):
            await _notify_discord(player, f"🕵️ *Ricerca dalla Web App — {name}:*\n{res['chat_reply']}")
        return web.json_response(res)

    async def api_ask(request: web.Request):
        from router import franchino_router
        from smart_features import (
            build_transcript_digest,
            create_timer_entry,
            get_transcript_lines,
            maybe_auto_remember,
            update_live_context,
        )
        import re as _re
        data = await request.json()
        text = (data.get("text") or "").strip()
        if not text:
            return web.json_response({"ok": False, "error": "Scrivi una domanda"}, status=400)
        guild, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        uid = str(data.get("user_id") or "web_ui").strip() or "web_ui"
        uname = str(data.get("user_name") or "Web App").strip()[:48] or "Web App"
        gid = str(guild.id) if guild else "default"
        update_live_context(guild, player)

        # Auto-memoria preferenze utente ("ricordati che ...", "tifo Milan")
        saved_note = maybe_auto_remember(uid, text)
        if saved_note and _re.search(r"\b(?:ricordati|ricorda|segna|memorizza)\b", text, _re.IGNORECASE):
            reply = f"🧠 Memorizzato per **{uname}**: *\"{saved_note}\"*. Me ne ricorderò nelle prossime conversazioni!"
            if data.get("speak") and player and player.voice_client and player.voice_client.is_connected():
                asyncio.create_task(player.speak_tts(f"Perfetto {uname}, me lo ricordo!", wait=False, interrupt_music=True))
            return web.json_response({"ok": True, "intent": "memory_save", "reply": reply, "voice_reply": ""})

        # Action-calling 1: Sondaggi inline
        if _re.search(r"\b(?:sondaggi|sondaggio|votazione|votazioni|apri\s+un\s+voto|fai\s+votare|crea\s+.*voto)\b", text, _re.IGNORECASE):
            return web.json_response({
                "ok": True,
                "intent": "poll_ui",
                "action": "open_poll_composer",
                "reply": "Perfetto! Compila qui sotto il **sondaggio**: appena lo pubblichi lo annuncio subito **in chat e vocalmente** nel canale Discord! 🗳️",
                "voice_reply": "",
            })

        # Action-calling 2: Riepilogo / Transcript stanza vocale
        if _re.search(r"\b(?:cosa\s+mi\s+sono\s+perso|riassumi\s+la\s+stanza|riepilogo\s+vocale|di\s+cosa\s+si\s+parlava|transcript)\b", text, _re.IGNORECASE):
            lines = get_transcript_lines(gid, limit=30)
            digest = build_transcript_digest(lines)
            return web.json_response({"ok": True, "intent": "transcript_summary", "reply": digest, "voice_reply": ""})

        # Action-calling 3: Timer / Promemoria rapido ("metti un timer di 10 minuti pasta")
        m_timer = _re.search(r"\b(?:timer|promemoria|ricordami)\s+(?:di|tra|fra)?\s*(\d+(?:[.,]\d+)?)\s*(?:min|minuti|minuto)\b(?:\s+(?:per|di|:)?\s*(.+))?", text, _re.IGNORECASE)
        if m_timer:
            mins = float(m_timer.group(1).replace(",", "."))
            lbl = (m_timer.group(2) or "Promemoria").strip().rstrip(".!?")
            entry = create_timer_entry(gid, mins, lbl, uname, player=player, notify_cb=_notify_discord)
            reply = f"⏰ Timer impostato da **{uname}**: **{entry['minutes']} min** — *{entry['label']}*! Ti avviserò in chat e a voce."
            await _notify_discord(player, reply)
            return web.json_response({"ok": True, "intent": "timer_set", "action": "refresh_timers", "reply": reply, "voice_reply": ""})

        # Action-calling 4: Lancia un Quiz vocale
        if _re.search(r"\b(?:lancia|avvia|fai|apri|inizia)\s+(?:un\s+)?quiz\b", text, _re.IGNORECASE):
            return web.json_response({
                "ok": True,
                "intent": "open_quiz",
                "action": "open_app_quiz",
                "reply": "Subito! Ti apro il **Quiz Live vocale** così lo leggo a tutti nel canale! 🎮",
                "voice_reply": "",
            })

        # Action-calling 5: Dado rapido
        if _re.search(r"\b(?:tira|lancia)\s+(?:un\s+)?dado(?:\s+da\s+(\d+))?\b", text, _re.IGNORECASE):
            import random as _rnd
            m_d = _re.search(r"da\s+(\d+)", text, _re.IGNORECASE)
            sides = max(2, min(1000, int(m_d.group(1)))) if m_d else 6
            val = _rnd.randint(1, sides)
            reply = f"🎲 **{uname}** ha tirato un d{sides} → **`{val}`**!"
            await _notify_discord(player, reply)
            if data.get("speak") and player and player.voice_client and player.voice_client.is_connected():
                asyncio.create_task(player.speak_tts(f"{uname} ha tirato un dado da {sides}: è uscito {val}!", wait=False, interrupt_music=True))
            return web.json_response({"ok": True, "intent": "dice", "reply": reply, "voice_reply": ""})

        # Action-calling 6: Spara effetto soundboard ("spara airhorn", "suona applausi")
        m_sfx = _re.search(r"\b(?:spara|lancia\s+effetto|suona\s+effetto)\s+(.+)", text, _re.IGNORECASE)
        if m_sfx and player and player.voice_client and player.voice_client.is_connected():
            from sfx_cooldown import check_sfx_cooldown, format_cooldown_message, mark_sfx_used
            gid_s = str(guild.id) if guild else "default"
            allowed, rem_s, cd_state = check_sfx_cooldown(gid_s)
            if not allowed:
                return web.json_response({
                    "ok": False,
                    "intent": "sfx_cooldown",
                    "reply": f"⏳ {format_cooldown_message(rem_s)}",
                    "cooldown": cd_state,
                }, status=429)
            sfx_name = m_sfx.group(1).strip()
            played = await find_and_play_sfx(player, sfx_name)
            if played:
                new_cd = mark_sfx_used(gid_s)
                reply = f"🔊 Effetto **{played}** lanciato in vocale!"
                await _notify_discord(player, reply)
                return web.json_response({"ok": True, "intent": "sfx_play", "reply": reply, "voice_reply": "", "cooldown": new_cd})

        res = await franchino_router.route(
            text=text,
            user_name=uname,
            user_id=uid,
            source="chat",
            guild_id=guild.id if guild else 0,
            guild_members=getattr(guild, "members", None) if guild else None,
            bot=bot,
        )
        reply = res.chat_reply or res.voice_reply or ""
        if not reply and res.embed:
            reply = f"{res.embed.title or ''}\n{res.embed.description or ''}".strip()
        if reply:
            await _notify_discord(player, f"🧠 **{uname}:** {text}\n{reply[:1600]}")
        elif res.embed:
            await _notify_discord(player, content=f"🧠 **{uname}:** {text}", embed=res.embed)
        if data.get("speak") and player and player.voice_client and player.voice_client.is_connected() and res.voice_reply:
            asyncio.create_task(player.speak_tts(res.voice_reply, wait=False, interrupt_music=True))
        return web.json_response({"ok": True, "intent": res.intent, "reply": reply, "voice_reply": res.voice_reply})

    async def api_capabilities(_request: web.Request):
        from capabilities import CURATED_SECTIONS, discover_extra_commands
        sections = [
            {"title": t, "body": b}
            for t, b, _ in CURATED_SECTIONS
        ]
        extras = discover_extra_commands(bot)
        return web.json_response({"sections": sections, "extras": extras, "total": len(list(getattr(bot, "commands", []) or []))})

    app.router.add_get("/", index)
    app.router.add_get("/manifest.webmanifest", manifest_asset)
    app.router.add_get("/sw.js", sw_asset)
    app.router.add_get("/icons/{name}", icon_asset)
    app.router.add_get("/auth", auth_page)
    app.router.add_post("/auth", auth_submit)
    app.router.add_get("/assets/franchino.jpg", logo_asset)
    app.router.add_get("/assets/uo_outlands.png", uo_logo_asset)
    app.router.add_get("/assets/default_cover.jpg", default_cover_asset)
    app.router.add_get("/assets/uo_outlands_map.jpg", uo_map_asset)
    app.router.add_get("/assets/dj_vinyl.png", dj_vinyl_asset)
    app.router.add_get("/assets/cursors/{name}", uo_cursor_asset)
    app.router.add_get("/api/uo/map/tiles/{z}/{x}/{y}.png", uo_map_tile_proxy)
    app.router.add_get("/api/state", api_state)
    app.router.add_post("/api/play", api_play)

    async def ws_dj_handler(request: web.Request):
        """WebSocket ultra-veloce (zero overhead HTTP) per scratch manuale in diretta su Discord."""
        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(request)
        import json as _json
        async for msg in ws:
            if msg.type != web.WSMsgType.TEXT:
                continue
            try:
                data = _json.loads(msg.data)
            except Exception:
                continue
            action = (data.get("action") or "").strip().lower()
            _, player = _pick_guild_and_player(bot, player_manager, data.get("guild_id"))
            if not player:
                continue
            if action == "scratch":
                try:
                    rate = float(data.get("value") or 0.0)
                except (TypeError, ValueError):
                    continue
                if hasattr(player, "set_scratch_rate"):
                    player.set_scratch_rate(rate, hold_sec=0.45)
            elif action == "backspin":
                if hasattr(player, "trigger_backspin"):
                    player.trigger_backspin()
            elif action == "brake":
                if hasattr(player, "toggle_brake"):
                    player.toggle_brake()
            elif action == "dj_pad":
                kind = (data.get("value") or "").strip().lower()
                if hasattr(player, "play_dj_pad"):
                    asyncio.create_task(player.play_dj_pad(kind))
        return ws

    app.router.add_get("/ws/dj", ws_dj_handler)
    app.router.add_get("/api/search", api_search)
    app.router.add_get("/api/music/insights", api_music_insights)
    app.router.add_post("/api/control", api_control)
    app.router.add_post("/api/perme", api_perme)
    app.router.add_get("/api/radios", api_radios)
    app.router.add_post("/api/radio", api_radio_play)
    app.router.add_get("/api/sfx", api_sfx_list)
    app.router.add_post("/api/sfx", api_sfx_play)
    app.router.add_post("/api/sfx/upload", api_sfx_upload)
    app.router.add_post("/api/sfx/edit", api_sfx_edit)
    app.router.add_post("/api/sfx/delete", api_sfx_delete)
    app.router.add_get("/api/top", api_top)
    app.router.add_get("/api/sports", api_sports)
    app.router.add_get("/api/sports/sources", api_sports_sources)
    app.router.add_post("/api/follow", api_follow)
    app.router.add_post("/api/unfollow", api_unfollow)
    app.router.add_get("/api/uo/alerts", api_uo_alerts)
    app.router.add_post("/api/uo/alerts", api_uo_add_alert)
    app.router.add_post("/api/uo/alerts/delete", api_uo_del_alert)
    app.router.add_post("/api/uo/calc", api_uo_calc)
    app.router.add_get("/api/uo/status", api_uo_status)
    app.router.add_get("/api/uo/wiki", api_uo_wiki)
    app.router.add_get("/api/uo/builds", api_uo_builds)
    app.router.add_get("/api/uo/scripts", api_uo_scripts)
    app.router.add_get("/api/uo/vendor", api_uo_vendor)
    app.router.add_get("/api/uo/vendor/suggest", api_uo_vendor_suggest)
    app.router.add_post("/api/holiday", api_holiday)
    app.router.add_get("/api/where", api_where)
    app.router.add_post("/api/ask", api_ask)
    app.router.add_get("/api/capabilities", api_capabilities)

    from web_extras import register_extra_routes
    register_extra_routes(app, bot, player_manager, _pick_guild_and_player, _notify_discord, _make_requester)
    from smart_features import register_smart_routes
    register_smart_routes(app, bot, player_manager, _pick_guild_and_player, _notify_discord, _make_requester)
    from music_and_uo_extras import register_music_uo_routes
    register_music_uo_routes(app, bot, player_manager, _pick_guild_and_player, _notify_discord, _make_requester)
    from wiki_hub import register_wiki_routes
    register_wiki_routes(app)
    from discord_auth import register_discord_auth_routes
    register_discord_auth_routes(app)
    from citofono import register_citofono_routes
    register_citofono_routes(app, bot, player_manager, _pick_guild_and_player, _notify_discord)
    from sports_live_hub import register_sports_live_routes
    register_sports_live_routes(app)
    return app


async def start_web_ui_server(bot, player_manager, host: str = WEB_UI_HOST, port: int = WEB_UI_PORT):
    """Avvia il server aiohttp della Web UI in background nel loop del bot."""
    app = create_web_app(bot, player_manager)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    logger.info(f"📱 Franchino Web App avviata su http://{host}:{port} (URL utente: {get_web_ui_url()})")
    return runner
