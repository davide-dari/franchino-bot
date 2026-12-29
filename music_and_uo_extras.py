"""
music_and_uo_extras.py - Extra Musica/Audio & UO Outlands/Gaming
================================================================
Musica & Audio:
  1. Testi sincronizzati (Lyrics) in diretta via LRCLIB (`GET /api/music/lyrics`)
  2. Sleep Timer & Fade-Out (`GET /api/music/sleep`, `POST /api/music/sleep`, `POST /api/music/sleep/cancel`)
  3. Vote-Skip democratico (`GET /api/music/voteskip`, `POST /api/music/voteskip`)

UO Outlands & Gaming:
  4. Registro Bottino / Split Loot di Gruppo (`GET/POST /api/uo/loot`, `POST /api/uo/loot/delete`)
  5. Timer Dungeon / Champion Spawn condivisi (`GET/POST /api/uo/spawns`, `POST /api/uo/spawns/delete`)
  6. Diario / Note condivise di Gilda (`GET/POST /api/uo/notes`, `POST /api/uo/notes/delete`)
"""

import asyncio
import json
import logging
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import aiohttp
from aiohttp import web

logger = logging.getLogger("Franchino.MusicUOExtras")

DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
LOOT_FILE = os.path.join(DATA_DIR, "uo_loot_log.json")
SPAWNS_FILE = os.path.join(DATA_DIR, "uo_spawn_timers.json")
NOTES_FILE = os.path.join(DATA_DIR, "uo_guild_notes.json")

# Stato in memoria per Sleep Timer e Vote-Skip (per guild)
_SLEEP_TIMERS: Dict[str, Dict[str, Any]] = {}
_VOTE_SKIPS: Dict[str, Dict[str, Any]] = {}
_SPAWN_TASKS: Dict[str, asyncio.Task] = {}
_LYRICS_CACHE: Dict[str, Tuple[Dict[str, Any], float]] = {}
_LYRICS_CACHE_TTL = 3600.0

# Preset spawn timer rapidi UO Outlands
SPAWN_PRESETS = [
    {"key": "miniboss", "label": "Mini-Boss", "minutes": 30, "emoji": "💀"},
    {"key": "shrine", "label": "Shrine Corrupted", "minutes": 45, "emoji": "⛩️"},
    {"key": "boss", "label": "Dungeon Boss", "minutes": 60, "emoji": "🐉"},
    {"key": "omni", "label": "Omni Boss", "minutes": 90, "emoji": "👑"},
    {"key": "idoc", "label": "IDOC Check", "minutes": 120, "emoji": "🏚️"},
]


def _load_json(path: str, default: Any) -> Any:
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return default


def _save_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


_LYRICS_NOISE_BRACKETS = re.compile(
    r"\s*[\(\[\{][^)\]\}]*(?:"
    r"official|ufficiale|video|audio|lyrics?|testo|testi|karaoke|sub\s*ita|traduzione|"
    r"hd|4k|8k|hq|mv|visualizer|remaster(?:ed)?|live|acoustic|acustic[oa]|"
    r"radio\s*edit|extended|mix|version|clip|prod\.?|feat\.?|ft\.?|explicit|clean|"
    r"sanremo|full\s*album|bonus\s*track|original|lyric\s*video|music\s*video"
    r")[^)\]\}]*[\)\]\}]",
    flags=re.IGNORECASE,
)
_LYRICS_FEAT_TAIL = re.compile(r"\s+(?:feat\.?|ft\.?|with|featuring)\s+.*$", flags=re.IGNORECASE)
_LYRICS_PIPE_TAIL = re.compile(r"\s*[|｜]\s*.*$")
_LYRICS_MULTI_SPACE = re.compile(r"\s+")


def _clean_song_query(title: str) -> str:
    t = str(title or "").strip()
    if not t:
        return ""
    t = _LYRICS_PIPE_TAIL.sub("", t)
    for _ in range(3):
        nt = _LYRICS_NOISE_BRACKETS.sub("", t)
        if nt == t:
            break
        t = nt
    t = re.sub(r"\s*(?:official\s*(?:music\s*)?video|video\s*ufficiale|lyric\s*video|testo\s*ufficiale|lyrics?|testo)\s*$", "", t, flags=re.IGNORECASE)
    t = t.replace('"', "").replace("“", "").replace("”", "")
    t = _LYRICS_MULTI_SPACE.sub(" ", t).strip(" -–—:;,.")
    return t


