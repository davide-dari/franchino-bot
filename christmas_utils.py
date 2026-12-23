"""
christmas_utils.py - Auguri di Natale & Spezzoni Classici Natalizi di Franchino
===============================================================================
Quando un utente augura Buon Natale a Franchino (in chat, a voce o con /natale):
1. Risponde con un augurio caldo in stile Franchino il Vocalist.
2. Genera e riproduce subito (0 ms di rete, zero dipendenza YouTube/cookie)
   uno spezzone musicale di un grande classico natalizio sintetizzato con
   suono caldo a carillon/campane + campanellini da slitta:
   - Jingle Bells
   - We Wish You a Merry Christmas
   - Astro del Ciel (Silent Night)
"""

import asyncio
import logging
import math
import os
import random
import re
import struct
import tempfile
import wave
from typing import Dict, List, Optional, Tuple

import discord

logger = logging.getLogger("Franchino.Christmas")

XMAS_DIR = os.path.join(tempfile.gettempdir(), "franchino_xmas")
SAMPLE_RATE = 44100

CHRISTMAS_GREETINGS: Tuple[str, ...] = (
    "Buon Natale {user}! Che la magia della musica e la luce delle stelle illuminino la tua notte! Vivere per vivere!",
    "Tantissimi auguri di Buon Natale {user}! Un abbraccio grande da tutta la console di Franchino! Magia pura!",
    "Buon Natale e buone feste {user}! Chiudi gli occhi, ascolta questa melodia e vola insieme al popolo della notte!",
    "Auguri di cuore per un magico Natale {user}! Pace, musica e vibrazioni bellissime per te e i tuoi cari!",
)

CHRISTMAS_WISH_RE = re.compile(
    r"\b(?:buon\s+natale|buon\s+vigilia|buona\s+vigilia|felice\s+natale|buone\s+feste|"
    r"auguri\s+(?:di\s+)?(?:buon\s+)?natale|tanti\s+auguri\s+(?:di\s+)?natale|"
    r"merry\s+christmas|happy\s+christmas|happy\s+holidays)\b",
    re.IGNORECASE,
)


def is_christmas_wish(text: str) -> bool:
    """Riconosce se una frase contiene un augurio di Buon Natale / buone feste."""
    return bool(text and CHRISTMAS_WISH_RE.search(text))


def get_christmas_greeting(user_name: str) -> str:
    """Restituisce un augurio di Natale personalizzato in stile Franchino."""
    template = random.choice(CHRISTMAS_GREETINGS)
    return template.format(user=user_name or "amico")


# Frequenze in Hz delle note musicali (ottave 4 e 5)
NOTE_FREQS: Dict[str, float] = {
    "R": 0.0,
    "C4": 261.63, "D4": 293.66, "E4": 329.63, "F4": 349.23, "F#4": 369.99,
    "G4": 392.00, "A4": 440.00, "Bb4": 466.16, "B4": 493.88,
    "C5": 523.25, "D5": 587.33, "E5": 659.25, "F5": 698.46, "G5": 783.99,
    "A5": 880.00,
    # Bassi / accordi morbidi ottava 3
    "C3": 130.81, "D3": 146.83, "E3": 164.81, "F3": 174.61, "G3": 196.00, "A3": 220.00, "B3": 246.94,
}

