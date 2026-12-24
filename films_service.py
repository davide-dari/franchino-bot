"""
films_service.py - Sezione «Film e Serie TV» della dashboard di Franchino.

Due fonti, entrambe legali:

* **TMDB** (themoviedb.org) — metadati: ricerca, di tendenza, trama, cast,
  locandine, trailer ufficiale (YouTube) e riga «dove vederlo legalmente»
  (watch providers, regione IT). Serve una API key gratuita in TMDB_API_KEY.
* **Internet Archive** (archive.org) — film di pubblico dominio con file MP4
  riproducibili direttamente nel player <video> della dashboard. Nessuna chiave.

Non c'è nessuno scraping di cataloghi di streaming non autorizzati: le fonti
sono un'API ufficiale e un archivio pubblico.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

logger = logging.getLogger("Franchino.Films")

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p"
IA_BASE = "https://archive.org"

# Impostazioni della sezione (la chiave incollata dalla dashboard finisce qui,
# con permessi 0600; il .env ha la precedenza)
SETTINGS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "films_settings.json"
)

TMDB_LANG = os.getenv("TMDB_LANGUAGE", "it-IT") or "it-IT"
TMDB_REGION = os.getenv("TMDB_REGION", "IT") or "IT"

CACHE_TTL = 600.0
NO_KEY_MESSAGE = (
    "Manca TMDB_API_KEY: crea una chiave gratuita su themoviedb.org "
    "(Impostazioni -> API), incollala in TMDB_API_KEY=... nel file .env e riavvia Franchino."
)

_HEADERS = {"User-Agent": "FranchinoBot/1.0 (dashboard film)"}
_TIMEOUT = aiohttp.ClientTimeout(total=12)

_cache: Dict[str, Tuple[float, Any]] = {}


class TmdbNotConfigured(RuntimeError):
    """Sollevata quando manca la API key di TMDB."""


# ---------------------------------------------------------------------------
# Configurazione
# ---------------------------------------------------------------------------

def tmdb_api_key() -> str:
    """Chiave TMDB: prima dall'ambiente (.env), poi da data/films_settings.json
    (quella incollata dalla dashboard)."""
    env_key = (os.getenv("TMDB_API_KEY") or "").strip()
    if env_key:
        return env_key
    try:
        return str(_load_settings().get("tmdb_api_key") or "").strip()
    except Exception:
        return ""


def key_source() -> str:
    if (os.getenv("TMDB_API_KEY") or "").strip():
        return "env"
    try:
        if str(_load_settings().get("tmdb_api_key") or "").strip():
            return "settings"
    except Exception:
        pass
    return "none"


def _load_settings() -> Dict[str, Any]:
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as exc:
        logger.debug("Impostazioni film non leggibili: %s", exc)
        return {}


def _save_settings(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    tmp_path = SETTINGS_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, SETTINGS_PATH)


async def _validate_key(candidate: str) -> None:
    """Verifica la chiave su TMDB (/configuration): solleva se non valida."""
    await _get_json(f"{TMDB_BASE}/configuration", {"api_key": candidate})


async def set_api_key(candidate: str) -> Dict[str, Any]:
    """Valida e salva la chiave incollata dalla dashboard (nessun riavvio)."""
    key = (candidate or "").strip()
    if not key:
        raise ValueError("Chiave vuota")
    try:
        await _validate_key(key)
    except Exception as exc:
        raise ValueError(
            "Chiave TMDB non valida o non raggiungibile: controlla di aver copiato "
            "la 'API Key (v3 auth)' da themoviedb.org e riprova."
        ) from exc

    settings = _load_settings()
    settings["tmdb_api_key"] = key
    _save_settings(settings)
    _cache.clear()
    return status()


def clear_api_key() -> Dict[str, Any]:
    settings = _load_settings()
    settings.pop("tmdb_api_key", None)
    try:
        _save_settings(settings)
    except Exception:
        pass
    _cache.clear()
    return status()


def is_configured() -> bool:
    return bool(tmdb_api_key())


def status() -> Dict[str, Any]:
    configured = is_configured()
    return {
        "configured": configured,
        "source": key_source(),
        "message": None if configured else NO_KEY_MESSAGE,
        "language": TMDB_LANG,
        "region": TMDB_REGION,
        "sources": ["tmdb", "internet_archive"],
    }


# ---------------------------------------------------------------------------
# Cache in memoria (TTL) e HTTP
# ---------------------------------------------------------------------------

def _cache_get(key: str) -> Any:
    hit = _cache.get(key)
    if hit and (time.monotonic() - hit[0]) < CACHE_TTL:
        return hit[1]
    return None


def _cache_put(key: str, value: Any) -> None:
    if len(_cache) > 300:
        _cache.clear()
    _cache[key] = (time.monotonic(), value)


async def _get_json(url: str, params: Any = None) -> Dict[str, Any]:
    async with aiohttp.ClientSession(timeout=_TIMEOUT, headers=_HEADERS) as session:
        async with session.get(url, params=params) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(f"HTTP {resp.status} da {url}: {body[:200]}")
            return await resp.json(content_type=None)


# ---------------------------------------------------------------------------
# TMDB
# ---------------------------------------------------------------------------

def _img(path: Optional[str], size: str = "w342") -> Optional[str]:
    return f"{TMDB_IMG}/{size}{path}" if path else None


async def _tmdb(path: str, **params: Any) -> Dict[str, Any]:
    if not is_configured():
        raise TmdbNotConfigured(NO_KEY_MESSAGE)
    query = {"api_key": tmdb_api_key(), "language": TMDB_LANG}
    query.update({k: v for k, v in params.items() if v is not None})
    return await _get_json(f"{TMDB_BASE}/{path}", query)


def _kind_of(raw: Dict[str, Any], kind: Optional[str] = None) -> Optional[str]:
    effective = kind or raw.get("media_type")
    if effective in ("movie", "tv"):
        return effective
    if effective is not None:
        # es. media_type "person" negli search/multi: non è un film né una serie
        return None
    # media_type assente (es. /movie/{id}): deduci dai campi presenti
    if raw.get("title") or raw.get("release_date"):
        return "movie"
    if raw.get("name") or raw.get("first_air_date"):
        return "tv"
    return None


def _norm_tmdb(raw: Dict[str, Any], kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    real_kind = _kind_of(raw, kind)
    if real_kind is None:
        return None
    title = raw.get("title") or raw.get("name") or ""
    date = raw.get("release_date") or raw.get("first_air_date") or ""
    vote = raw.get("vote_average")
    return {
        "kind": real_kind,
        "id": raw.get("id"),
        "title": title,
        "year": (date or "")[:4],
        "poster": _img(raw.get("poster_path")),
        "backdrop": _img(raw.get("backdrop_path"), "w780"),
        "overview": (raw.get("overview") or "").strip(),
        "rating": round(float(vote), 1) if vote else None,
        "source": "tmdb",
    }


async def trending(kind: str = "all", limit: int = 24) -> List[Dict[str, Any]]:
    kind = kind if kind in ("movie", "tv") else "all"
    key = f"trending:{kind}:{limit}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = await _tmdb(f"trending/{kind}/week")
    items: List[Dict[str, Any]] = []
    for raw in data.get("results") or []:
        norm = _norm_tmdb(raw)
        if norm:
            items.append(norm)
        if len(items) >= limit:
            break
    _cache_put(key, items)
    return items


async def search(query: str, kind: str = "all", limit: int = 24) -> List[Dict[str, Any]]:
    query = (query or "").strip()
    if not query:
        return []
    kind = kind if kind in ("movie", "tv") else "all"
    key = f"search:{kind}:{query.lower()}:{limit}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    if kind == "all":
        data = await _tmdb("search/multi", query=query, include_adult="false")
    else:
        data = await _tmdb(f"search/{kind}", query=query, include_adult="false")

    items: List[Dict[str, Any]] = []
    for raw in data.get("results") or []:
        norm = _norm_tmdb(raw)
        if norm:
            items.append(norm)
        if len(items) >= limit:
            break
    _cache_put(key, items)
    return items


# Elenchi "stile Netflix" della home (tutti da TMDB, nessuna chiave in più)
LISTS: Dict[str, Tuple[str, Optional[str]]] = {
    "trending": ("trending/all/week", None),
    "now_playing": ("movie/now_playing", "movie"),
    "popular_movies": ("movie/popular", "movie"),
    "on_the_air": ("tv/on_the_air", "tv"),
    "popular_tv": ("tv/popular", "tv"),
}


async def fetch_list(name: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Una delle righe della home: trending, now_playing, popular_movies, on_the_air, popular_tv."""
    name = (name or "trending").strip().lower()
    if name not in LISTS:
        raise ValueError(f"Elenco sconosciuto: {name}")
    path, kind = LISTS[name]
    key = f"list:{name}:{limit}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = await _tmdb(path)
    items: List[Dict[str, Any]] = []
    for raw in data.get("results") or []:
        norm = _norm_tmdb(raw, kind)
        if norm:
            items.append(norm)
        if len(items) >= limit:
            break
    _cache_put(key, items)
    return items


