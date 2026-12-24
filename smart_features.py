"""
smart_features.py - Intelligenza avanzata & nuove funzionalità di Franchino
===========================================================================
1. Memoria persistente preferenze utente (`data/user_memory.json`)
2. Contesto live del server per RAG esteso (musica, vocale, sport, quiz)
3. Transcript stanza vocale & riepilogo ("cosa mi sono perso?")
4. Timer & promemoria personali con notifica chat + vocale
5. Mini-giochi rapidi (Dadi, Sasso-Carta-Forbici, Squadre random, Indovina la canzone)
6. Statistiche server aggregate
7. Feed notifiche live per Push Web (Browser Notification API)
8. Equalizzatore audio live (preset + bande bass/mid/treble)
"""

import asyncio
from collections import deque
import json
import logging
import os
import random
import re
import time
import uuid
from typing import Any, Deque, Dict, List, Optional

from aiohttp import web

logger = logging.getLogger("Franchino.SmartFeatures")

DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
USER_MEMORY_FILE = os.path.join(DATA_DIR, "user_memory.json")
TIMERS_FILE = os.path.join(DATA_DIR, "timers.json")

# Buffer in memoria per transcript stanza vocale (per guild)
_TRANSCRIPTS: Dict[str, Deque[Dict[str, Any]]] = {}
_TRANSCRIPT_MAX = 80

# Feed notifiche recenti per Push Web / Browser Notifications
_NOTIFICATIONS: Deque[Dict[str, Any]] = deque(maxlen=40)

# Contesto live aggiornato ad ogni richiesta/stato
_LIVE_CONTEXT_TEXT: str = ""

# Task timer attivi
_TIMER_TASKS: Dict[str, asyncio.Task] = {}

# Canzoni famose italiane/internazionali per "Indovina la canzone"
_GUESS_SONGS = [
    ("Caparezza - Fuori Dal Tunnel", ["caparezza", "fuori dal tunnel"]),
    ("883 - Hanno Ucciso l'Uomo Ragno", ["883", "uomo ragno", "pezzali"]),
    ("Eiffel 65 - Blue (Da Ba Dee)", ["eiffel 65", "blue", "da ba dee"]),
    ("Vasco Rossi - Albachiara", ["vasco", "albachiara"]),
    ("Gigi D'Agostino - L'Amour Toujours", ["gigi", "lamour toujours", "amour toujours"]),
    ("Queen - Bohemian Rhapsody", ["queen", "bohemian rhapsody"]),
    ("Linkin Park - In The End", ["linkin park", "in the end"]),
    ("Ligabue - Certe Notti", ["ligabue", "certe notti"]),
    ("Daft Punk - One More Time", ["daft punk", "one more time"]),
    ("Lunapop - 50 Special", ["lunapop", "50 special", "cremonini"]),
]
_ACTIVE_GUESS: Dict[str, Dict[str, Any]] = {}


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


# ==========================================================================
# 1. MEMORIA PERSISTENTE UTENTE
# ==========================================================================
def get_user_notes(user_id: str) -> List[str]:
    uid = str(user_id or "").strip()
    if not uid or uid in ("0", "web_ui"):
        return []
    return list(_load_json(USER_MEMORY_FILE, {}).get(uid, []))


def save_user_note(user_id: str, note: str) -> List[str]:
    uid = str(user_id or "").strip()
    clean = (note or "").strip()[:160]
    if not uid or uid in ("0", "web_ui") or not clean:
        return []
    data = _load_json(USER_MEMORY_FILE, {})
    notes: List[str] = data.get(uid, [])
    if clean.lower() not in [n.lower() for n in notes]:
        notes.insert(0, clean)
        notes = notes[:12]
        data[uid] = notes
        _save_json(USER_MEMORY_FILE, data)
    return notes


def delete_user_note(user_id: str, index: int) -> List[str]:
    uid = str(user_id or "").strip()
    data = _load_json(USER_MEMORY_FILE, {})
    notes: List[str] = data.get(uid, [])
    if 0 <= index < len(notes):
        notes.pop(index)
        data[uid] = notes
        _save_json(USER_MEMORY_FILE, data)
    return notes


def format_user_notes_prompt(user_id: str) -> str:
    notes = get_user_notes(user_id)
    if not notes:
        return ""
    return "[PREFERENZE RICORDATE DELL'UTENTE]: " + " | ".join(notes[:6])


