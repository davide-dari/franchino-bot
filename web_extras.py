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
from typing import Any, Dict, List

from aiohttp import web

logger = logging.getLogger("Franchino.WebExtras")

DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
PLAYLISTS_FILE = os.path.join(DATA_DIR, "server_playlists.json")
MARKET_ALERTS_FILE = os.path.join(DATA_DIR, "vendor_alerts.json")
POLLS_FILE = os.path.join(DATA_DIR, "polls.json")

_ACTIVE_QUIZ: Dict[str, Dict[str, Any]] = {}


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
        q = pick_quiz_question(cat)
        qid = uuid.uuid4().hex[:8]
        _ACTIVE_QUIZ[qid] = {
            "question": q["question"],
            "options": q["options"],
            "answer": int(q.get("answer_idx", q.get("answer", 0))),
            "category": q.get("category", "generale"),
            "created_at": time.time(),
            "answered_by": [],
        }
        # Pulisci vecchie domande > 20 min
        now = time.time()
        for k in list(_ACTIVE_QUIZ.keys()):
            if now - _ACTIVE_QUIZ[k]["created_at"] > 1200:
                _ACTIVE_QUIZ.pop(k, None)
        return web.json_response({
            "ok": True,
            "id": qid,
            "category": q.get("category", "generale"),
            "question": q["question"],
            "options": q["options"],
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
        for tr in pl["tracks"][:15]:
            try:
                songs = await player.source_manager.resolve_url_or_query(tr["query"], requester=req_user)
                if songs:
                    await player.add_songs(songs, text_channel=getattr(player, "text_channel", None))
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
        alerts = _guild_market_alerts(gid)
        entry = {
            "id": uuid.uuid4().hex[:8],
            "item": item,
            "max_price": max_price,
            "last_best": None,
            "last_checked": None,
            "created_by": (data.get("user_name") or "Gilda")[:40],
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
        from uo_outlands_service import search_vendor
        data = await request.json()
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        alerts = _guild_market_alerts(gid)
        hits = []
        for a in alerts[:8]:
            try:
                res = await search_vendor(a["item"], max_results=5)
                if res.items:
                    best = min(res.items, key=lambda x: x.price)
                    a["last_best"] = best.price
                    a["last_vendor"] = best.vendor_name
                    a["last_checked"] = int(time.time())
                    if best.price <= int(a["max_price"]):
                        hits.append({"item": a["item"], "price": best.price, "max_price": a["max_price"], "vendor": best.vendor_name})
                        await notify_discord(
                            player,
                            f"💰 **Allarme Market UO Outlands!**\n**{best.item_name}** a **`{best.price:,} gp`** (soglia `{a['max_price']:,} gp`) su **{best.vendor_name}**!",
                        )
            except Exception:
                continue
        _save_guild_market_alerts(gid, alerts)
        return web.json_response({"ok": True, "hits": hits, "alerts": alerts})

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
        emb = discord.Embed(title=f"🗳️ Nuovo Sondaggio: {question}", description=f"{lines}\n\nAperto da **{creator}** dalla Web App!", color=0x3498DB)
        await notify_discord(player, embed=emb)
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

    app.router.add_get("/api/polls", api_polls_list)
    app.router.add_post("/api/polls/create", api_polls_create)
    app.router.add_post("/api/polls/vote", api_polls_vote)
    app.router.add_post("/api/polls/close", api_polls_close)
    app.router.add_post("/api/polls/delete", api_polls_delete)