async def seasons(tv_id: Any) -> List[Dict[str, Any]]:
    """Stagioni di una serie (dati TMDB)."""
    tv_id = str(tv_id or "").strip()
    if not tv_id:
        raise ValueError("id serie mancante")
    key = f"seasons:{tv_id}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = await _tmdb(f"tv/{tv_id}")
    out: List[Dict[str, Any]] = []
    for season in data.get("seasons") or []:
        if not isinstance(season, dict):
            continue
        number = season.get("season_number")
        if number is None or int(number) <= 0:
            continue
        out.append({
            "season": int(number),
            "name": season.get("name") or f"Stagione {number}",
            "episodes": season.get("episode_count") or 0,
            "year": (season.get("air_date") or "")[:4],
            "poster": _img(season.get("poster_path"), "w185"),
        })
    _cache_put(key, out)
    return out


async def episodes(tv_id: Any, season: Any) -> List[Dict[str, Any]]:
    """Episodi di una stagione (dati TMDB, solo informazioni)."""
    tv_id = str(tv_id or "").strip()
    if not tv_id:
        raise ValueError("id serie mancante")
    try:
        season_number = int(season)
    except (TypeError, ValueError):
        raise ValueError("stagione non valida")
    key = f"episodes:{tv_id}:{season_number}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = await _tmdb(f"tv/{tv_id}/season/{season_number}")
    out: List[Dict[str, Any]] = []
    for ep in data.get("episodes") or []:
        if not isinstance(ep, dict):
            continue
        out.append({
            "episode": ep.get("episode_number"),
            "name": ep.get("name") or f"Episodio {ep.get('episode_number')}",
            "overview": (ep.get("overview") or "").strip(),
            "runtime": ep.get("runtime"),
            "air_date": ep.get("air_date") or "",
        })
    _cache_put(key, out)
    return out


