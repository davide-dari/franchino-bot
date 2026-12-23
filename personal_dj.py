"""
personal_dj.py - DJ Personale Basato sullo Storico Ascolti dell'Utente
======================================================================
Analizza le canzoni realmente fatte partire da un utente in `song_history`
per consigliare e far partire automaticamente:
- Una canzone che gli piace (`mode="song"`)
- Un genere che ascolta di frequente (`mode="genre"`)
- Una playlist su misura per lui (`mode="playlist"`)
"""

import asyncio
from collections import Counter
import logging
import random
import re
from typing import Any, Dict, List, Optional, Tuple

import discord

logger = logging.getLogger("Franchino.PersonalDJ")

# Mappa euristiche keyword -> genere musicale (estesa su titoli italiani & internazionali)
GENRE_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("techno", ("techno", "hardtechno", "acid", "rave", "metempsicosi", "jaiss", "insomnia", "franchino", "ricky le roy", "mario piu", "mario più", "zicky", "luca pechino", "joy kitikonti", "bostik", "daniele mondello", "hardstyle")),
    ("progressive", ("progressive", "prog house", "prog trance", "melodic techno", "afterlife")),
    ("house", ("house", "deep house", "tech house", "afro house", "slap house", "gigi d'agostino", "lento violento", "gabry ponte", "molella", "fargetta", "prezioso")),
    ("trance", ("trance", "psytrance", "goa", "uplifting", "armin", "tiesto", "robert miles", "dream trance")),
    ("rap", ("rap", "hip hop", "hip-hop", "freestyle", "fabri fibra", "caparezza", "marracash", "gue", "guè", "salmo", "gemitaiz", "madman", "noyz", "club dogo", "lazza", "eminem", "kendrick", "drake")),
    ("trap", ("trap", "drill", "sfera ebbasta", "shiva", "geolier", "rondo", "tedua", "tony effe", "ghali", "baby gang")),
    ("rock", ("rock", "punk", "grunge", "vasco", "ligabue", "maneskin", "måneskin", "queen", "ac/dc", "metallica", "nirvana", "linkin park", "red hot", "foo fighters", "oasis", "pink floyd")),
    ("metal", ("metal", "heavy metal", "death metal", "iron maiden", "slipknot", "rammstein", "system of a down", "pantera")),
    ("italiana", ("sanremo", "musica italiana", "max pezzali", "883", "battisti", "de andre", "de andré", "dalla", "pino daniele", "jovanotti", "tiziano ferro", "mengoni", "elodie", "annalisa", "ultimo", "calcutta", "pinguini tattici")),
    ("reggaeton", ("reggaeton", "bad bunny", "daddy yankee", "ozuna", "j balvin", "latino", "bachata", "salsa")),
    ("dance", ("dance", "eurodance", "edm", "festival", "tomorrowland", "disco", "90s dance", "anni 90", "anni 2000")),
    ("pop", ("pop", "dua lipa", "the weeknd", "taylor swift", "ed sheeran", "billie eilish", "coldplay", "bruno mars")),
    ("lofi", ("lofi", "lo-fi", "chill", "ambient", "relax", "study")),
    ("jazz", ("jazz", "blues", "soul", "funk", "swing")),
    ("dnb", ("drum and bass", "dnb", "jungle", "liquid dnb")),
)

_CLEAN_TITLE_NOISE_RE = re.compile(
    r"\s*[\(\[\{][^)\]\}]*(?:official|video|audio|lyrics?|testo|hd|4k|hq|mv|visualizer|remaster|prod\.?|feat\.?|ft\.?|explicit|clean|version|edit|radio)[^)\]\}]*[\)\]\}]",
    re.IGNORECASE,
)