def _split_artist_track(cleaned: str) -> Tuple[str, str]:
    """Estrae (artist, track) da titoli tipo 'Artista - Titolo'."""
    for sep in (" - ", " – ", " — "):
        if sep in cleaned:
            left, right = cleaned.split(sep, 1)
            artist = _LYRICS_FEAT_TAIL.sub("", left).strip(" -–—:;,.")
            track = _LYRICS_FEAT_TAIL.sub("", right).strip(" -–—:;,.")
            if artist and track:
                return artist, track
    return "", _LYRICS_FEAT_TAIL.sub("", cleaned).strip()


def _pick_best_lrclib(results: List[Dict[str, Any]], duration: Optional[float] = None) -> Dict[str, Any]:
    """Sceglie il miglior risultato LRCLIB preferendo syncedLyrics e durata più vicina."""
    def _score(r: Dict[str, Any]) -> Tuple[int, float]:
        has_synced = 2 if (r.get("syncedLyrics") or "").strip() else (1 if (r.get("plainLyrics") or "").strip() else 0)
        if duration and duration > 0 and isinstance(r.get("duration"), (int, float)):
            diff = abs(float(r["duration"]) - float(duration))
        else:
            diff = 0.0
        return (-has_synced, diff)

    return min(results, key=_score)


def _format_lrclib_hit(best: Dict[str, Any], fallback_title: str) -> Dict[str, Any]:
    synced = _parse_lrc(best.get("syncedLyrics") or "")
    plain = (best.get("plainLyrics") or "").strip()
    return {
        "ok": True,
        "track": best.get("trackName") or fallback_title,
        "artist": best.get("artistName") or "",
        "synced": synced,
        "plain": plain,
        "source": "LRCLIB" if synced else "LRCLIB (testo)",
    }


def _parse_lrc(lrc_text: str) -> List[Dict[str, Any]]:
    lines = []
    for raw in (lrc_text or "").splitlines():
        m = re.match(r"\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)", raw.strip())
        if m:
            sec = int(m.group(1)) * 60 + float(m.group(2))
            txt = m.group(3).strip()
            if txt:
                lines.append({"time": round(sec, 2), "text": txt})
    return lines


async def fetch_lyrics_lrclib(title: str, duration: Optional[float] = None) -> Dict[str, Any]:
    clean = _clean_song_query(title)
    if not clean:
        return {"ok": False, "error": "Nessun brano in riproduzione"}

    cache_key = clean.lower()
    cached = _LYRICS_CACHE.get(cache_key)
    if cached and (time.time() - cached[1]) < _LYRICS_CACHE_TTL:
        return cached[0]

    artist, track = _split_artist_track(clean)
    headers = {"User-Agent": "FranchinoBot/2.0 (https://franchino-app.duckdns.org)"}
    timeout = aiohttp.ClientTimeout(total=8.0)
    search_queries: List[str] = []
    if artist and track:
        search_queries.append(f"{artist} {track}")
    flat_clean = re.sub(r"[-–—]+", " ", clean)
    flat_clean = _LYRICS_MULTI_SPACE.sub(" ", flat_clean).strip()
    if flat_clean and flat_clean not in search_queries:
        search_queries.append(flat_clean)
    if track and track not in search_queries:
        search_queries.append(track)

    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            # 1) Match esatto su LRCLIB (/api/get) se abbiamo artista + titolo
            if artist and track:
                params: Dict[str, Any] = {"artist_name": artist, "track_name": track}
                if duration and duration > 0:
                    params["duration"] = int(round(duration))
                try:
                    async with session.get("https://lrclib.net/api/get", params=params) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            if isinstance(data, dict) and ((data.get("syncedLyrics") or "").strip() or (data.get("plainLyrics") or "").strip()):
                                out = _format_lrclib_hit(data, track or clean)
                                _cache_lyrics(cache_key, out)
                                return out
                except Exception:
                    pass

            # 2) Ricerca multi-query su LRCLIB (/api/search)
            best_plain_only: Optional[Dict[str, Any]] = None
            for sq in search_queries:
                try:
                    async with session.get("https://lrclib.net/api/search", params={"q": sq}) as resp:
                        if resp.status != 200:
                            continue
                        results = await resp.json()
                        if not isinstance(results, list) or not results:
                            continue
                        valid = [
                            r for r in results
                            if isinstance(r, dict) and ((r.get("syncedLyrics") or "").strip() or (r.get("plainLyrics") or "").strip())
                        ]
                        if not valid:
                            continue
                        best = _pick_best_lrclib(valid, duration=duration)
                        out = _format_lrclib_hit(best, track or clean)
                        if out["synced"]:
                            _cache_lyrics(cache_key, out)
                            return out
                        if best_plain_only is None and out["plain"]:
                            best_plain_only = out
                except Exception:
                    continue

            if best_plain_only:
                _cache_lyrics(cache_key, best_plain_only)
                return best_plain_only

            # 3) Fallback automatico a lyrics.ovh se abbiamo artista + titolo
            if artist and track:
                try:
                    ovh_url = f"https://api.lyrics.ovh/v1/{quote(artist)}/{quote(track)}"
                    async with session.get(ovh_url) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            plain = (data.get("lyrics") or "").strip() if isinstance(data, dict) else ""
                            if plain:
                                out = {
                                    "ok": True,
                                    "track": track,
                                    "artist": artist,
                                    "synced": [],
                                    "plain": plain,
                                    "source": "lyrics.ovh",
                                }
                                _cache_lyrics(cache_key, out)
                                return out
                except Exception:
                    pass

            return {"ok": False, "error": f"Nessun testo trovato per '{clean}'"}
    except Exception as e:
        logger.debug(f"Errore fetch lyrics '{clean}': {e}")
        return {"ok": False, "error": "Servizio testi temporaneamente non disponibile"}