def maybe_auto_remember(user_id: str, text: str) -> Optional[str]:
    """Riconosce frasi come 'ricordati che ...' o 'tifo Milan' e salva la nota."""
    if not user_id or str(user_id) in ("0", "web_ui"):
        return None
    t = (text or "").strip()
    m = re.search(r"\b(?:ricordati\s+che|ricorda\s+che|segna\s+che|memorizza\s+che)\s+(.+)", t, re.IGNORECASE)
    if m:
        fact = m.group(1).strip().rstrip(".!?")
        if len(fact) >= 3:
            save_user_note(user_id, fact)
            return fact
    m2 = re.search(r"\b(?:tifo|sono\s+tifoso\s+(?:del|della|di))\s+([A-Za-zÀ-ÿ0-9\s]{3,28})", t, re.IGNORECASE)
    if m2:
        fact = f"tifa {m2.group(1).strip().rstrip('.!?')}"
        save_user_note(user_id, fact)
        return fact
    return None


# ==========================================================================
# 2. CONTESTO LIVE DEL SERVER (RAG esteso)
# ==========================================================================
def update_live_context(guild: Any, player: Any) -> str:
    parts = []
    if player:
        cur = getattr(player, "current", None)
        if cur and getattr(cur, "title", None):
            st = "in pausa" if player.is_paused() else "in riproduzione"
            parts.append(f"Musica {st}: '{cur.title}' (coda: {len(getattr(player, 'queue', []))} brani)")
        else:
            parts.append("Nessuna musica in onda")
        vc = getattr(player, "voice_client", None)
        if vc and vc.is_connected() and getattr(vc, "channel", None):
            names = [m.display_name for m in getattr(vc.channel, "members", []) if not getattr(m, "bot", False)]
            parts.append(f"Canale '{vc.channel.name}': {len(names)} utenti ({', '.join(names[:8]) or 'solo bot'})")
    if guild:
        gid = str(guild.id)
        tr = _TRANSCRIPTS.get(gid)
        if tr:
            parts.append(f"Ultime frasi in vocale: {len(tr)} registrate")
    global _LIVE_CONTEXT_TEXT
    _LIVE_CONTEXT_TEXT = "; ".join(parts)
    return _LIVE_CONTEXT_TEXT


def get_cached_live_context() -> str:
    return _LIVE_CONTEXT_TEXT


# ==========================================================================
# 3. TRANSCRIPT STANZA VOCALE & RIEPILOGO
# ==========================================================================
def record_transcript_line(guild_id: Any, user_name: str, text: str) -> None:
    gid = str(guild_id or "default")
    clean = (text or "").strip()
    if len(clean) < 3:
        return
    dq = _TRANSCRIPTS.get(gid)
    if dq is None:
        dq = deque(maxlen=_TRANSCRIPT_MAX)
        _TRANSCRIPTS[gid] = dq
    dq.append({"ts": int(time.time()), "user": (user_name or "Utente")[:32], "text": clean[:240]})


def get_transcript_lines(guild_id: Any, limit: int = 25) -> List[Dict[str, Any]]:
    gid = str(guild_id or "default")
    dq = _TRANSCRIPTS.get(gid)
    if not dq:
        return []
    return list(dq)[-max(1, min(limit, _TRANSCRIPT_MAX)):]


def build_transcript_digest(lines: List[Dict[str, Any]]) -> str:
    if not lines:
        return "Non ho ancora frasi recenti registrate nel canale vocale."
    speakers: Dict[str, int] = {}
    for ln in lines:
        u = ln.get("user", "Utente")
        speakers[u] = speakers.get(u, 0) + 1
    top_sp = ", ".join(f"**{u}** ({c})" for u, c in sorted(speakers.items(), key=lambda x: -x[1])[:4])
    last_few = "\n".join(f"• **{ln['user']}**: {ln['text']}" for ln in lines[-8:])
    return f"📊 **Ultime {len(lines)} frasi in vocale** • Più attivi: {top_sp}\n\n{last_few}"


# ==========================================================================
# 4. FEED NOTIFICHE LIVE (Browser Notifications / PWA)
# ==========================================================================
def push_notification(title: str, body: str, kind: str = "info") -> Dict[str, Any]:
    evt = {
        "id": uuid.uuid4().hex[:8],
        "ts": time.time(),
        "title": str(title)[:80],
        "body": str(body)[:200],
        "kind": kind,
    }
    _NOTIFICATIONS.append(evt)
    return evt


