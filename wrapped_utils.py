"""
wrapped_utils.py - Franchino Wrapped Annuale (stile Spotify Wrapped)
====================================================================
Costruisce report annuali (dal 1° gennaio al 31 dicembre) per:
- Ogni singolo utente (`/wrapped`)
- Tutto il server (`/wrapped_server`)
con embed ricchi, minuti/ore di ascolto, mese più caldo, fascia oraria,
sorgente preferita e "Personalità da Console" in stile Franchino!
"""

from datetime import datetime
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

import discord

ROME_TZ = ZoneInfo("Europe/Rome")

MONTH_NAMES_IT = [
    "", "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno",
    "Luglio", "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre",
]

SOURCE_LABELS = {
    "youtube": "YouTube",
    "soundcloud": "SoundCloud",
    "spotify": "Spotify",
    "radio": "Radio Live",
}


def resolve_wrapped_year(year: Optional[int] = None, now: Optional[datetime] = None) -> int:
    """Restituisce l'anno richiesto, oppure l'anno corrente (fuso Europe/Rome)."""
    if year is not None and 2020 <= int(year) <= 2100:
        return int(year)
    ref = now or datetime.now(ROME_TZ)
    return ref.year


def format_listen_time(total_seconds: int) -> str:
    """Formatta il tempo totale di ascolto in ore e minuti."""
    secs = max(0, int(total_seconds or 0))
    if secs < 60:
        return f"{secs} sec"
    mins = secs // 60
    if mins < 60:
        return f"{mins} min"
    hours, rem_mins = divmod(mins, 60)
    if rem_mins == 0:
        return f"{hours} ore" if hours != 1 else "1 ora"
    h_label = "ore" if hours != 1 else "ora"
    return f"{hours} {h_label} e {rem_mins} min"


def get_console_persona(stats: Dict[str, Any]) -> Tuple[str, str]:
    """Assegna una personalità musicale da vocalist in base alle statistiche annuali."""
    plays = int(stats.get("total_plays") or 0)
    top_hour = (stats.get("top_hour") or {}).get("hour")

    if top_hour is not None and (top_hour >= 22 or top_hour <= 4):
        return "🌙 Signor* della Notte", "La tua console prende vita quando il mondo va a dormire. Magia pura!"
    if plays >= 200:
        return "🚀 Leggenda della Consolle", "Cassa dritta tutto l'anno! Senza di te il server sarebbe silenzioso."
    if plays >= 75:
        return "🎧 Resident DJ", "Colonna portante del tempio della musica. Sempre un pezzo giusto in coda!"
    if plays >= 20:
        return "✨ Viaggiatore Sonoro", "Scelte mirate e vibrazioni giuste per accendere la serata."
    return "🎶 Esploratore della Notte", "Hai iniziato il tuo viaggio musicale con Franchino!"


