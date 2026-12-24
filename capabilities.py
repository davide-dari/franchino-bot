"""
capabilities.py - Registro Dinamico delle Funzionalità di Franchino
====================================================================
Risponde a "Franchino che cosa sai fare?" (voce, chat e `/cosasaifare`)
combinando:
1. Categorie curate delle capacità principali (voce, musica, sport, UO, AI).
2. **Auto-discovery** di tutti i comandi reali registrati su `bot.commands`:
   ogni nuovo comando aggiunto in futuro compare AUTOMATICAMENTE nella sezione
   "✨ Altri / Nuovi Comandi" senza dover aggiornare a mano questo file!
"""

import re
from typing import Any, Dict, List, Optional, Set, Tuple

import discord

CAPABILITIES_QUERY_RE = re.compile(
    r"\b(?:che\s+cosa\s+sai\s+fare|cosa\s+sai\s+fare|che\s+sai\s+fare|cosa\s+puoi\s+fare|"
    r"che\s+cosa\s+puoi\s+fare|elenca\s+le\s+tue\s+funzionalit[àa]|le\s+tue\s+funzionalit[àa]|"
    r"quali\s+funzionalit[àa]\s+hai|che\s+comandi\s+hai|quali\s+comandi\s+hai|lista\s+comandi|"
    r"fammi\s+vedere\s+cosa\s+sai\s+fare|dimmi\s+cosa\s+sai\s+fare|cosa\s+fai\s+franchino)\b",
    re.IGNORECASE,
)


def is_capabilities_question(text: str) -> bool:
    return bool(text and CAPABILITIES_QUERY_RE.search(text))


# Sezioni curate (con comandi associati, così l'auto-discovery non li duplica)
CURATED_SECTIONS: Tuple[Tuple[str, str, Set[str]], ...] = (
    (
        "🎵 Musica, DJ & Radio",
        (
            "• YouTube (via WARP anti-bot), SoundCloud, link Spotify e **Radio Italiane live**\n"
            "• **DJ Personale (`/perme`)**: *\"metti una canzone che mi piace\"*, *\"un genere che ascolto di frequente\"*, *\"una playlist per me\"*\n"
            "• **Classifiche (`/top`)** & **Franchino Wrapped (`/wrapped`, `/wrapped_server`)** dal 1° gennaio\n"
            "• 12 effetti DJ in tempo reale, coda, pausa, skip, loop, preferiti"
        ),
        {
            "play", "p", "skip", "pause", "resume", "stop", "queue", "volume", "loop",
            "shuffle", "nowplaying", "effetto", "radio", "perme", "top", "wrapped",
            "wrapped_server", "preferiti", "salva",
        },
    ),
    (
        "🎙️ Voce, Intro & Assistente AI",
        (
            "• Comandi vocali sempre pronti dicendo **\"Franchino ...\"** e **chat intelligente**\n"
            "• **Intro personalizzate (`/intro`)**: frase TTS o file audio (`.mp3`/`.wav`/`.ogg`/`.m4a`)\n"
            "• Ora (`/ora`), meteo, calcoli, timer/sveglie, barzellette, favole live (`Gemma 2 2B`)\n"
            "• Soundboard ed effetti sonori + auguri **Vigilia (`/vigilia`)**, **Natale (`/natale`)** e **Capodanno (`/capodanno`)** con spumante!\n"
            "• **`/web`** / **`/app`** — Pulsante per aprire l'**App Web smartphone (Spotify Style)** di Franchino"
        ),
        {
            "intro", "ora", "meteo", "timer", "favola_live", "natale", "vigilia", "capodanno", "cisei",
            "riavvia", "hub_stats", "hub_recent", "novita", "cosasaifare", "app", "web", "help",
        },
    ),
    (
        "🕵️ Presenza Utenti & Community",
        (
            "• **`/dove <utente>`**: *\"dov'è andato Marco?\"* / *\"da quanto è mutato Luca?\"*\n"
            "• **`/quiz`** & **`/quiz_classifica`**: quiz interattivo Musica, Calcio e UO Outlands\n"
            "• Memoria dei comportamenti e messaggi vocali privati (DM)"
        ),
        {"dove", "quiz", "quiz_classifica"},
    ),
    (
        "⚽ Sport Live & Avvisi Gol",
        (
            "• Palinsesto e risultati per Serie A, Champions, Premier, NBA, Eurolega, Tennis, F1, MotoGP\n"
            "• **`/segui` / `/unsegui` / `/seguite`**: avvisi automatici calcio d'inizio, gol e risultato finale"
        ),
        {"partita", "partite", "segui", "unsegui", "seguite"},
    ),
    (
        "⚔️ UO Outlands & Gilda",
        (
            "• Wiki locale sub-ms (build, dungeon, boss, aspect, Razor scripts) + monitor patch & news\n"
            "• Calcolatori **`/aspect`**, **`/dps`**, **`/echo`**\n"
            "• Alert **`/gilda_timer`**, **`/gilda_society_reset`**, **`/gilda_timers`**, **`/gilda_timer_cancella`**"
        ),
        {
            "outlands", "aspect", "dps", "echo",
            "gilda_timer", "gilda_society_reset", "gilda_timers", "gilda_timer_cancella",
        },
    ),
)