def _providers(bucket: Any) -> List[Dict[str, Any]]:
    if not isinstance(bucket, list):
        return []
    out = []
    for p in bucket:
        if not isinstance(p, dict):
            continue
        out.append({
            "name": p.get("provider_name") or "",
            "logo": _img(p.get("logo_path"), "w92"),
        })
    return out


async def detail(kind: str, tmdb_id: Any) -> Dict[str, Any]:
    kind = "tv" if kind == "tv" else "movie"
    tmdb_id = str(tmdb_id or "").strip()
    if not tmdb_id:
        raise ValueError("id mancante")
    key = f"detail:{kind}:{tmdb_id}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    data = await _tmdb(f"{kind}/{tmdb_id}", append_to_response="credits,videos,watch/providers")
    base = _norm_tmdb(data, kind) or {"kind": kind, "id": tmdb_id}

    cast = [
        {
            "name": member.get("name") or "",
            "role": member.get("character") or "",
            "photo": _img(member.get("profile_path"), "w185"),
        }
        for member in ((data.get("credits") or {}).get("cast") or [])[:12]
    ]

    videos = ((data.get("videos") or {}).get("results")) or []
    trailer = None
    for video in videos:
        if video.get("site") == "YouTube" and video.get("type") in ("Trailer", "Teaser"):
            trailer = video.get("key")
            break
    if not trailer:
        for video in videos:
            if video.get("site") == "YouTube":
                trailer = video.get("key")
                break

    region_data = (((data.get("watch/providers") or {}).get("results")) or {}).get(TMDB_REGION) or {}
    providers = {
        "link": region_data.get("link"),
        "flatrate": _providers(region_data.get("flatrate")),
        "free": _providers(region_data.get("free")),
        "rent": _providers(region_data.get("rent")),
        "buy": _providers(region_data.get("buy")),
    }

    genres = [g.get("name") for g in (data.get("genres") or []) if isinstance(g, dict) and g.get("name")]

    result = dict(base)
    result.update({
        "genres": genres,
        "cast": cast,
        "trailer_youtube": trailer,
        "providers": providers,
        "runtime": data.get("runtime"),
        "seasons": data.get("number_of_seasons"),
        "episodes": data.get("number_of_episodes"),
        "tmdb_url": f"https://www.themoviedb.org/{kind}/{tmdb_id}",
        "tagline": data.get("tagline") or "",
    })
    _cache_put(key, result)
    return result


