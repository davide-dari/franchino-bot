"""
citofono.py - Citofono Vocale & Testuale di Franchino
=====================================================
Permette a chi è fuori dal canale vocale (o dentro Discord) di:
  - Registrare/inviare un messaggio vocale al volo a TUTTO il canale Discord
    (Franchino annuncia: "<UTENTE> ha mandato un vocale dal citofono!" e lo riproduce!)
  - Inviare un messaggio vocale o testuale nella casella Citofono di un utente specifico
    (anche tramite comando vocale: "Franchino manda audio a <UTENTE>")
  - Riascoltare e leggere la cronologia dei messaggi vocali e testuali del Citofono
  - Inviare messaggi DM e spostare utenti tra canali vocali dal menu utente
"""

import asyncio
import io
import json
import logging
import os
import time
import uuid
import wave
from typing import Any, Dict, List, Optional

from aiohttp import web

logger = logging.getLogger("Franchino.Citofono")

DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
CITOFONO_DIR = os.path.join(DATA_DIR, "citofono")
CITOFONO_INDEX = os.path.join(CITOFONO_DIR, "index.json")

_ALLOWED_AUDIO_EXTS = (".webm", ".mp3", ".wav", ".ogg", ".m4a", ".opus")
_MAX_AUDIO_BYTES = 6 * 1024 * 1024