# Melodie classiche: lista di (nota, durata_in_battute, nota_basso_opzionale)
CHRISTMAS_CLASSICS: Dict[str, Dict[str, object]] = {
    "jingle_bells": {
        "title": "🔔 Jingle Bells",
        "bpm": 152,
        "sleigh_bells": True,
        "notes": [
            ("E5", 1, "C3"), ("E5", 1, "C3"), ("E5", 2, "G3"),
            ("E5", 1, "C3"), ("E5", 1, "C3"), ("E5", 2, "G3"),
            ("E5", 1, "C3"), ("G5", 1, "G3"), ("C5", 1.5, "C3"), ("D5", 0.5, "G3"), ("E5", 4, "C3"),
            ("F5", 1, "F3"), ("F5", 1, "F3"), ("F5", 1.5, "F3"), ("F5", 0.5, "F3"),
            ("F5", 1, "C3"), ("E5", 1, "C3"), ("E5", 1, "C3"), ("E5", 0.5, "C3"), ("E5", 0.5, "C3"),
            ("E5", 1, "G3"), ("D5", 1, "G3"), ("D5", 1, "G3"), ("E5", 1, "G3"),
            ("D5", 2, "G3"), ("G5", 2, "G3"),
            ("E5", 1, "C3"), ("E5", 1, "C3"), ("E5", 2, "G3"),
            ("E5", 1, "C3"), ("E5", 1, "C3"), ("E5", 2, "G3"),
            ("E5", 1, "C3"), ("G5", 1, "G3"), ("C5", 1.5, "C3"), ("D5", 0.5, "G3"), ("E5", 4, "C3"),
        ],
    },
    "we_wish": {
        "title": "🎄 We Wish You a Merry Christmas",
        "bpm": 138,
        "sleigh_bells": True,
        "notes": [
            ("D4", 1, "G3"),
            ("G4", 1, "G3"), ("G4", 0.5, "G3"), ("A4", 0.5, "D3"), ("G4", 0.5, "G3"), ("F#4", 0.5, "D3"),
            ("E4", 1, "C3"), ("E4", 1, "C3"), ("E4", 1, "C3"),
            ("A4", 1, "A3"), ("A4", 0.5, "A3"), ("B4", 0.5, "E3"), ("A4", 0.5, "A3"), ("G4", 0.5, "G3"),
            ("F#4", 1, "D3"), ("D4", 1, "D3"), ("D4", 1, "D3"),
            ("B4", 1, "B3"), ("B4", 0.5, "B3"), ("C5", 0.5, "C3"), ("B4", 0.5, "G3"), ("A4", 0.5, "D3"),
            ("G4", 1, "G3"), ("E4", 1, "C3"), ("D4", 0.5, "D3"), ("D4", 0.5, "D3"),
            ("E4", 1, "C3"), ("A4", 1, "D3"), ("F#4", 1, "D3"), ("G4", 3, "G3"),
        ],
    },
    "silent_night": {
        "title": "✨ Astro del Ciel (Silent Night)",
        "bpm": 96,
        "sleigh_bells": False,
        "notes": [
            ("G4", 1.5, "C3"), ("A4", 0.5, "C3"), ("G4", 1, "C3"), ("E4", 3, "C3"),
            ("G4", 1.5, "C3"), ("A4", 0.5, "C3"), ("G4", 1, "C3"), ("E4", 3, "C3"),
            ("D5", 2, "G3"), ("D5", 1, "G3"), ("B4", 3, "G3"),
            ("C5", 2, "C3"), ("C5", 1, "C3"), ("G4", 3, "C3"),
        ],
    },
}


