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
import difflib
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


def _clean_music_title_for_match(title: str) -> str:
    s = _CLEAN_TITLE_NOISE_RE.sub("", str(title or "")).lower()
    s = re.sub(r"[^a-z0-9àèéìòùáéíóú\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


async def match_song_from_history(
    guild_id: Any,
    user_id: Any,
    queries: List[str],
    min_score: float = 0.72,
) -> Optional[str]:
    """
    Confronta TUTTE le ipotesi N-best dello Speech-to-Text con lo storico reale
    dell'utente e del server su Central Hub. Se una canzone già ascoltata corrisponde
    chiaramente (es. STT sente 'sburro around' -> 'Tiger Fregna - Sburoaround'),
    restituisce il titolo esatto per azzeccare sempre il brano al primo colpo!
    """
    clean_queries = []
    for q in (queries or []):
        nq = re.sub(r"[^a-z0-9àèéìòùáéíóú\s]", " ", str(q or "").lower())
        nq = re.sub(r"\s+", " ", nq).strip()
        if len(nq) >= 3 and nq not in clean_queries:
            clean_queries.append(nq)
    if not clean_queries:
        return None

    try:
        from central_hub import hub
        gid = str(guild_id or "")
        uid = str(user_id or "")
        # Recupera storico personale + storico gilda in parallelo
        user_hist_task = hub.get_user_song_history(gid, user_id=uid, limit=60) if uid and uid != "0" else None
        guild_hist_task = hub.get_user_song_history(gid, user_id=None, limit=120)
        if user_hist_task:
            user_hist, guild_hist = await asyncio.gather(user_hist_task, guild_hist_task, return_exceptions=True)
        else:
            user_hist = []
            guild_hist = await guild_hist_task
        if isinstance(user_hist, Exception):
            user_hist = []
        if isinstance(guild_hist, Exception):
            guild_hist = []
    except Exception:
        return None

    # Aggrega conteggi per titolo pulito (boost leggero per i brani ascoltati spesso dall'utente)
    title_scores_base: Dict[str, Tuple[str, float]] = {}
    for row in (guild_hist or []):
        t = (row.get("title") or "").strip()
        if not t:
            continue
        key = _clean_music_title_for_match(t)
        if key:
            prev_t, prev_b = title_scores_base.get(key, (t, 0.0))
            title_scores_base[key] = (prev_t, min(0.04, prev_b + 0.008))
    for row in (user_hist or []):
        t = (row.get("title") or "").strip()
        if not t:
            continue
        key = _clean_music_title_for_match(t)
        if key:
            prev_t, prev_b = title_scores_base.get(key, (t, 0.0))
            title_scores_base[key] = (prev_t, min(0.08, prev_b + 0.025))

    if not title_scores_base:
        return None

    best_title: Optional[str] = None
    best_score = 0.0
    for q in clean_queries:
        q_nospace = q.replace(" ", "")
        q_words = {w for w in q.split() if len(w) >= 3}
        for key, (orig_title, pop_bonus) in title_scores_base.items():
            key_nospace = key.replace(" ", "")
            # 1. Match esatto / compatto (senza spazi: es. "sburo around" == "sburoaround")
            if q == key or q_nospace == key_nospace:
                sc = 1.0
            elif len(q_nospace) >= 5 and (q_nospace in key_nospace):
                # Bonus forte se la query è contenuta nel titolo (es. "sburo" in "tiger fregna sburoaround")
                ratio_len = len(q_nospace) / max(len(key_nospace), 1)
                sc = 0.78 + 0.20 * ratio_len
            else:
                # 2. Confronto su titolo intero, parte dopo " - ", e sequenza compatta
                parts = [key]
                for sep in (" - ", " – ", " — "):
                    if sep in orig_title:
                        parts.append(_clean_music_title_for_match(orig_title.split(sep, 1)[1]))
                sc = max(
                    difflib.SequenceMatcher(None, q, p).ratio()
                    for p in parts if p
                )
                sc_ns = difflib.SequenceMatcher(None, q_nospace, key_nospace).ratio()
                sc = max(sc, sc_ns)
                # 3. Bonus sovrapposizione parole (es. ordine invertito o parola extra STT)
                if q_words:
                    k_words = {w for w in key.split() if len(w) >= 3}
                    if k_words:
                        overlap = len(q_words & k_words) / len(q_words)
                        sc = max(sc, 0.55 + 0.42 * overlap)
            total = sc + pop_bonus
            if total > best_score:
                best_score = total
                best_title = orig_title

    if best_title and best_score >= min_score:
        logger.info("🎯 Voice History MATCH (%.2f): %s -> '%s'", best_score, clean_queries[:3], best_title)
        return best_title
    return None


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


# ======================================================================
# RICONOSCIMENTO INTELLIGENTE "IL SOLITO <PAROLA>" (es. "metti il solito sburo")
# ======================================================================

_USUAL_SONG_RE = re.compile(
    r"(?:metti|rimetti|mettimi|suona|avvia|lancia|riproduci|fai\s+partire|manda|play)\s+"
    r"(?:(?:il|la|lo|l'|i|le)\s+)?"
    r"(?:(?:mi[oa]|tu[oa])\s+)?"
    r"(?:solit[oaei]|classico|classica|solit[oa]\s+(?:pezzo|canzone|traccia|brano)|"
    r"quell[ao]\s+(?:di\s+sempre|che\s+metto\s+(?:sempre|di\s+solito|spesso)|che\s+ascolto\s+(?:sempre|spesso)|mi[oa]\s+solit[ao]))"
    r"(?:\s+(?:di|del|della|dell'|da|su|chiamat[ao]|tipo))?\s+(.+)$",
    re.IGNORECASE,
)


def extract_usual_song_hint(text: str) -> Optional[str]:
    """Estrae l'indizio parziale da frasi come 'metti il solito sburo' -> 'sburo'."""
    t = (text or "").strip().replace("’", "'")
    if not t:
        return None
    m = _USUAL_SONG_RE.search(t)
    if not m:
        return None
    hint = (m.group(1) or "").strip(" .,!?\"'")
    # Rimuove eventuali riempitivi finali
    hint = re.sub(r"\s+(?:per\s+favore|dai|subito|franchino)$", "", hint, flags=re.IGNORECASE).strip()
    if len(hint) < 2:
        return None
    return hint


def match_usual_song(
    hint: str,
    history_rows: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Cerca nello storico ascolti la canzone più probabile corrispondente a `hint`
    (es. hint='sburo' -> 'Sburoaround'), combinando match esatto, prefisso,
    similarità fuzzy e frequenza di ascolto.
    """
    h = re.sub(r"[^a-z0-9àèéìòùáéíóú]+", " ", (hint or "").lower()).strip()
    if not h or not history_rows:
        return None
    h_compact = h.replace(" ", "")

    # Aggrega occorrenze per titolo normalizzato (mantieni il titolo originale più recente e il suo URL)
    agg: Dict[str, Dict[str, Any]] = {}
    for row in history_rows:
        title = (row.get("title") or "").strip()
        if not title:
            continue
        key = title.lower()
        if key not in agg:
            agg[key] = {
                "title": title,
                "webpage_url": (row.get("webpage_url") or "").strip(),
                "plays": 0,
            }
        agg[key]["plays"] += 1
        if not agg[key]["webpage_url"] and row.get("webpage_url"):
            agg[key]["webpage_url"] = str(row["webpage_url"]).strip()

    best_entry: Optional[Dict[str, Any]] = None
    best_score = 0.0

    for item in agg.values():
        tl = item["title"].lower()
        t_clean = re.sub(r"[^a-z0-9àèéìòùáéíóú]+", " ", tl).strip()
        t_compact = t_clean.replace(" ", "")
        words = t_clean.split()

        base_score = 0.0
        # 1. Substring esatta (es. "sburo" dentro "sburoaround" / "sburoaroud")
        if h in t_clean or h_compact in t_compact:
            base_score = 0.88
            if any(w.startswith(h_compact) for w in words):
                base_score = 0.96
            if t_clean == h or t_compact == h_compact:
                base_score = 1.0
        else:
            # 2. Fuzzy similarity su ogni parola e sul prefisso del titolo
            best_sim = difflib.SequenceMatcher(None, h_compact, t_compact).ratio()
            for w in words:
                if len(w) >= 3:
                    sim_w = difflib.SequenceMatcher(None, h_compact, w).ratio()
                    # Match su prefisso parola (es. "sburo" vs "sbura...")
                    if len(h_compact) >= 4 and len(w) >= 4:
                        sim_p = difflib.SequenceMatcher(None, h_compact, w[: len(h_compact) + 2]).ratio()
                        sim_w = max(sim_w, sim_p)
                    best_sim = max(best_sim, sim_w)
            base_score = best_sim

        if base_score < 0.62:
            continue

        # Bonus frequenza: favorisce la canzone che l'utente mette davvero "di solito"
        freq_bonus = min(int(item["plays"]), 12) * 0.035
        total_score = base_score + freq_bonus

        if total_score > best_score:
            best_score = total_score
            best_entry = {**item, "score": round(total_score, 3), "base_score": round(base_score, 3)}

    return best_entry


async def play_usual_song(
    player: Any,
    guild_id: int,
    user_id: int,
    user_name: str,
    hint: str,
    requester: Any = None,
    notify_coro=None,
) -> Dict[str, Any]:
    """
    Controlla la cronologia dell'utente (poi fallback server) per trovare
    la canzone che mette di solito corrispondente a `hint`, conferma il match
    e la fa partire subito (interrompendo anche eventuale radio live).
    """
    from central_hub import hub

    gid_str = str(guild_id)
    uid_str = str(user_id)
    matched: Optional[Dict[str, Any]] = None
    is_server_fallback = False

    try:
        user_hist = await hub.get_user_song_history(gid_str, user_id=uid_str, limit=250)
        matched = match_usual_song(hint, user_hist or [])
        if not matched:
            srv_hist = await hub.get_user_song_history(gid_str, user_id=None, limit=250)
            matched = match_usual_song(hint, srv_hist or [])
            is_server_fallback = bool(matched)
    except Exception as e:
        logger.debug(f"Errore controllo storico usual song '{hint}': {e}")

    if matched:
        target_query = matched.get("webpage_url") or matched["title"]
        plays = int(matched.get("plays") or 1)
        who_txt = "sul server" if is_server_fallback else "tu"
        plays_txt = f"{plays} volta" if plays == 1 else f"{plays} volte"
        explain = f"Ho controllato lo storico: è **{matched['title']}** (ascoltata {plays_txt} da {who_txt})!"
        voice_msg = f"Ho controllato: è {matched['title'][:45]}! La faccio partire subito!"
    else:
        target_query = hint
        explain = f"Non ho trovato *\"{hint}\"* nello storico ascolti, la cerco subito su YouTube!"
        voice_msg = f"Non l'ho trovata nello storico, cerco {hint} subito!"

    songs = []
    try:
        songs = await player.source_manager.resolve_url_or_query(target_query, requester=requester)
    except Exception as e:
        logger.warning(f"Errore risoluzione usual song '{target_query}': {e}")

    if not songs:
        if notify_coro is not None:
            await notify_coro(f"⚠️ {explain}\nMa non sono riuscito a caricarla da YouTube.")
        return {"ok": False, "matched": matched, "query": target_query, "explanation": explain}

    chosen = songs[:1]
    if player.voice_client and player.voice_client.is_connected():
        if hasattr(player, "play_now"):
            await player.play_now(chosen, text_channel=getattr(player, "text_channel", None))
        else:
            await player.add_songs(chosen, text_channel=getattr(player, "text_channel", None))
        asyncio.create_task(player.speak_tts(voice_msg, wait=False, interrupt_music=True))

    if notify_coro is not None:
        embed = discord.Embed(
            title=f"🧠 Check Storico • {user_name}",
            description=f"{explain}\n▶️ In riproduzione: **{chosen[0].title}**",
            color=0x1DB954,
        )
        embed.set_footer(text=f"Richiesta: \"il solito {hint}\"")
        await notify_coro(embed=embed)

    return {
        "ok": True,
        "matched": matched,
        "is_server_fallback": is_server_fallback,
        "query": target_query,
        "explanation": explain,
        "songs": chosen,
    }
