import asyncio
import collections
import json
import logging
import os
import random
import time
from typing import Optional, List, Dict, Tuple, Union, Any
import discord
from discord.ext import commands

from config import (
    COMMAND_PREFIX,
    DEFAULT_VOLUME,
    INACTIVITY_TIMEOUT,
    VOICE_RECONNECT_GRACE,
    COLOR_FRANCHINO,
    COLOR_INFO,
    FRANCHINO_QUOTES,
    FRANCHINO_ENTRANCE_QUOTES
)
from sources import SongInfo, SourceManager, format_duration
from latency import latency
from views import FranchinoControlsView, QueuePaginationView

logger = logging.getLogger("Franchino.Player")

FFMPEG_OPTIONS = {
    "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5",
    "options": "-vn"
}


def is_voice_link_reconnecting(vc) -> bool:
    """True se il voice client NON è connesso ma non è nemmeno morto.

    discord.py 2.7 tiene la sessione vocale in una macchina a stati
    (`VoiceConnectionState`) e `is_connected()` risponde True solo nello stato
    finale `connected`: durante un kick di Discord (close 4014/4022), un cambio
    di voice server (4015) o un micro-drop di rete lo stato è intermedio
    (`set_guild_voice_state`, `websocket_connected`, `got_ip_discovery`, ...) e
    il client sta già ricucendo da solo. In quella finestra NON va distrutto:
    force-disconnectarlo è ciò che trasformava un drop di 2 secondi in
    un'uscita dalla stanza con blackout di 60 secondi (e in rate limit 4021).
    """
    if vc is None:
        return False
    try:
        if vc.is_connected():
            return False
    except Exception:
        return False

    conn = getattr(vc, "_connection", None)
    state = getattr(conn, "state", None)
    if state is None:
        return False
    name = str(getattr(state, "name", state)).strip().lower()
    return name not in ("disconnected", "none", "")


# ==============================================================================
# TTS: cache su disco e preriscaldamento delle frasi canoniche
# ------------------------------------------------------------------------------
# La generazione vocale (edge-tts, fallback gTTS) costa 300-700 ms di rete: le
# frasi che Franchino pronuncia sempre uguali vengono pre-generate all'avvio
# così la risposta parte a latenza zero.
# ==============================================================================
TTS_CACHE_DIR = "/tmp/franchino_cache"

# Frasi pronunciate identiche ad ogni sessione (vedi voice_commands.py)
WARM_TTS_PHRASES: Tuple[str, ...] = (
    "Magia! Dimmi tutto, sono qui in console!",
    "Dimmi il titolo!",
    "A chi vuoi mandare il messaggio?",
    "Ti sento forte e chiaro! Se mi senti a scatti, dimmi pure Franchino riavviati!",
)


USER_INTROS_DIR = os.path.join(
    os.getenv("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")),
    "user_intros",
)
ALLOWED_INTRO_AUDIO_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".webm")


def get_audio_intro_path(guild_id: int | str, user_id: int | str) -> Optional[str]:
    """Restituisce il percorso del file audio intro personalizzato dell'utente, se esiste."""
    prefix = f"{guild_id}_{user_id}"
    for ext in ALLOWED_INTRO_AUDIO_EXTS:
        candidate = os.path.join(USER_INTROS_DIR, f"{prefix}{ext}")
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 100:
            return candidate
    return None


def remove_audio_intro_files(guild_id: int | str, user_id: int | str) -> int:
    """Rimuove eventuali file audio intro personalizzati dell'utente."""
    removed = 0
    prefix = f"{guild_id}_{user_id}"
    for ext in ALLOWED_INTRO_AUDIO_EXTS:
        candidate = os.path.join(USER_INTROS_DIR, f"{prefix}{ext}")
        try:
            if os.path.isfile(candidate):
                os.remove(candidate)
                removed += 1
        except OSError:
            pass
    return removed


async def play_custom_audio_file(
    player,
    file_path: str,
    interrupt_music: bool = False,
    resume: bool = True,
) -> bool:
    """Riproduce un file audio locale (intro vocale o suono custom soundboard) nel canale vocale."""
    if not file_path or not os.path.isfile(file_path):
        logger.warning(f"File audio custom non trovato: '{file_path}'")
        return False

    vc = getattr(player, "voice_client", None)
    if (not vc or not vc.is_connected()) and getattr(player, "guild", None) is not None:
        gvc = getattr(player.guild, "voice_client", None)
        if gvc and gvc.is_connected():
            vc = gvc
            player.voice_client = gvc

    if not vc or not vc.is_connected():
        logger.warning("Impossibile riprodurre audio custom: bot non connesso al canale vocale.")
        return False

    if (player.is_playing() or player.is_paused() or vc.is_playing() or vc.is_paused()) and not interrupt_music:
        logger.info(f"Audio custom '{os.path.basename(file_path)}' saltato: canale occupato (interrupt_music=False).")
        return False

    try:
        was_playing_music = (
            player.is_playing()
            and not getattr(player, "_playing_tts", False)
            and getattr(player, "current", None) is not None
        )
        if was_playing_music and getattr(player.current, "stream_url", None) and getattr(player, "_interrupted_song", None) is None:
            player._interrupted_song = player.current
            player._interrupted_elapsed = max(0, int(time.monotonic() - getattr(player, "_track_start_monotonic", time.monotonic())))

        if vc.is_playing() or vc.is_paused():
            try:
                if hasattr(vc, "stop_playing"):
                    vc.stop_playing()
                else:
                    vc.stop()
            except Exception:
                pass
            for _ in range(10):
                if not vc.is_playing() and not vc.is_paused():
                    break
                await asyncio.sleep(0.03)

        player._playing_tts = True
        player._is_tts_source = True
        player._tts_start_time = time.monotonic()

        loop = getattr(getattr(player, "bot", None), "loop", None)

        def _after_custom(err):
            player._playing_tts = False
            player._is_tts_source = False
            if err:
                logger.warning(f"Errore callback riproduzione audio custom '{file_path}': {err}")
            if resume and getattr(player, "_interrupted_song", None) and not getattr(player, "_manual_stop", False) and loop:
                try:
                    asyncio.run_coroutine_threadsafe(player.resume_interrupted_song(), loop)
                except Exception as re_err:
                    logger.warning(f"Errore ripresa brano dopo audio custom: {re_err}")

        source = discord.FFmpegPCMAudio(file_path, options="-vn -af volume=1.4")
        vol = min(1.0, max(0.80, float(getattr(player, "volume", 0.5)) + 0.30))
        transformed = discord.PCMVolumeTransformer(source, volume=vol)
        vc.play(transformed, after=_after_custom)
        logger.info(f"🔊 Riproduzione audio custom avviata: {os.path.basename(file_path)} (vol={vol:.2f})")
        return True
    except Exception as e:
        player._playing_tts = False
        player._is_tts_source = False
        logger.warning(f"Errore riproduzione file audio custom '{file_path}': {e}")
        return False


def _tts_cache_key(text: str, dramatic_fable: bool = False) -> str:
    """Chiave md5 stabile per una frase (stesso schema storico, cache già esistente valida)."""
    import hashlib
    return hashlib.md5(f"vocalist_v2_{text.strip().lower()}_{dramatic_fable}".encode("utf-8")).hexdigest()


VOICE_OVERRIDES_DIR = os.getenv(
    "FRANCHINO_VOICE_OVERRIDES_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds", "franchino", "custom"),
)


def _build_tts_af_chain(
    used_gtts_fallback: bool = False,
    vocalist_mode: bool = True,
    dramatic_fable: bool = False,
) -> str:
    """Costruisce la catena di filtri FFmpeg 'Franchino il Vocalist'."""
    filters = []
    if used_gtts_fallback:
        filters.append("asetrate=24000*0.78,aresample=48000,atempo=1.22")

    filters.append("equalizer=f=250:t=q:w=1.0:g=-3")
    filters.append("equalizer=f=500:t=q:w=1.2:g=1.5")
    filters.append("equalizer=f=2000:t=q:w=1.2:g=-2.5")
    filters.append("equalizer=f=4000:t=q:w=1.5:g=-2")
    filters.append("acompressor=threshold=-16dB:ratio=4:attack=5:release=50:makeup=3")

    if vocalist_mode:
        if dramatic_fable:
            filters.append("aecho=0.8:0.75:165|330:0.36|0.18")
        else:
            filters.append("aecho=0.8:0.75:140|280:0.28|0.14")
    filters.append("volume=1.4")
    return ",".join(filters)


def tts_dsp_cache_path(
    text: str,
    dramatic_fable: bool = False,
    vocalist_mode: bool = True,
    gtts: bool = False,
) -> str:
    """Path del file TTS già processato con la catena DSP (zero filtri a runtime)."""
    v_flag = "v1" if vocalist_mode else "v0"
    g_flag = ".gtts" if gtts else ""
    return os.path.join(TTS_CACHE_DIR, f"tts_{_tts_cache_key(text, dramatic_fable)}_{v_flag}{g_flag}.dsp.mp3")


def find_cached_dsp_tts(
    text: str,
    dramatic_fable: bool = False,
    vocalist_mode: bool = True,
) -> Optional[str]:
    """Cerca il file TTS post-DSP già renderizzato in cache."""
    for gtts in (False, True):
        p = tts_dsp_cache_path(text, dramatic_fable, vocalist_mode, gtts=gtts)
        try:
            if os.path.isfile(p) and os.path.getsize(p) > 100:
                return p
        except OSError:
            pass
    return None


async def render_dsp_tts_cache(
    src_path: str,
    text: str,
    dramatic_fable: bool = False,
    vocalist_mode: bool = True,
    used_gtts: bool = False,
) -> Optional[str]:
    """Pre-renderizza in background la catena DSP su disco per i playback successivi."""
    dest_path = tts_dsp_cache_path(text, dramatic_fable, vocalist_mode, gtts=used_gtts)
    try:
        if os.path.isfile(dest_path) and os.path.getsize(dest_path) > 100:
            return dest_path
        af_chain = _build_tts_af_chain(used_gtts, vocalist_mode, dramatic_fable)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-i",
            src_path,
            "-vn",
            "-af",
            af_chain,
            "-c:a",
            "libmp3lame",
            "-q:a",
            "2",
            dest_path,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=15.0)
        if proc.returncode == 0 and os.path.isfile(dest_path) and os.path.getsize(dest_path) > 100:
            return dest_path
    except Exception:
        pass
    return None


def tts_cache_path(text: str, dramatic_fable: bool = False, gtts: bool = False) -> str:
    """Path del file in cache. Il suffisso distingue la voce edge-tts da quella gTTS.

    Distinguere i due motori è necessario: la catena ffmpeg applica un pitch shift
    solo ai file gTTS. Con un nome unico, un file gTTS ripreso dalla cache veniva
    riprodotto senza il filtro di correzione (voce sbagliata dopo il primo ascolto).
    """
    suffix = ".gtts.mp3" if gtts else ".mp3"
    return os.path.join(TTS_CACHE_DIR, f"tts_{_tts_cache_key(text, dramatic_fable)}{suffix}")


def find_cached_tts(text: str, dramatic_fable: bool = False) -> Tuple[Optional[str], bool]:
    """Cerca la frase in cache (prima override voce reale, poi edge-tts/gTTS). Ritorna (path, usato_gtts)."""
    key = _tts_cache_key(text, dramatic_fable)
    if VOICE_OVERRIDES_DIR:
        for ext in (".mp3", ".wav"):
            override_path = os.path.join(VOICE_OVERRIDES_DIR, f"tts_{key}{ext}")
            try:
                if os.path.isfile(override_path) and os.path.getsize(override_path) > 100:
                    return override_path, False
            except OSError:
                pass

    edge_path = tts_cache_path(text, dramatic_fable, gtts=False)
    try:
        if os.path.isfile(edge_path) and os.path.getsize(edge_path) > 100:
            return edge_path, False
        gtts_path = tts_cache_path(text, dramatic_fable, gtts=True)
        if os.path.isfile(gtts_path) and os.path.getsize(gtts_path) > 100:
            return gtts_path, True
    except OSError:
        pass
    return None, False


async def generate_tts_file(text: str, dramatic_fable: bool = False) -> Tuple[Optional[str], bool]:
    """Genera il file vocale (edge-tts, poi gTTS) e lo lascia in cache.

    Ritorna (path, usato_gtts). Isolata da speak_tts per poter preriscaldare la
    cache all'avvio senza un player connesso.
    """
    try:
        os.makedirs(TTS_CACHE_DIR, exist_ok=True)
    except OSError as e:
        logger.debug(f"Impossibile creare la cache TTS: {e}")

    # 1. Microsoft Edge Neural TTS (voce maschile italiana espressiva)
    try:
        import edge_tts
        # Voce tarata sulle REGISTRAZIONI VERE (11 clip estratte, 16,2 s di
        # parlato, F0 mediana 157 Hz). Misurato:
        #   GiuseppeNeural a -6 Hz -> 155 Hz  (-0,2 semitoni)  <- più vicino
        #   DiegoNeural a 0 Hz     -> 193 Hz  (+3,6 semitoni)  <- troppo alta
        # Nota: la prima stima (197 Hz) veniva da voci URLATE su basi dance:
        # era un riferimento sbagliato e aveva fatto preferire Diego.
        pitch_val = "-8Hz" if dramatic_fable else "-6Hz"
        rate_val = "-4%" if dramatic_fable else "+0%"
        target = tts_cache_path(text, dramatic_fable, gtts=False)
        try:
            communicate = edge_tts.Communicate(
                text=text,
                voice="it-IT-GiuseppeMultilingualNeural",
                pitch=pitch_val,
                rate=rate_val,
            )
            await asyncio.wait_for(communicate.save(target), timeout=12.0)
        except Exception as ve:
            logger.warning(f"⚠️ GiuseppeMultilingualNeural non disponibile ({ve}), fallback su DiegoNeural...")
            communicate = edge_tts.Communicate(
                text=text,
                # Diego parte più in alto: per avvicinarsi ai 157 Hz serve uno
                # shift molto più marcato.
                voice="it-IT-DiegoNeural",
                pitch="-38Hz" if dramatic_fable else "-36Hz",
                rate=rate_val,
            )
            await asyncio.wait_for(communicate.save(target), timeout=12.0)

        if os.path.isfile(target) and os.path.getsize(target) > 100:
            logger.info(f"🔊 Audio vocalist generato con successo tramite edge-tts per: '{text[:45]}'")
            return target, False
    except Exception as e:
        logger.warning(f"⚠️ edge-tts non riuscito ({e}), fallback su gTTS in corso...")

    # 2. Fallback d'emergenza a gTTS (con pitch shift maschile in FFmpeg)
    def _generate_gtts(phrase: str, dest: str) -> bool:
        try:
            from gtts import gTTS
            tts = gTTS(text=phrase, lang="it", slow=False)
            tts.save(dest)
            return True
        except Exception as ge:
            logger.error(f"❌ Errore generazione anche con gTTS: {ge}")
            return False

    gtts_target = tts_cache_path(text, dramatic_fable, gtts=True)
    try:
        ok = await asyncio.wait_for(asyncio.to_thread(_generate_gtts, text, gtts_target), timeout=10.0)
    except Exception as ge:
        logger.warning(f"⚠️ Timeout o errore fallback gTTS: {ge}")
        ok = False

    if ok and os.path.isfile(gtts_target) and os.path.getsize(gtts_target) > 100:
        return gtts_target, True
    return None, False