def build_wrapped_embed_and_voice(
    stats: Dict[str, Any],
    scope_name: str,
    is_server: bool = False,
) -> Tuple[discord.Embed, str]:
    """Costruisce `(embed, voice_summary)` per il Wrapped personale o del server."""
    year = int(stats.get("year") or datetime.now(ROME_TZ).year)
    total_plays = int(stats.get("total_plays") or 0)
    total_seconds = int(stats.get("total_seconds") or 0)
    unique_tracks = int(stats.get("unique_tracks") or 0)
    unique_users = int(stats.get("unique_users") or 0)

    if total_plays == 0:
        next_jan = f"1° gennaio {year + 1}" if year < datetime.now(ROME_TZ).year + 1 else f"1° gennaio {year}"
        title = (
            f"🎁 Franchino Wrapped {year} • Server {scope_name}"
            if is_server
            else f"🎁 Franchino Wrapped {year} • {scope_name}"
        )
        embed = discord.Embed(
            title=title,
            description=(
                f"Non ci sono ancora brani registrati per il **{year}** (periodo **1° gen – 31 dic {year}**).\n\n"
                f"📅 Il tracciamento annuale registra automaticamente ogni canzone riprodotta a partire dal **{next_jan}**! "
                "Metti musica con `/play` per riempire la tua classifica."
            ),
            color=0x1DB954,
        )
        embed.set_footer(text=f"Franchino Wrapped {year} • Periodo: 01/01/{year} – 31/12/{year}")
        voice = f"Non ci sono ancora ascolti registrati per il Wrapped {year} di {scope_name}! Mettiamo un po' di musica per iniziare!"
        return embed, voice

    persona_title, persona_desc = get_console_persona(stats)
    time_str = format_listen_time(total_seconds)

    if is_server:
        embed = discord.Embed(
            title=f"🎁 Franchino Wrapped {year} • Server {scope_name}",
            description=f"**{persona_title}**\n*{persona_desc}*",
            color=0x1DB954,
        )
        embed.add_field(name="▶️ Ascolti Totali", value=f"**{total_plays}**", inline=True)
        embed.add_field(name="⏱️ Tempo in Console", value=f"**{time_str}**", inline=True)
        embed.add_field(name="👥 DJ Attivi", value=f"**{unique_users}** ({unique_tracks} brani unici)", inline=True)
    else:
        embed = discord.Embed(
            title=f"🎁 Franchino Wrapped {year} • {scope_name}",
            description=f"**{persona_title}**\n*{persona_desc}*",
            color=0x9B59B6,
        )
        embed.add_field(name="▶️ I tuoi Ascolti", value=f"**{total_plays}**", inline=True)
        embed.add_field(name="⏱️ Tempo Totale", value=f"**{time_str}**", inline=True)
        embed.add_field(name="🎵 Brani Unici", value=f"**{unique_tracks}**", inline=True)

    # Top brani
    top_songs = stats.get("top_songs") or []
    if top_songs:
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for idx, s in enumerate(top_songs, 1):
            prefix = medals[idx - 1] if idx <= 3 else f"`{idx}.`"
            dur_part = f" • {format_listen_time(s['seconds'])}" if s.get("seconds", 0) > 0 else ""
            lines.append(f"{prefix} **{s['title'][:55]}** — `{s['plays']}x`{dur_part}")
        embed.add_field(
            name=f"🔥 Top {len(top_songs)} Brani del {year}",
            value="\n".join(lines)[:1024],
            inline=False,
        )

    # Top DJ (solo server)
    if is_server and stats.get("top_djs"):
        dj_lines = [
            f"`{i}.` **{d['user_name']}** — `{d['plays']} brani`"
            + (f" ({format_listen_time(d['seconds'])})" if d.get("seconds", 0) > 0 else "")
            for i, d in enumerate(stats["top_djs"], 1)
        ]
        embed.add_field(
            name=f"🎧 Top {len(dj_lines)} DJ del {year}",
            value="\n".join(dj_lines)[:1024],
            inline=False,
        )

    # Insight extra: mese più caldo, ora preferita, sorgente preferita
    highlights = []
    if stats.get("top_month"):
        m_idx = int(stats["top_month"]["month"])
        m_name = MONTH_NAMES_IT[m_idx] if 1 <= m_idx <= 12 else str(m_idx)
        highlights.append(f"📅 **Mese più caldo:** {m_name} (`{stats['top_month']['plays']}x`)")
    if stats.get("top_hour"):
        h = int(stats["top_hour"]["hour"])
        highlights.append(f"🕒 **Ora di punta:** `{h:02d}:00` (`{stats['top_hour']['plays']}x`)")
    if stats.get("top_source"):
        st = stats["top_source"]["source_type"]
        highlights.append(f"📡 **Sorgente top:** {SOURCE_LABELS.get(st, st.title())}")

    if highlights:
        embed.add_field(name="✨ Momenti della Stagione", value="\n".join(highlights), inline=False)

    embed.set_footer(text=f"Franchino Wrapped {year} • Periodo tracciato: 01/01/{year} – 31/12/{year}")

    top_song_title = top_songs[0]["title"][:50] if top_songs else ""
    if is_server:
        voice = (
            f"Ecco il Franchino Wrapped {year} del server! "
            f"{total_plays} ascolti totali e {time_str} di musica! "
            f"In cima a tutte c'è {top_song_title}! Vi ho messo tutto il report in chat! Magia!"
        )
    else:
        voice = (
            f"Ecco il tuo Franchino Wrapped {year}, {scope_name}! "
            f"Hai messo {total_plays} brani per {time_str} di musica! "
            f"La tua canzone numero uno è {top_song_title}! Tutto in chat!"
        )
    return embed, voice