def _cache_lyrics(key: str, payload: Dict[str, Any]) -> None:
    if len(_LYRICS_CACHE) > 128:
        oldest = sorted(_LYRICS_CACHE.keys(), key=lambda k: _LYRICS_CACHE[k][1])[:32]
        for k in oldest:
            _LYRICS_CACHE.pop(k, None)
    _LYRICS_CACHE[key] = (payload, time.time())


def register_music_uo_routes(
    app: web.Application,
    bot: Any,
    player_manager: Any,
    pick_guild_and_player: Any,
    notify_discord: Any,
    make_requester: Any,
) -> None:
    # ==================================================================
    # 1. 🎤 TESTI SINCRONIZZATI (LYRICS)
    # ==================================================================
    async def api_music_lyrics(request: web.Request):
        q = (request.query.get("q") or "").strip()
        duration: Optional[float] = None
        raw_dur = (request.query.get("duration") or "").strip()
        if raw_dur:
            try:
                d_val = float(raw_dur)
                if d_val > 0:
                    duration = d_val
            except Exception:
                pass
        if not q or duration is None:
            _, player = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
            if player and getattr(player, "current", None):
                if not q:
                    q = getattr(player.current, "title", "") or ""
                if duration is None:
                    cur_dur = getattr(player.current, "duration", None)
                    if isinstance(cur_dur, (int, float)) and cur_dur > 0:
                        duration = float(cur_dur)
        if not q:
            return web.json_response({"ok": False, "error": "Nessun brano in onda"})
        res = await fetch_lyrics_lrclib(q, duration=duration)
        return web.json_response(res)

    # ==================================================================
    # 2. 🌙 SLEEP TIMER & FADE-OUT
    # ==================================================================
    def _sleep_status(gid: str) -> Dict[str, Any]:
        info = _SLEEP_TIMERS.get(gid)
        if not info:
            return {"active": False, "remaining_sec": 0, "minutes": 0}
        rem = max(0, int(info["end_at"] - time.time()))
        if rem <= 0:
            _SLEEP_TIMERS.pop(gid, None)
            return {"active": False, "remaining_sec": 0, "minutes": 0}
        return {"active": True, "remaining_sec": rem, "minutes": info["minutes"], "set_by": info.get("set_by", "")}

    async def api_music_sleep_get(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"ok": True, **_sleep_status(gid)})

    async def api_music_sleep_set(request: web.Request):
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        minutes = max(1.0, min(360.0, float(data.get("minutes") or 30)))
        set_by = (data.get("user_name") or "Console").strip()[:40]

        prev = _SLEEP_TIMERS.pop(gid, None)
        if prev and prev.get("task"):
            prev["task"].cancel()

        total_sec = minutes * 60.0
        fade_sec = min(15.0, max(3.0, total_sec * 0.25))
        end_at = time.time() + total_sec

        async def _sleep_runner():
            try:
                await asyncio.sleep(max(0.0, total_sec - fade_sec))
                if player and player.is_playing():
                    orig_vol = float(getattr(player, "volume", 0.6))
                    steps = 8
                    for i in range(steps):
                        new_vol = max(0.0, orig_vol * (1.0 - (i + 1) / steps))
                        try:
                            await player.set_volume(new_vol)
                        except Exception:
                            pass
                        await asyncio.sleep(fade_sec / steps)
                    try:
                        await player.stop()
                    except Exception:
                        pass
                    try:
                        await player.set_volume(orig_vol)
                    except Exception:
                        pass
                await notify_discord(player, f"🌙 **Sleep Timer completato** ({int(minutes)} min): musica spenta con fade-out!")
                try:
                    from smart_features import push_notification
                    push_notification("🌙 Sleep Timer", "Musica fermata con fade-out.", kind="music")
                except Exception:
                    pass
            except asyncio.CancelledError:
                pass
            finally:
                _SLEEP_TIMERS.pop(gid, None)

        task = asyncio.get_running_loop().create_task(_sleep_runner())
        _SLEEP_TIMERS[gid] = {"end_at": end_at, "minutes": minutes, "set_by": set_by, "task": task}
        await notify_discord(player, f"🌙 **{set_by}** ha attivato lo **Sleep Timer**: fade-out tra **{int(minutes)} min**!")
        return web.json_response({"ok": True, **_sleep_status(gid)})

    async def api_music_sleep_cancel(request: web.Request):
        data = await request.json() if request.can_read_body else {}
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        prev = _SLEEP_TIMERS.pop(gid, None)
        if prev and prev.get("task"):
            prev["task"].cancel()
        return web.json_response({"ok": True, "active": False, "remaining_sec": 0})

    # ==================================================================
    # 3. ⏭️ VOTE-SKIP DEMOCRATICO
    # ==================================================================
    def _voteskip_state(gid: str, player: Any) -> Dict[str, Any]:
        cur = getattr(player, "current", None) if player else None
        cur_title = getattr(cur, "title", "") if cur else ""
        humans = 0
        if player and getattr(player, "voice_client", None) and getattr(player.voice_client, "channel", None):
            humans = len([m for m in player.voice_client.channel.members if not getattr(m, "bot", False)])
        needed = max(1, (humans // 2) + 1) if humans > 0 else 1
        st = _VOTE_SKIPS.get(gid)
        if not st or st.get("track") != cur_title:
            return {"track": cur_title, "votes": [], "count": 0, "needed": needed, "humans": humans}
        return {"track": cur_title, "votes": list(st["votes"]), "count": len(st["votes"]), "needed": needed, "humans": humans}

    async def api_music_voteskip_get(request: web.Request):
        guild, player = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"ok": True, **_voteskip_state(gid, player)})

    async def api_music_voteskip_vote(request: web.Request):
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not player or not getattr(player, "current", None):
            return web.json_response({"ok": False, "error": "Nessun brano in riproduzione"}, status=400)
        gid = str(guild.id) if guild else "default"
        voter = (data.get("user_name") or "Ospite").strip()[:40]
        cur_title = getattr(player.current, "title", "") or ""
        st = _VOTE_SKIPS.get(gid)
        if not st or st.get("track") != cur_title:
            st = {"track": cur_title, "votes": set()}
            _VOTE_SKIPS[gid] = st
        st["votes"].add(voter)
        info = _voteskip_state(gid, player)
        skipped = False
        if info["count"] >= info["needed"]:
            _VOTE_SKIPS.pop(gid, None)
            skipped = True
            await player.skip()
            await notify_discord(player, f"⏭️ **Vote-Skip approvato** ({info['count']}/{info['needed']})! Passo al prossimo brano.")
        else:
            await notify_discord(player, f"🗳️ **{voter}** ha votato per skippare ({info['count']}/{info['needed']}).")
        return web.json_response({"ok": True, "skipped": skipped, **info})

    # ==================================================================
    # 4. 💰 REGISTRO BOTTINO / SPLIT LOOT DI GRUPPO (UO OUTLANDS)
    # ==================================================================
    def _guild_loot(gid: str) -> List[Dict[str, Any]]:
        return _load_json(LOOT_FILE, {}).get(gid, [])

    def _save_guild_loot(gid: str, items: List[Dict[str, Any]]) -> None:
        all_d = _load_json(LOOT_FILE, {})
        all_d[gid] = items[:40]
        _save_json(LOOT_FILE, all_d)

    async def api_uo_loot_list(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"ok": True, "entries": _guild_loot(gid)})

    async def api_uo_loot_add(request: web.Request):
        import discord
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        dungeon = (data.get("dungeon") or "Dungeon Run").strip()[:60]
        gold = max(0, int(data.get("gold") or 0))
        items_val = max(0, int(data.get("items_value") or 0))
        players = max(1, min(40, int(data.get("players") or 1)))
        notes = (data.get("notes") or "").strip()[:200]
        created_by = (data.get("user_name") or "Gilda").strip()[:40]
        total = gold + items_val
        per_player = total // players
        entry = {
            "id": uuid.uuid4().hex[:8],
            "dungeon": dungeon,
            "gold": gold,
            "items_value": items_val,
            "total": total,
            "players": players,
            "per_player": per_player,
            "notes": notes,
            "created_by": created_by,
            "created_at": int(time.time()),
        }
        entries = _guild_loot(gid)
        entries.insert(0, entry)
        _save_guild_loot(gid, entries)
        desc = (
            f"Oro: **{gold:,} gp**\n"
            f"Stima item: **{items_val:,} gp**\n"
            f"Totale: **{total:,} gp** ÷ **{players}** player\n"
            f"➡️ Quota a testa: **`{per_player:,} gp`**"
        )
        if notes:
            desc += f"\n📝 {notes}"
        emb = discord.Embed(title=f"💰 Split Loot: {dungeon}", description=desc, color=0xF1C40F)
        await notify_discord(player, embed=emb)
        return web.json_response({"ok": True, "entry": entry, "entries": entries})

    async def api_uo_loot_delete(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        eid = (data.get("id") or "").strip()
        entries = [e for e in _guild_loot(gid) if e["id"] != eid]
        _save_guild_loot(gid, entries)
        return web.json_response({"ok": True, "entries": entries})

    # ==================================================================
    # 5. 🐉 TIMER DUNGEON / CHAMPION SPAWN CONDIVISI
    # ==================================================================
    def _guild_spawns(gid: str) -> List[Dict[str, Any]]:
        now = time.time()
        all_s = _load_json(SPAWNS_FILE, {})
        active = [s for s in all_s.get(gid, []) if float(s.get("fire_at", 0)) > now - 10]
        if len(active) != len(all_s.get(gid, [])):
            all_s[gid] = active
            _save_json(SPAWNS_FILE, all_s)
        return active

    def _save_guild_spawns(gid: str, items: List[Dict[str, Any]]) -> None:
        all_s = _load_json(SPAWNS_FILE, {})
        all_s[gid] = items[:30]
        _save_json(SPAWNS_FILE, all_s)

    async def api_uo_spawns_list(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"ok": True, "presets": SPAWN_PRESETS, "spawns": _guild_spawns(gid)})

    async def api_uo_spawns_add(request: web.Request):
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        label = (data.get("label") or "Dungeon Boss").strip()[:60]
        minutes = max(1.0, min(1440.0, float(data.get("minutes") or 60)))
        emoji = (data.get("emoji") or "🐉").strip()[:4]
        created_by = (data.get("user_name") or "Gilda").strip()[:40]
        secs = minutes * 60.0
        entry = {
            "id": uuid.uuid4().hex[:8],
            "label": label,
            "emoji": emoji,
            "minutes": int(minutes),
            "created_by": created_by,
            "fire_at": time.time() + secs,
        }
        items = _guild_spawns(gid)
        items.append(entry)
        items.sort(key=lambda x: x["fire_at"])
        _save_guild_spawns(gid, items)

        async def _spawn_runner():
            try:
                await asyncio.sleep(secs)
                cur = [s for s in _guild_spawns(gid) if s["id"] != entry["id"]]
                _save_guild_spawns(gid, cur)
                await notify_discord(player, f"{emoji} **RESPAWN PRONTO!** **{label}** è di nuovo attivo!")
                try:
                    from smart_features import push_notification
                    push_notification(f"{emoji} Spawn UO Ready!", label, kind="uo")
                except Exception:
                    pass
                if player and getattr(player, "voice_client", None) and player.voice_client.is_connected():
                    asyncio.create_task(player.speak_tts(f"Attenzione gilda! Respawn pronto per {label}!", wait=False, interrupt_music=True))
            except asyncio.CancelledError:
                pass
            finally:
                _SPAWN_TASKS.pop(entry["id"], None)

        _SPAWN_TASKS[entry["id"]] = asyncio.get_running_loop().create_task(_spawn_runner())
        await notify_discord(player, f"{emoji} **{created_by}** ha avviato timer spawn **{label}** ({int(minutes)} min)!")
        return web.json_response({"ok": True, "spawn": entry, "spawns": _guild_spawns(gid)})

    async def api_uo_spawns_delete(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        sid = (data.get("id") or "").strip()
        t = _SPAWN_TASKS.pop(sid, None)
        if t:
            t.cancel()
        items = [s for s in _guild_spawns(gid) if s["id"] != sid]
        _save_guild_spawns(gid, items)
        return web.json_response({"ok": True, "spawns": items})

    # ==================================================================
    # 6. 📓 DIARIO / NOTE CONDIVISE DI GILDA
    # ==================================================================
    def _guild_notes(gid: str) -> List[Dict[str, Any]]:
        return _load_json(NOTES_FILE, {}).get(gid, [])

    def _save_guild_notes(gid: str, notes: List[Dict[str, Any]]) -> None:
        all_n = _load_json(NOTES_FILE, {})
        all_n[gid] = notes[:60]
        _save_json(NOTES_FILE, all_n)

    async def api_uo_notes_list(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"ok": True, "notes": _guild_notes(gid)})

    async def api_uo_notes_add(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        title = (data.get("title") or "").strip()[:80]
        body = (data.get("body") or "").strip()[:600]
        category = (data.get("category") or "Generale").strip()[:24]
        author = (data.get("user_name") or "Gilda").strip()[:40]
        if not title and not body:
            return web.json_response({"ok": False, "error": "Inserisci titolo o contenuto"}, status=400)
        note = {
            "id": uuid.uuid4().hex[:8],
            "title": title or category,
            "body": body,
            "category": category,
            "author": author,
            "created_at": int(time.time()),
        }
        notes = _guild_notes(gid)
        notes.insert(0, note)
        _save_guild_notes(gid, notes)
        return web.json_response({"ok": True, "note": note, "notes": notes})

    async def api_uo_notes_delete(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        nid = (data.get("id") or "").strip()
        notes = [n for n in _guild_notes(gid) if n["id"] != nid]
        _save_guild_notes(gid, notes)
        return web.json_response({"ok": True, "notes": notes})

    # ==================================================================
    # 7. 🏰 STATO LIVE SHARD PRIVATO "UO FRANCHINO" (ModernUO + WS bridge)
    # ==================================================================
    async def api_uo_franchino_status(request: web.Request):
        port = int(os.getenv("UO_SHARD_PORT", "2593"))
        env_host = (os.getenv("UO_SHARD_HOST") or "").strip()
        candidates = [h for h in (env_host, "172.17.0.1", "129.152.26.163", "127.0.0.1") if h]
        online = False
        latency_ms: Optional[float] = None
        for host in candidates:
            t0 = time.perf_counter()
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=1.5)
                latency_ms = round((time.perf_counter() - t0) * 1000, 1)
                online = True
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
                break
            except Exception:
                continue
        public_host = os.getenv("UO_SHARD_PUBLIC_HOST", "franchino-app.duckdns.org")
        return web.json_response({
            "ok": True,
            "online": online,
            "latency_ms": latency_ms,
            "name": os.getenv("UO_SHARD_NAME", "uo-franchino"),
            "engine": "ModernUO 0.15.6 (.NET 11)",
            "client_version": "7.0.118.46",
            "host": public_host,
            "port": port,
            "ws_url": f"wss://{public_host}/uo-ws",
            "web_client_url": "https://play.classicuo.org/",
            "maps": 7,
            "regions": 1005,
        })

    # Registra tutte le route
    app.router.add_get("/api/uo/franchino/status", api_uo_franchino_status)
    app.router.add_get("/api/music/lyrics", api_music_lyrics)
    app.router.add_get("/api/music/sleep", api_music_sleep_get)
    app.router.add_post("/api/music/sleep", api_music_sleep_set)
    app.router.add_post("/api/music/sleep/cancel", api_music_sleep_cancel)
    app.router.add_get("/api/music/voteskip", api_music_voteskip_get)
    app.router.add_post("/api/music/voteskip", api_music_voteskip_vote)

    app.router.add_get("/api/uo/loot", api_uo_loot_list)
    app.router.add_post("/api/uo/loot", api_uo_loot_add)
    app.router.add_post("/api/uo/loot/delete", api_uo_loot_delete)

    app.router.add_get("/api/uo/spawns", api_uo_spawns_list)
    app.router.add_post("/api/uo/spawns", api_uo_spawns_add)
    app.router.add_post("/api/uo/spawns/delete", api_uo_spawns_delete)

    app.router.add_get("/api/uo/notes", api_uo_notes_list)
    app.router.add_post("/api/uo/notes", api_uo_notes_add)
    app.router.add_post("/api/uo/notes/delete", api_uo_notes_delete)
