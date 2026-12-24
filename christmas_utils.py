"""
christmas_utils.py - Auguri di Vigilia, Natale & Capodanno di Franchino
========================================================================
Gestisce in chat, a voce e tramite `/natale`, `/vigilia`, `/capodanno`:
1. **Vigilia di Natale**: augurio caldo + spezzone di *Tu Scendi Dalle Stelle* / *Astro del Ciel*.
2. **Natale**: augurio caldo + *Jingle Bells* / *We Wish You a Merry Christmas* / *Astro del Ciel*.
3. **Capodanno / Buon Anno**: augurio festoso + **rumore realistico del tappo di spumante e bollicine**
   + **medley esteso (~1 minuto e 10 secondi)** di brani storici di Capodanno
   (*Auld Lang Syne*, *Marcia di Radetzky*, *Inno alla Gioia*).

Tutto generato localmente in WAV (0 ms di rete, zero dipendenza esterna).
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

VIGILIA_GREETINGS: Tuple[str, ...] = (
    "Buona Vigilia di Natale {user}! L'attesa è magia pura: stasera accendiamo il cuore e la musica in console!",
    "Tanti auguri di una splendida Vigilia {user}! Che questa notte speciale porti calore, sorrisi e tanta armonia!",
    "Buona Vigilia {user}! Chiudi gli occhi, respira la magia della notte prima di Natale e lasciati trasportare!",
)

NEWYEAR_GREETINGS: Tuple[str, ...] = (
    "Buon Anno {user}! Stappiamo lo spumante in console! Che il nuovo anno sia un viaggio pieno di luce, musica e magia!",
    "Felice Anno Nuovo {user}! Cin cin da tutta la console di Franchino! Alziamo i calici e voliamo nel nuovo anno!",
    "Auguroni di un anno strepitoso {user}! Che ogni giorno batta forte come la cassa migliore! Buon Capodanno!",
)

VIGILIA_WISH_RE = re.compile(
    r"\b(?:buona\s+vigilia|buon\s+vigilia|vigilia\s+di\s+natale|auguri\s+(?:di\s+)?(?:buona\s+)?vigilia|"
    r"christmas\s+eve)\b",
    re.IGNORECASE,
)

NEWYEAR_WISH_RE = re.compile(
    r"\b(?:buon\s+anno|felice\s+anno\s+nuovo|buon\s+capodanno|capodanno|auguri\s+(?:di\s+)?(?:buon\s+)?anno|"
    r"buon\s+20\d{2}|happy\s+new\s+year|felice\s+20\d{2})\b",
    re.IGNORECASE,
)

CHRISTMAS_WISH_RE = re.compile(
    r"\b(?:buon\s+natale|felice\s+natale|buone\s+feste|"
    r"auguri\s+(?:di\s+)?(?:buon\s+)?natale|tanti\s+auguri\s+(?:di\s+)?natale|"
    r"merry\s+christmas|happy\s+christmas|happy\s+holidays)\b",
    re.IGNORECASE,
)


def detect_holiday_wish(text: str) -> Optional[str]:
    """Riconosce il tipo di augurio: 'vigilia', 'newyear', 'christmas' oppure None."""
    if not text:
        return None
    if VIGILIA_WISH_RE.search(text):
        return "vigilia"
    if NEWYEAR_WISH_RE.search(text):
        return "newyear"
    if CHRISTMAS_WISH_RE.search(text):
        return "christmas"
    return None


def is_christmas_wish(text: str) -> bool:
    """Compatibilità: ritorna True se la frase contiene auguri di Natale o Vigilia."""
    return detect_holiday_wish(text) in ("christmas", "vigilia")


def get_christmas_greeting(user_name: str) -> str:
    """Restituisce un augurio di Natale personalizzato in stile Franchino."""
    return random.choice(CHRISTMAS_GREETINGS).format(user=user_name or "amico")


def get_holiday_greeting(kind: str, user_name: str) -> str:
    name = user_name or "amico"
    if kind == "vigilia":
        return random.choice(VIGILIA_GREETINGS).format(user=name)
    if kind == "newyear":
        return random.choice(NEWYEAR_GREETINGS).format(user=name)
    return random.choice(CHRISTMAS_GREETINGS).format(user=name)


# Frequenze in Hz delle note musicali (ottave 3, 4 e 5)
NOTE_FREQS: Dict[str, float] = {
    "R": 0.0,
    "C4": 261.63, "D4": 293.66, "E4": 329.63, "F4": 349.23, "F#4": 369.99,
    "G4": 392.00, "G#4": 415.30, "A4": 440.00, "Bb4": 466.16, "B4": 493.88,
    "C5": 523.25, "D5": 587.33, "E5": 659.25, "F5": 698.46, "F#5": 739.99, "G5": 783.99, "A5": 880.00,
    "C3": 130.81, "D3": 146.83, "E3": 164.81, "F3": 174.61, "G3": 196.00, "A3": 220.00, "Bb3": 233.08, "B3": 246.94,
}

# Classici natalizi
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

# Classici italiani della Vigilia
VIGILIA_CLASSICS: Dict[str, Dict[str, object]] = {
    "tu_scendi": {
        "title": "🌟 Tu Scendi Dalle Stelle",
        "bpm": 108,
        "sleigh_bells": False,
        "notes": [
            ("G4", 1, "C3"), ("G4", 0.5, "C3"), ("A4", 0.5, "C3"), ("G4", 1, "C3"),
            ("F4", 0.5, "F3"), ("E4", 0.5, "C3"), ("D4", 1, "G3"), ("E4", 0.5, "C3"), ("F4", 0.5, "F3"),
            ("G4", 1, "C3"), ("G4", 0.5, "C3"), ("A4", 0.5, "C3"), ("G4", 1, "C3"),
            ("F4", 0.5, "F3"), ("E4", 0.5, "C3"), ("D4", 2, "G3"),
            ("E4", 1, "C3"), ("F4", 1, "F3"), ("G4", 1, "C3"),
            ("A4", 1, "F3"), ("G4", 1, "C3"), ("F4", 1, "F3"), ("E4", 1, "C3"), ("D4", 1, "G3"), ("C4", 3, "C3"),
        ],
    },
    "silent_night": CHRISTMAS_CLASSICS["silent_night"],
}

# Medley storico di Capodanno: Auld Lang Syne + Marcia di Radetzky + Inno alla Gioia
NEWYEAR_MEDLEY_SECTIONS: List[Tuple[str, float, List[Tuple[str, float, Optional[str]]]]] = [
    (
        "Auld Lang Syne",
        104.0,
        [
            ("C4", 1, "F3"), ("F4", 1.5, "F3"), ("E4", 0.5, "C3"), ("F4", 1, "F3"), ("A4", 1, "F3"),
            ("G4", 1.5, "C3"), ("F4", 0.5, "C3"), ("G4", 1, "C3"), ("A4", 1, "F3"),
            ("F4", 1.5, "F3"), ("F4", 0.5, "F3"), ("A4", 1, "F3"), ("C5", 1, "F3"),
            ("D5", 3, "Bb3"), ("D5", 1, "Bb3"),
            ("C5", 1.5, "F3"), ("A4", 0.5, "F3"), ("A4", 1, "F3"), ("F4", 1, "F3"),
            ("G4", 1.5, "C3"), ("F4", 0.5, "C3"), ("G4", 1, "C3"), ("A4", 0.5, "F3"), ("G4", 0.5, "C3"),
            ("F4", 1.5, "F3"), ("D4", 0.5, "Bb3"), ("D4", 1, "Bb3"), ("C4", 1, "F3"),
            ("F4", 3, "F3"), ("R", 1, None),
        ],
    ),
    (
        "Marcia di Radetzky",
        128.0,
        [
            ("D5", 0.5, "D3"), ("D5", 0.5, "D3"), ("D5", 1, "G3"), ("R", 0.5, None),
            ("B4", 0.5, "G3"), ("A4", 0.5, "D3"), ("G4", 0.5, "G3"), ("A4", 1, "A3"), ("B4", 1, "G3"),
            ("C5", 0.5, "C3"), ("C5", 0.5, "C3"), ("C5", 1, "F3"), ("R", 0.5, None),
            ("A4", 0.5, "F3"), ("G4", 0.5, "C3"), ("F#4", 0.5, "D3"), ("G4", 1, "G3"), ("A4", 1, "D3"),
            ("D5", 0.5, "D3"), ("D5", 0.5, "D3"), ("D5", 1, "G3"), ("E5", 1, "C3"), ("F#5", 1, "D3"),
            ("G5", 2, "G3"), ("D5", 1, "G3"), ("G5", 2, "G3"), ("R", 1, None),
            ("D5", 0.5, "D3"), ("D5", 0.5, "D3"), ("D5", 1, "G3"), ("R", 0.5, None),
            ("B4", 0.5, "G3"), ("A4", 0.5, "D3"), ("G4", 0.5, "G3"), ("A4", 1, "A3"), ("B4", 1, "G3"),
            ("G4", 3, "G3"), ("R", 1, None),
        ],
    ),
    (
        "Inno alla Gioia",
        118.0,
        [
            ("E4", 1, "C3"), ("E4", 1, "C3"), ("F4", 1, "G3"), ("G4", 1, "C3"),
            ("G4", 1, "G3"), ("F4", 1, "G3"), ("E4", 1, "C3"), ("D4", 1, "G3"),
            ("C4", 1, "C3"), ("C4", 1, "C3"), ("D4", 1, "G3"), ("E4", 1, "C3"),
            ("E4", 1.5, "C3"), ("D4", 0.5, "G3"), ("D4", 2, "G3"),
            ("E4", 1, "C3"), ("E4", 1, "C3"), ("F4", 1, "G3"), ("G4", 1, "C3"),
            ("G4", 1, "G3"), ("F4", 1, "G3"), ("E4", 1, "C3"), ("D4", 1, "G3"),
            ("C4", 1, "C3"), ("C4", 1, "C3"), ("D4", 1, "G3"), ("E4", 1, "C3"),
            ("D4", 1.5, "G3"), ("C4", 0.5, "C3"), ("C4", 3, "C3"),
        ],
    ),
]


def _render_notes_into(
    frames: List[int],
    notes: List[Tuple[str, float, Optional[str]]],
    bpm: float,
    sleigh_bells: bool = False,
    festive_brass: bool = False,
) -> None:
    beat_sec = 60.0 / bpm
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
                attack = min(1.0, t / 0.012)
                decay = math.exp(-t * (2.4 if festive_brass else 3.0)) * (1.0 - 0.12 * rel)
                if festive_brass:
                    voice = (
                        0.55 * math.sin(2.0 * math.pi * freq * t)
                        + 0.25 * math.sin(2.0 * math.pi * freq * 2.0 * t)
                        + 0.12 * math.sin(2.0 * math.pi * freq * 3.0 * t)
                        + 0.06 * math.sin(2.0 * math.pi * freq * 4.0 * t)
                    )
                else:
                    voice = (
                        0.65 * math.sin(2.0 * math.pi * freq * t)
                        + 0.22 * math.sin(2.0 * math.pi * freq * 2.0 * t) * math.exp(-t * 5.0)
                        + 0.10 * math.sin(2.0 * math.pi * freq * 3.0 * t) * math.exp(-t * 8.0)
                    )
                sample += 0.56 * voice * attack * decay

            if bass_freq > 0:
                b_attack = min(1.0, t / 0.025)
                b_decay = math.exp(-t * 2.2)
                sample += 0.28 * math.sin(2.0 * math.pi * bass_freq * t) * b_attack * b_decay

            if sleigh_bells:
                cur_beat = beat_cursor + (t / beat_sec)
                frac = cur_beat - math.floor(cur_beat)
                if frac < 0.12:
                    s_t = frac * beat_sec
                    jingle = rng.uniform(-1.0, 1.0) * math.exp(-s_t * 38.0)
                    sample += 0.08 * jingle

            sample = max(-0.95, min(0.95, sample))
            frames.append(int(sample * 32767.0))

        beat_cursor += float(beats)


def _render_champagne_pop_into(frames: List[int]) -> None:
    """Sintetizza il classico STAP di bottiglia di spumante + frizzante effervescente (~2.8s)."""
    rng = random.Random(2027)
    total_samples = int(SAMPLE_RATE * 2.8)
    prev_noise = 0.0

    for i in range(total_samples):
        t = i / SAMPLE_RATE
        sample = 0.0

        # 1. Breve suspense iniziale (0.00s - 0.20s)
        if t < 0.20:
            pass
        # 2. Il colpo del tappo di sughero: impulso risonante a pitch discendente (0.20s - 0.36s)
        elif t < 0.36:
            pt = t - 0.20
            # Pitch scende rapidamente da 980Hz a 140Hz -> effetto "PLOP/POP!"
            freq = 140.0 + 840.0 * math.exp(-pt * 34.0)
            pop_env = math.exp(-pt * 24.0) * min(1.0, pt / 0.002)
            sample += 0.90 * math.sin(2.0 * math.pi * freq * pt) * pop_env
            sample += 0.38 * rng.uniform(-1.0, 1.0) * math.exp(-pt * 50.0)
        # 3. Getto di pressione e frizzantezza delle bollicine (0.30s - 2.80s)
        if t >= 0.30:
            ft = t - 0.30
            noise = rng.uniform(-1.0, 1.0)
            # Filtro passa-alto semplice (sottrae componente lenta -> "sssss frizzante")
            hp = noise - prev_noise
            prev_noise = 0.82 * prev_noise + 0.18 * noise
            fizz_env = min(1.0, ft / 0.04) * math.exp(-ft * 1.15)
            sample += 0.28 * hp * fizz_env
            # Micro scoppiettii di bollicine
            if rng.random() < 0.008 * fizz_env:
                sample += 0.35 * rng.choice((-1.0, 1.0)) * fizz_env

        sample = max(-0.95, min(0.95, sample))
        frames.append(int(sample * 32767.0))


def _write_wav(dest_path: str, frames: List[int]) -> str:
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    with wave.open(dest_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(struct.pack(f"<{len(frames)}h", *frames))
    return dest_path


def _synthesize_classic_wav(track_key: str, dest_path: str) -> str:
    meta = CHRISTMAS_CLASSICS.get(track_key) or VIGILIA_CLASSICS[track_key]
    frames: List[int] = []
    _render_notes_into(
        frames,
        meta["notes"],  # type: ignore[arg-type]
        bpm=float(meta["bpm"]),
        sleigh_bells=bool(meta.get("sleigh_bells", False)),
    )
    return _write_wav(dest_path, frames)


def _synthesize_newyear_wav(dest_path: str) -> str:
    """Genera: tappo di spumante + frizzante + medley storico di Capodanno (~70s)."""
    frames: List[int] = []
    _render_champagne_pop_into(frames)
    for _, bpm, notes in NEWYEAR_MEDLEY_SECTIONS:
        _render_notes_into(frames, notes, bpm=bpm, sleigh_bells=False, festive_brass=True)
    return _write_wav(dest_path, frames)


def get_christmas_clip_path(track_key: Optional[str] = None) -> Tuple[str, str, str]:
    """Restituisce (track_key, title, wav_path) per un classico natalizio."""
    if not track_key or track_key not in CHRISTMAS_CLASSICS:
        track_key = random.choice(list(CHRISTMAS_CLASSICS.keys()))
    title = str(CHRISTMAS_CLASSICS[track_key]["title"])
    dest_path = os.path.join(XMAS_DIR, f"xmas_{track_key}.wav")
    if not os.path.isfile(dest_path) or os.path.getsize(dest_path) < 1000:
        _synthesize_classic_wav(track_key, dest_path)
    return track_key, title, dest_path


def get_vigilia_clip_path(track_key: Optional[str] = None) -> Tuple[str, str, str]:
    """Restituisce (track_key, title, wav_path) per un classico della Vigilia."""
    if not track_key or track_key not in VIGILIA_CLASSICS:
        track_key = random.choice(list(VIGILIA_CLASSICS.keys()))
    title = str(VIGILIA_CLASSICS[track_key]["title"])
    dest_path = os.path.join(XMAS_DIR, f"vigilia_{track_key}.wav")
    if not os.path.isfile(dest_path) or os.path.getsize(dest_path) < 1000:
        _synthesize_classic_wav(track_key, dest_path)
    return track_key, title, dest_path


def get_newyear_clip_path() -> Tuple[str, str, str]:
    """Restituisce ('capodanno_medley', title, wav_path) con spumante + medley storico."""
    title = "🍾🥂 Spumante + Medley Capodanno (Auld Lang Syne • Marcia di Radetzky • Inno alla Gioia)"
    dest_path = os.path.join(XMAS_DIR, "newyear_spumante_medley.wav")
    if not os.path.isfile(dest_path) or os.path.getsize(dest_path) < 1000:
        _synthesize_newyear_wav(dest_path)
    return "capodanno_medley", title, dest_path


async def play_holiday_response(
    player,
    user_name: str,
    kind: str = "christmas",
    notify_coro=None,
    track_key: Optional[str] = None,
) -> Dict[str, object]:
    """Esegue risposta festiva per 'christmas', 'vigilia' o 'newyear'."""
    greeting = get_holiday_greeting(kind, user_name)

    if kind == "vigilia":
        key, title, wav_path = await asyncio.to_thread(get_vigilia_clip_path, track_key)
        embed_title = f"🌟🕯️ Buona Vigilia di Natale da Franchino! • {title}"
        color = 0xD4AF37
        footer = "Franchino Bot • Magia della Vigilia in Console ✨"
    elif kind == "newyear":
        key, title, wav_path = await asyncio.to_thread(get_newyear_clip_path)
        embed_title = "🍾🎆 Buon Anno da Franchino! • Cin Cin in Console!"
        color = 0xF1C40F
        footer = "Franchino Bot • Spumante & Classici Storici di Capodanno 🥂"
    else:
        key, title, wav_path = await asyncio.to_thread(get_christmas_clip_path, track_key)
        embed_title = f"🎅🎄 Buon Natale da Franchino! • {title}"
        color = 0xC0392B
        footer = "Franchino Bot • Magia di Natale in Console ✨"

    embed = discord.Embed(
        title=embed_title,
        description=f"🎙️ *\"{greeting}\"*\n\n🎶 *In onda ora: **{title}***",
        color=color,
    )
    embed.set_footer(text=footer)

    if notify_coro is not None:
        try:
            await notify_coro(embed=embed)
        except Exception as e:
            logger.debug(f"Errore invio embed festivo ({kind}): {e}")

    vc = getattr(player, "voice_client", None) if player else None
    if vc and vc.is_connected():
        async def _speak_then_play():
            try:
                await player.speak_tts(greeting, wait=True, interrupt_music=True)
            except Exception as e:
                logger.debug(f"Errore TTS augurio ({kind}): {e}")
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
                source = discord.FFmpegPCMAudio(wav_path, options='-vn -af "aecho=0.8:0.75:90|180:0.22|0.10,volume=1.1"')
                transformed = discord.PCMVolumeTransformer(source, volume=min(1.0, getattr(player, "volume", 0.5) + 0.25))
                vc_now.play(transformed)
            except Exception as e:
                logger.debug(f"Errore riproduzione audio festivo ({kind}): {e}")

        asyncio.create_task(_speak_then_play())

    return {"kind": kind, "greeting": greeting, "track_key": key, "title": title, "wav_path": wav_path, "embed": embed}


async def play_christmas_response(
    player,
    user_name: str,
    notify_coro=None,
    track_key: Optional[str] = None,
) -> Dict[str, object]:
    """Compatibilità con chiamate esistenti."""
    return await play_holiday_response(
        player=player,
        user_name=user_name,
        kind="christmas",
        notify_coro=notify_coro,
        track_key=track_key,
    )