def detect_personal_dj_mode(text: str) -> Optional[str]:
    """Riconosce richieste vocali/chat di raccomandazione musicale personalizzata."""
    t = (text or "").lower().strip().replace("’", "'")
    if not t:
        return None

    # Playlist personalizzata
    if re.search(
        r"\b(?:playlist|mix|compilation|scaletta)\b.*\b(?:mi\s+potrebbe\s+piacere|che\s+mi\s+piace|per\s+me|mia|miei\s+gusti|mio\s+gusto|ascolto\s+di\s+frequente|ascolto\s+spesso|consigliat[ae]|simile)\b"
        r"|\b(?:fammi|crea|prepara|metti)\s+(?:una\s+)?(?:playlist|compilation)\s+(?:per\s+me|su\s+misura|personalizzata|mia)\b",
        t,
    ):
        return "playlist"

    # Genere frequente / preferito
    if re.search(
        r"\b(?:un\s+)?genere\s+(?:che\s+ascolto|che\s+mi\s+piace|che\s+preferisco|mio|preferito)\b"
        r"|\b(?:il\s+mio\s+genere|musica\s+del\s+mio\s+genere|qualcosa\s+del\s+mio\s+genere|genere\s+che\s+metto\s+spesso|genere\s+pi[ùu]\s+ascoltato)\b",
        t,
    ):
        return "genre"

    # Canzone che mi piace / scelta personalizzata
    if re.search(
        r"\b(?:una\s+canzone|un\s+brano|una\s+traccia|un\s+pezzo|qualcosa|musica)\s+(?:che\s+mi\s+piace|che\s+mi\s+potrebbe\s+piacere|che\s+ascolto\s+(?:spesso|di\s+frequente|di\s+pi[ùu])|per\s+me|in\s+base\s+ai\s+miei\s+gusti|sui\s+miei\s+gusti)\b"
        r"|\b(?:consigliami\s+una\s+canzone|metti\s+qualcosa\s+per\s+me|scegli\s+tu\s+per\s+me|sorprendimi\s+con\s+la\s+musica|metti\s+la\s+mia\s+musica|fammi\s+sentire\s+qualcosa\s+che\s+mi\s+piace)\b",
        t,
    ):
        return "song"

    return None


def extract_artist_and_genre(title: str) -> Tuple[Optional[str], Optional[str]]:
    """Estrae artista (euristica 'Artista - Titolo') e genere probabile dal titolo."""
    raw = (title or "").strip()
    if not raw:
        return None, None

    cleaned = _CLEAN_TITLE_NOISE_RE.sub("", raw).strip()
    low = cleaned.lower()

    # Rilevamento genere
    detected_genre: Optional[str] = None
    for genre, keywords in GENRE_KEYWORDS:
        if any(kw in low for kw in keywords):
            detected_genre = genre
            break

    # Estrazione artista (formato classico "Artista - Brano")
    artist: Optional[str] = None
    for sep in (" - ", " – ", " — ", " | "):
        if sep in cleaned:
            candidate = cleaned.split(sep, 1)[0].strip(" \"'[]()")
            # Rimuovi eventuale "feat."
            candidate = re.split(r"\s+(?:feat\.?|ft\.?|x)\s+", candidate, maxsplit=1, flags=re.IGNORECASE)[0].strip()
            if 2 <= len(candidate) <= 45 and not candidate.isdigit():
                artist = candidate
            break

    return artist, detected_genre