def _load_index() -> List[Dict[str, Any]]:
    try:
        if os.path.isfile(CITOFONO_INDEX):
            with open(CITOFONO_INDEX, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
    except Exception:
        pass
    return []


def _save_index(items: List[Dict[str, Any]]) -> None:
    os.makedirs(CITOFONO_DIR, exist_ok=True)
    with open(CITOFONO_INDEX, "w", encoding="utf-8") as f:
        json.dump(items[:100], f, ensure_ascii=False, indent=2)


def pcm48k_stereo_to_wav(stereo_pcm_48k: bytes) -> bytes:
    """Converte PCM stereo 48kHz s16le catturato da Discord in file WAV standard."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(stereo_pcm_48k)
    return buf.getvalue()


def save_citofono_voice_message(
    guild_id: str,
    sender_id: str,
    sender_name: str,
    target_id: str,
    target_name: str,
    audio_bytes: bytes,
    ext: str = ".webm",
) -> Dict[str, Any]:
    """Salva un messaggio vocale nel Citofono e aggiorna l'indice."""
    os.makedirs(CITOFONO_DIR, exist_ok=True)
    clean_ext = ext.lower() if ext.lower() in _ALLOWED_AUDIO_EXTS else ".webm"
    mid = uuid.uuid4().hex[:10]
    filename = f"cito_{mid}{clean_ext}"
    fpath = os.path.join(CITOFONO_DIR, filename)
    with open(fpath, "wb") as f:
        f.write(audio_bytes)
    entry = {
        "id": mid,
        "kind": "voice",
        "guild_id": str(guild_id),
        "sender_id": str(sender_id or "0"),
        "sender_name": str(sender_name or "Ospite")[:48],
        "target_id": str(target_id or "channel"),
        "target_name": str(target_name or "Canale Discord")[:48],
        "filename": filename,
        "audio_url": f"/api/citofono/audio/{filename}",
        "text": "",
        "created_at": int(time.time()),
    }
    items = _load_index()
    items.insert(0, entry)
    _save_index(items)
    return entry


def save_citofono_text_message(
    guild_id: str,
    sender_id: str,
    sender_name: str,
    target_id: str,
    target_name: str,
    text: str,
) -> Dict[str, Any]:
    """Salva un messaggio testuale nel Citofono e aggiorna l'indice."""
    mid = uuid.uuid4().hex[:10]
    entry = {
        "id": mid,
        "kind": "text",
        "guild_id": str(guild_id),
        "sender_id": str(sender_id or "0"),
        "sender_name": str(sender_name or "Ospite")[:48],
        "target_id": str(target_id or "channel"),
        "target_name": str(target_name or "Canale Discord")[:48],
        "filename": "",
        "audio_url": "",
        "text": str(text or "").strip()[:500],
        "created_at": int(time.time()),
    }
    items = _load_index()
    items.insert(0, entry)
    _save_index(items)
    return entry


def _find_member(guild: Any, user_id: str) -> Optional[Any]:
    if not guild or not user_id:
        return None
    for m in getattr(guild, "members", []) or []:
        if str(getattr(m, "id", "")) == str(user_id):
            return m
    return None


def _resolve_target(guild: Any, target: str) -> tuple[str, str, Optional[Any]]:
    t = (target or "channel").strip()
    if not t or t == "channel":
        return "channel", "Canale Discord", None
    member = _find_member(guild, t)
    if member:
        return str(member.id), (getattr(member, "display_name", None) or getattr(member, "name", "Utente")), member
    return t, "Utente", None


def register_citofono_routes(
    app: web.Application,
    bot: Any,
    player_manager: Any,
    pick_guild_and_player: Any,
    notify_discord: Any,
) -> None:
    # --- Lista messaggi Citofono ---
    async def api_citofono_messages(request: web.Request):
        guild, _ = pick_guild_and_player(bot, player_manager, request.query.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        uid = (request.query.get("user_id") or "").strip()
        flt = (request.query.get("filter") or "all").strip().lower()
        items = [x for x in _load_index() if x.get("guild_id") in (gid, "default")]
        if flt == "channel":
            items = [x for x in items if x.get("target_id") == "channel"]
        elif flt == "mine" and uid:
            items = [x for x in items if x.get("target_id") == uid or x.get("sender_id") == uid]
        return web.json_response({"ok": True, "messages": items[:60]})

    # --- Serve audio Citofono (safe, no path traversal) ---
    async def api_citofono_audio(request: web.Request):
        fname = os.path.basename(request.match_info.get("filename", ""))
        if not fname.startswith("cito_") or os.path.splitext(fname)[1].lower() not in _ALLOWED_AUDIO_EXTS:
            return web.Response(status=404, text="Audio non trovato")
        fpath = os.path.join(CITOFONO_DIR, fname)
        if not os.path.isfile(fpath):
            return web.Response(status=404, text="Audio non trovato")
        return web.FileResponse(fpath)

    # --- Invia messaggio vocale dal Citofono ---
    async def api_citofono_send_voice(request: web.Request):
        from player import play_custom_audio_file
        reader = await request.multipart()
        sender_id = "0"
        sender_name = "Ospite"
        target_raw = "channel"
        gid_raw = ""
        file_bytes = b""
        orig_name = "citofono.webm"
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "user_id":
                sender_id = (await part.text()).strip()
            elif part.name == "user_name":
                sender_name = (await part.text()).strip()[:48] or "Ospite"
            elif part.name == "target":
                target_raw = (await part.text()).strip() or "channel"
            elif part.name == "guild_id":
                gid_raw = (await part.text()).strip()
            elif part.name == "file":
                orig_name = part.filename or orig_name
                chunks = []
                total = 0
                while True:
                    chunk = await part.read_chunk(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_AUDIO_BYTES:
                        return web.json_response({"ok": False, "error": "Audio troppo grande (max 6 MB)"}, status=400)
                    chunks.append(chunk)
                file_bytes = b"".join(chunks)

        if not file_bytes:
            return web.json_response({"ok": False, "error": "Nessun audio ricevuto"}, status=400)

        guild, player = pick_guild_and_player(bot, player_manager, gid_raw or None)
        gid = str(guild.id) if guild else "default"
        target_id, target_name, target_member = _resolve_target(guild, target_raw)
        ext = os.path.splitext(orig_name)[1].lower()
        entry = save_citofono_voice_message(gid, sender_id, sender_name, target_id, target_name, file_bytes, ext=ext)
        fpath = os.path.join(CITOFONO_DIR, entry["filename"])

        try:
            from smart_features import push_notification
            push_notification("📞 Citofono Vocale", f"{sender_name} → {target_name}", kind="citofono")
        except Exception:
            pass

        if target_id == "channel":
            await notify_discord(player, f"📞 **{sender_name}** ha mandato un **messaggio vocale** dal Citofono!")
            if player and getattr(player, "voice_client", None) and player.voice_client.is_connected():
                async def _announce_and_play():
                    try:
                        await player.speak_tts(
                            f"{sender_name} ha mandato un vocale dal citofono!",
                            wait=True,
                            interrupt_music=True,
                        )
                    except Exception:
                        pass
                    await play_custom_audio_file(player, fpath, interrupt_music=True, resume=True)
                asyncio.create_task(_announce_and_play())
        else:
            await notify_discord(player, f"📞 **{sender_name}** ha lasciato un **vocale nel Citofono** per **{target_name}**!")
            if target_member and hasattr(target_member, "send"):
                try:
                    await target_member.send(f"📞 **{sender_name}** ti ha lasciato un messaggio vocale nel **Citofono** di Franchino! Apri la dashboard per riascoltarlo.")
                except Exception:
                    pass

        return web.json_response({"ok": True, "entry": entry})

    # --- Invia messaggio testuale dal Citofono ---
    async def api_citofono_send_text(request: web.Request):
        data = await request.json()
        text = (data.get("text") or "").strip()[:500]
        if not text:
            return web.json_response({"ok": False, "error": "Scrivi un messaggio"}, status=400)
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        gid = str(guild.id) if guild else "default"
        sender_id = str(data.get("user_id") or "0")
        sender_name = str(data.get("user_name") or "Ospite")[:48]
        target_id, target_name, target_member = _resolve_target(guild, data.get("target") or "channel")
        entry = save_citofono_text_message(gid, sender_id, sender_name, target_id, target_name, text)

        try:
            from smart_features import push_notification
            push_notification("📞 Citofono Testo", f"{sender_name}: {text[:80]}", kind="citofono")
        except Exception:
            pass

        if target_id == "channel":
            await notify_discord(player, f"📞 **{sender_name}** *(Citofono)*: {text}")
            if player and getattr(player, "voice_client", None) and player.voice_client.is_connected():
                asyncio.create_task(
                    player.speak_tts(
                        f"{sender_name} scrive dal citofono: {text}",
                        wait=False,
                        interrupt_music=True,
                    )
                )
        else:
            await notify_discord(player, f"📞 **{sender_name}** ha lasciato un messaggio nel Citofono per **{target_name}**.")
            if target_member and hasattr(target_member, "send"):
                try:
                    await target_member.send(f"📞 **Messaggio nel Citofono da {sender_name}:**\n{text}")
                except Exception:
                    pass

        return web.json_response({"ok": True, "entry": entry})

    # --- Elimina messaggio Citofono ---
    async def api_citofono_delete(request: web.Request):
        data = await request.json()
        mid = (data.get("id") or "").strip()
        items = _load_index()
        kept = []
        for it in items:
            if it.get("id") == mid:
                fn = it.get("filename")
                if fn:
                    fp = os.path.join(CITOFONO_DIR, os.path.basename(fn))
                    if os.path.isfile(fp):
                        try:
                            os.remove(fp)
                        except Exception:
                            pass
                continue
            kept.append(it)
        _save_index(kept)
        return web.json_response({"ok": True, "messages": kept[:60]})

    # --- Azioni dirette su utente connesso: Invia DM & Sposta di canale ---
    async def api_voice_dm(request: web.Request):
        data = await request.json()
        target_id = str(data.get("target_id") or "").strip()
        text = (data.get("text") or "").strip()[:500]
        sender_name = str(data.get("user_name") or "Ospite")[:48]
        if not target_id or not text:
            return web.json_response({"ok": False, "error": "Destinatario o messaggio mancante"}, status=400)
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        member = _find_member(guild, target_id)
        if not member:
            return web.json_response({"ok": False, "error": "Utente non trovato"}, status=404)
        # Salva anche nel Citofono del destinatario
        target_name = getattr(member, "display_name", None) or getattr(member, "name", "Utente")
        save_citofono_text_message(str(guild.id), str(data.get("user_id") or "0"), sender_name, str(member.id), target_name, text)
        sent_dm = False
        if hasattr(member, "send"):
            try:
                await member.send(f"💬 **Messaggio da {sender_name} (via Franchino):**\n{text}")
                sent_dm = True
            except Exception:
                sent_dm = False
        if not sent_dm:
            await notify_discord(player, f"💬 **{sender_name}** → **{target_name}**: {text}")
        return web.json_response({"ok": True, "sent_dm": sent_dm, "target_name": target_name})

    async def api_voice_move(request: web.Request):
        data = await request.json()
        target_id = str(data.get("target_id") or "").strip()
        channel_id = str(data.get("channel_id") or "").strip()
        sender_name = str(data.get("user_name") or "Ospite")[:48]
        guild, player = pick_guild_and_player(bot, player_manager, data.get("guild_id"))
        if not guild:
            return web.json_response({"ok": False, "error": "Server non disponibile"}, status=400)
        member = _find_member(guild, target_id)
        if not member:
            return web.json_response({"ok": False, "error": "Utente non trovato"}, status=404)
        ch = next((c for c in getattr(guild, "voice_channels", []) or [] if str(getattr(c, "id", "")) == channel_id), None)
        if not ch:
            return web.json_response({"ok": False, "error": "Canale vocale non trovato"}, status=404)
        try:
            await member.move_to(ch, reason=f"Spostato da {sender_name} via Franchino Web App")
        except Exception as e:
            logger.warning(f"Errore spostamento utente {target_id} -> {channel_id}: {e}")
            return web.json_response({"ok": False, "error": "Permessi insufficienti per spostare l'utente"}, status=403)
        t_name = getattr(member, "display_name", None) or getattr(member, "name", "Utente")
        await notify_discord(player, f"🔀 **{sender_name}** ha spostato **{t_name}** in **{ch.name}**!")
        return web.json_response({"ok": True, "channel_name": ch.name, "target_name": t_name})

    app.router.add_get("/api/citofono/messages", api_citofono_messages)
    app.router.add_get("/api/citofono/audio/{filename}", api_citofono_audio)
    app.router.add_post("/api/citofono/send_voice", api_citofono_send_voice)
    app.router.add_post("/api/citofono/send_text", api_citofono_send_text)
    app.router.add_post("/api/citofono/delete", api_citofono_delete)
    app.router.add_post("/api/voice/dm", api_voice_dm)
    app.router.add_post("/api/voice/move", api_voice_move)
