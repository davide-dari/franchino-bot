"""
web_extras.py - Estensioni della Web App di Franchino
=====================================================
Implementa 5 moduli integrati con Discord e il database centrale:
1. 🎮 Quiz Live & Classifica (`/api/quiz/*`)
2. 🎙️ Gestione Intro Vocali (`/api/intro/*`)
3. 📋 Playlist Personalizzate del Server (`/api/playlists/*`)
4. ⚔️ UO Outlands — Prezzi & Allarmi Market (`/api/uo/market_alerts*`)
5. 🗳️ Sondaggi / Votazioni Live (`/api/polls/*`)
"""

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from aiohttp import web

logger = logging.getLogger("Franchino.WebExtras")

DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
PLAYLISTS_FILE = os.path.join(DATA_DIR, "server_playlists.json")
MARKET_ALERTS_FILE = os.path.join(DATA_DIR, "vendor_alerts.json")
POLLS_FILE = os.path.join(DATA_DIR, "polls.json")

import re
import unicodedata

_ACTIVE_QUIZ: Dict[str, Dict[str, Any]] = {}
_GUILD_ACTIVE_QUIZ: Dict[str, str] = {}


def _norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _format_quiz_speech(entry: Dict[str, Any]) -> str:
    letters = ["A", "B", "C", "D", "E", "F"]
    opts = entry.get("options") or []
    opt_str = ". ".join(f"{letters[i]}, {opt}" for i, opt in enumerate(opts[:6]))
    cat = entry.get("category") or "quiz"
    return f"Domanda di {cat}! {entry['question']} Le opzioni sono: {opt_str}. Rispondete pure a voce!"


def _match_quiz_option(text: str, options: List[str]) -> int:
    norm = _norm_text(text)
    if not norm:
        return -1
    words = set(norm.split())
    letter_map = {
        "a": 0, "opzione a": 0, "risposta a": 0, "prima": 0, "uno": 0, "1": 0,
        "b": 1, "opzione b": 1, "risposta b": 1, "seconda": 1, "due": 1, "2": 1,
        "c": 2, "opzione c": 2, "risposta c": 2, "terza": 2, "tre": 2, "3": 2,
        "d": 3, "opzione d": 3, "risposta d": 3, "quarta": 3, "quattro": 3, "4": 3,
    }
    if norm in letter_map and letter_map[norm] < len(options):
        return letter_map[norm]

    # Match esatto o sottostringa dell'opzione nel parlato
    best_idx = -1
    best_score = 0
    for idx, opt in enumerate(options):
        no = _norm_text(opt)
        if not no:
            continue
        if no in norm or (len(norm) >= 3 and norm in no):
            score = len(no) + 10
            if score > best_score:
                best_score = score
                best_idx = idx
            continue
        owords = [w for w in no.split() if len(w) >= 3]
        hits = sum(1 for w in owords if w in words)
        if hits > 0 and hits > best_score:
            best_score = hits
            best_idx = idx
    if best_idx >= 0:
        return best_idx

    # Singola parola lettera/numero finale (es. "dico italia" / "secondo me è la b")
    m = re.search(r"\b(?:la|opzione|risposta|numero)\s+([abcd1234])\b", norm)
    if m:
        key = m.group(1)
        idx = letter_map.get(key, -1)
        if 0 <= idx < len(options):
            return idx
    return -1