def build_taste_profile(history_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Costruisce il profilo gusti di un utente a partire dalle sue riproduzioni passate."""
    artist_counts: Counter = Counter()
    genre_counts: Counter = Counter()
    title_counts: Counter = Counter()
    recent_urls = set()

    for row in history_rows:
        title = (row.get("title") or "").strip()
        if not title:
            continue
        title_counts[title] += 1
        if row.get("webpage_url"):
            recent_urls.add(row["webpage_url"])
        artist, genre = extract_artist_and_genre(title)
        if artist:
            artist_counts[artist] += 1
        if genre:
            genre_counts[genre] += 1

    return {
        "total_plays": len(history_rows),
        "top_artists": [a for a, _ in artist_counts.most_common(5)],
        "top_genres": [g for g, _ in genre_counts.most_common(3)],
        "top_titles": [t for t, _ in title_counts.most_common(5)],
        "recent_urls": recent_urls,
    }


def build_recommendation_query(
    profile: Dict[str, Any],
    mode: str = "song",
    is_server_fallback: bool = False,
) -> Tuple[str, str]:
    """Genera `(query_di_ricerca, spiegazione_italiana)` in base al profilo gusti e modalità."""
    artists = profile.get("top_artists") or []
    genres = profile.get("top_genres") or []
    titles = profile.get("top_titles") or []
    src_note = "gusti del server" if is_server_fallback else "tuoi ascolti"

    # Se non c'è nessuno storico, usa la firma sonora di Franchino
    if not artists and not genres and not titles:
        if mode == "playlist":
            return "progressive techno classics mix playlist", "Non ho ancora ascolti salvati, quindi parto con una playlist **Progressive Techno** in pieno stile Franchino!"
        if mode == "genre":
            return "italian progressive techno house mix", "Non ho ancora dati sui tuoi generi preferiti: accendo la console con la **Progressive Techno**!"
        return "franchino robert miles children progressive", "Non ho ancora ascolti salvati per te, ma ti porto subito nelle stelle con una traccia **Progressive** da favola!"

    if mode == "playlist":
        if artists and genres:
            artist = random.choice(artists[:3])
            genre = genres[0]
            return f"{artist} {genre} mix playlist", f"Ho preparato una playlist su misura dai {src_note}: **{artist}** / **{genre}**!"
        if genres:
            genre = random.choice(genres[:2])
            return f"best {genre} playlist mix", f"Ho scelto una playlist **{genre.title()}** basata sui {src_note}!"
        artist = random.choice(artists[:3]) if artists else titles[0]
        return f"{artist} mix playlist", f"Ecco una playlist ispirata a **{artist}** dai {src_note}!"

    if mode == "genre":
        if genres:
            genre = random.choice(genres[:2])
            return f"best {genre} mix song", f"Dal profilo dei {src_note}, il genere che spingi di più è **{genre.title()}**! Accendiamolo!"
        # Fallback su artista/titolo
        seed = random.choice((artists or titles)[:3])
        return f"{seed} style music", f"Dai {src_note} pesco sonorità nello stile di **{seed}**!"

    # mode == "song"
    if artists:
        artist = random.choice(artists[:3])
        return f"{artist} official audio", f"Basandomi sui {src_note}, ti metto un pezzo di **{artist}**!"
    if genres:
        genre = genres[0]
        return f"top {genre} track", f"Dai {src_note}, ecco una traccia **{genre.title()}** che fa per te!"
    seed = random.choice(titles[:3])
    return seed, f"Dai {src_note}, rilancio un tuo classico: **{seed}**!"


async def play_personalized_music(
    player: Any,
    guild_id: int,
    user_id: int,
    user_name: str,
    mode: str = "song",
    requester: Any = None,
    notify_coro=None,
) -> Dict[str, Any]:
    """Interroga lo storico su Central Hub, sceglie e avvia il brano/genere/playlist consigliato."""
    from central_hub import hub

    gid_str = str(guild_id)
    uid_str = str(user_id)
    history = await hub.get_user_song_history(gid_str, user_id=uid_str, limit=150)
    is_server_fallback = False

    if not history:
        history = await hub.get_user_song_history(gid_str, user_id=None, limit=150)
        is_server_fallback = bool(history)

    profile = build_taste_profile(history)
    query, explanation = build_recommendation_query(profile, mode=mode, is_server_fallback=is_server_fallback)

    embed_color = 0x1DB954
    mode_labels = {
        "song": "🎵 Canzone Consigliata per Te",
        "genre": "🎚️ Il Tuo Genere Frequente",
        "playlist": "📻 Playlist su Misura",
    }

    songs = []
    error_msg = ""
    try:
        songs = await player.source_manager.resolve_url_or_query(query, requester=requester)
    except Exception as e:
        error_msg = str(e)
        logger.warning(f"Errore risoluzione raccomandazione '{query}': {e}")

    if not songs:
        if notify_coro is not None:
            await notify_coro(f"⚠️ Non sono riuscito a trovare subito un brano per *{query}*. {error_msg[:180]}")
        return {"ok": False, "query": query, "explanation": explanation, "songs": []}

    # Se possibile evita la traccia esatta già suonata di recente (quando ci sono più opzioni)
    chosen_songs = songs[:5] if mode == "playlist" else songs[:1]
    if player.voice_client and player.voice_client.is_connected():
        await player.add_songs(chosen_songs, text_channel=getattr(player, "text_channel", None))
        started_msg = f"▶️ In riproduzione: **{chosen_songs[0].title}**"
    else:
        started_msg = f"ℹ️ Entra in un canale vocale per ascoltare **{chosen_songs[0].title}**!"

    embed = discord.Embed(
        title=f"{mode_labels.get(mode, '🎧 Scelta di Franchino')} • {user_name}",
        description=f"{explanation}\n\n{started_msg}\n🔎 *Ricerca usata:* `{query}`",
        color=embed_color,
    )
    if profile.get("top_genres"):
        embed.add_field(name="🏷️ Generi più ascoltati", value=", ".join(g.title() for g in profile["top_genres"]), inline=True)
    if profile.get("top_artists"):
        embed.add_field(name="🎤 Artisti top", value=", ".join(profile["top_artists"][:3]), inline=True)
    embed.set_footer(text=f"Basato su {profile['total_plays']} riproduzioni salvate in Central Hub")

    if notify_coro is not None:
        await notify_coro(embed=embed)

    voice = f"{explanation.replace('*', '')} Parte {chosen_songs[0].title[:50]}!"
    if player.voice_client and player.voice_client.is_connected():
        asyncio.create_task(player.speak_tts(voice, wait=False, interrupt_music=True))

    return {"ok": True, "query": query, "explanation": explanation, "songs": chosen_songs, "profile": profile, "embed": embed}