# ==========================================================================
# 5. TIMER & PROMEMORIA PERSONALI
# ==========================================================================
def _list_timers(gid: str) -> List[Dict[str, Any]]:
    now = time.time()
    all_t = _load_json(TIMERS_FILE, {})
    items = [t for t in all_t.get(gid, []) if float(t.get("fire_at", 0)) > now - 5]
    if len(items) != len(all_t.get(gid, [])):
        all_t[gid] = items
        _save_json(TIMERS_FILE, all_t)
    return items


def _save_timers(gid: str, items: List[Dict[str, Any]]) -> None:
    all_t = _load_json(TIMERS_FILE, {})
    all_t[gid] = items[:30]
    _save_json(TIMERS_FILE, all_t)


def create_timer_entry(gid: str, minutes: float, label: str, user_name: str, player: Any = None, notify_cb: Any = None) -> Dict[str, Any]:
    secs = max(5.0, min(86400.0, float(minutes) * 60.0))
    entry = {
        "id": uuid.uuid4().hex[:8],
        "label": (label or "Promemoria").strip()[:100],
        "user_name": (user_name or "Console")[:40],
        "minutes": round(secs / 60.0, 2),
        "created_at": time.time(),
        "fire_at": time.time() + secs,
    }
    items = _list_timers(gid)
    items.append(entry)
    items.sort(key=lambda x: x["fire_at"])
    _save_timers(gid, items)

    async def _runner():
        try:
            await asyncio.sleep(secs)
            # Rimuovi dalla lista attiva
            cur = [t for t in _list_timers(gid) if t["id"] != entry["id"]]
            _save_timers(gid, cur)
            msg = f"⏰ **Tempo scaduto!** ({entry['user_name']}): **{entry['label']}**"
            push_notification("⏰ Timer scaduto", f"{entry['user_name']}: {entry['label']}", kind="timer")
            if notify_cb:
                await notify_cb(player, msg)
            if player and getattr(player, "voice_client", None) and player.voice_client.is_connected():
                asyncio.create_task(
                    player.speak_tts(
                        f"Attenzione {entry['user_name']}! Tempo scaduto per: {entry['label']}!",
                        wait=False,
                        interrupt_music=True,
                    )
                )
        except asyncio.CancelledError:
            pass
        finally:
            _TIMER_TASKS.pop(entry["id"], None)

    try:
        loop = asyncio.get_running_loop()
        _TIMER_TASKS[entry["id"]] = loop.create_task(_runner())
    except RuntimeError:
        pass
    return entry