async def try_handle_voice_quiz_answer(
    guild: Any,
    player: Any,
    user: Any,
    candidates: List[str],
    notify_cb: Any = None,
) -> bool:
    """Intercetta una risposta vocale nel canale se c'è una domanda di quiz attiva."""
    if not guild or not player:
        return False
    gid = str(guild.id)
    qid = _GUILD_ACTIVE_QUIZ.get(gid)
    if not qid:
        return False
    entry = _ACTIVE_QUIZ.get(qid)
    if not entry or entry.get("solved") or (time.time() - entry.get("created_at", 0) > 180):
        _GUILD_ACTIVE_QUIZ.pop(gid, None)
        return False

    choice = -1
    for cand in candidates:
        choice = _match_quiz_option(cand, entry["options"])
        if choice >= 0:
            break
    if choice < 0:
        return False

    uid = str(getattr(user, "id", "0") or "0")
    uname = getattr(user, "display_name", None) or getattr(user, "name", None) or "Utente"
    if uid in entry.get("answered_by", []):
        return False

    entry.setdefault("answered_by", []).append(uid)
    answer_idx = int(entry["answer"])
    answer_text = entry["options"][answer_idx]
    chosen_text = entry["options"][choice]

    if choice == answer_idx:
        entry["solved"] = True
        entry["winner"] = uname
        entry["winner_id"] = uid
        entry["last_feedback"] = f"🎉 {uname} ha indovinato a voce: {answer_text}!"
        _GUILD_ACTIVE_QUIZ.pop(gid, None)
        try:
            from central_hub import hub
            await hub.record_quiz_win(gid, uid, uname, points=1)
        except Exception as e:
            logger.warning(f"Errore salvataggio punto quiz vocale: {e}")
        msg = f"🎉 **{uname}** ha indovinato il Quiz a voce! Risposta giusta: **{answer_text}** (+1 pt)"
        if notify_cb:
            try:
                await notify_cb(msg)
            except Exception:
                pass
        elif getattr(player, "text_channel", None):
            try:
                await player.text_channel.send(msg)
            except Exception:
                pass
        if getattr(player, "voice_client", None) and player.voice_client.is_connected():
            asyncio.create_task(
                player.speak_tts(
                    f"Bravissimo {uname}! Hai detto la risposta giusta, {answer_text}! Punto in classifica!",
                    wait=False,
                    interrupt_music=True,
                )
            )
    else:
        entry["last_feedback"] = f"❌ {uname} ha detto \"{chosen_text}\" (sbagliato)"
        if getattr(player, "voice_client", None) and player.voice_client.is_connected():
            asyncio.create_task(
                player.speak_tts(
                    f"No {uname}, non è {chosen_text}. Riprovi qualcun altro!",
                    wait=False,
                    interrupt_music=True,
                )
            )
    return True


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