_IGNORED_AUTO_CMDS = {"sync", "kick", "ban", "timeout", "muta", "smuta", "sposta", "spostatutti", "scollega", "ruolo", "soprannome", "pulisci"}


def discover_extra_commands(bot: Any) -> List[str]:
    """Scopre automaticamente eventuali comandi registrati su `bot` non ancora elencati."""
    if bot is None:
        return []
    known: Set[str] = set(_IGNORED_AUTO_CMDS)
    for _, _, cmd_set in CURATED_SECTIONS:
        known.update(cmd_set)

    extras: List[str] = []
    cmds = getattr(bot, "commands", None) or []
    for cmd in sorted(cmds, key=lambda c: getattr(c, "name", "")):
        name = (getattr(cmd, "name", "") or "").strip()
        if not name or name in known:
            continue
        desc = (getattr(cmd, "description", "") or getattr(cmd, "short_doc", "") or "").strip()
        if desc:
            extras.append(f"`/{name}` — {desc[:60]}")
        else:
            extras.append(f"`/{name}`")
    return extras


def build_capabilities_embed_and_voice(bot: Any = None) -> Tuple[discord.Embed, str]:
    """Costruisce embed aggiornato dinamicamente + riassunto vocale."""
    total_cmds = len(list(getattr(bot, "commands", None) or [])) if bot else 0
    subtitle = (
        f"Al momento ho **{total_cmds} comandi** attivi! Quasi tutto funziona **sia con `/` sia a voce** (*\"Franchino ...\"*)."
        if total_cmds > 0
        else "Quasi tutto funziona **sia con `/` sia a voce** (*\"Franchino ...\"*)."
    )
    embed = discord.Embed(
        title="🎙️🧠 Che cosa so fare? • Guida Dinamica di Franchino",
        description=subtitle,
        color=0x3498DB,
    )

    for section_title, section_body, _ in CURATED_SECTIONS:
        embed.add_field(name=section_title, value=section_body, inline=False)

    extras = discover_extra_commands(bot)
    if extras:
        embed.add_field(
            name=f"✨ Altri / Nuovi Comandi ({len(extras)})",
            value="\n".join(f"• {item}" for item in extras[:12])[:1024],
            inline=False,
        )

    embed.set_footer(text="Lista auto-aggiornata: ogni nuovo comando aggiunto compare qui automaticamente! • /cosasaifare")

    voice = (
        "Ecco tutto quello che so fare ragazzi! "
        "Metto musica da YouTube, SoundCloud e radio italiane, imparo i vostri gusti per consigliarvi canzoni, generi e playlist, "
        "preparo il Franchino Wrapped dell'anno, seguo i gol delle partite, ricordo dov'è andato chi è mutato, "
        "faccio quiz, racconto favole, calcolo aspect e dps per UO Outlands e gestisco i timer di gilda! "
        "Vi ho messo l'elenco completo e sempre aggiornato in chat!"
    )
    return embed, voice