async def warm_tts_cache(phrases: Optional[Tuple[str, ...]] = None) -> int:
    """Preriscalda la cache TTS delle frasi canoniche (best effort, mai bloccante)."""
    if phrases is None:
        phrases = WARM_TTS_PHRASES

    generati = 0
    for phrase in phrases:
        cached, used_gtts = find_cached_tts(phrase, False)
        if not cached:
            try:
                cached, used_gtts = await generate_tts_file(phrase, False)
                if cached:
                    generati += 1
            except Exception as e:
                logger.debug(f"Warm TTS fallito per '{phrase[:30]}': {e}")
                continue
        if cached and not find_cached_dsp_tts(phrase, False, True):
            try:
                await render_dsp_tts_cache(cached, phrase, dramatic_fable=False, vocalist_mode=True, used_gtts=used_gtts)
            except Exception:
                pass

    if generati:
        logger.info(f"🔊 Cache TTS preriscaldata: {generati} frasi canoniche pronte a latenza zero.")
    return generati


# ==============================================================================
# 12 Effetti Audio Musicali DJ in Tempo Reale (FFmpeg Audio Filters)
# ==============================================================================
DJ_EFFECTS: Dict[str, Dict[str, str]] = {
    "off": {
        "label": "Normale (Originale)",
        "emoji": "🎧",
        "filter": "",
    },
    "bassboost": {
        "label": "Bass Boost (Club)",
        "emoji": "🔊",
        "filter": "bass=g=12:f=110:w=0.6",
    },
    "megabass": {
        "label": "Mega Sub-Bass (Estremo)",
        "emoji": "💣",
        "filter": "bass=g=18:f=95:w=0.7,dynaudnorm",
    },
    "nightcore": {
        "label": "Nightcore (Dance/Rave)",
        "emoji": "⚡",
        "filter": "asetrate=48000*1.20,aresample=48000,bass=g=4",
    },
    "slowed": {
        "label": "Slowed + Reverb",
        "emoji": "🌙",
        "filter": "asetrate=48000*0.86,aresample=48000,aecho=0.8:0.88:60:0.4",
    },
    "8d": {
        "label": "8D Audio Surround",
        "emoji": "🌀",
        "filter": "apulsator=hz=0.125",
    },
    "reverb": {
        "label": "Eco / Riverbero Arena",
        "emoji": "🏛️",
        "filter": "aecho=0.8:0.88:90|180:0.35|0.25",
    },
    "karaoke": {
        "label": "Karaoke (Attenua Voce)",
        "emoji": "🎤",
        "filter": "stereotools=mlev=0.03",
    },
    "vaporwave": {
        "label": "Vaporwave Lo-Fi",
        "emoji": "🌴",
        "filter": "asetrate=48000*0.80,aresample=48000,lowpass=f=3800",
    },
    "chipmunk": {
        "label": "Voce Scoiattolo (Chipmunk)",
        "emoji": "🐿️",
        "filter": "asetrate=48000*1.38,aresample=48000,atempo=0.78",
    },
    "demon": {
        "label": "Voce Profonda (Dark/Demon)",
        "emoji": "👹",
        "filter": "asetrate=48000*0.72,aresample=48000,atempo=1.25",
    },
    "vintage": {
        "label": "Radio Vintage / Vinile",
        "emoji": "📻",
        "filter": "highpass=f=420,lowpass=f=3200,aecho=0.7:0.7:25:0.25",
    },
}

FAVORITES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "favorites.json")