# ==========================================================================
# 6. REGISTRAZIONE ROUTE SMART FEATURES
# ==========================================================================
def register_smart_routes(
    app: web.Application,
    bot: Any,
    player_manager: Any,
    pick_guild_and_player: Any,
    notify_discord: Any,
    make_requester: Any,
) -> None:
    # --- Memoria utente ---
    async def api_memory_list(request: web.Request):
        uid = (request.query.get("user_id") or "").strip()
        return web.json_response({"notes": get_user_notes(uid)})

    async def api_memory_add(request: web.Request):
        data = await request.json()
        uid = str(data.get("user_id") or "").strip()
        note = (data.get("note") or "").strip()
        notes = save_user_note(uid, note)
        return web.json_response({"ok": bool(notes), "notes": notes})

    async def api_memory_delete(request: web.Request):
        data = await request.json()
        uid = str(data.get("user_id") or "").strip()
        idx = int(data.get("index", -1))
        notes = delete_user_note(uid, idx)
        return web.json_response({"ok": True, "notes": notes})

    # --- Transcript / Riepilogo stanza vocale ---
    async def api_transcript_summary(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        lines = get_transcript_lines(gid, limit=30)
        summary = build_transcript_digest(lines)
        return web.json_response({"ok": True, "count": len(lines), "lines": lines[-15:], "summary": summary})

    # --- Timer & Promemoria ---
    async def api_timers_list(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"timers": _list_timers(gid)})

    async def api_timers_add(request: web.Request):
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        minutes = float(data.get("minutes") or 5)
        label = (data.get("label") or "Promemoria").strip()
        user_name = (data.get("user_name") or "Console").strip()
        entry = create_timer_entry(gid, minutes, label, user_name, player=player, notify_cb=notify_discord)
        await notify_discord(player, f"⏰ **{user_name}** ha impostato un timer di **{entry['minutes']} min**: *{entry['label']}*")
        return web.json_response({"ok": True, "timer": entry, "timers": _list_timers(gid)})

    async def api_timers_delete(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        tid = (data.get("id") or "").strip()
        task = _TIMER_TASKS.pop(tid, None)
        if task:
            task.cancel()
        items = [t for t in _list_timers(gid) if t["id"] != tid]
        _save_timers(gid, items)
        return web.json_response({"ok": True, "timers": items})

    # --- Mini-giochi rapidi ---
    async def api_games_dice(request: web.Request):
        data = await request.json()
        sides = max(2, min(1000, int(data.get("sides") or 6)))
        user_name = (data.get("user_name") or "Giocatore").strip()[:40]
        val = random.randint(1, sides)
        _, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        await notify_discord(player, f"🎲 **{user_name}** ha tirato un d{sides} → **`{val}`**!")
        if player and getattr(player, "voice_client", None) and player.voice_client.is_connected():
            asyncio.create_task(player.speak_tts(f"{user_name} ha tirato un dado da {sides}: è uscito {val}!", wait=False, interrupt_music=True))
        return web.json_response({"ok": True, "sides": sides, "value": val, "result": f"🎲 d{sides} → {val}"})

    async def api_games_rps(request: web.Request):
        data = await request.json()
        choice = (data.get("choice") or "sasso").strip().lower()
        if choice not in ("sasso", "carta", "forbici"):
            choice = "sasso"
        bot_choice = random.choice(["sasso", "carta", "forbici"])
        wins = {("sasso", "forbici"), ("carta", "sasso"), ("forbici", "carta")}
        if choice == bot_choice:
            outcome = "Pareggio!"
        elif (choice, bot_choice) in wins:
            outcome = "Hai vinto!"
        else:
            outcome = "Ho vinto io!"
        user_name = (data.get("user_name") or "Giocatore").strip()[:40]
        _, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        await notify_discord(player, f"✊ **SCF ({user_name})**: {choice} vs **{bot_choice}** → **{outcome}**")
        return web.json_response({"ok": True, "user": choice, "bot": bot_choice, "outcome": outcome})

    async def api_games_teams(request: web.Request):
        data = await request.json()
        raw_names = data.get("players") or []
        names = [str(n).strip()[:32] for n in raw_names if str(n).strip()]
        _, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not names and player and getattr(player, "voice_client", None) and getattr(player.voice_client, "channel", None):
            names = [m.display_name for m in player.voice_client.channel.members if not getattr(m, "bot", False)]
        if len(names) < 2:
            return web.json_response({"ok": False, "error": "Servono almeno 2 giocatori (o utenti in vocale)"}, status=400)
        random.shuffle(names)
        mid = (len(names) + 1) // 2
        t1, t2 = names[:mid], names[mid:]
        await notify_discord(player, f"⚔️ **Squadre estratte!**\n🔴 Squadra A: {', '.join(t1)}\n🔵 Squadra B: {', '.join(t2)}")
        if player and getattr(player, "voice_client", None) and player.voice_client.is_connected():
            asyncio.create_task(player.speak_tts(f"Squadre fatte! Squadra A: {', '.join(t1)}. Squadra B: {', '.join(t2)}!", wait=False, interrupt_music=True))
        return web.json_response({"ok": True, "team_a": t1, "team_b": t2})

    async def api_games_guess_song(request: web.Request):
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        action = (data.get("action") or "start").strip().lower()
        if action == "guess":
            active = _ACTIVE_GUESS.get(gid)
            if not active:
                return web.json_response({"ok": False, "error": "Avvia prima una partita!"}, status=400)
            guess = (data.get("guess") or "").strip().lower()
            correct = any(kw in guess for kw in active["keywords"])
            if correct:
                title = active["title"]
                _ACTIVE_GUESS.pop(gid, None)
                uname = (data.get("user_name") or "Ospite").strip()
                await notify_discord(player, f"🎵 **{uname}** ha indovinato la canzone: **{title}**!")
                if player and getattr(player, "voice_client", None) and player.voice_client.is_connected():
                    asyncio.create_task(player.speak_tts(f"Bravo {uname}! Era proprio {title}!", wait=False, interrupt_music=True))
                return web.json_response({"ok": True, "correct": True, "title": title})
            return web.json_response({"ok": True, "correct": False})
        title, kws = random.choice(_GUESS_SONGS)
        _ACTIVE_GUESS[gid] = {"title": title, "keywords": kws, "started_at": time.time()}
        if player and getattr(player, "voice_client", None) and player.voice_client.is_connected():
            try:
                songs = await player.source_manager.resolve_url_or_query(title, requester=make_requester(data))
                if songs:
                    await player.play_now([songs[0]], text_channel=getattr(player, "text_channel", None))
                    async def _stop_snippet():
                        await asyncio.sleep(7.0)
                        if gid in _ACTIVE_GUESS and player.voice_client and player.voice_client.is_playing():
                            try:
                                if hasattr(player.voice_client, "stop_playing"):
                                    player.voice_client.stop_playing()
                                else:
                                    player.voice_client.stop()
                            except Exception:
                                pass
                    asyncio.create_task(_stop_snippet())
            except Exception as e:
                logger.debug(f"Guess song snippet error: {e}")
        return web.json_response({"ok": True, "hint": "Ascolta 7 secondi di musica e indovina titolo o artista!", "started": True})

    # --- Statistiche Server aggregate ---
    async def api_stats_overview(request: web.Request):
        from central_hub import hub
        guild, player = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        uid = (request.query.get("user_id") or "").strip()
        quiz_top = []
        wrapped = {}
        if guild:
            try:
                quiz_top = await hub.get_quiz_leaderboard(gid, limit=5)
            except Exception:
                pass
            try:
                wrapped = await hub.get_wrapped_stats(gid, limit=5)
            except Exception:
                pass
        vc_count = 0
        if player and getattr(player, "voice_client", None) and getattr(player.voice_client, "channel", None):
            vc_count = len([m for m in player.voice_client.channel.members if not getattr(m, "bot", False)])
        return web.json_response({
            "ok": True,
            "voice_users": vc_count,
            "active_timers": len(_list_timers(gid)),
            "transcript_lines": len(get_transcript_lines(gid, limit=80)),
            "quiz_leaders": quiz_top,
            "wrapped": wrapped or {},
            "user_notes": get_user_notes(uid),
            "ai_engine": (
                f"groq:{os.getenv('GROQ_MODEL', 'llama-3.3-70b-versatile')}" if os.getenv("GROQ_API_KEY", "").strip()
                else (f"gemini:{os.getenv('GEMINI_MODEL', 'gemini-2.0-flash')}" if os.getenv("GEMINI_API_KEY", "").strip()
                      else f"ollama:{os.getenv('OLLAMA_MODEL', 'gemma2:2b')}")
            ),
        })

    # --- Notifiche Push Web (poll) ---
    async def api_notifications_poll(request: web.Request):
        since = float(request.query.get("since") or 0)
        items = [n for n in _NOTIFICATIONS if n["ts"] > since]
        return web.json_response({"ok": True, "now": time.time(), "notifications": items})

    # --- Equalizzatore Audio Live ---
    async def api_audio_eq_get(request: web.Request):
        _, player = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        preset = getattr(player, "eq_preset", "normal") if player else "normal"
        gains = getattr(player, "eq_gains", {"bass": 0, "mid": 0, "treble": 0}) if player else {"bass": 0, "mid": 0, "treble": 0}
        return web.json_response({"ok": True, "preset": preset, "gains": gains})

    async def api_audio_eq_set(request: web.Request):
        data = await request.json()
        _, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not player:
            return web.json_response({"ok": False, "error": "Player non disponibile"}, status=400)
        res = await player.set_eq(
            preset=data.get("preset", "custom"),
            bass=float(data.get("bass", 0) or 0),
            mid=float(data.get("mid", 0) or 0),
            treble=float(data.get("treble", 0) or 0),
        )
        return web.json_response({"ok": True, **res})

    app.router.add_get("/api/memory", api_memory_list)
    app.router.add_post("/api/memory/add", api_memory_add)
    app.router.add_post("/api/memory/delete", api_memory_delete)
    app.router.add_get("/api/transcript/summary", api_transcript_summary)
    app.router.add_get("/api/timers", api_timers_list)
    app.router.add_post("/api/timers/add", api_timers_add)
    app.router.add_post("/api/timers/delete", api_timers_delete)
    app.router.add_post("/api/games/dice", api_games_dice)
    app.router.add_post("/api/games/rps", api_games_rps)
    app.router.add_post("/api/games/teams", api_games_teams)
    app.router.add_post("/api/games/guess_song", api_games_guess_song)
    app.router.add_get("/api/stats/overview", api_stats_overview)
    app.router.add_get("/api/notifications/poll", api_notifications_poll)
    app.router.add_get("/api/audio/eq", api_audio_eq_get)
    app.router.add_post("/api/audio/eq", api_audio_eq_set)