# ---------------------------------------------------------------------------
# Internet Archive (film di pubblico dominio, riproducibili nel <video>)
# ---------------------------------------------------------------------------

_IA_COLLECTION_FILTER = (
    "mediatype:movies AND "
    "(collection:feature_films OR collection:moviesandfilms OR collection:publicmovies)"
)


def _first(value: Any, default: Any = "") -> Any:
    if isinstance(value, list):
        return value[0] if value else default
    return value if value is not None else default


async def archive_search(query: str = "", limit: int = 24) -> List[Dict[str, Any]]:
    query = (query or "").strip()
    limit = max(1, min(48, int(limit)))
    key = f"ia:{query.lower()}:{limit}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    q = _IA_COLLECTION_FILTER if not query else f"({_IA_COLLECTION_FILTER}) AND ({query})"
    params: List[Tuple[str, str]] = [
        ("q", q),
        ("fl[]", "identifier"),
        ("fl[]", "title"),
        ("fl[]", "year"),
        ("fl[]", "downloads"),
        ("rows", str(limit)),
        ("page", "1"),
        ("output", "json"),
        ("sort[]", "downloads desc"),
    ]
    data = await _get_json(f"{IA_BASE}/advancedsearch.php", params)
    docs = ((data.get("response") or {}).get("docs")) or []

    items: List[Dict[str, Any]] = []
    for doc in docs:
        identifier = _first(doc.get("identifier"))
        if not identifier:
            continue
        items.append({
            "identifier": identifier,
            "title": _first(doc.get("title"), identifier),
            "year": str(_first(doc.get("year"), "") or ""),
            "thumb": f"{IA_BASE}/services/img/{identifier}",
            "downloads": int(_first(doc.get("downloads"), 0) or 0),
            "page": f"{IA_BASE}/details/{identifier}",
            "source": "archive",
        })
    _cache_put(key, items)
    return items


async def archive_stream(identifier: str) -> Dict[str, Any]:
    identifier = (identifier or "").strip()
    if not identifier:
        raise ValueError("identificatore mancante")
    key = f"ia_stream:{identifier}"
    cached = _cache_get(key)
    if cached is not None:
        return cached

    meta = await _get_json(f"{IA_BASE}/metadata/{identifier}")
    files = meta.get("files") or []

    candidates: List[Tuple[int, int, str, str]] = []
    for f in files:
        if not isinstance(f, dict):
            continue
        name = f.get("name") or ""
        low = name.lower()
        if not low.endswith((".mp4", ".webm", ".ogv", ".m4v")):
            continue
        fmt = (f.get("format") or "").lower()
        raw_size = str(f.get("size") or "")
        size = int(raw_size) if raw_size.isdigit() else 0
        rank = 0
        if low.endswith(".mp4"):
            rank += 2
        if "h.264" in fmt or "mpeg4" in fmt or "512kb" in fmt:
            rank += 1
        candidates.append((rank, size, name, fmt))

    if not candidates:
        raise ValueError("Nessun file video riproducibile in questo elemento dell'archivio")

    candidates.sort(key=lambda c: (-c[0], c[1]))
    best_rank, best_size, best_name, best_format = candidates[0]
    quoted = urllib.parse.quote(best_name)
    result = {
        "ok": True,
        "identifier": identifier,
        "url": f"{IA_BASE}/download/{identifier}/{quoted}",
        "filename": best_name,
        "format": best_format,
        "size": best_size,
        "page": f"{IA_BASE}/details/{identifier}",
        "alternatives": [c[2] for c in candidates[:4]],
    }
    _cache_put(key, result)
    return result