def _synthesize_classic_wav(track_key: str, dest_path: str) -> str:
    """Genera un file WAV con timbro caldo a campane/carillon per il classico natalizio scelto."""
    meta = CHRISTMAS_CLASSICS[track_key]
    bpm = float(meta["bpm"])
    beat_sec = 60.0 / bpm
    sleigh_bells = bool(meta.get("sleigh_bells", False))
    notes: List[Tuple[str, float, Optional[str]]] = meta["notes"]  # type: ignore[assignment]

    frames: List[int] = []
    rng = random.Random(42)
    beat_cursor = 0.0

    for note_name, beats, bass_name in notes:
        freq = NOTE_FREQS.get(note_name, 0.0)
        bass_freq = NOTE_FREQS.get(bass_name, 0.0) if bass_name else 0.0
        n_samples = int(SAMPLE_RATE * beat_sec * float(beats))

        for i in range(n_samples):
            t = i / SAMPLE_RATE
            rel = i / max(1, n_samples)
            sample = 0.0

            if freq > 0:
                # Timbro morbido da campana/celesta (fondamentale + armoniche delicate)
                attack = min(1.0, t / 0.012)
                decay = math.exp(-t * 3.0) * (1.0 - 0.15 * rel)
                bell = (
                    0.65 * math.sin(2.0 * math.pi * freq * t)
                    + 0.22 * math.sin(2.0 * math.pi * freq * 2.0 * t) * math.exp(-t * 5.0)
                    + 0.10 * math.sin(2.0 * math.pi * freq * 3.0 * t) * math.exp(-t * 8.0)
                )
                sample += 0.58 * bell * attack * decay

            if bass_freq > 0:
                b_attack = min(1.0, t / 0.025)
                b_decay = math.exp(-t * 2.2)
                sample += 0.26 * math.sin(2.0 * math.pi * bass_freq * t) * b_attack * b_decay

            # Campanellini da slitta sui battiti pieni
            if sleigh_bells:
                cur_beat = beat_cursor + (t / beat_sec)
                frac = cur_beat - math.floor(cur_beat)
                if frac < 0.12:
                    s_t = frac * beat_sec
                    jingle = (rng.uniform(-1.0, 1.0)) * math.exp(-s_t * 38.0)
                    sample += 0.08 * jingle

            sample = max(-0.95, min(0.95, sample))
            frames.append(int(sample * 32767.0))

        beat_cursor += float(beats)

    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    with wave.open(dest_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(struct.pack(f"<{len(frames)}h", *frames))

    return dest_path


def get_christmas_clip_path(track_key: Optional[str] = None) -> Tuple[str, str, str]:
    """Restituisce (track_key, title, wav_path) generando e cachando il file se manca."""
    if not track_key or track_key not in CHRISTMAS_CLASSICS:
        track_key = random.choice(list(CHRISTMAS_CLASSICS.keys()))
    meta = CHRISTMAS_CLASSICS[track_key]
    title = str(meta["title"])
    dest_path = os.path.join(XMAS_DIR, f"xmas_{track_key}.wav")
    if not os.path.isfile(dest_path) or os.path.getsize(dest_path) < 1000:
        _synthesize_classic_wav(track_key, dest_path)
    return track_key, title, dest_path


async def play_christmas_response(
    player,
    user_name: str,
    notify_coro=None,
    track_key: Optional[str] = None,
) -> Dict[str, str]:
    """
    Esegue l'intera risposta natalizia di Franchino:
    1. Prepara augurio + spezzone di un classico natalizio.
    2. Mostra embed festivo in chat (via `notify_coro`).
    3. Se connesso in vocale: dice prima l'augurio e subito dopo suona lo spezzone musicale!
    """
    greeting = get_christmas_greeting(user_name)
    key, title, wav_path = await asyncio.to_thread(get_christmas_clip_path, track_key)

    embed = discord.Embed(
        title=f"🎅🎄 Buon Natale da Franchino! • {title}",
        description=f"🎙️ *\"{greeting}\"*\n\n🎶 *In onda ora uno spezzone di **{title}**!*",
        color=0xC0392B,
    )
    embed.set_footer(text="Franchino Bot • Magia di Natale in Console ✨")

    if notify_coro is not None:
        try:
            await notify_coro(embed=embed)
        except Exception as e:
            logger.debug(f"Errore invio embed Natale: {e}")

    vc = getattr(player, "voice_client", None) if player else None
    if vc and vc.is_connected():
        async def _speak_then_play():
            try:
                await player.speak_tts(greeting, wait=True, interrupt_music=True)
            except Exception as e:
                logger.debug(f"Errore TTS augurio Natale: {e}")
            try:
                vc_now = getattr(player, "voice_client", None)
                if not vc_now or not vc_now.is_connected():
                    return
                if vc_now.is_playing() or vc_now.is_paused():
                    try:
                        if hasattr(vc_now, "stop_playing"):
                            vc_now.stop_playing()
                        else:
                            vc_now.stop()
                    except Exception:
                        pass
                    await asyncio.sleep(0.1)
                source = discord.FFmpegPCMAudio(wav_path, options='-vn -af "aecho=0.8:0.75:90|180:0.25|0.12,volume=1.1"')
                transformed = discord.PCMVolumeTransformer(source, volume=min(1.0, getattr(player, "volume", 0.5) + 0.25))
                vc_now.play(transformed)
            except Exception as e:
                logger.debug(f"Errore riproduzione spezzone natalizio: {e}")

        asyncio.create_task(_speak_then_play())

    return {"greeting": greeting, "track_key": key, "title": title, "wav_path": wav_path, "embed": embed}