def _load_all_favorites() -> Dict[str, List[dict]]:
    try:
        if os.path.isfile(FAVORITES_FILE):
            with open(FAVORITES_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        logger.debug(f"Errore lettura favorites.json: {e}")
    return {}


def _save_all_favorites(data: Dict[str, List[dict]]) -> None:
    try:
        os.makedirs(os.path.dirname(FAVORITES_FILE), exist_ok=True)
        with open(FAVORITES_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning(f"Errore salvataggio favorites.json: {e}")


def resolve_preferred_text_channel(guild: discord.Guild, fallback_channel=None):
    """
    Cerca prima un canale testuale chiamato 'musica' (es. #musica, #🎵-musica) nel server Discord.
    Se non esiste, usa la chat da cui è partito il comando o la chat del canale vocale.
    """
    if guild and guild.me:
        # 1. Cerca corrispondenza esatta 'musica'
        for ch in guild.text_channels:
            clean_name = ch.name.lower().strip()
            if clean_name == "musica" and ch.permissions_for(guild.me).send_messages:
                return ch

        # 2. Cerca un canale testuale che contenga la parola 'musica' (es. 🎵-musica, chat-musica)
        for ch in guild.text_channels:
            clean_name = ch.name.lower()
            if "musica" in clean_name and ch.permissions_for(guild.me).send_messages:
                return ch

    # 3. Altrimenti usa il canale dove è partito (chat testuale o chat del canale vocale)
    if fallback_channel is not None:
        if not guild or not guild.me or fallback_channel.permissions_for(guild.me).send_messages:
            return fallback_channel

    # 4. Ultimo fallback: system_channel o primo canale testuale scrivibile
    if guild and guild.me:
        if guild.system_channel and guild.system_channel.permissions_for(guild.me).send_messages:
            return guild.system_channel
        for ch in guild.text_channels:
            if ch.permissions_for(guild.me).send_messages:
                return ch

    return fallback_channel


def build_commands_embed() -> discord.Embed:
    """Costruisce l'embed completo con tutti i comandi vocali, testuali, effetti DJ, Soundboard e pulsanti di Franchino."""
    embed = discord.Embed(
        title="🎧 Franchino DJ — Guida a tutti i Comandi & Effetti Audio",
        description=(
            "Puoi controllare Franchino **con la voce** (parlando nel canale vocale), "
            "**con i pulsanti e menu interattivi** o **scrivendo in chat**!\n"
            "*(Tutte le notifiche vengono inviate automaticamente nel canale `#musica` se presente)*"
        ),
        color=COLOR_FRANCHINO
    )

    embed.add_field(
        name="🎙️ Comandi Vocali Principali (dì nel microfono...)",
        value=(
            "• **\"Franchino ci senti?\"** / **\"ci sei?\"** / **\"sei vivo?\"** — Verifica l'ascolto e la presenza in console!\n"
            "• **\"Franchino metti `<titolo e artista>`\"** — Cerca e avvia subito la canzone\n"
            "• **\"Franchino aggiungi `<titolo>`\"** — Aggiunge il brano in coda\n"
            "• **\"Franchino manda messaggio a `<nome>`\"** — Ti chiede *\"Cosa scrivo nel messaggio?\"* e manda il DM all'amico nella stanza!\n"
            "• **\"Franchino salta\"** / **\"pausa\"** / **\"riprendi\"** / **\"stop\"** — Controlla la riproduzione\n"
            "• **\"Franchino alza\"** / **\"abbassa\"** / **\"volume a 50\"** / **\"a palla\"** — Regola il volume\n"
            "• **\"Franchino salva\"** / **\"metti i preferiti\"** — Salva o avvia i ❤️ Preferiti del server\n"
            "• **\"Franchino attiva radio\"** / **\"riavviati\"** / **\"comandi\"** / **\"esci\"**"
        ),
        inline=False
    )

    embed.add_field(
        name="🎛️ 12 Effetti Audio DJ Live sulla Musica (Vocali, Menu o `/effetto`)",
        value=(
            "Dì **\"Franchino `<effetto>`\"** mentre suona una canzone per trasformarla in tempo reale:\n"
            "🔊 `bass boost` • 💣 `mega bass` • ⚡ `nightcore` • 🌙 `slowed` • 🌀 `8d` • 🏛️ `eco` (`reverb`)\n"
            "🎤 `karaoke` • 🌴 `vaporwave` • 🐿️ `voce scoiattolo` (`chipmunk`) • 👹 `voce profonda` (`demon`) • 📻 `radio vintage` • 🎧 `normale`"
        ),
        inline=False
    )

    embed.add_field(
        name="📯 12 Effetti Sonori Soundboard Istantanei (Vocali, Menu o `/suono`)",
        value=(
            "Dì **\"Franchino `<suono>`\"** per sparare un effetto sonoro in stanza:\n"
            "📯 `trombetta` (`airhorn`) • 🚨 `sirena` • 💣 `drop` • 🥁 `rullo di tamburi` (`battuta`) • 👏 `applausi` • 🎺 `fail` (`figura di merda`)\n"
            "🏆 `vittoria` • 🔫 `laser` • 🤬 `censura` (`beep`) • ⚽ `fischio` (`arbitro`) • 😂 `risata` • 👎 `buuu` (`errore`)"
        ),
        inline=False
    )

    embed.add_field(
        name="🛡️ Comandi da Admin & Moderatore Discord (Vocali & Slash)",
        value=(
            "• **\"Franchino sposta `<nome>` in `<stanza>`\"** (o *\"porta qui `<nome>`\"*, *\"sposta tutti in `<stanza>`\"*)\n"
            "• **\"Franchino caccia `<nome>` dalla stanza\"** (disconnette dalla vocale)\n"
            "• **\"Franchino muta `<nome>`\"** / **\"smuta `<nome>`\"** / **\"muta tutti\"** / **\"smuta tutti\"**\n"
            "• **\"Franchino togli l'audio a `<nome>`\"** / **\"ridai l'audio a `<nome>`\"** (Deafen cuffie)\n"
            "• **\"Franchino dai il ruolo `<ruolo>` a `<nome>`\"** / **\"togli il ruolo `<ruolo>` a `<nome>`\"** / **\"crea il ruolo `<nome>`\"**\n"
            "• **\"Franchino cambia soprannome a `<nome>` in `<nuovo nome>`\"** / **\"resetta soprannome a `<nome>`\"**\n"
            "• **\"Franchino metti in timeout `<nome>` per 5 minuti\"** / **\"libera `<nome>`\"**\n"
            "• **\"Franchino pulisci la chat\"** (o *\"cancella 20 messaggi\"*) • **\"crea stanza vocale `<nome>`\"** • **\"chiudi/apri la stanza\"**\n"
            "• **\"Franchino espelli `<nome>` dal server\"** / **\"banna `<nome>`\"** / **\"sbanna `<nome>`\"**"
        ),
        inline=False
    )

    embed.add_field(
        name="📖 Enciclopedia Vocale UO Outlands (wiki.uooutlands.com in Italiano!)",
        value=(
            "Fai qualsiasi domanda a voce su **Ultima Online Outlands** e Franchino cercherà sulla Wiki ufficiale, "
            "tradurrà tutto in italiano e **ti risponderà a voce** (+ scheda completa in chat):\n"
            "• **\"Hey Franchino cos'è il Mastery Chain?\"** • **\"Hey Franchino spiegami gli Aspect\"**\n"
            "• **\"Hey Franchino come si allena Animal Taming?\"** • **\"Hey Franchino dove si trova Aegis Keep?\"**\n"
            "• **\"Hey Franchino cerca sul vendor aspect core\"** • `/vendor <oggetto>` (`/prezzi`, `/status`, `/patch`, `/builds`)\n"
            "• Oppure usa il comando `/wiki <domanda>` (`/outlands`)"
        ),
        inline=False
    )

    embed.add_field(
        name="💖 Interazioni Sociali con gli Utenti (Vocali & Slash)",
        value=(
            "Dì a Franchino di interagire con chi è nella stanza vocale con te o con tutta la chat:\n"
            "• **\"Franchino saluta `<nome>`\"** / **\"saluta tutti\"** — 🎙️ Saluto da vocalist con trombetta DJ\n"
            "• **\"Franchino fai un brindisi per `<nome>`\"** / **\"brindiamo a tutti\"** — 🥂 Cin cin ed energia Insomnia!\n"
            "• **\"Franchino abbraccia `<nome>`\"** — 🫂 Caloroso abbraccio dalla console\n"
            "• **\"Franchino carica `<nome>`\"** / **\"carica la stanza\"** — 🔥 Hype a mille con sirena DJ!\n"
            "• **\"Franchino fai gli auguri a `<nome>`\"** — 🎂 Tanti auguri di compleanno con fanfare di vittoria!\n"
            "• **\"Franchino dai la buonanotte a `<nome>`\"** — 🌙 Sogni d'oro e atmosfera notturna\n"
            "• **\"Franchino batti il cinque a `<nome>`\"** — ✋ High five al volo dalla console!\n"
            "• **\"Franchino prendi in giro `<nome>`\"** — 😜 Sfottò amichevole con trombone fail!\n"
            "*(Disponibili anche via Slash:* `/saluta`, `/brindisi`, `/abbraccio`, `/carica`, `/auguri`, `/buonanotte`, `/cinque`, `/troll`*)*"
        ),
        inline=False
    )

    embed.add_field(
        name="🤖 Suite Assistente Intelligente Vocale (stile Alexa / Google Home)",
        value=(
            "Parla a voce con Franchino o usa i comandi slash dedicati:\n"
            "• **\"Franchino che ore sono?\"** / `/ora` — Ora e data esatta italiana (`Europe/Rome`)\n"
            "• **\"Franchino che tempo fa a Milano?\"** / `/meteo [citta]` — Previsioni live Open-Meteo\n"
            "• **\"Franchino metti un timer di 5 minuti per la pasta\"** / `/timer <durata> [motivo]` — Timer asincrono con sveglia 'Driiiin!' e TTS\n"
            "• **\"Franchino quanto fa 25 per 4?\"** / `/calcola <espressione>` — Calcolatrice vocale e AST di precisione\n"
            "• **\"Franchino lancia un dado\"** / **\"testa o croce\"** / `/lancia [tipo]` — Sorti, dadi e monete\n"
            "• **\"Franchino raccontami una barzelletta\"** / `/barzelletta` — Freddure e battute da vocalist della notte"
        ),
        inline=False
    )

    embed.add_field(
        name="⚽ Palinsesto Sportivo & Telecronaca Live in Vocale",
        value=(
            "Segui le partite in diretta o consulta il calendario sportivo:\n"
            "• **`/stream <squadra>`** (o **`/partita stream <squadra>`**) — Ascolta la telecronaca audio in vocale da MadPlay77\n"
            "• **`/partite [lega]`** (o **`/sport`**) — Palinsesto sportivo completo (Calcio, Serie A, Champions, NBA, Tennis, F1, MotoGP)\n"
            "• **`/partita <squadra>`** — Cerca la partita, l'orario e il canale di trasmissione\n"
            "• A voce: **\"Hey Franchino metti la telecronaca del Milan\"** • **\"Hey Franchino chi gioca stasera?\"**"
        ),
        inline=False
    )

    embed.add_field(
        name="💬 Comandi Slash & Chat",
        value=(
            f"`/stream <squadra>` • `/partita <squadra>` • `/partite` • `/sport`\n"
            f"`/ora` • `/meteo [citta]` • `/timer <tempo> [motivo]` • `/calcola <operazione>` • `/lancia [dado|moneta]` • `/barzelletta`\n"
            f"`/cisei` (`/ping`, `/cisenti`, `/seivivo`) • `/play <brano>` • `/pause` • `/resume` • `/skip` • `/stop` • `/queue` • `/volume <1-100>`\n"
            f"`/saluta` • `/brindisi` • `/abbraccio` • `/carica` • `/auguri` • `/buonanotte` • `/cinque` • `/troll`\n"
            f"`/wiki <domanda>` (`/outlands`, `/vendor`, `/prezzi`, `/patch`, `/status`) • `/radio` • `/comandi` • `!sync`\n"
            f"**Admin:** `/sposta` • `/spostatutti` • `/scollega` • `/muta` • `/smuta` • `/ruolo` • `/soprannome` • `/timeout` • `/pulisci` • `/kick` • `/ban`"
        ),
        inline=False
    )

    embed.set_footer(
        text="Franchino DJ, UO Outlands Wiki & Server Admin • Sempre in ascolto 24/7! ✨",
        icon_url="https://cdn-icons-png.flaticon.com/512/3845/3845868.png"
    )
    return embed


def _synth_dj_pad_pcm(kind: str) -> bytes:
    """Sintetizza in puro Python (zero dipendenze) effetti FX DJ a 48kHz stereo int16."""
    import array as _arr
    import math as _m
    import random as _rnd

    sr = 48000
    k = (kind or "").strip().lower()
    if k == "airhorn":
        dur = 0.72
        freqs = (440.0, 554.37, 659.25, 880.0)
        n = int(sr * dur)
        out = _arr.array("h", [0] * (n * 2))
        for i in range(n):
            t = i / sr
            env = min(1.0, t / 0.015) * max(0.0, 1.0 - (t / dur) ** 2.2)
            # Triplo colpo da airhorn classico
            if 0.14 < t < 0.17 or 0.30 < t < 0.33:
                env *= 0.25
            s = 0.0
            for f in freqs:
                phase = (t * f) % 1.0
                s += (2.0 * phase - 1.0) * 0.22
            val = int(max(-32767, min(32767, s * env * 22000)))
            out[i * 2] = val
            out[i * 2 + 1] = val
        return out.tobytes()

    if k == "siren":
        dur = 0.95
        n = int(sr * dur)
        out = _arr.array("h", [0] * (n * 2))
        phase = 0.0
        for i in range(n):
            t = i / sr
            env = min(1.0, t / 0.02) * max(0.0, 1.0 - (t / dur) ** 3.0)
            freq = 820.0 + 380.0 * _m.sin(2.0 * _m.pi * 2.6 * t)
            phase += freq / sr
            tri = 4.0 * abs((phase % 1.0) - 0.5) - 1.0
            val = int(max(-32767, min(32767, tri * env * 18000)))
            out[i * 2] = val
            out[i * 2 + 1] = val
        return out.tobytes()

    if k == "drop":
        dur = 0.80
        n = int(sr * dur)
        out = _arr.array("h", [0] * (n * 2))
        phase = 0.0
        for i in range(n):
            t = i / sr
            env = min(1.0, t / 0.01) * max(0.0, (1.0 - t / dur) ** 1.4)
            freq = 34.0 + 135.0 * ((1.0 - t / dur) ** 2.8)
            phase += freq / sr
            val = int(max(-32767, min(32767, _m.sin(2.0 * _m.pi * phase) * env * 28000)))
            out[i * 2] = val
            out[i * 2 + 1] = val
        return out.tobytes()

    if k == "scratch":
        # Scratch realistico stile "wicka-wicka" (doppio colpo avanti/indietro con chirp risonante + click mixer)
        dur = 0.52
        n = int(sr * dur)
        out = _arr.array("h", [0] * (n * 2))
        lp = 0.0
        hp = 0.0
        prev_n = 0.0
        phase = 0.0
        for i in range(n):
            t = i / sr
            # 3 micro-stroke rapidi (fwd -> back -> fwd) come un vero baby scratch da club
            if t < 0.16:
                u = t / 0.16
                f_inst = 320.0 + 1850.0 * _m.sin(_m.pi * u) ** 0.8
                env = _m.sin(_m.pi * u) ** 0.55
            elif t < 0.34:
                u = (t - 0.16) / 0.18
                f_inst = 240.0 + 1450.0 * (1.0 - u) ** 0.7
                env = _m.sin(_m.pi * u) ** 0.55
            else:
                u = (t - 0.34) / 0.18
                f_inst = 380.0 + 2100.0 * _m.sin(_m.pi * u)
                env = _m.sin(_m.pi * u) ** 0.6
            phase += f_inst / sr
            # Onda vocale/tonale simulata (formante vinyl pitch-bent) + friction solco
            tone = _m.sin(2.0 * _m.pi * phase) * 0.52 + _m.sin(4.0 * _m.pi * phase) * 0.24
            raw_n = _rnd.uniform(-1.0, 1.0)
            # Filtro passa-banda semplice sulla grana del vinile
            lp = lp * 0.72 + raw_n * 0.28
            hp = lp - prev_n * 0.85
            prev_n = lp
            sample = (tone * 0.68 + hp * 0.65) * env
            val = int(max(-32767, min(32767, sample * 25000)))
            out[i * 2] = val
            out[i * 2 + 1] = val
        return out.tobytes()

    return b""


class _RawPCMSource(discord.AudioSource):
    """Sorgente PCM usa-e-getta per riprodurre FX pad quando nessun brano è in corso."""
    FRAME_BYTES = 3840

    def __init__(self, pcm: bytes):
        self._pcm = pcm
        self._off = 0

    def is_opus(self) -> bool:
        return False

    def read(self) -> bytes:
        if self._off >= len(self._pcm):
            return b""
        chunk = self._pcm[self._off : self._off + self.FRAME_BYTES]
        self._off += self.FRAME_BYTES
        if len(chunk) < self.FRAME_BYTES:
            chunk += b"\x00" * (self.FRAME_BYTES - len(chunk))
        return chunk


class ScratchPCMBuffer(discord.AudioSource):
    """
    Wrapper PCM ad alte prestazioni (frame 20ms @ 48kHz stereo int16) con
    ring-buffer circolare O(1) degli ultimi 3 secondi di musica reale e
    interpolazione lineare vera per scratch avanti/indietro, backspin, brake
    e overlay FX live direttamente nel canale vocale Discord.
    """
    FRAME_BYTES = 3840        # 960 stereo frames * 2 channels * 2 bytes
    FRAMES_PER_CHUNK = 960
    MAX_HISTORY_FRAMES = 960 * 150  # 3.0 secondi @ 48kHz

    def __init__(self, source: discord.AudioSource):
        import array as _arr
        self._arr = _arr
        self._source = source
        self._cap = self.MAX_HISTORY_FRAMES  # numero di frame stereo
        self._ring = _arr.array("h", [0] * (self._cap * 2))
        self._write_pos = 0      # prossimo frame stereo da scrivere (0 .. cap-1)
        self._filled = 0         # quanti frame validi sono nel buffer (0 .. cap)
        self._overlays: List[Any] = []  # lista di [array('h'), offset_samples]
        self._mode = "normal"    # "normal" | "scratch" | "backspin" | "brake" | "spinup"
        self._rate = 1.0
        self._target_rate = 1.0
        self._cursor = 0.0       # offset all'indietro rispetto alla testa (<= 0)
        self._hold_until = 0.0
        self._mode_start = 0.0
        self._braking = False
        self._last_dir = 1

    def inject_overlay(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes:
            return
        a = self._arr.array("h")
        a.frombytes(pcm_bytes)
        if a:
            self._overlays.append([a, 0])

    def _mix_overlays(self, data: bytes) -> bytes:
        if not self._overlays or not data:
            return data
        if len(data) != self.FRAME_BYTES:
            return data
        base = self._arr.array("h")
        base.frombytes(data)
        n = len(base)
        alive = []
        for entry in self._overlays:
            ov, off = entry
            rem = len(ov) - off
            if rem <= 0:
                continue
            take = n if rem >= n else rem
            for i in range(take):
                v = base[i] + ov[off + i]
                base[i] = 32767 if v > 32767 else (-32768 if v < -32768 else v)
            off += take
            if off < len(ov):
                entry[1] = off
                alive.append(entry)
        self._overlays = alive
        return base.tobytes()

    def is_opus(self) -> bool:
        return False

    def set_scratch(self, rate: float, hold_sec: float = 0.38) -> None:
        r = max(-4.0, min(4.0, float(rate)))
        now = time.monotonic()
        if abs(r - 1.0) < 0.08:
            self._mode = "normal"
            self._rate = 1.0
            self._target_rate = 1.0
            self._cursor = 0.0
            self._braking = False
            return
        # Inversione netta di direzione durante lo scratch = micro-click realistico da fader/vinile
        new_dir = 1 if r >= 0 else -1
        if self._mode == "scratch" and new_dir != self._last_dir and abs(r) > 0.65:
            self._last_dir = new_dir
        self._mode = "scratch"
        self._target_rate = r
        self._hold_until = now + max(0.12, min(1.2, float(hold_sec)))
        self._braking = False

    def trigger_backspin(self) -> None:
        self._mode = "backspin"
        self._mode_start = time.monotonic()
        self._rate = -3.4
        self._target_rate = -3.4
        self._cursor = -2.0
        self._braking = False

    def toggle_brake(self) -> bool:
        self._braking = not self._braking
        self._mode = "brake" if self._braking else "spinup"
        self._mode_start = time.monotonic()
        return self._braking

    def _write_ring(self, samples) -> None:
        n_frames = len(samples) // 2
        cap = self._cap
        wp = self._write_pos
        end = wp + n_frames
        if end <= cap:
            self._ring[wp * 2 : end * 2] = samples
            self._write_pos = end % cap
        else:
            first = cap - wp
            self._ring[wp * 2 : cap * 2] = samples[: first * 2]
            rem = n_frames - first
            self._ring[0 : rem * 2] = samples[first * 2 :]
            self._write_pos = rem
        self._filled = min(cap, self._filled + n_frames)

    def _read_resampled(self, target_rate: float) -> bytes:
        n_total = self._filled
        if n_total < 64:
            return b"\x00" * self.FRAME_BYTES
        ring = self._ring
        cap = self._cap
        head = (self._write_pos - 1) % cap
        out = self._arr.array("h", [0] * (self.FRAMES_PER_CHUNK * 2))
        cur_r = self._rate
        r_step = (target_rate - cur_r) / self.FRAMES_PER_CHUNK
        pos = self._cursor  # offset <= 0 rispetto alla testa
        min_pos = -float(n_total - 2)
        for i in range(self.FRAMES_PER_CHUNK):
            cur_r += r_step
            # Rimbalza dolcemente se raggiunge il bordo del buffer (evita silenzio durante scratch lunghi!)
            if pos < min_pos:
                pos = min_pos + 1.0
                if cur_r < 0:
                    cur_r = -cur_r * 0.65
            elif pos > 0.0:
                pos = 0.0
            abs_pos = (head + pos) % cap
            idx0 = int(abs_pos)
            idx1 = idx0 + 1
            if idx1 >= cap:
                idx1 = 0
            frac = abs_pos - idx0
            b0 = idx0 * 2
            b1 = idx1 * 2
            # Interpolazione lineare vera: suono analogico liscio stile Technics SL-1200!
            l = ring[b0] + (ring[b1] - ring[b0]) * frac
            r = ring[b0 + 1] + (ring[b1 + 1] - ring[b0 + 1]) * frac
            # Leggero boost presenza (+22%) per emergere chiaramente nell'Opus di Discord
            vl = int(l * 1.22)
            vr = int(r * 1.22)
            o2 = i * 2
            out[o2] = 32767 if vl > 32767 else (-32768 if vl < -32768 else vl)
            out[o2 + 1] = 32767 if vr > 32767 else (-32768 if vr < -32768 else vr)
            pos += cur_r
        self._rate = target_rate
        self._cursor = max(min_pos, min(0.0, pos))
        return out.tobytes()

    def read(self) -> bytes:
        now = time.monotonic()
        if self._mode == "normal":
            data = self._source.read()
            if data and len(data) == self.FRAME_BYTES:
                s = self._arr.array("h")
                s.frombytes(data)
                self._write_ring(s)
            return self._mix_overlays(data)

        if self._mode == "scratch":
            if now >= self._hold_until:
                self._mode = "normal"
                self._rate = 1.0
                self._target_rate = 1.0
                self._cursor = 0.0
                return self._mix_overlays(self._source.read())
            return self._mix_overlays(self._read_resampled(self._target_rate))

        if self._mode == "backspin":
            dt = now - self._mode_start
            if dt >= 0.90:
                self._mode = "normal"
                self._rate = 1.0
                self._target_rate = 1.0
                self._cursor = 0.0
                return self._mix_overlays(self._source.read())
            rate = -3.4 * ((1.0 - dt / 0.90) ** 1.55)
            return self._mix_overlays(self._read_resampled(rate))

        if self._mode == "brake":
            dt = now - self._mode_start
            if dt >= 0.65:
                return self._mix_overlays(b"\x00" * self.FRAME_BYTES)
            rate = max(0.0, 1.0 - (dt / 0.65))
            return self._mix_overlays(self._read_resampled(rate))

        if self._mode == "spinup":
            dt = now - self._mode_start
            if dt >= 0.45:
                self._mode = "normal"
                self._rate = 1.0
                self._target_rate = 1.0
                self._cursor = 0.0
                return self._mix_overlays(self._source.read())
            rate = min(1.0, dt / 0.45)
            return self._mix_overlays(self._read_resampled(rate))

        return self._mix_overlays(self._source.read())

    def cleanup(self) -> None:
        try:
            self._source.cleanup()
        except Exception:
            pass


class GuildPlayer:
    """Gestisce la riproduzione musicale, la coda, gli effetti DJ, la radio e i preferiti per un server Discord."""

    def __init__(self, bot: commands.Bot, guild: discord.Guild, source_manager: SourceManager):
        self.bot = bot
        self.guild = guild
        self.source_manager = source_manager

        self.queue: collections.deque[SongInfo] = collections.deque()
        self.current: Optional[SongInfo] = None
        self.last_played_song: Optional[SongInfo] = None
        self.history_urls: set[str] = set()

        self.loop_mode: str = "off"       # "off", "song", "queue"
        self.autoplay: bool = False       # Modalità Radio Infinita
        self.audio_effect: str = "off"    # "off", "bassboost", "nightcore", "slowed", "8d"
        self.vocalist_mode: bool = True   # Voce maschile profonda con eco da Console Vocalist (Franchino)
        self.volume: float = DEFAULT_VOLUME

        self.voice_client: Optional[discord.VoiceClient] = None
        self.text_channel: Optional[discord.TextChannel] = None
        self.now_playing_message: Optional[discord.Message] = None

        self.play_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()
        self.inactivity_task: Optional[asyncio.Task] = None
        self._manual_stop = False
        self._restarting = False
        self._playing_tts = False
        self._is_tts_source: bool = False
        self._current_tts_id: int = 0
        self._tts_start_time: float = 0.0
        self._tts_max_duration: float = 25.0
        self._tts_lock = asyncio.Lock()
        self._track_start_monotonic: float = 0.0
        self._interrupted_song: Optional[SongInfo] = None
        self._interrupted_elapsed: int = 0
        self._tts_done_event: Optional[asyncio.Event] = None

        # Stato Auto-Ducking (abbassamento automatico volume musica mentre qualcuno parla)
        self._is_ducked: bool = False
        self._duck_restore_task: Optional[asyncio.Task] = None
        self._last_entrance_greeting_time: float = 0.0
        self._consecutive_play_errors: int = 0
        self._last_activity_time: float = time.monotonic()
        self._manual_leave_until: float = 0.0
        self._last_connect_time: float = 0.0
        self._connect_cooldown_seconds: float = 5.0
        self._is_disconnecting: bool = False
        # Timestamp delle disconnessioni vocale subite (kick di Discord / drop di rete):
        # serve a distinguere un drop isolato da un martellamento che va rallentato.
        self._voice_kick_history: List[float] = []
        # Da quando la sessione vocale risulta in riconnessione (per non aspettare all'infinito)
        self._reconnecting_since: float = 0.0

    def is_connected(self) -> bool:
        """Verifica se il voice client è attivo e connesso a Discord."""
        return bool(self.voice_client and self.voice_client.is_connected())

    def set_manual_leave_cooldown(self, seconds: float = 60.0):
        """Imposta un periodo di cooldown dopo una disconnessione manuale per impedire l'auto-join immediato."""
        self._manual_leave_until = time.monotonic() + seconds

    def has_manual_leave_cooldown(self) -> bool:
        """Controlla se è ancora attivo il cooldown di disconnessione manuale."""
        leave_until = getattr(self, "_manual_leave_until", 0.0)
        try:
            return float(leave_until) > time.monotonic()
        except (TypeError, ValueError):
            return False

    def clear_manual_leave_cooldown(self):
        """Azzera il cooldown di disconnessione manuale."""
        self._manual_leave_until = 0.0

    def record_activity(self):
        """Registra attività (musica, comandi vocali, interazioni) e aggiorna il timer di inattività."""
        self._last_activity_time = time.monotonic()
        if not self.is_playing() and not self.queue:
            self._reset_inactivity_timer()

    @property
    def is_speaking_tts(self) -> bool:
        """Verifica se Franchino sta effettivamente parlando in vocale, auto-resettando flag bloccati."""
        if not self._playing_tts:
            return False
        if not (self.voice_client and self.voice_client.is_connected() and self.voice_client.is_playing()):
            self._playing_tts = False
            self._is_tts_source = False
            return False
        # Se la musica è in corso e non è una sorgente TTS dedicata, allora sta suonando una canzone, non TTS!
        if self.current and self._interrupted_song is None and not self._is_tts_source:
            self._playing_tts = False
            return False
        # Timeout di sicurezza: nessun messaggio TTS dura più di _tts_max_duration (default 30s)
        if time.monotonic() - getattr(self, "_tts_start_time", 0) > getattr(self, "_tts_max_duration", 30.0):
            self._playing_tts = False
            self._is_tts_source = False
            return False
        return True

    @property
    def is_active(self) -> bool:
        return (self.is_playing() or self.is_paused()) and not self.is_speaking_tts

    @property
    def is_busy(self) -> bool:
        """Indica se Franchino sta suonando, parlando in TTS, riproducendo un effetto o ha elementi in coda."""
        return (
            self.is_playing()
            or self.is_paused()
            or self.is_speaking_tts
            or bool(self.queue)
            or bool(self.current)
            or bool(self._interrupted_song)
        )

    def is_playing(self) -> bool:
        return bool(self.voice_client and self.voice_client.is_playing())

    def is_paused(self) -> bool:
        return bool(self.voice_client and self.voice_client.is_paused())

    # ==========================================================================
    # Auto-Ducking (Abbassa il volume della musica quando qualcuno parla)
    # ==========================================================================
    def trigger_auto_duck(self):
        """Abbassa temporaneamente il volume della musica quando un utente inizia a parlare nel canale."""
        if not self.is_playing() or self._playing_tts:
            return
        if self.voice_client and self.voice_client.source and hasattr(self.voice_client.source, "volume"):
            duck_vol = min(self.volume, 0.16)
            if not self._is_ducked and self.volume > 0.20:
                self._is_ducked = True
                self.voice_client.source.volume = duck_vol
            # Pianifica il ripristino automatico dopo 2.6s se non arrivano altri pacchetti voce
            if self._duck_restore_task and not self._duck_restore_task.done():
                self._duck_restore_task.cancel()
            self._duck_restore_task = self.bot.loop.create_task(self._auto_restore_duck_after(2.6))

    async def _auto_restore_duck_after(self, delay: float):
        try:
            await asyncio.sleep(delay)
            self.restore_duck_volume()
        except asyncio.CancelledError:
            pass

    def restore_duck_volume(self):
        """Ripristina il volume originale della musica appena l'utente finisce di parlare."""
        if self._duck_restore_task and not self._duck_restore_task.done():
            self._duck_restore_task.cancel()
        self._duck_restore_task = None
        if self._is_ducked:
            self._is_ducked = False
            if self.voice_client and self.voice_client.source and hasattr(self.voice_client.source, "volume"):
                self.voice_client.source.volume = self.volume

    # ==========================================================================
    # Voce del Vero Franchino il Vocalist (100% Gratuita: Neural Male TTS + Console Club DSP)
    # ==========================================================================
    async def speak_tts(
        self,
        text: str,
        wait: bool = False,
        interrupt_music: bool = True,
        keep_paused_after: bool = False,
        dramatic_fable: bool = False,
    ):
        """
        Fa parlare Franchino nel canale vocale emulando gratuitamente la voce di Franchino il Vocalist:
        - Usa gratuitamente la voce neurale maschile italiana profonda (`it-IT-DiegoNeural` via `edge-tts`, zero API key)
          con pitch ribassato e cadenza ipnotica da vocalist notturno.
        - Applica in FFmpeg la catena DSP da Console Club (calore sui medio-bassi + eco/delay da discoteca).
        """
        if (not self.voice_client or not self.voice_client.is_connected()) and self.guild.voice_client:
            if self.guild.voice_client.is_connected():
                self.voice_client = self.guild.voice_client

        if not self.voice_client or not self.voice_client.is_connected():
            logger.warning(f"⚠️ Impossibile eseguire speak_tts: Franchino non è connesso a una stanza vocale in '{self.guild.name}'")
            return
        if (self.is_playing() or self.is_paused()) and not interrupt_music and not self._playing_tts:
            return

        # 1. Cache su disco: se la frase è già stata generata, zero attesa di rete
        tts_file, used_gtts_fallback = find_cached_tts(text, dramatic_fable)
        generated_ok = tts_file is not None

        # 2. Altrimenti genera (edge-tts, poi gTTS) tramite l'helper condiviso
        if not generated_ok:
            tts_file, used_gtts_fallback = await generate_tts_file(text, dramatic_fable)
            generated_ok = tts_file is not None

        if not generated_ok or not tts_file or not os.path.isfile(tts_file):
            logger.error(f"❌ Impossibile generare l'audio vocale per la frase: '{text}'")
            return

        # Telemetria: file vocale pronto (cache o generazione appena conclusa)
        latency.mark("tts")

        async with self._tts_lock:
            if not self.voice_client or not self.voice_client.is_connected():
                return

            self._current_tts_id += 1
            tts_id = self._current_tts_id

            # Se c'è musica o un TTS/audio precedente in corso, ferma la riproduzione in sicurezza
            if self.voice_client and (self.voice_client.is_playing() or self.voice_client.is_paused()):
                if not interrupt_music:
                    return
                # Salva il brano musicale solo se è effettivamente musica e non un TTS precedente
                if self.current and self.current.stream_url and self._interrupted_song is None and not self._is_tts_source:
                    self._interrupted_song = self.current
                    self._interrupted_elapsed = max(0, int(time.monotonic() - self._track_start_monotonic))
                self._playing_tts = True
                self._is_tts_source = True
                try:
                    if hasattr(self.voice_client, "stop_playing"):
                        self.voice_client.stop_playing()
                    else:
                        self.voice_client.stop()
                except Exception:
                    pass
                # Attende fino a 350ms che il player si fermi completamente per evitare ClientException("Already playing audio")
                for _ in range(7):
                    if not self.voice_client.is_playing() and not self.voice_client.is_paused():
                        break
                    await asyncio.sleep(0.05)

            done_ev = asyncio.Event()
            self._tts_done_event = done_ev
            self._playing_tts = True
            self._is_tts_source = True
            self._tts_start_time = time.monotonic()
            self._tts_max_duration = min(35.0, max(6.0, len(text) / 12.0 + 3.0))

            def _after_tts(err):
                if err:
                    logger.error(f"❌ Errore callback after_tts: {err}")
                if self._current_tts_id == tts_id:
                    self._playing_tts = False
                    self._is_tts_source = False
                self.bot.loop.call_soon_threadsafe(done_ev.set)

            try:
                vocalist_mode = getattr(self, "vocalist_mode", True)
                dsp_cached = find_cached_dsp_tts(text, dramatic_fable, vocalist_mode)
                if dsp_cached:
                    source = discord.FFmpegPCMAudio(dsp_cached, options="-vn")
                else:
                    af_chain = _build_tts_af_chain(used_gtts_fallback, vocalist_mode, dramatic_fable)
                    source = discord.FFmpegPCMAudio(tts_file, options=f'-vn -af "{af_chain}"')
                    # Pre-renderizza in background la versione post-DSP per le riproduzioni future
                    asyncio.create_task(
                        render_dsp_tts_cache(
                            tts_file,
                            text,
                            dramatic_fable=dramatic_fable,
                            vocalist_mode=vocalist_mode,
                            used_gtts=used_gtts_fallback,
                        )
                    )
                transformed = discord.PCMVolumeTransformer(source, volume=min(1.0, self.volume + 0.35))
                logger.info(f"🗣️ Avvio riproduzione audio TTS nella stanza vocale: '{text[:50]}'")
                self.voice_client.play(transformed, after=_after_tts)
                # Telemetria: primo audio vocale effettivamente in onda
                latency.mark("first_audio")

                async def _tts_completion_monitor():
                    try:
                        timeout_dur = getattr(self, "_tts_max_duration", 25.0) + 4.0
                        await asyncio.wait_for(done_ev.wait(), timeout=timeout_dur)
                    except Exception as te:
                        logger.debug(f"Timeout o interruzione monitoraggio TTS: {te}")
                    finally:
                        if self._current_tts_id == tts_id:
                            self._playing_tts = False
                            self._is_tts_source = False
                            if self._interrupted_song and not keep_paused_after and not self._manual_stop:
                                await self.resume_interrupted_song()

                if wait:
                    await _tts_completion_monitor()
                else:
                    asyncio.create_task(_tts_completion_monitor())
            except asyncio.CancelledError:
                if self._current_tts_id == tts_id:
                    self._playing_tts = False
                    self._is_tts_source = False
                raise
            except Exception as e:
                if self._current_tts_id == tts_id:
                    self._playing_tts = False
                    self._is_tts_source = False
                logger.error(f"❌ Errore durante la riproduzione audio TTS: {e}", exc_info=True)
            finally:
                if wait and self._current_tts_id == tts_id:
                    self._playing_tts = False
                    self._is_tts_source = False

    async def resume_interrupted_song(self):
        """Riprende il brano musicale esattamente dal secondo in cui Franchino lo aveva sospeso per parlare."""
        song = self._interrupted_song
        elapsed = self._interrupted_elapsed
        self._interrupted_song = None
        self._interrupted_elapsed = 0

        if not song or not song.stream_url or not self.voice_client or not self.voice_client.is_connected():
            return
        if self.is_playing():
            return

        try:
            self.current = song
            self._playing_tts = False
            self._is_tts_source = False
            transformed_source = self._build_ffmpeg_audio_source(
                song.stream_url,
                seek_seconds=elapsed,
                http_headers=getattr(song, "http_headers", None)
            )

            def after_playback(error):
                if error:
                    if self._manual_stop:
                        return
                    try:
                        if self.bot.loop and self.bot.loop.is_running():
                            self.bot.loop.call_soon_threadsafe(
                                lambda: asyncio.create_task(self._handle_after_playback_error(song, error))
                            )
                    except Exception as e:
                        logger.error(f"Errore nella schedulazione after_playback: {e}")
                    return

                self._consecutive_play_errors = 0
                if self._manual_stop or self._playing_tts:
                    return
                try:
                    if self.bot.loop and self.bot.loop.is_running():
                        self.bot.loop.call_soon_threadsafe(lambda: asyncio.create_task(self.play_next()))
                except Exception as e:
                    logger.error(f"Errore nella schedulazione after_playback: {e}")

            self._track_start_monotonic = time.monotonic() - elapsed
            self.voice_client.play(transformed_source, after=after_playback)
        except Exception as e:
            logger.debug(f"Errore ripresa brano interrotto: {e}")

    async def play_entrance_greeting(self, member: Optional[discord.Member] = None):
        """Saluta l'utente all'ingresso solo se ha configurato un'intro personalizzata."""
        if not member or getattr(member, "bot", False):
            return
        if not self.voice_client or not self.voice_client.is_connected():
            return
        now = time.monotonic()
        cooldowns = getattr(self, "_intro_cooldowns", None)
        if cooldowns is None:
            cooldowns = {}
            self._intro_cooldowns = cooldowns
        last_ts = cooldowns.get(member.id, 0.0)
        if (now - last_ts) < 300.0:
            return
        try:
            from central_hub import hub
            intro_val = await hub.get_user_intro(str(self.guild.id), str(member.id))
            if not intro_val:
                audio_fallback = get_audio_intro_path(self.guild.id, member.id)
                if audio_fallback:
                    intro_val = f"audio:{audio_fallback}"
            if not intro_val:
                return
            cooldowns[member.id] = now
            if intro_val.startswith("audio:"):
                audio_path = intro_val[len("audio:"):].strip()
                if os.path.isfile(audio_path):
                    await play_custom_audio_file(self, audio_path, interrupt_music=not self.is_playing())
                return
            phrase = intro_val.replace("{user}", member.display_name)
            await self.speak_tts(phrase, wait=False, interrupt_music=not self.is_playing())
        except Exception as e:
            logger.debug(f"Intro personalizzata non riprodotta: {e}")

    # ==========================================================================
    # Effetti DJ in Tempo Reale (FFmpeg Filter Hot-Swap)
    # ==========================================================================
    def _build_ffmpeg_audio_source(
        self, stream_url: str, seek_seconds: int = 0, http_headers: Optional[Dict[str, str]] = None
    ) -> discord.PCMVolumeTransformer:
        """Crea la sorgente FFmpeg applicando probe ultra-veloce, intestazioni HTTP e filtri DJ."""
        effect_info = DJ_EFFECTS.get(self.audio_effect, DJ_EFFECTS["off"])
        af_parts = []
        if effect_info["filter"]:
            af_parts.append(effect_info["filter"])
        # Equalizzatore personalizzato live (bass / mid / treble)
        eq_gains = getattr(self, "eq_gains", None) or {}
        bass_g = float(eq_gains.get("bass", 0) or 0)
        mid_g = float(eq_gains.get("mid", 0) or 0)
        treble_g = float(eq_gains.get("treble", 0) or 0)
        if abs(bass_g) >= 0.5:
            af_parts.append(f"equalizer=f=100:t=q:w=1.0:g={bass_g:.1f}")
        if abs(mid_g) >= 0.5:
            af_parts.append(f"equalizer=f=1000:t=q:w=1.0:g={mid_g:.1f}")
        if abs(treble_g) >= 0.5:
            af_parts.append(f"equalizer=f=8000:t=q:w=1.0:g={treble_g:.1f}")
        af_filter = ",".join(af_parts)

        before_parts = []
        if stream_url.startswith("http://") or stream_url.startswith("https://"):
            # Probe ultra-rapido: avvio istantaneo senza attesa analyze (taglia ~100ms per brano)
            before_parts.append("-probesize 32768 -analyzeduration 0 -fflags +nobuffer+fastseek -flags low_delay")
            before_parts.append("-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5")
            # Passa le intestazioni HTTP (User-Agent, etc.) se presenti per evitare 403 Forbidden su YouTube
            if http_headers:
                header_lines = "".join(f"{k}: {v}\r\n" for k, v in http_headers.items())
                safe_headers = header_lines.replace('"', '\\"')
                before_parts.append(f'-headers "{safe_headers}"')
        if seek_seconds > 0:
            before_parts.append(f"-ss {seek_seconds}")

        before_opts = " ".join(before_parts) if before_parts else None
        opts = f'-vn -af "{af_filter}"' if af_filter else "-vn"

        if before_opts:
            audio_source = discord.FFmpegPCMAudio(stream_url, before_options=before_opts, options=opts)
        else:
            audio_source = discord.FFmpegPCMAudio(stream_url, options=opts)

        scratch_wrapped = ScratchPCMBuffer(audio_source)
        self._scratch_source = scratch_wrapped
        return discord.PCMVolumeTransformer(scratch_wrapped, volume=self.volume)

    def _get_scratch_source(self):
        src = getattr(self, "_scratch_source", None)
        if src is not None:
            return src
        vc = getattr(self, "voice_client", None)
        cur_src = getattr(vc, "source", None) if vc else None
        if isinstance(cur_src, ScratchPCMBuffer):
            return cur_src
        orig = getattr(cur_src, "original", None)
        if isinstance(orig, ScratchPCMBuffer):
            return orig
        return None

    def set_scratch_rate(self, rate: float, hold_sec: float = 0.45) -> bool:
        """Applica scratch reale in tempo reale sul flusso PCM verso Discord."""
        src = self._get_scratch_source()
        if not src or not self.is_playing():
            logger.debug(f"Scratch ignorato: src={bool(src)}, playing={self.is_playing()}")
            return False
        src.set_scratch(rate, hold_sec=hold_sec)
        return True

    def trigger_backspin(self) -> bool:
        """Esegue un vero backspin sul brano in onda su Discord."""
        src = self._get_scratch_source()
        if not src or not self.is_playing():
            return False
        src.trigger_backspin()
        return True

    def toggle_brake(self) -> bool:
        """Attiva/disattiva il freno vinile (decelerazione stile Technics SL-1200) su Discord."""
        src = self._get_scratch_source()
        if not src or not self.is_playing():
            return False
        return src.toggle_brake()

    async def play_dj_pad(self, kind: str) -> bool:
        """Riproduce un effetto FX pad (scratch/airhorn/siren/drop) LIVE nel canale vocale Discord."""
        vc = getattr(self, "voice_client", None)
        if not vc or not vc.is_connected():
            return False
        k = (kind or "").strip().lower()
        pcm = _synth_dj_pad_pcm(k)
        if not pcm:
            return False
        src = self._get_scratch_source()
        if k == "scratch" and src and self.is_playing():
            src.trigger_backspin()
            src.inject_overlay(pcm)
            return True
        if src and self.is_playing():
            src.inject_overlay(pcm)
            return True
        # Nessun brano in play: riproduci l'effetto standalone direttamente su Discord
        try:
            import io as _io
            raw = _RawPCMSource(pcm)
            vc.play(discord.PCMVolumeTransformer(raw, volume=min(1.0, max(0.3, self.volume))))
            return True
        except Exception as e:
            logger.warning(f"Errore riproduzione DJ pad '{k}': {e}")
            return False

    async def set_effect(self, effect_key: str) -> str:
        """Imposta un filtro audio DJ e lo applica in tempo reale al brano in corso senza interromperlo."""
        if effect_key not in DJ_EFFECTS:
            effect_key = "off"
        self.audio_effect = effect_key
        effect_meta = DJ_EFFECTS[effect_key]

        # Se c'è una canzone in riproduzione, applica subito il filtro al secondo corrente!
        if self.is_playing() and self.current and self.current.stream_url and self.voice_client:
            try:
                elapsed = max(0, int(time.monotonic() - self._track_start_monotonic))
                old_source = self.voice_client.source
                new_source = self._build_ffmpeg_audio_source(
                    self.current.stream_url,
                    seek_seconds=elapsed,
                    http_headers=getattr(self.current, "http_headers", None),
                )
                self.voice_client.source = new_source
                self._track_start_monotonic = time.monotonic() - elapsed
                if old_source:
                    try:
                        old_source.cleanup()
                    except Exception:
                        pass
            except Exception as e:
                logger.warning(f"Errore applicazione effetto DJ live: {e}")

        return f"{effect_meta['emoji']} {effect_meta['label']}"

    async def set_eq(self, preset: str = "normal", bass: float = 0, mid: float = 0, treble: float = 0) -> Dict[str, Any]:
        """Applica preset/bande Equalizzatore in tempo reale (FFmpeg hot-swap)."""
        presets = {
            "normal": (0.0, 0.0, 0.0),
            "bass": (8.0, -1.0, 1.0),
            "vocal": (-2.0, 5.0, 3.0),
            "club": (6.0, 1.0, 4.0),
            "cinema": (5.0, -1.0, 5.0),
        }
        p_key = (preset or "custom").strip().lower()
        if p_key in presets:
            b, m, t = presets[p_key]
        else:
            p_key = "custom"
            b = max(-12.0, min(12.0, float(bass or 0)))
            m = max(-12.0, min(12.0, float(mid or 0)))
            t = max(-12.0, min(12.0, float(treble or 0)))
        self.eq_preset = p_key
        self.eq_gains = {"bass": b, "mid": m, "treble": t}

        if self.is_playing() and self.current and self.current.stream_url and self.voice_client:
            try:
                elapsed = max(0, int(time.monotonic() - self._track_start_monotonic))
                old_source = self.voice_client.source
                new_source = self._build_ffmpeg_audio_source(
                    self.current.stream_url,
                    seek_seconds=elapsed,
                    http_headers=getattr(self.current, "http_headers", None),
                )
                self.voice_client.source = new_source
                if old_source and hasattr(old_source, "cleanup"):
                    try:
                        old_source.cleanup()
                    except Exception:
                        pass
            except Exception as e:
                logger.warning(f"Errore applicazione EQ live: {e}")

        return {"preset": self.eq_preset, "gains": self.eq_gains}

    async def play_sound_effect(self, sfx_key: str, resume: bool = True) -> str:
        """
        Riproduce un effetto sonoro della Soundboard DJ (Trombetta, Sirena, Drop, Rullo di Tamburi, Applausi, ecc.).
        Se una canzone sta suonando, la mette un istante in pausa al secondo esatto, spara l'effetto sonoro
        e riprende subito la canzone da dove si era fermata (se resume=True)!
        """
        from sound_effects import soundboard_effects, ensure_sfx_file

        effetti = soundboard_effects()
        if sfx_key not in effetti:
            sfx_key = "airhorn"
        meta = effetti[sfx_key]
        label = f"{meta['emoji']} {meta['label']}"

        if (not self.voice_client or not self.voice_client.is_connected()) and self.guild.voice_client:
            if self.guild.voice_client.is_connected():
                self.voice_client = self.guild.voice_client

        if not self.voice_client or not self.voice_client.is_connected():
            return label

        try:
            wav_path = await asyncio.to_thread(ensure_sfx_file, sfx_key)
        except Exception as e:
            logger.error(f"Errore generazione effetto sonoro {sfx_key}: {e}")
            return label

        # Se c'è una canzone o altro audio in riproduzione, ferma temporaneamente
        if self.voice_client.is_playing() or self.voice_client.is_paused():
            if self.is_playing() and not self._playing_tts and self.current and self.current.stream_url and self._interrupted_song is None:
                self._interrupted_song = self.current
                self._interrupted_elapsed = max(0, int(time.monotonic() - self._track_start_monotonic))
            self._playing_tts = True
            self._is_tts_source = True
            if hasattr(self.voice_client, "stop_playing"):
                self.voice_client.stop_playing()
            else:
                self.voice_client.stop()
            for _ in range(10):
                if not self.voice_client.is_playing() and not self.voice_client.is_paused():
                    break
                await asyncio.sleep(0.03)

        done_ev = asyncio.Event()
        self._tts_done_event = done_ev
        self._playing_tts = True
        self._is_tts_source = True
        self._tts_start_time = time.monotonic()

        def _after_sfx(err):
            self._playing_tts = False
            self._is_tts_source = False
            if err:
                logger.warning(f"Errore callback SFX {sfx_key}: {err}")
            self.bot.loop.call_soon_threadsafe(done_ev.set)

        try:
            source = discord.FFmpegPCMAudio(wav_path, options="-vn -af volume=1.5")
            vol = min(1.0, max(0.80, float(self.volume) + 0.30))
            transformed = discord.PCMVolumeTransformer(source, volume=vol)
            self.voice_client.play(transformed, after=_after_sfx)
            logger.info(f"🔊 SFX avviato: {sfx_key} ({wav_path}, vol={vol:.2f})")
            await asyncio.wait_for(done_ev.wait(), timeout=5.0)
        except asyncio.CancelledError:
            self._playing_tts = False
            self._is_tts_source = False
            raise
        except Exception as e:
            self._playing_tts = False
            self._is_tts_source = False
            logger.warning(f"Errore riproduzione SFX {sfx_key}: {e}")
        finally:
            self._playing_tts = False
            self._is_tts_source = False

        if resume and self._interrupted_song and not self._manual_stop:
            await self.resume_interrupted_song()

        return label

    # ==========================================================================
    # Playlist "Preferiti del Server" (Salvataggio & Riproduzione)
    # ==========================================================================
    def get_favorites(self) -> List[dict]:
        all_favs = _load_all_favorites()
        return all_favs.get(str(self.guild.id), [])

    def save_current_to_favorites(self, user=None) -> Tuple[bool, Optional[SongInfo], int]:
        """Salva il brano attualmente in riproduzione nei Preferiti del server."""
        song = self.current or self.last_played_song
        if not song:
            return False, None, len(self.get_favorites())

        all_favs = _load_all_favorites()
        guild_key = str(self.guild.id)
        fav_list = all_favs.get(guild_key, [])

        url = song.webpage_url or song.spotify_url or ""
        for item in fav_list:
            if (url and item.get("webpage_url") == url) or item.get("title", "").lower() == song.title.lower():
                return False, song, len(fav_list)

        fav_list.append({
            "title": song.title,
            "webpage_url": url,
            "duration": song.duration,
            "thumbnail": song.thumbnail,
            "uploader": song.uploader,
            "saved_by": getattr(user, "display_name", "Amico"),
        })
        all_favs[guild_key] = fav_list
        _save_all_favorites(all_favs)
        return True, song, len(fav_list)

    def load_favorites_as_songs(self, requester=None) -> List[SongInfo]:
        """Converte i Preferiti del server in oggetti SongInfo pronti da riprodurre."""
        fav_list = self.get_favorites()
        songs: List[SongInfo] = []
        for item in fav_list:
            songs.append(
                SongInfo(
                    title=item.get("title", "Brano Preferito"),
                    webpage_url=item.get("webpage_url", ""),
                    duration=int(item.get("duration") or 0),
                    thumbnail=item.get("thumbnail"),
                    uploader=item.get("uploader"),
                    requester=requester,
                    source_type="youtube",
                )
            )
        return songs

    # ==========================================================================
    # Connessione Vocale & Watchdog Multi-Utente
    # ==========================================================================
    async def _cleanup_stale_voice_client(self):
        """Pulisce eventuali sessioni vocali zombie rimaste registrate in discord.py."""
        for vc in (self.voice_client, self.guild.voice_client):
            if vc is not None:
                try:
                    if hasattr(vc, "stop_listening"):
                        vc.stop_listening()
                except Exception:
                    pass
                try:
                    vc.stop()
                except Exception:
                    pass
                try:
                    await vc.disconnect(force=True)
                except Exception:
                    pass
        try:
            if hasattr(self.guild, "_state") and hasattr(self.guild._state, "_remove_voice_client"):
                self.guild._state._remove_voice_client(self.guild.id)
        except Exception:
            pass
        self.voice_client = None

    def _voice_link_reconnecting(self, vc: Optional[discord.VoiceClient] = None) -> bool:
        """True se la sessione vocale è in riconnessione automatica (client vivo, non ancora `connected`)."""
        return is_voice_link_reconnecting(vc if vc is not None else (self.voice_client or self.guild.voice_client))

    async def _await_voice_reconnect(self, timeout: Optional[float] = None) -> bool:
        """Aspetta che discord.py finisca di ricucire la sessione vocale invece di distruggerla.

        Ritorna True se la connessione è tornata attiva entro la finestra di grazia.
        """
        vc = self.guild.voice_client or self.voice_client
        if vc is None or not is_voice_link_reconnecting(vc):
            return False

        budget = VOICE_RECONNECT_GRACE if timeout is None else timeout
        wait_until_connected = getattr(vc, "wait_until_connected", None)
        connected = False
        try:
            if wait_until_connected is not None:
                # wait_until_connected attende su un threading.Event: mai sul loop asyncio
                connected = bool(await asyncio.to_thread(wait_until_connected, budget))
            else:
                deadline = time.monotonic() + budget
                while time.monotonic() < deadline:
                    await asyncio.sleep(0.25)
                    if vc.is_connected():
                        connected = True
                        break
        except Exception as e:
            logger.debug(f"Attesa di riconnessione vocale fallita per '{self.guild.name}': {e}")
            connected = False

        if connected:
            self.voice_client = vc
            logger.info(f"🔌 Sessione vocale ricucita da discord.py su '{self.guild.name}': nessuna uscita dalla stanza.")
        return connected

    async def connect(
        self,
        channel: discord.VoiceChannel,
        text_channel: Optional[discord.TextChannel] = None,
        is_auto: bool = False,
    ) -> Optional[discord.VoiceClient]:
        """Connette Franchino al canale vocale specificato e attiva l'ascolto dei comandi vocali."""
        async with self._connect_lock:
            # Se è una connessione automatica e il cooldown di disconnessione manuale è attivo, non connetterti
            if is_auto and self.has_manual_leave_cooldown():
                logger.debug(f"🛑 Auto-connessione annullata per '{self.guild.name}': cooldown disconnessione manuale attivo.")
                return None

            # Backoff / cooldown sulle riconnessioni per evitare rate limit Gateway Voice OP 4 (Close Code 4021)
            now = time.monotonic()
            time_since_last_connect = now - getattr(self, "_last_connect_time", 0.0)
            connect_cooldown = getattr(self, "_connect_cooldown_seconds", 5.0)
            if time_since_last_connect < connect_cooldown:
                if self.is_connected() and self.voice_client and self.voice_client.channel == channel:
                    return self.voice_client
                wait_time = connect_cooldown - time_since_last_connect
                logger.debug(f"⏳ Cooldown connessione vocale per '{self.guild.name}': attesa {wait_time:.1f}s...")
                await asyncio.sleep(wait_time)

                if is_auto and self.has_manual_leave_cooldown():
                    logger.debug(f"🛑 Auto-connessione annullata dopo attesa per '{self.guild.name}': cooldown attivo.")
                    return None

            self._last_connect_time = time.monotonic()
            if not is_auto:
                self.clear_manual_leave_cooldown()

            self.text_channel = resolve_preferred_text_channel(self.guild, text_channel or self.text_channel or channel)

            # Sincronizza eventuale voice_client già attivo sul server
            if (not self.voice_client or not self.voice_client.is_connected()) and self.guild.voice_client:
                if self.guild.voice_client.is_connected():
                    self.voice_client = self.guild.voice_client

            # Se discord.py sta già ricucendo la sessione vocale, lasciamolo lavorare:
            # distruggere il client in riconnessione era ciò che trasformava un
            # micro-drop di rete in un'uscita dalla stanza + rate limit 4021.
            if await self._await_voice_reconnect():
                if getattr(self.voice_client, "channel", None) != channel:
                    try:
                        await self.voice_client.move_to(channel)
                    except Exception as e:
                        logger.debug(f"Spostamento dopo riconnessione vocale non riuscito: {e}")
                self._ensure_voice_listening()
                self._reset_inactivity_timer()
                return self.voice_client

            if not self.voice_client or not self.voice_client.is_connected():
                if self.guild.voice_client is not None:
                    await self._cleanup_stale_voice_client()
                try:
                    import voice_commands  # noqa: F401
                    from discord.ext import voice_recv
                    self.voice_client = await channel.connect(
                        cls=voice_recv.VoiceRecvClient,
                        reconnect=True,
                        timeout=20.0,
                        self_deaf=False,
                    )
                except Exception as e:
                    logger.warning(f"Errore primo tentativo connessione vocale ({e}), pulizia e riprova...")
                    await self._cleanup_stale_voice_client()
                    await asyncio.sleep(0.5)
                    try:
                        from discord.ext import voice_recv
                        self.voice_client = await channel.connect(
                            cls=voice_recv.VoiceRecvClient,
                            reconnect=True,
                            timeout=20.0,
                            self_deaf=False,
                        )
                    except Exception as e2:
                        logger.warning(f"Fallback a VoiceClient standard ({e2})")
                        await self._cleanup_stale_voice_client()
                        self.voice_client = await channel.connect(reconnect=True, timeout=20.0, self_deaf=False)
            elif self.voice_client.channel != channel:
                await self.voice_client.move_to(channel)

            self._ensure_voice_listening()
            self._reset_inactivity_timer()
            return self.voice_client

    def _ensure_voice_listening(self):
        """Avvia il sink di riconoscimento vocale se non è già in ascolto e mantiene attivo il watchdog."""
        if not self.voice_client or not self.voice_client.is_connected():
            if self.guild.voice_client and self.guild.voice_client.is_connected():
                self.voice_client = self.guild.voice_client
            else:
                return
        try:
            if hasattr(self.voice_client, "is_listening") and not self.voice_client.is_listening():
                from voice_commands import FranchinoVoiceSink
                self.voice_client.listen(FranchinoVoiceSink(self))
                logger.info(f"🎙️ Ascolto vocale 'Franchino...' attivo nel server {self.guild.name}")
        except Exception as e:
            logger.warning(f"Impossibile avviare l'ascolto vocale: {e}")

        if not hasattr(self, "_watchdog_task") or self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = self.bot.loop.create_task(self._voice_listener_watchdog())

    async def _voice_listener_watchdog(self):
        """
        Watchdog audio sink: controlla periodicamente che, SE Franchino è connesso,
        il sink di ricezione vocale rimanga attivo.
        NON chiama MAI self.connect() per evitare loop di riconnessione e rate limit 4021.
        """
        try:
            consecutive_disconnected_checks = 0
            while True:
                await asyncio.sleep(2.0)
                if self._restarting:
                    continue

                if (not self.voice_client or not self.voice_client.is_connected()) and self.guild.voice_client:
                    if self.guild.voice_client.is_connected():
                        self.voice_client = self.guild.voice_client
                        consecutive_disconnected_checks = 0

                # Riconnessione automatica in corso (kick 4014/4015, cambio voice server):
                # il client è vivo e sta ricucendo da solo. Non contarlo come disconnessione,
                # altrimenti il watchdog muore proprio durante il recupero.
                if self._voice_link_reconnecting():
                    consecutive_disconnected_checks = 0
                    continue

                # Se non è connesso, non tentare di riconnetterti:
                # la riconnessione è gestita esclusivamente da on_voice_state_update o comandi utente.
                if not self.voice_client or not self.voice_client.is_connected():
                    consecutive_disconnected_checks += 1
                    if consecutive_disconnected_checks >= 5:
                        logger.debug(f"🛑 Watchdog vocale per '{self.guild.name}' terminato per disconnessione prolungata.")
                        break
                    continue

                consecutive_disconnected_checks = 0

                reader = getattr(self.voice_client, "_reader", None)
                router_dead = bool(
                    reader
                    and hasattr(reader, "packet_router")
                    and not reader.packet_router.is_alive()
                )
                sink = getattr(reader, "sink", None) if reader else None
                sink_dead = bool(
                    reader
                    and (
                        sink is None
                        or not getattr(sink, "_running", False)
                        or (hasattr(sink, "_monitor_task") and sink._monitor_task and sink._monitor_task.done())
                    )
                )
                not_listening = hasattr(self.voice_client, "is_listening") and not self.voice_client.is_listening()
                if not_listening or router_dead or sink_dead:
                    logger.info("🔄 Riattivazione automatica del listener vocale di Franchino...")
                    from voice_commands import FranchinoVoiceSink
                    try:
                        if hasattr(self.voice_client, "stop_listening"):
                            self.voice_client.stop_listening()
                    except Exception:
                        pass
                    try:
                        self.voice_client.listen(FranchinoVoiceSink(self))
                    except Exception as e:
                        logger.debug(f"Errore riattivazione listener: {e}")
        except asyncio.CancelledError:
            pass

    async def restart_console(self, target_channel: Optional[discord.VoiceChannel] = None) -> Optional[discord.VoiceClient]:
        """Riavvia i lock, ferma l'audio bloccato e riavvia il ricevitore microfono senza uscire dalla stanza."""
        self._restarting = True
        try:
            channel = target_channel
            if not channel and self.voice_client and self.voice_client.channel:
                channel = self.voice_client.channel
            if not channel and self.guild.voice_client and self.guild.voice_client.channel:
                channel = self.guild.voice_client.channel
            if not channel:
                bot_user = getattr(self.bot, "user", None)
                bot_id = bot_user.id if bot_user else 0
                if not bot_id and getattr(self.guild, "me", None):
                    bot_id = getattr(self.guild.me, "id", 0)
                afk_channel = getattr(self.guild, "afk_channel", None)
                for vc_ch in self.guild.voice_channels:
                    if afk_channel and (vc_ch == afk_channel or getattr(vc_ch, "id", None) == getattr(afk_channel, "id", None)):
                        continue
                    human_ids = []
                    for uid in getattr(vc_ch, "voice_states", {}).keys():
                        if bot_id and uid == bot_id:
                            continue
                        m = self.guild.get_member(uid) if hasattr(self.guild, "get_member") else None
                        if m and getattr(m, "bot", False):
                            continue
                        u = getattr(self.bot, "get_user", lambda _: None)(uid)
                        if u and getattr(u, "bot", False):
                            continue
                        human_ids.append(uid)
                    if human_ids:
                        channel = vc_ch
                        break

            self.play_lock = asyncio.Lock()
            self._tts_lock = asyncio.Lock()
            self.queue.clear()
            self.current = None
            self.loop_mode = "off"
            self.audio_effect = "off"
            self._is_ducked = False
            self._playing_tts = False
            self._is_tts_source = False
            self._interrupted_song = None
            self._interrupted_elapsed = 0

            vc = self.voice_client or self.guild.voice_client
            if vc and vc.is_connected():
                self.voice_client = vc
                try:
                    if hasattr(vc, "stop_playing"):
                        vc.stop_playing()
                    else:
                        vc.stop()
                except Exception:
                    pass
                try:
                    if hasattr(vc, "stop_listening"):
                        vc.stop_listening()
                except Exception:
                    pass
                await asyncio.sleep(0.15)
                if channel and vc.channel != channel:
                    try:
                        await vc.move_to(channel)
                    except Exception:
                        pass
                try:
                    from voice_commands import FranchinoVoiceSink
                    vc.listen(FranchinoVoiceSink(self))
                except Exception:
                    pass
                self._ensure_voice_listening()
                return vc

            if hasattr(self, "_watchdog_task") and self._watchdog_task:
                self._watchdog_task.cancel()
                self._watchdog_task = None

            await self._cleanup_stale_voice_client()
            await asyncio.sleep(0.5)

            if channel:
                return await self.connect(channel, self.text_channel or channel)
            return None
        finally:
            self._restarting = False

    async def disconnect(self):
        """Disconnette Franchino dal canale vocale e pulisce lo stato."""
        self._is_disconnecting = True
        try:
            async with self._connect_lock:
                self._cancel_inactivity_timer()
                if hasattr(self, "_watchdog_task") and self._watchdog_task:
                    self._watchdog_task.cancel()
                    self._watchdog_task = None
                self.queue.clear()
                self.current = None

                if self.now_playing_message:
                    try:
                        await self.now_playing_message.edit(view=None)
                    except Exception:
                        pass
                    self.now_playing_message = None

                await self._cleanup_stale_voice_client()
        finally:
            self._is_disconnecting = False

    def pause(self):
        if self.is_playing():
            self.voice_client.pause()

    def resume(self):
        if self.is_paused():
            self.voice_client.resume()

    def skip(self):
        """Salta il brano corrente forzando l'interruzione senza fermare il microfono."""
        self._consecutive_play_errors = 0
        if self.voice_client and (self.voice_client.is_playing() or self.voice_client.is_paused()):
            if self.loop_mode == "song":
                self.loop_mode = "off"
            if hasattr(self.voice_client, "stop_playing"):
                self.voice_client.stop_playing()
            else:
                self.voice_client.stop()

    def stop(self):
        """
        Ferma IMMEDIATAMENTE qualsiasi attività audio di Franchino:
        - Interrompe la musica o brani in corso (e svuota la coda)
        - Interrompe all'istante la voce di Franchino se sta parlando (TTS, favole, spiegazioni wiki, annunci)
        - Interrompe gli effetti sonori della soundboard (trombetta, sirene, ecc.)
        - Azzera qualsiasi brano sospeso che avrebbe dovuto riprendere dopo il parlato
        - Spegne autoplay e radio
        - Mantiene il microfono aperto e pronto in ascolto per i prossimi comandi vocali.
        """
        self._manual_stop = True
        self._consecutive_play_errors = 0
        self.queue.clear()
        self.current = None
        self.autoplay = False
        self.loop_mode = "off"
        self._interrupted_song = None
        self._interrupted_elapsed = 0
        self._playing_tts = False

        # Risveglia ed esce istantaneamente da qualsiasi await su speak_tts o play_sound_effect
        if getattr(self, "_tts_done_event", None) is not None:
            self._tts_done_event.set()

        # Ferma l'output audio reale su Discord (musica, voce o effetti)
        if self.voice_client and (self.voice_client.is_playing() or self.voice_client.is_paused()):
            try:
                if hasattr(self.voice_client, "stop_playing"):
                    self.voice_client.stop_playing()
                else:
                    self.voice_client.stop()
            except Exception as e:
                logger.debug(f"Errore stop voice_client: {e}")

        self.restore_duck_volume()
        self._ensure_voice_listening()
        self._reset_inactivity_timer()

    def shuffle(self):
        """Mescola casualmente i brani presenti in coda."""
        temp = list(self.queue)
        random.shuffle(temp)
        self.queue = collections.deque(temp)

    def set_volume(self, volume: float):
        """Imposta il volume (0.01 - 1.0)."""
        self.volume = max(0.01, min(1.0, volume))
        self._is_ducked = False
        if self.voice_client and self.voice_client.source:
            if hasattr(self.voice_client.source, "volume"):
                self.voice_client.source.volume = self.volume

    def remove(self, index: int) -> Optional[SongInfo]:
        """Rimuove un brano dalla coda per indice (1-based)."""
        if 1 <= index <= len(self.queue):
            temp = list(self.queue)
            removed = temp.pop(index - 1)
            self.queue = collections.deque(temp)
            return removed
        return None

    def clear_queue(self) -> int:
        """Svuota i brani in attesa mantenendo la riproduzione del brano corrente."""
        count = len(self.queue)
        self.queue.clear()
        return count

    async def add_songs(self, songs: List[SongInfo], text_channel: Optional[discord.TextChannel] = None):
        """Aggiunge una o più tracce alla coda e avvia la riproduzione se non già attiva."""
        self._manual_stop = False
        self._consecutive_play_errors = 0
        self.text_channel = resolve_preferred_text_channel(self.guild, text_channel or self.text_channel)

        self._cancel_inactivity_timer()

        # Se c'è una radio live attiva (o in buffering) e l'utente mette una canzone, interrompi subito la radio!
        if (
            getattr(self.current, "source_type", "") == "radio"
            and any(getattr(s, "source_type", "") != "radio" for s in songs)
        ):
            logger.info("📻➡️🎵 Radio live interrotta automaticamente per avviare subito il brano richiesto.")
            for song in reversed(songs):
                self.queue.appendleft(song)
            if self.voice_client and (self.voice_client.is_playing() or self.voice_client.is_paused()):
                self.skip()
            else:
                await self.play_next()
            return

        for song in songs:
            self.queue.append(song)

        if not self.is_active:
            await self.play_next()
        else:
            asyncio.create_task(self._prefetch_next_song())

    async def play_now(
        self,
        songs: List[SongInfo],
        text_channel: Optional[discord.TextChannel] = None,
        voice_announce: Optional[str] = None,
    ):
        """Avvia immediatamente il brano richiesto (usato dai comandi vocali 'Franchino metti...')."""
        self._manual_stop = False
        self._consecutive_play_errors = 0
        self.text_channel = resolve_preferred_text_channel(self.guild, text_channel or self.text_channel)

        self._cancel_inactivity_timer()

        for song in reversed(songs):
            self.queue.appendleft(song)

        if self.is_active:
            self.skip()
        else:
            await self.play_next()

        if voice_announce and songs:
            asyncio.create_task(self.speak_tts(voice_announce, wait=False))

    async def stream_sports_match(
        self,
        match: Dict[str, Any],
        voice_channel: Optional[discord.VoiceChannel] = None,
        text_channel: Optional[discord.TextChannel] = None,
        requester: Optional[Union[discord.Member, discord.User, str]] = None,
        send_embed: bool = True,
    ) -> Tuple[Optional[SongInfo], discord.Embed, discord.ui.View, str]:
        """
        Avvia lo streaming audio della telecronaca della partita scelta nel canale vocale di Discord,
        e pubblica un Discord Embed ricco con statistiche live, comandi del player e link video web.
        """
        from sports_scraper import sports_scraper

        if (not self.voice_client or not self.voice_client.is_connected()) and voice_channel:
            await self.connect(voice_channel, text_channel or self.text_channel)

        # Se il match non ha ancora i dettagli completi dello stream, risolvili
        if not match.get("direct_hls_available") and not match.get("stream_url"):
            stream_meta = await sports_scraper.get_match_stream_info(
                match.get("id") or match.get("match_id"), match.get("sport_type", 1)
            )
            match.update(stream_meta)

        title = match.get("title", "Partita Live")
        league = match.get("league") or match.get("sport_name") or "🏆 Live Sport"
        channel = match.get("channel_name") or match.get("tv_channels") or "MadPlay77 Live"
        match_web_url = match.get("match_page_url") or match.get("url") or match.get("web_url") or "https://web01.madplay77.ru/it/football.html"
        stream_url = match.get("stream_url")
        direct_hls = match.get("direct_hls_available", False) and bool(stream_url) and not str(stream_url).endswith(".html")

        stream_headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
            "Referer": "https://web01.madplay77.ru/",
            "Origin": "https://web01.madplay77.ru",
        }

        song = None
        if direct_hls:
            song = SongInfo(
                title=f"⚽ {title} - Telecronaca Live ({league})",
                webpage_url=match_web_url,
                stream_url=stream_url,
                duration=0,
                thumbnail=match.get("league_logo"),
                uploader=f"MadPlay77 ({channel})",
                requester=requester,
                source_type="sports_stream",
                http_headers=stream_headers,
                is_direct_stream=True,
            )

        embed, view, voice_msg = sports_scraper.build_match_streaming_embed(match, player=self, requester=requester)

        target_ch = resolve_preferred_text_channel(self.guild, text_channel or self.text_channel)

        if direct_hls and song:
            await self.play_now([song], text_channel=target_ch, voice_announce=voice_msg)
        else:
            # Flusso audio non ancora attivo su CDN: annuncia via TTS vocale se connesso
            if self.voice_client and self.voice_client.is_connected() and voice_msg:
                asyncio.create_task(self.speak_tts(voice_msg, wait=False, interrupt_music=True))

        if send_embed and target_ch:
            try:
                await target_ch.send(
                    content=f"🎙️ **Franchino**: *\"{voice_msg}\"*",
                    embed=embed,
                    view=view,
                )
            except Exception as e:
                logger.debug(f"Errore invio embed streaming sportivo: {e}")

        return song, embed, view, voice_msg

    async def _prefetch_next_song(self):
        """Pre-scarica in background il prossimo brano in coda per evitare attese al cambio traccia."""
        if not self.queue:
            return
        next_in_queue = self.queue[0]
        if next_in_queue.stream_url:
            return
        try:
            await self.source_manager.ensure_stream_url(next_in_queue)
            logger.info(f"Pre-caricato in cache il prossimo brano: {next_in_queue.title}")
        except Exception as e:
            logger.debug(f"Pre-caricamento non riuscito per {next_in_queue.title}: {e}")

    async def _send_circuit_breaker_warning(self):
        """Invia un avviso in chat quando scatta il circuit breaker anti-crash loop."""
        if self.text_channel:
            try:
                await self.text_channel.send(
                    "🛑 Franchino ha riscontrato troppi errori consecutivi durante la riproduzione. Riproduzione interrotta per sicurezza!"
                )
            except Exception:
                pass

    def _invalidate_radio_cache(self, song: Optional[SongInfo]) -> None:
        """Se una radio cade, il suo URL non è più valido: lo risolverà di nuovo al prossimo uso."""
        if song is None or getattr(song, "source_type", "") != "radio":
            return
        try:
            from radio import invalidate as _radio_invalidate
            _radio_invalidate(station_key=getattr(song, "search_query", None) or None)
        except Exception as e:
            logger.debug(f"Invalidazione cache radio non riuscita: {e}")
        song.stream_url = None

    async def _handle_after_playback_error(self, song: Optional[SongInfo], error: Exception):
        """Gestisce in modo difensivo gli errori di riproduzione asincroni nel thread audio."""
        self._consecutive_play_errors += 1
        title = getattr(song, "title", "Sconosciuto")
        logger.error(f"Errore durante la riproduzione del brano '{title}': {error}")
        self._invalidate_radio_cache(song)
        self.current = None
        if self.loop_mode == "song":
            self.loop_mode = "off"

        if self._consecutive_play_errors > 3:
            logger.warning(
                f"🛑 Raggiunto limite errori consecutivi ({self._consecutive_play_errors}) per guild {self.guild.id}. Interruzione riproduzione."
            )
            await self._send_circuit_breaker_warning()
            self._reset_inactivity_timer()
            return

        if self.text_channel:
            try:
                await self.text_channel.send(
                    f"⚠️ Franchino non è riuscito a riprodurre **{title}**: `{error}`. Salto al prossimo brano!"
                )
            except Exception:
                pass

        await asyncio.sleep(1.0)
        if not self._manual_stop:
            asyncio.create_task(self.play_next())

    async def play_next(self):
        """Prepara e riproduce la traccia successiva nella coda (o un brano correlato se AutoPlay Radio è attivo)."""
        async with self.play_lock:
            if (not self.voice_client or not self.voice_client.is_connected()) and self.guild.voice_client:
                self.voice_client = self.guild.voice_client

            if not self.voice_client or not self.voice_client.is_connected():
                logger.warning("Voice client non connesso in play_next.")
                self._reset_inactivity_timer()
                return

            self._ensure_voice_listening()

            next_song: Optional[SongInfo] = None

            if self.loop_mode == "song" and self.current:
                next_song = self.current
            elif self.loop_mode == "queue" and self.current:
                self.queue.append(self.current)
                if self.queue:
                    next_song = self.queue.popleft()
            elif self.queue:
                next_song = self.queue.popleft()

            # Modalità AutoPlay / Radio Infinita quando la coda termina
            if not next_song and self.autoplay and self.last_played_song:
                related = await self.source_manager.resolve_related_song(self.last_played_song, self.history_urls)
                if related:
                    next_song = related
                    if self.text_channel:
                        try:
                            await self.text_channel.send(
                                f"📻 **AutoPlay Radio di Franchino**: proseguo la serata con **{related.title}**! ✨"
                            )
                        except Exception:
                            pass

            if not next_song:
                self.current = None
                self._consecutive_play_errors = 0
                self._reset_inactivity_timer()
                if self.now_playing_message:
                    try:
                        await self.now_playing_message.edit(view=None)
                    except Exception:
                        pass
                return

            self.current = next_song
            self.last_played_song = next_song
            if next_song.webpage_url:
                self.history_urls.add(next_song.webpage_url)
                if len(self.history_urls) > 50:
                    self.history_urls.clear()

            self._cancel_inactivity_timer()

            try:
                stream_url = await self.source_manager.ensure_stream_url(next_song)
                transformed_source = self._build_ffmpeg_audio_source(
                    stream_url, seek_seconds=0, http_headers=getattr(next_song, "http_headers", None)
                )

                def after_playback(error):
                    if error:
                        if self._manual_stop:
                            return
                        try:
                            if self.bot.loop and self.bot.loop.is_running():
                                self.bot.loop.call_soon_threadsafe(
                                    lambda: asyncio.create_task(self._handle_after_playback_error(next_song, error))
                                )
                        except Exception as e:
                            logger.error(f"Errore nella schedulazione after_playback: {e}")
                        return

                    self._consecutive_play_errors = 0
                    if self._manual_stop or self._playing_tts:
                        return
                    try:
                        if self.bot.loop and self.bot.loop.is_running():
                            self.bot.loop.call_soon_threadsafe(lambda: asyncio.create_task(self.play_next()))
                    except Exception as e:
                        logger.error(f"Errore nella schedulazione after_playback: {e}")

                self._track_start_monotonic = time.monotonic()
                self.voice_client.play(transformed_source, after=after_playback)
                self._consecutive_play_errors = 0

                try:
                    from central_hub import hub
                    req_user = getattr(next_song, "requester", None)
                    req_id = str(getattr(req_user, "id", "0") or "0")
                    req_name = getattr(req_user, "display_name", None) or getattr(req_user, "name", None) or "Console"
                    asyncio.create_task(
                        hub.record_song_play(
                            guild_id=str(self.guild.id),
                            user_id=req_id,
                            user_name=req_name,
                            title=next_song.title,
                            webpage_url=next_song.webpage_url or "",
                            source_type=getattr(next_song, "source_type", "youtube"),
                            duration_sec=int(getattr(next_song, "duration", 0) or 0),
                        )
                    )
                except Exception:
                    pass

                await self._send_now_playing_message(next_song)

                if self.queue:
                    asyncio.create_task(self._prefetch_next_song())

            except Exception as e:
                # Se lo streaming diretto fallisce, tenta un download audio locale come fallback prima di arrendersi
                # (solo brani multimediali: MAI per telecronache live o radio, che non hanno un file da scaricare)
                if getattr(next_song, "is_direct_stream", False) and getattr(next_song, "source_type", "") not in ("sports_stream", "radio"):
                    try:
                        logger.warning(f"Flusso diretto non riuscito per '{getattr(next_song, 'title', '')}', tento fallback download locale...")
                        target = next_song.webpage_url or next_song.title
                        dl_song = await asyncio.to_thread(self.source_manager._download_youtube_audio, target, next_song.requester)
                        next_song.stream_url = dl_song.stream_url
                        next_song.is_direct_stream = False
                        transformed_source = self._build_ffmpeg_audio_source(dl_song.stream_url, seek_seconds=0)
                        self._track_start_monotonic = time.monotonic()
                        self.voice_client.play(transformed_source, after=after_playback)
                        self._consecutive_play_errors = 0
                        await self._send_now_playing_message(next_song)
                        if self.queue:
                            asyncio.create_task(self._prefetch_next_song())
                        return
                    except Exception as fb_err:
                        logger.error(f"Fallback download fallito per '{getattr(next_song, 'title', '')}': {fb_err}")

                self._consecutive_play_errors += 1
                title = getattr(next_song, "title", "Sconosciuto")
                logger.error(f"Errore riproduzione brano '{title}': {e}", exc_info=True)
                self.current = None
                if self.loop_mode == "song":
                    self.loop_mode = "off"

                if self._consecutive_play_errors > 3:
                    logger.warning(
                        f"🛑 Raggiunto limite errori consecutivi ({self._consecutive_play_errors}) per guild {self.guild.id}. Interruzione riproduzione."
                    )
                    await self._send_circuit_breaker_warning()
                    self._reset_inactivity_timer()
                    return

                if self.text_channel:
                    try:
                        await self.text_channel.send(
                            f"⚠️ Franchino non è riuscito a riprodurre **{title}**: `{e}`. Salto al prossimo brano!"
                        )
                    except Exception:
                        pass
                await asyncio.sleep(1.0)
                if not self._manual_stop:
                    asyncio.create_task(self.play_next())

    def _build_now_playing_embed(
        self,
        song: SongInfo,
        quote: str,
        elapsed_sec: float = 0.0,
        paused: bool = False,
    ) -> discord.Embed:
        embed = song.create_embed(
            title_prefix=f"🎧 Franchino in console: {quote}",
            elapsed_sec=elapsed_sec,
            paused=paused,
        )

        queue_info = f"{len(self.queue)} brani in attesa" if self.queue else ("AutoPlay Radio 📻" if self.autoplay else "Nessun altro brano")
        loop_status = "Traccia 🔂" if self.loop_mode == "song" else ("Coda 🔁" if self.loop_mode == "queue" else "Disattivo ➡️")
        effect_meta = DJ_EFFECTS.get(self.audio_effect, DJ_EFFECTS["off"])

        embed.add_field(name="📜 Coda", value=f"`{queue_info}`", inline=True)
        embed.add_field(name="🔁 Loop", value=f"`{loop_status}`", inline=True)
        embed.add_field(name="🔊 Volume", value=f"`{int(self.volume * 100)}%`", inline=True)
        embed.add_field(name="🎛️ Effetto DJ", value=f"`{effect_meta['emoji']} {effect_meta['label']}`", inline=True)
        embed.add_field(name="📻 Radio AutoPlay", value=f"`{'Attiva ✅' if self.autoplay else 'Spenta ❌'}`", inline=True)
        embed.add_field(name="❤️ Preferiti Server", value=f"`{len(self.get_favorites())} salvati`", inline=True)
        return embed

    def _cancel_progress_updater(self):
        task = getattr(self, "_progress_updater_task", None)
        if task and not task.done():
            task.cancel()
        self._progress_updater_task = None

    async def _progress_updater_loop(self, song: SongInfo, msg: discord.Message, quote: str):
        """Aggiorna ogni 6s la barra del minutaggio nella UI del lettore musicale."""
        last_paused = False
        try:
            while self.current is song and self.now_playing_message is msg:
                await asyncio.sleep(6.0)
                if self.current is not song or self.now_playing_message is not msg:
                    break
                if not self.voice_client or not self.voice_client.is_connected():
                    break
                paused = self.is_paused()
                if not self.is_playing() and not paused:
                    break
                if paused and last_paused:
                    continue
                last_paused = paused
                elapsed = max(0.0, time.monotonic() - getattr(self, "_track_start_monotonic", time.monotonic()))
                if song.duration and elapsed > song.duration:
                    elapsed = float(song.duration)
                try:
                    embed = self._build_now_playing_embed(song, quote, elapsed_sec=elapsed, paused=paused)
                    await msg.edit(embed=embed)
                except (discord.NotFound, discord.Forbidden):
                    break
                except Exception as edit_err:
                    logger.debug(f"Aggiornamento barra minutaggio saltato: {edit_err}")
        except asyncio.CancelledError:
            pass

    async def _send_now_playing_message(self, song: SongInfo):
        """Invia un messaggio ricco con copertina grande, barra minutaggio live e controlli chat."""
        if getattr(song, "source_type", "") == "sports_stream":
            return  # Lo streaming sportivo ha il proprio MatchStreamingView dedicato

        self._cancel_progress_updater()
        self.text_channel = resolve_preferred_text_channel(
            self.guild,
            self.text_channel or (self.voice_client.channel if self.voice_client else None)
        )
        if not self.text_channel:
            return

        if self.now_playing_message:
            try:
                await self.now_playing_message.edit(view=None)
            except Exception:
                pass

        quote = random.choice(FRANCHINO_QUOTES)
        embed = self._build_now_playing_embed(song, quote, elapsed_sec=0.0, paused=False)

        view = FranchinoControlsView(self)
        try:
            self.now_playing_message = await self.text_channel.send(embed=embed, view=view)
            self._progress_updater_task = self.bot.loop.create_task(
                self._progress_updater_loop(song, self.now_playing_message, quote)
            )
        except Exception as e:
            logger.warning(f"Impossibile inviare messaggio Now Playing: {e}")

    def _reset_inactivity_timer(self):
        """Avvia o resetta il timer di inattività: se la stanza resta inattiva per INACTIVITY_TIMEOUT, disconnette il bot."""
        self._cancel_inactivity_timer()
        self._ensure_voice_listening()
        self._last_activity_time = time.monotonic()
        if self.is_connected() and not self.is_playing() and not self.queue:
            self.inactivity_task = self.bot.loop.create_task(self._inactivity_countdown())

    def _cancel_inactivity_timer(self):
        """Cancella eventuali timer di inattività attivi."""
        if self.inactivity_task and not self.inactivity_task.done():
            self.inactivity_task.cancel()
        self.inactivity_task = None

    async def _inactivity_countdown(self):
        """Disconnette Franchino in modo pulito se rimane inattivo senza brani o comandi vocali per INACTIVITY_TIMEOUT secondi."""
        timeout = float(INACTIVITY_TIMEOUT)
        try:
            while True:
                now = time.monotonic()
                elapsed = now - getattr(self, "_last_activity_time", now)
                remaining = timeout - elapsed
                if remaining <= 0:
                    break
                await asyncio.sleep(min(remaining, 5.0))
                # Se è iniziata la musica, TTS o ci sono canzoni in coda, fermiamo il conto alla rovescia
                if self.is_playing() or self.is_speaking_tts or (self.queue and len(self.queue) > 0):
                    return

            if not self.is_playing() and not self.is_speaking_tts and not self.queue and self.is_connected():
                # Verifichiamo se ci sono utenti umani nel canale vocale
                channel = getattr(self.voice_client, "channel", None)
                if channel:
                    try:
                        from main import _get_human_ids_in_channel
                        human_ids = _get_human_ids_in_channel(channel)
                        if human_ids:
                            # Ci sono utenti umani nella stanza: Franchino NON abbandona la console
                            return
                    except Exception:
                        pass

                logger.info(f"⏳ Inattività di {int(timeout)}s trascorsa su '{self.guild.name}': Franchino lascia la console.")
                if self.text_channel:
                    try:
                        await self.text_channel.send("👋 **Franchino lascia la console per inattività!** A presto ragazzi! 🎧")
                    except Exception:
                        pass
                await self.disconnect()
        except asyncio.CancelledError:
            pass

    def create_queue_embed(self, page: int = 1) -> discord.Embed:
        """Genera un embed formattato con l'elenco dei brani in coda e paginazione."""
        items_per_page = 10
        total_items = len(self.queue)
        total_pages = max(1, (total_items + items_per_page - 1) // items_per_page)
        page = max(1, min(page, total_pages))

        embed = discord.Embed(
            title="📜 Coda musicale di Franchino",
            color=COLOR_INFO
        )

        if self.current:
            embed.add_field(
                name="▶️ Attualmente in riproduzione",
                value=f"**[{self.current.title}]({self.current.webpage_url or self.current.spotify_url})**\n⏱️ `{self.current.duration_str}` | Richiesto da: {self.current.requester_mention}",
                inline=False
            )

        if not self.queue:
            embed.description = "La coda è attualmente vuota! Usa `/play` o dì *\"Franchino metti...\"* per aggiungere nuova musica."
        else:
            start_idx = (page - 1) * items_per_page
            end_idx = min(start_idx + items_per_page, total_items)
            queue_list = list(self.queue)

            lines = []
            for i in range(start_idx, end_idx):
                song = queue_list[i]
                lines.append(f"`{i + 1}.` **[{song.title}]({song.webpage_url or song.spotify_url})** (`{song.duration_str}`) - {song.requester_mention}")

            embed.description = "\n".join(lines)

            total_seconds = sum(s.duration for s in self.queue)
            embed.set_footer(
                text=f"Pagina {page}/{total_pages} • {total_items} brani in attesa • Durata totale: {format_duration(total_seconds)}"
            )

        return embed


class PlayerManager:
    """Mantiene e gestisce i player musicali attivi per ciascun server (Guild)."""

    def __init__(self, bot: commands.Bot, source_manager: SourceManager):
        self.bot = bot
        self.source_manager = source_manager
        self.players: Dict[int, GuildPlayer] = {}

    def get_player(self, guild: discord.Guild) -> GuildPlayer:
        """Ottiene o crea il player dedicato per un server."""
        if guild.id not in self.players:
            self.players[guild.id] = GuildPlayer(self.bot, guild, self.source_manager)
        return self.players[guild.id]

    async def remove_player(self, guild_id: int):
        """Rimuove e disconnette il player di un server."""
        if guild_id in self.players:
            await self.players[guild_id].disconnect()
            del self.players[guild_id]