def register_extra_routes(
    app: web.Application,
    bot: Any,
    player_manager: Any,
    pick_guild_and_player: Any,
    notify_discord: Any,
    make_requester: Any,
) -> None:
    # ==================================================================
    # 1. 🎮 QUIZ LIVE & CLASSIFICA
    # ==================================================================
    async def api_quiz_question(request: web.Request):
        from community_features import pick_quiz_question
        cat = (request.query.get("category") or "").strip().lower() or None
        speak_param = request.query.get("speak", "0").strip().lower() in ("1", "true", "yes")
        guild, player = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        q = pick_quiz_question(cat)
        qid = uuid.uuid4().hex[:8]
        entry = {
            "question": q["question"],
            "options": q["options"],
            "answer": int(q.get("answer_idx", q.get("answer", 0))),
            "category": q.get("category", "generale"),
            "created_at": time.time(),
            "answered_by": [],
            "solved": False,
            "winner": None,
            "last_feedback": "",
            "voice_active": False,
        }
        _ACTIVE_QUIZ[qid] = entry
        if guild:
            _GUILD_ACTIVE_QUIZ[str(guild.id)] = qid
            entry["voice_active"] = bool(player and player.voice_client and player.voice_client.is_connected())
        # Pulisci vecchie domande > 20 min
        now = time.time()
        for k in list(_ACTIVE_QUIZ.keys()):
            if now - _ACTIVE_QUIZ[k]["created_at"] > 1200:
                _ACTIVE_QUIZ.pop(k, None)
        if speak_param and player and player.voice_client and player.voice_client.is_connected():
            spoken = _format_quiz_speech(entry)
            asyncio.create_task(player.speak_tts(spoken, wait=False, interrupt_music=True))
            await notify_discord(
                player,
                f"🎮 **Quiz Live ({entry['category']})** — rispondete a voce!\n**{entry['question']}**\n"
                + "\n".join(f"• {chr(65+i)}) {o}" for i, o in enumerate(entry["options"])),
            )
        return web.json_response({
            "ok": True,
            "id": qid,
            "category": entry["category"],
            "question": entry["question"],
            "options": entry["options"],
            "voice_active": entry["voice_active"],
        })

    async def api_quiz_speak(request: web.Request):
        data = await request.json()
        qid = (data.get("id") or "").strip()
        entry = _ACTIVE_QUIZ.get(qid)
        if not entry:
            return web.json_response({"ok": False, "error": "Nessuna domanda attiva"}, status=404)
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not player or not player.voice_client or not player.voice_client.is_connected():
            return web.json_response({"ok": False, "error": "Franchino non è in vocale!"}, status=400)
        if guild:
            _GUILD_ACTIVE_QUIZ[str(guild.id)] = qid
        entry["created_at"] = time.time()
        entry["voice_active"] = True
        asyncio.create_task(player.speak_tts(_format_quiz_speech(entry), wait=False, interrupt_music=True))
        return web.json_response({"ok": True})

    async def api_quiz_status(request: web.Request):
        qid = (request.query.get("id") or "").strip()
        entry = _ACTIVE_QUIZ.get(qid)
        if not entry:
            return web.json_response({"ok": False, "error": "Domanda scaduta"}, status=404)
        return web.json_response({
            "ok": True,
            "solved": bool(entry.get("solved")),
            "winner": entry.get("winner"),
            "last_feedback": entry.get("last_feedback", ""),
            "answer_index": int(entry["answer"]) if entry.get("solved") else None,
            "answer_text": entry["options"][int(entry["answer"])] if entry.get("solved") else None,
            "voice_active": bool(entry.get("voice_active")),
        })

    async def api_quiz_answer(request: web.Request):
        from central_hub import hub
        data = await request.json()
        qid = (data.get("id") or "").strip()
        choice = int(data.get("choice", -1))
        entry = _ACTIVE_QUIZ.get(qid)
        if not entry:
            return web.json_response({"ok": False, "error": "Domanda scaduta, generane una nuova!"}, status=404)
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        req_user = make_requester(data)
        correct = (choice == int(entry["answer"]))
        uid = str(req_user.id or "0")
        uname = req_user.display_name or "Ospite"
        already = uid in entry["answered_by"]
        if not already:
            entry["answered_by"].append(uid)
        if correct and guild and not already:
            await hub.record_quiz_win(str(guild.id), uid, uname, points=1)
            await notify_discord(player, f"🎉 **{uname}** ha indovinato il Quiz (**{entry['category']}**): *{entry['question']}*")
        return web.json_response({
            "ok": True,
            "correct": correct,
            "answer_index": int(entry["answer"]),
            "answer_text": entry["options"][int(entry["answer"])],
        })

    async def api_quiz_leaderboard(request: web.Request):
        from central_hub import hub
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        if not guild:
            return web.json_response({"leaders": []})
        leaders = await hub.get_quiz_leaderboard(str(guild.id), limit=10)
        return web.json_response({"leaders": leaders})

    # ==================================================================
    # 2. 🎙️ GESTIONE INTRO VOCALI
    # ==================================================================
    async def api_intro_get(request: web.Request):
        from central_hub import hub
        from player import get_audio_intro_path
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        uid = (request.query.get("user_id") or "").strip()
        if not guild or not uid or uid == "0":
            return web.json_response({"ok": False, "kind": "none", "value": "", "error": "Seleziona prima il tuo profilo utente in alto!"})
        val = await hub.get_user_intro(str(guild.id), uid)
        apath = get_audio_intro_path(guild.id, uid)
        if apath and os.path.isfile(apath):
            return web.json_response({"ok": True, "kind": "audio", "value": os.path.basename(apath)})
        if val and val.startswith("audio:"):
            return web.json_response({"ok": True, "kind": "audio", "value": os.path.basename(val[6:])})
        if val:
            return web.json_response({"ok": True, "kind": "text", "value": val})
        return web.json_response({"ok": True, "kind": "none", "value": ""})

    async def api_intro_save(request: web.Request):
        from central_hub import hub
        from player import remove_audio_intro_files
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        req_user = make_requester(data)
        phrase = (data.get("phrase") or "").strip()[:160]
        if not guild or str(req_user.id) == "0":
            return web.json_response({"ok": False, "error": "Seleziona prima il tuo profilo utente in alto!"}, status=400)
        if not phrase:
            return web.json_response({"ok": False, "error": "Scrivi una frase per la tua intro"}, status=400)
        remove_audio_intro_files(guild.id, req_user.id)
        await hub.set_user_intro(str(guild.id), str(req_user.id), req_user.display_name, phrase)
        await notify_discord(player, f"🎙️ **{req_user.display_name}** ha aggiornato la sua intro dalla **Web App**: *\"{phrase}\"*")
        return web.json_response({"ok": True, "kind": "text", "value": phrase})

    async def api_intro_upload(request: web.Request):
        from central_hub import hub
        from player import USER_INTROS_DIR, remove_audio_intro_files
        reader = await request.multipart()
        uid = ""
        uname = "Utente"
        gid = ""
        file_bytes = b""
        orig_name = "intro.webm"
        max_bytes = 5 * 1024 * 1024
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "user_id":
                uid = (await part.text()).strip()
            elif part.name == "user_name":
                uname = (await part.text()).strip()[:64] or uname
            elif part.name == "guild_id":
                gid = (await part.text()).strip()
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
                        return web.json_response({"ok": False, "error": "File troppo grande (max 5 MB)"}, status=400)
                    chunks.append(chunk)
                file_bytes = b"".join(chunks)
        guild, player = pick_guild_and_player(bot, player_manager, gid or None)
        if not guild or not uid or uid == "0":
            return web.json_response({"ok": False, "error": "Seleziona prima il tuo profilo utente in alto!"}, status=400)
        if not file_bytes:
            return web.json_response({"ok": False, "error": "Nessun file audio ricevuto"}, status=400)
        ext = os.path.splitext(orig_name)[1].lower()
        if ext not in (".mp3", ".wav", ".ogg", ".m4a", ".webm", ".opus"):
            ext = ".webm"
        os.makedirs(USER_INTROS_DIR, exist_ok=True)
        remove_audio_intro_files(guild.id, uid)
        fpath = os.path.join(USER_INTROS_DIR, f"{guild.id}_{uid}{ext}")
        with open(fpath, "wb") as f:
            f.write(file_bytes)
        await hub.set_user_intro(str(guild.id), str(uid), uname, f"audio:{fpath}")
        await notify_discord(player, f"🎙️ **{uname}** ha caricato una nuova **intro audio** dalla **Web App**!")
        return web.json_response({"ok": True, "kind": "audio", "value": os.path.basename(fpath)})

    async def api_intro_clear(request: web.Request):
        from central_hub import hub
        from player import remove_audio_intro_files
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        uid = str(data.get("user_id") or "0")
        if not guild or uid == "0":
            return web.json_response({"ok": False, "error": "Profilo non valido"}, status=400)
        remove_audio_intro_files(guild.id, uid)
        await hub.clear_user_intro(str(guild.id), uid)
        return web.json_response({"ok": True})

    async def api_intro_test(request: web.Request):
        from central_hub import hub
        from player import get_audio_intro_path, play_custom_audio_file
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        req_user = make_requester(data)
        if not guild or not player or not player.voice_client or not player.voice_client.is_connected():
            return web.json_response({"ok": False, "error": "Franchino non è in vocale!"}, status=400)
        apath = get_audio_intro_path(guild.id, req_user.id)
        if apath and os.path.isfile(apath):
            await play_custom_audio_file(player, apath, interrupt_music=True)
            return web.json_response({"ok": True, "played": "audio"})
        val = await hub.get_user_intro(str(guild.id), str(req_user.id))
        if val and not val.startswith("audio:"):
            asyncio.create_task(player.speak_tts(val.replace("{user}", req_user.display_name), wait=False, interrupt_music=True))
            return web.json_response({"ok": True, "played": "text"})
        return web.json_response({"ok": False, "error": "Non hai ancora una intro salvata!"}, status=404)

    # ==================================================================
    # 3. 📋 PLAYLIST PERSONALIZZATE DEL SERVER
    # ==================================================================
    def _guild_playlists(gid: str) -> List[Dict[str, Any]]:
        all_pl = _load_json(PLAYLISTS_FILE, {})
        return all_pl.get(gid, [])

    def _save_guild_playlists(gid: str, pls: List[Dict[str, Any]]) -> None:
        all_pl = _load_json(PLAYLISTS_FILE, {})
        all_pl[gid] = pls
        _save_json(PLAYLISTS_FILE, all_pl)

    async def api_playlists_list(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"playlists": _guild_playlists(gid)})

    async def api_playlists_create(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        name = (data.get("name") or "").strip()[:48]
        if not name:
            return web.json_response({"ok": False, "error": "Inserisci un nome"}, status=400)
        pls = _guild_playlists(gid)
        pl = {"id": uuid.uuid4().hex[:8], "name": name, "created_by": (data.get("user_name") or "Console")[:40], "tracks": []}
        pls.insert(0, pl)
        _save_guild_playlists(gid, pls)
        return web.json_response({"ok": True, "playlist": pl, "playlists": pls})

    async def api_playlists_rename(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        pid = (data.get("id") or "").strip()
        name = (data.get("name") or "").strip()[:48]
        pls = _guild_playlists(gid)
        for p in pls:
            if p["id"] == pid and name:
                p["name"] = name
                _save_guild_playlists(gid, pls)
                return web.json_response({"ok": True, "playlists": pls})
        return web.json_response({"ok": False, "error": "Playlist non trovata"}, status=404)

    async def api_playlists_delete(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        pid = (data.get("id") or "").strip()
        pls = [p for p in _guild_playlists(gid) if p["id"] != pid]
        _save_guild_playlists(gid, pls)
        return web.json_response({"ok": True, "playlists": pls})

    async def api_playlists_add(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        pid = (data.get("id") or "").strip()
        query = (data.get("query") or "").strip()[:240]
        title = (data.get("title") or query).strip()[:120]
        if not query:
            return web.json_response({"ok": False, "error": "Inserisci un titolo o link"}, status=400)
        pls = _guild_playlists(gid)
        for p in pls:
            if p["id"] == pid:
                p.setdefault("tracks", []).append({"title": title, "query": query})
                _save_guild_playlists(gid, pls)
                return web.json_response({"ok": True, "playlist": p, "playlists": pls})
        return web.json_response({"ok": False, "error": "Playlist non trovata"}, status=404)

    async def api_playlists_remove(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        pid = (data.get("id") or "").strip()
        idx = int(data.get("index", -1))
        pls = _guild_playlists(gid)
        for p in pls:
            if p["id"] == pid and 0 <= idx < len(p.get("tracks", [])):
                p["tracks"].pop(idx)
                _save_guild_playlists(gid, pls)
                return web.json_response({"ok": True, "playlists": pls})
        return web.json_response({"ok": False, "error": "Brano non trovato"}, status=404)

    async def api_playlists_play(request: web.Request):
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not player or not player.voice_client or not player.voice_client.is_connected():
            return web.json_response({"ok": False, "error": "Franchino non è in vocale!"}, status=400)
        gid = str(guild.id)
        pid = (data.get("id") or "").strip()
        pl = next((p for p in _guild_playlists(gid) if p["id"] == pid), None)
        if not pl or not pl.get("tracks"):
            return web.json_response({"ok": False, "error": "Playlist vuota o non trovata"}, status=404)
        req_user = make_requester(data)
        added = 0
        was_radio = getattr(getattr(player, "current", None), "source_type", "") == "radio"
        for tr in pl["tracks"][:15]:
            try:
                songs = await player.source_manager.resolve_url_or_query(tr["query"], requester=req_user)
                if songs:
                    text_ch = getattr(player, "text_channel", None)
                    if was_radio and added == 0 and hasattr(player, "play_now"):
                        await player.play_now(songs, text_channel=text_ch)
                        was_radio = False
                    else:
                        await player.add_songs(songs, text_channel=text_ch)
                    added += len(songs)
            except Exception:
                continue
        await notify_discord(player, f"📋 **{req_user.display_name}** ha avviato la playlist **{pl['name']}** ({added} brani)!")
        return web.json_response({"ok": True, "name": pl["name"], "added": added})

    # ==================================================================
    # 4. ⚔️ UO OUTLANDS — PREZZI & ALLARMI MARKET
    # ==================================================================
    def _guild_market_alerts(gid: str) -> List[Dict[str, Any]]:
        return _load_json(MARKET_ALERTS_FILE, {}).get(gid, [])

    def _save_guild_market_alerts(gid: str, items: List[Dict[str, Any]]) -> None:
        all_a = _load_json(MARKET_ALERTS_FILE, {})
        all_a[gid] = items
        _save_json(MARKET_ALERTS_FILE, all_a)

    async def api_market_alerts_list(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"alerts": _guild_market_alerts(gid)})

    async def api_market_alerts_add(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        item = (data.get("item") or "").strip()[:80]
        max_price = max(1, int(data.get("max_price") or 1000))
        if not item:
            return web.json_response({"ok": False, "error": "Inserisci il nome dell'oggetto"}, status=400)
        # Identifica l'utente Discord reale che ha impostato l'alert (per inviargli un DM diretto)
        auth_u = None
        try:
            from discord_auth import get_authenticated_user
            auth_u = get_authenticated_user(request)
        except Exception:
            auth_u = None
        uid = ""
        uname = (data.get("user_name") or "Gilda")[:40]
        if auth_u:
            uid = str(auth_u.get("id") or "").strip()
            uname = (auth_u.get("global_name") or auth_u.get("username") or uname)[:40]
        elif data.get("user_id") and str(data.get("user_id")).isdigit():
            uid = str(data.get("user_id")).strip()
        alerts = _guild_market_alerts(gid)
        entry = {
            "id": uuid.uuid4().hex[:8],
            "item": item,
            "max_price": max_price,
            "last_best": None,
            "last_checked": None,
            "last_notified_price": None,
            "last_notified_at": 0,
            "created_by_id": uid or None,
            "created_by": uname,
        }
        alerts.insert(0, entry)
        _save_guild_market_alerts(gid, alerts)
        return web.json_response({"ok": True, "alert": entry, "alerts": alerts})

    async def api_market_alerts_delete(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        aid = (data.get("id") or "").strip()
        alerts = [a for a in _guild_market_alerts(gid) if a["id"] != aid]
        _save_guild_market_alerts(gid, alerts)
        return web.json_response({"ok": True, "alerts": alerts})

    async def api_market_alerts_check(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        hits = await check_and_notify_market_alerts(bot, player_manager, only_guild_id=gid, force=True)
        return web.json_response({"ok": True, "hits": hits, "alerts": _guild_market_alerts(gid)})

    # ==================================================================
    # 5. 🗳️ SONDAGGI / VOTAZIONI LIVE
    # ==================================================================
    def _guild_polls(gid: str) -> List[Dict[str, Any]]:
        return _load_json(POLLS_FILE, {}).get(gid, [])

    def _save_guild_polls(gid: str, polls: List[Dict[str, Any]]) -> None:
        all_p = _load_json(POLLS_FILE, {})
        all_p[gid] = polls[:30]
        _save_json(POLLS_FILE, all_p)

    async def api_polls_list(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        return web.json_response({"polls": _guild_polls(gid)})

    async def api_polls_create(request: web.Request):
        import discord
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        question = (data.get("question") or "").strip()[:140]
        raw_opts = data.get("options") or []
        opts = [str(o).strip()[:60] for o in raw_opts if str(o).strip()][:6]
        if not question or len(opts) < 2:
            return web.json_response({"ok": False, "error": "Inserisci una domanda e almeno 2 opzioni"}, status=400)
        creator = (data.get("user_name") or "Console")[:40]
        poll = {
            "id": uuid.uuid4().hex[:8],
            "question": question,
            "options": [{"text": o, "votes": []} for o in opts],
            "created_by": creator,
            "closed": False,
            "created_at": int(time.time()),
        }
        polls = _guild_polls(gid)
        polls.insert(0, poll)
        _save_guild_polls(gid, polls)
        lines = "\n".join(f"• {o}" for o in opts)
        emb = discord.Embed(title=f"🗳️ Nuovo Sondaggio: {question}", description=f"{lines}\n\nAperto da **{creator}** tramite Franchino AI!", color=0x3498DB)
        await notify_discord(player, embed=emb)
        try:
            from smart_features import push_notification
            push_notification("🗳️ Nuovo Sondaggio", f"{creator}: {question}", kind="poll")
        except Exception:
            pass
        if player and player.voice_client and player.voice_client.is_connected():
            spoken = f"Attenzione ragazzi! Nuovo sondaggio da {creator}: {question} Le opzioni sono: {', '.join(opts)}. Andate a votare!"
            asyncio.create_task(player.speak_tts(spoken, wait=False, interrupt_music=True))
        return web.json_response({"ok": True, "poll": poll, "polls": polls})

    async def api_polls_vote(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        pid = (data.get("id") or "").strip()
        idx = int(data.get("option", -1))
        voter = (data.get("user_name") or "Ospite").strip()[:40]
        polls = _guild_polls(gid)
        for p in polls:
            if p["id"] == pid:
                if p.get("closed"):
                    return web.json_response({"ok": False, "error": "Sondaggio chiuso"}, status=400)
                if not (0 <= idx < len(p["options"])):
                    return web.json_response({"ok": False, "error": "Opzione non valida"}, status=400)
                for o in p["options"]:
                    if voter in o["votes"]:
                        o["votes"].remove(voter)
                p["options"][idx]["votes"].append(voter)
                _save_guild_polls(gid, polls)
                return web.json_response({"ok": True, "poll": p, "polls": polls})
        return web.json_response({"ok": False, "error": "Sondaggio non trovato"}, status=404)

    async def api_polls_close(request: web.Request):
        import discord
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        pid = (data.get("id") or "").strip()
        polls = _guild_polls(gid)
        for p in polls:
            if p["id"] == pid:
                p["closed"] = True
                _save_guild_polls(gid, polls)
                summary = "\n".join(f"• **{o['text']}**: {len(o['votes'])} voti" for o in p["options"])
                emb = discord.Embed(title=f"🏁 Sondaggio chiuso: {p['question']}", description=summary, color=0x1DB954)
                await notify_discord(player, embed=emb)
                if player and player.voice_client and player.voice_client.is_connected() and p["options"]:
                    top = max(p["options"], key=lambda x: len(x["votes"]))
                    vcnt = len(top["votes"])
                    spoken = (
                        f"Sondaggio chiuso: {p['question']} Vince {top['text']} con {vcnt} voti!"
                        if vcnt > 0
                        else f"Sondaggio chiuso: {p['question']} Nessun voto registrato."
                    )
                    asyncio.create_task(player.speak_tts(spoken, wait=False, interrupt_music=True))
                return web.json_response({"ok": True, "polls": polls})
        return web.json_response({"ok": False, "error": "Sondaggio non trovato"}, status=404)

    async def api_polls_delete(request: web.Request):
        data = await request.json()
        guild, _ = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        pid = (data.get("id") or "").strip()
        polls = [p for p in _guild_polls(gid) if p["id"] != pid]
        _save_guild_polls(gid, polls)
        return web.json_response({"ok": True, "polls": polls})

    # Registra tutte le route
    app.router.add_get("/api/quiz/question", api_quiz_question)
    app.router.add_post("/api/quiz/speak", api_quiz_speak)
    app.router.add_get("/api/quiz/status", api_quiz_status)
    app.router.add_post("/api/quiz/answer", api_quiz_answer)
    app.router.add_get("/api/quiz/leaderboard", api_quiz_leaderboard)

    app.router.add_get("/api/intro/get", api_intro_get)
    app.router.add_post("/api/intro/save", api_intro_save)
    app.router.add_post("/api/intro/upload", api_intro_upload)
    app.router.add_post("/api/intro/clear", api_intro_clear)
    app.router.add_post("/api/intro/test", api_intro_test)

    app.router.add_get("/api/playlists", api_playlists_list)
    app.router.add_post("/api/playlists/create", api_playlists_create)
    app.router.add_post("/api/playlists/rename", api_playlists_rename)
    app.router.add_post("/api/playlists/delete", api_playlists_delete)
    app.router.add_post("/api/playlists/add", api_playlists_add)
    app.router.add_post("/api/playlists/remove", api_playlists_remove)
    app.router.add_post("/api/playlists/play", api_playlists_play)

    app.router.add_get("/api/uo/market_alerts", api_market_alerts_list)
    app.router.add_post("/api/uo/market_alerts/add", api_market_alerts_add)
    app.router.add_post("/api/uo/market_alerts/delete", api_market_alerts_delete)
    app.router.add_post("/api/uo/market_alerts/check", api_market_alerts_check)

    async def api_voice_greet(request: web.Request):
        data = await request.json()
        target = (data.get("name") or "").strip()[:48]
        sender = (data.get("user_name") or "la dashboard").strip()[:40]
        if not target:
            return web.json_response({"ok": False, "error": "Nome utente mancante"}, status=400)
        _, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not player or not getattr(player, "voice_client", None) or not player.voice_client.is_connected():
            return web.json_response({"ok": False, "error": "Franchino non è in vocale!"}, status=400)
        await notify_discord(player, f"👋 **{sender}** ha mandato un saluto a **{target}** nel canale vocale!")
        asyncio.create_task(
            player.speak_tts(
                f"Ehi {target}! Un grande saluto da {sender}!",
                wait=False,
                interrupt_music=True,
            )
        )
        return web.json_response({"ok": True, "target": target})

    app.router.add_post("/api/voice/greet", api_voice_greet)

    app.router.add_get("/api/polls", api_polls_list)
    app.router.add_post("/api/polls/create", api_polls_create)
    app.router.add_post("/api/polls/vote", api_polls_vote)
    app.router.add_post("/api/polls/close", api_polls_close)
    app.router.add_post("/api/polls/delete", api_polls_delete)


async def check_and_notify_market_alerts(
    bot,
    player_manager=None,
    only_guild_id: Optional[str] = None,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """
    Controlla gli alert di Vendor Search su UO Outlands e invia esclusivamente un DM Discord diretto
    all'utente che ha impostato l'alert (mai in #musica o altri canali pubblici).
    Evita spam dello stesso prezzo per 6 ore (salvo force=True).
    """
    from uo_outlands_service import search_vendor
    all_alerts = _load_json(MARKET_ALERTS_FILE, {})
    if not all_alerts:
        return []
    target_gids = [only_guild_id] if only_guild_id else list(all_alerts.keys())
    now = int(time.time())
    hits: List[Dict[str, Any]] = []
    changed = False

    for gid in target_gids:
        alerts = all_alerts.get(gid) or []
        if not alerts:
            continue
        for a in alerts[:12]:
            try:
                res = await search_vendor(a["item"], max_results=5)
                a["last_checked"] = now
                changed = True
                if not res or not getattr(res, "items", None):
                    continue
                best = min(res.items, key=lambda x: x.price)
                a["last_best"] = best.price
                a["last_vendor"] = best.vendor_name
                max_p = int(a.get("max_price") or 0)
                if best.price > max_p:
                    continue
                already_sent = (
                    not force
                    and a.get("last_notified_price") == best.price
                    and (now - int(a.get("last_notified_at") or 0)) < 21600
                )
                hit_info = {
                    "item": a["item"],
                    "found_name": best.item_name,
                    "price": best.price,
                    "max_price": max_p,
                    "vendor": best.vendor_name,
                    "location": getattr(best, "location", "") or "",
                    "owner_id": a.get("created_by_id"),
                    "dm_sent": False,
                }
                hits.append(hit_info)
                if already_sent:
                    continue

                a["last_notified_price"] = best.price
                a["last_notified_at"] = now
                changed = True

                # Notifica in-app
                try:
                    from smart_features import push_notification
                    push_notification(
                        "💰 Alert Vendor Search UO",
                        f"{best.item_name} a {best.price:,} gp su {best.vendor_name}",
                        kind="market",
                    )
                except Exception:
                    pass

                # Costruisci messaggio diretto all'utente
                owner_id = str(a.get("created_by_id") or "").strip()
                owner_name = a.get("created_by") or "Avventuriero"
                loc_str = f"\n📍 Posizione: **{hit_info['location']}**" if hit_info["location"] else ""
                dm_text = (
                    f"💰 **Alert Vendor Search • UO Outlands!**\n"
                    f"L'oggetto che stavi cercando è disponibile sotto la tua soglia!\n\n"
                    f"• Oggetto: **{best.item_name}**\n"
                    f"• Prezzo: **`{best.price:,} gp`** (tua soglia: `{max_p:,} gp`)\n"
                    f"• Vendor: **{best.vendor_name}**{loc_str}\n"
                    f"• Apri Franchino App: https://franchino-app.duckdns.org"
                )
                dm_sent = False
                if bot is not None:
                    target_user = None
                    if owner_id.isdigit():
                        try:
                            target_user = bot.get_user(int(owner_id)) or await bot.fetch_user(int(owner_id))
                        except Exception:
                            target_user = None
                    # Se un vecchio alert non aveva user_id, cerca il membro per nome nella guild per inviare comunque in DM
                    if target_user is None and owner_name:
                        try:
                            g_obj = bot.get_guild(int(gid)) if str(gid).isdigit() else None
                            if g_obj:
                                low = owner_name.strip().lower()
                                for m in getattr(g_obj, "members", ()):
                                    if (
                                        (getattr(m, "display_name", "") or "").lower() == low
                                        or (getattr(m, "name", "") or "").lower() == low
                                        or (getattr(m, "global_name", "") or "").lower() == low
                                    ):
                                        target_user = m
                                        break
                        except Exception:
                            pass
                    if target_user is not None:
                        try:
                            await target_user.send(dm_text)
                            dm_sent = True
                        except Exception as e:
                            logger.warning(f"Impossibile inviare DM alert Vendor Search a {owner_name} ({owner_id}): {e}")
                hit_info["dm_sent"] = dm_sent
                # Solo chat privata (DM): mai inviare alert Vendor Search in #musica o altri canali pubblici.
            except Exception:
                continue

    if changed:
        _save_json(MARKET_ALERTS_FILE, all_alerts)
    return hits
