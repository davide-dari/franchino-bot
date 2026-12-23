"""
central_hub.py - Hub Centrale dei Dati, Memoria e Conoscenza di Franchino
========================================================================
Archivia permanentemente OGNI richiesta, comando, domanda e interazione degli utenti
per arricchire continuamente il bot (memoria a lungo termine, RAG, analytics).

Progettato per essere l'HUB CENTRALE del server:
- Supporta PostgreSQL (per connessione multi-container e da qualsiasi altro progetto futuro sul server).
- Fallback automatico trasparente su SQLite WAL locale (data/central_hub.db) se Postgres non è ancora attivo.
- Qualsiasi altro servizio sul server può collegarsi allo stesso database PostgreSQL (porta 5432).
"""

import asyncio
from collections import OrderedDict
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("Franchino.CentralHub")

# Configurazione Database da variabili d'ambiente
DB_HOST = os.getenv("DB_HOST", "central-hub-db")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_USER = os.getenv("DB_USER", "franchino_admin")
DB_PASS = os.getenv("DB_PASS", "franchino_secure_pass")
DB_NAME = os.getenv("DB_NAME", "franchino_hub")
DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
SQLITE_PATH = os.path.join(DATA_DIR, "central_hub.db")

# Flag asyncpg disponibile
try:
    import asyncpg
    HAS_ASYNCPG = True
except ImportError:
    HAS_ASYNCPG = False


class CentralKnowledgeHub:
    """
    Gestore dell'archivio centrale condiviso tra Franchino e tutti i progetti futuri del server.
    """

    def __init__(self):
        self._pg_pool = None
        self._use_postgres = False
        self._initialized = False
        self._init_lock = asyncio.Lock()
        self._intent_cache: OrderedDict[str, Dict[str, Any]] = OrderedDict()
        self._intent_cache_max = 1000

    async def initialize(self):
        """Inizializza la connessione al database (PostgreSQL se raggiungibile, altrimenti SQLite)."""
        async with self._init_lock:
            if self._initialized:
                return

            os.makedirs(DATA_DIR, exist_ok=True)

            if HAS_ASYNCPG and DB_HOST:
                try:
                    logger.info(f"🔌 Tentativo di connessione a PostgreSQL su {DB_HOST}:{DB_PORT}/{DB_NAME}...")
                    self._pg_pool = await asyncpg.create_pool(
                        host=DB_HOST,
                        port=DB_PORT,
                        user=DB_USER,
                        password=DB_PASS,
                        database=DB_NAME,
                        min_size=1,
                        max_size=5,
                        timeout=5.0,
                    )
                    self._use_postgres = True
                    await self._create_pg_tables()
                    logger.info("✅ Connesso con successo al Database PostgreSQL Centrale!")
                    self._initialized = True
                    await self.warmup_intent_cache()
                    return
                except Exception as e:
                    logger.warning(f"⚠️ Impossibile collegarsi a PostgreSQL ({e}). Uso SQLite locale come storage affidabile.")
                    self._use_postgres = False

            # Inizializza SQLite
            await asyncio.to_thread(self._create_sqlite_tables)
            logger.info(f"✅ Hub centrale inizializzato su SQLite locale: {SQLITE_PATH}")
            self._initialized = True
            await self.warmup_intent_cache()

    async def _create_pg_tables(self):
        """Crea le tabelle dell'Hub su PostgreSQL."""
        query = """
        CREATE TABLE IF NOT EXISTS interactions (
            id SERIAL PRIMARY KEY,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            project VARCHAR(64) DEFAULT 'franchino',
            user_id VARCHAR(64) NOT NULL,
            user_name VARCHAR(128) NOT NULL,
            channel_name VARCHAR(128),
            input_type VARCHAR(32) DEFAULT 'voice',
            raw_query TEXT NOT NULL,
            intent VARCHAR(64),
            ai_response TEXT,
            voice_summary TEXT,
            metadata JSONB,
            feedback VARCHAR(16)
        );

        CREATE TABLE IF NOT EXISTS knowledge_vault (
            id SERIAL PRIMARY KEY,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            project_source VARCHAR(64) DEFAULT 'franchino',
            category VARCHAR(64) NOT NULL,
            topic VARCHAR(256) NOT NULL,
            content TEXT NOT NULL,
            tags VARCHAR(256),
            hit_count INT DEFAULT 0,
            verified BOOLEAN DEFAULT TRUE
        );

        CREATE TABLE IF NOT EXISTS user_profiles (
            user_id VARCHAR(64) PRIMARY KEY,
            user_name VARCHAR(128) NOT NULL,
            favorite_genres TEXT,
            uo_build TEXT,
            interaction_count INT DEFAULT 1,
            last_seen TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            notes TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_interactions_user ON interactions(user_id);
        CREATE INDEX IF NOT EXISTS idx_interactions_intent ON interactions(intent);
        CREATE INDEX IF NOT EXISTS idx_interactions_created ON interactions(created_at);
        CREATE INDEX IF NOT EXISTS idx_knowledge_topic ON knowledge_vault(topic);

        CREATE TABLE IF NOT EXISTS song_history (
            id SERIAL PRIMARY KEY,
            played_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            guild_id VARCHAR(64) NOT NULL,
            user_id VARCHAR(64) NOT NULL,
            user_name VARCHAR(128) NOT NULL,
            title TEXT NOT NULL,
            webpage_url TEXT,
            source_type VARCHAR(32) DEFAULT 'youtube'
        );
        CREATE INDEX IF NOT EXISTS idx_song_history_guild ON song_history(guild_id);

        CREATE TABLE IF NOT EXISTS user_intros (
            guild_id VARCHAR(64) NOT NULL,
            user_id VARCHAR(64) NOT NULL,
            user_name VARCHAR(128) NOT NULL,
            intro_text TEXT NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (guild_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS quiz_scores (
            guild_id VARCHAR(64) NOT NULL,
            user_id VARCHAR(64) NOT NULL,
            user_name VARCHAR(128) NOT NULL,
            points INT DEFAULT 0,
            correct_answers INT DEFAULT 0,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (guild_id, user_id)
        );
        """
        async with self._pg_pool.acquire() as conn:
            await conn.execute(query)

    def _create_sqlite_tables(self):
        """Crea le tabelle dell'Hub su SQLite locale."""
        conn = sqlite3.connect(SQLITE_PATH)
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS interactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            project TEXT DEFAULT 'franchino',
            user_id TEXT NOT NULL,
            user_name TEXT NOT NULL,
            channel_name TEXT,
            input_type TEXT DEFAULT 'voice',
            raw_query TEXT NOT NULL,
            intent TEXT,
            ai_response TEXT,
            voice_summary TEXT,
            metadata TEXT,
            feedback TEXT
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS knowledge_vault (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            project_source TEXT DEFAULT 'franchino',
            category TEXT NOT NULL,
            topic TEXT NOT NULL,
            content TEXT NOT NULL,
            tags TEXT,
            hit_count INTEGER DEFAULT 0,
            verified INTEGER DEFAULT 1
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS user_profiles (
            user_id TEXT PRIMARY KEY,
            user_name TEXT NOT NULL,
            favorite_genres TEXT,
            uo_build TEXT,
            interaction_count INTEGER DEFAULT 1,
            last_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
            notes TEXT
        );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_interactions_user ON interactions(user_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_interactions_intent ON interactions(intent);")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS song_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            played_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            user_name TEXT NOT NULL,
            title TEXT NOT NULL,
            webpage_url TEXT,
            source_type TEXT DEFAULT 'youtube'
        );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_song_history_guild ON song_history(guild_id);")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS user_intros (
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            user_name TEXT NOT NULL,
            intro_text TEXT NOT NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (guild_id, user_id)
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS quiz_scores (
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            user_name TEXT NOT NULL,
            points INTEGER DEFAULT 0,
            correct_answers INTEGER DEFAULT 0,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (guild_id, user_id)
        );
        """)
        conn.commit()
        conn.close()

    async def archive_interaction(
        self,
        user_id: str,
        user_name: str,
        raw_query: str,
        intent: Optional[str] = None,
        ai_response: Optional[str] = None,
        voice_summary: Optional[str] = None,
        channel_name: Optional[str] = None,
        input_type: str = "voice",
        project: str = "franchino",
        metadata: Optional[Dict[str, Any]] = None,
    ):
        """
        Archivia in modo sicuro e asincrono ogni interazione dell'utente.
        Non blocca mai il thread principale e non solleva eccezioni fatali.
        """
        if not self._initialized:
            await self.initialize()

        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        self._record_intent_cache(
            raw_query=raw_query,
            intent=intent or "general",
            ai_response=ai_response or "",
            voice_summary=voice_summary or "",
            metadata=metadata or {},
        )

        try:
            if self._use_postgres and self._pg_pool:
                query = """
                INSERT INTO interactions (
                    project, user_id, user_name, channel_name, input_type,
                    raw_query, intent, ai_response, voice_summary, metadata
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                """
                async with self._pg_pool.acquire() as conn:
                    await conn.execute(
                        query,
                        project,
                        str(user_id),
                        user_name,
                        channel_name or "Voce",
                        input_type,
                        raw_query,
                        intent or "general",
                        ai_response or "",
                        voice_summary or "",
                        meta_json,
                    )
            else:
                def _insert_sqlite():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        """
                        INSERT INTO interactions (
                            project, user_id, user_name, channel_name, input_type,
                            raw_query, intent, ai_response, voice_summary, metadata
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            project,
                            str(user_id),
                            user_name,
                            channel_name or "Voce",
                            input_type,
                            raw_query,
                            intent or "general",
                            ai_response or "",
                            voice_summary or "",
                            meta_json,
                        ),
                    )
                    conn.commit()
                    conn.close()

                await asyncio.to_thread(_insert_sqlite)

            logger.info(f"💾 Interazione archiviata nell'Hub [{project}]: '{raw_query}' (Intent: {intent}) da {user_name}")
        except Exception as e:
            logger.error(f"Errore archiviazione interazione: {e}")

    async def get_stats(self) -> Dict[str, Any]:
        """Restituisce le statistiche dell'archivio centrale."""
        if not self._initialized:
            await self.initialize()

        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    total = await conn.fetchval("SELECT COUNT(*) FROM interactions;")
                    intents = await conn.fetch(
                        "SELECT intent, COUNT(*) as cnt FROM interactions GROUP BY intent ORDER BY cnt DESC LIMIT 5;"
                    )
                    users = await conn.fetchval("SELECT COUNT(DISTINCT user_id) FROM interactions;")
                    return {
                        "backend": "PostgreSQL (Multi-Project Shared)",
                        "total_interactions": total,
                        "unique_users": users,
                        "top_intents": [(r["intent"], r["cnt"]) for r in intents],
                    }
            else:
                def _get_sqlite_stats():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute("SELECT COUNT(*) FROM interactions;")
                    total = cur.fetchone()[0]
                    cur.execute("SELECT COUNT(DISTINCT user_id) FROM interactions;")
                    users = cur.fetchone()[0]
                    cur.execute("SELECT intent, COUNT(*) as cnt FROM interactions GROUP BY intent ORDER BY cnt DESC LIMIT 5;")
                    intents = cur.fetchall()
                    conn.close()
                    return {
                        "backend": "SQLite WAL Locale",
                        "total_interactions": total,
                        "unique_users": users,
                        "top_intents": intents,
                    }

                return await asyncio.to_thread(_get_sqlite_stats)
        except Exception as e:
            return {"error": str(e), "total_interactions": 0}

    @staticmethod
    def _normalize_query(text: str) -> str:
        cleaned = re.sub(r"[^\w\s]", " ", (text or "").lower())
        return re.sub(r"\s+", " ", cleaned).strip()

    @staticmethod
    def _query_tokens(norm_text: str) -> Set[str]:
        return {t for t in norm_text.split() if len(t) >= 2}

    def _record_intent_cache(
        self,
        raw_query: str,
        intent: str,
        ai_response: str,
        voice_summary: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        norm = self._normalize_query(raw_query)
        if not norm or len(norm) < 4:
            return
        if intent in ("general", "error", ""):
            return
        entry = {
            "raw_query": raw_query,
            "norm": norm,
            "tokens": self._query_tokens(norm),
            "intent": intent,
            "ai_response": ai_response or "",
            "voice_summary": voice_summary or "",
            "metadata": metadata or {},
        }
        if norm in self._intent_cache:
            self._intent_cache.move_to_end(norm)
        self._intent_cache[norm] = entry
        while len(self._intent_cache) > self._intent_cache_max:
            self._intent_cache.popitem(last=False)

    async def warmup_intent_cache(self, limit: int = 500) -> int:
        """Carica in RAM le interazioni recenti per lookup semantico istantaneo."""
        try:
            rows = await self.get_recent_interactions(limit=limit)
            loaded = 0
            for r in reversed(rows):
                self._record_intent_cache(
                    raw_query=r.get("raw_query") or "",
                    intent=r.get("intent") or "general",
                    ai_response=r.get("ai_response") or "",
                    voice_summary=r.get("voice_summary") or "",
                    metadata=r.get("metadata") if isinstance(r.get("metadata"), dict) else {},
                )
                loaded += 1
            return loaded
        except Exception as e:
            logger.debug(f"Warmup intent cache saltato: {e}")
            return 0

    def lookup_cached_intent(self, query: str, min_similarity: float = 0.90) -> Optional[Dict[str, Any]]:
        """Restituisce un intent/risposta già visto se la query è identica o quasi identica."""
        norm = self._normalize_query(query)
        if not norm or not self._intent_cache:
            return None

        # 1. Match esatto normalizzato
        if norm in self._intent_cache:
            hit = self._intent_cache[norm]
            self._intent_cache.move_to_end(norm)
            return {**hit, "similarity": 1.0}

        # 2. Match per similarità Jaccard sui token
        q_tokens = self._query_tokens(norm)
        if len(q_tokens) < 2:
            return None
        best_score = 0.0
        best_hit = None
        for entry in self._intent_cache.values():
            e_tokens = entry["tokens"]
            if not e_tokens:
                continue
            union_len = len(q_tokens | e_tokens)
            if union_len == 0:
                continue
            sim = len(q_tokens & e_tokens) / union_len
            if sim > best_score:
                best_score = sim
                best_hit = entry

        if best_hit is not None and best_score >= min_similarity:
            return {**best_hit, "similarity": best_score}
        return None

    def find_few_shot_examples(self, query: str, limit: int = 3, min_similarity: float = 0.45) -> List[Dict[str, str]]:
        """Restituisce fino a `limit` esempi simili dallo storico per migliorare il prompt LLM."""
        norm = self._normalize_query(query)
        q_tokens = self._query_tokens(norm)
        if not q_tokens or not self._intent_cache:
            return []
        scored = []
        for entry in self._intent_cache.values():
            e_tokens = entry["tokens"]
            if not e_tokens:
                continue
            sim = len(q_tokens & e_tokens) / len(q_tokens | e_tokens)
            if min_similarity <= sim < 0.95:
                scored.append((sim, entry))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                "query": e["raw_query"],
                "intent": e["intent"],
                "voice_reply": e["voice_summary"],
            }
            for _, e in scored[:limit]
        ]

    async def get_recent_interactions(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Recupera le interazioni più recenti archiviate."""
        if not self._initialized:
            await self.initialize()

        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    rows = await conn.fetch(
                        "SELECT created_at, user_name, raw_query, intent, voice_summary FROM interactions ORDER BY id DESC LIMIT $1;",
                        limit,
                    )
                    return [dict(r) for r in rows]
            else:
                def _get_sqlite():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT created_at, user_name, raw_query, intent, voice_summary FROM interactions ORDER BY id DESC LIMIT ?;",
                        (limit,),
                    )
                    res = []
                    for row in cur.fetchall():
                        res.append({
                            "created_at": row[0],
                            "user_name": row[1],
                            "raw_query": row[2],
                            "intent": row[3],
                            "voice_summary": row[4],
                        })
                    conn.close()
                    return res

                return await asyncio.to_thread(_get_sqlite)
        except Exception as e:
            logger.error(f"Errore recupero interazioni recenti: {e}")
            return []

    async def record_song_play(
        self,
        guild_id: str,
        user_id: str,
        user_name: str,
        title: str,
        webpage_url: str = "",
        source_type: str = "youtube",
    ) -> None:
        """Registra una riproduzione musicale per le classifiche del server."""
        if not title:
            return
        if not self._initialized:
            await self.initialize()
        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    await conn.execute(
                        "INSERT INTO song_history (guild_id, user_id, user_name, title, webpage_url, source_type) VALUES ($1, $2, $3, $4, $5, $6);",
                        str(guild_id), str(user_id), user_name, title, webpage_url or "", source_type or "youtube",
                    )
            else:
                def _ins():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "INSERT INTO song_history (guild_id, user_id, user_name, title, webpage_url, source_type) VALUES (?, ?, ?, ?, ?, ?);",
                        (str(guild_id), str(user_id), user_name, title, webpage_url or "", source_type or "youtube"),
                    )
                    conn.commit()
                    conn.close()
                await asyncio.to_thread(_ins)
        except Exception as e:
            logger.debug(f"Errore record_song_play: {e}")

    async def get_top_songs(self, guild_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Restituisce i brani più riprodotti nel server."""
        if not self._initialized:
            await self.initialize()
        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    rows = await conn.fetch(
                        "SELECT title, MAX(webpage_url) AS webpage_url, COUNT(*) AS plays "
                        "FROM song_history WHERE guild_id = $1 GROUP BY title ORDER BY plays DESC LIMIT $2;",
                        str(guild_id), limit,
                    )
                    return [{"title": r["title"], "webpage_url": r["webpage_url"], "plays": r["plays"]} for r in rows]
            else:
                def _q():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT title, MAX(webpage_url), COUNT(*) as plays "
                        "FROM song_history WHERE guild_id = ? GROUP BY title ORDER BY plays DESC LIMIT ?;",
                        (str(guild_id), limit),
                    )
                    out = [{"title": r[0], "webpage_url": r[1], "plays": r[2]} for r in cur.fetchall()]
                    conn.close()
                    return out
                return await asyncio.to_thread(_q)
        except Exception as e:
            logger.debug(f"Errore get_top_songs: {e}")
            return []

    async def get_top_djs(self, guild_id: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Restituisce gli utenti che hanno richiesto più brani nel server."""
        if not self._initialized:
            await self.initialize()
        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    rows = await conn.fetch(
                        "SELECT user_name, COUNT(*) AS plays FROM song_history WHERE guild_id = $1 GROUP BY user_name ORDER BY plays DESC LIMIT $2;",
                        str(guild_id), limit,
                    )
                    return [{"user_name": r["user_name"], "plays": r["plays"]} for r in rows]
            else:
                def _q():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT user_name, COUNT(*) as plays FROM song_history WHERE guild_id = ? GROUP BY user_name ORDER BY plays DESC LIMIT ?;",
                        (str(guild_id), limit),
                    )
                    out = [{"user_name": r[0], "plays": r[1]} for r in cur.fetchall()]
                    conn.close()
                    return out
                return await asyncio.to_thread(_q)
        except Exception as e:
            logger.debug(f"Errore get_top_djs: {e}")
            return []

    async def set_user_intro(self, guild_id: str, user_id: str, user_name: str, intro_text: str) -> None:
        """Imposta l'intro vocale personalizzata di un utente all'ingresso in stanza."""
        if not self._initialized:
            await self.initialize()
        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    await conn.execute(
                        "INSERT INTO user_intros (guild_id, user_id, user_name, intro_text, updated_at) "
                        "VALUES ($1, $2, $3, $4, CURRENT_TIMESTAMP) "
                        "ON CONFLICT (guild_id, user_id) DO UPDATE SET user_name = EXCLUDED.user_name, intro_text = EXCLUDED.intro_text, updated_at = CURRENT_TIMESTAMP;",
                        str(guild_id), str(user_id), user_name, intro_text.strip(),
                    )
            else:
                def _up():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "INSERT INTO user_intros (guild_id, user_id, user_name, intro_text, updated_at) "
                        "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) "
                        "ON CONFLICT(guild_id, user_id) DO UPDATE SET user_name = excluded.user_name, intro_text = excluded.intro_text, updated_at = CURRENT_TIMESTAMP;",
                        (str(guild_id), str(user_id), user_name, intro_text.strip()),
                    )
                    conn.commit()
                    conn.close()
                await asyncio.to_thread(_up)
        except Exception as e:
            logger.debug(f"Errore set_user_intro: {e}")

    async def get_user_intro(self, guild_id: str, user_id: str) -> Optional[str]:
        """Recupera l'intro vocale personalizzata dell'utente, se impostata."""
        if not self._initialized:
            await self.initialize()
        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    return await conn.fetchval(
                        "SELECT intro_text FROM user_intros WHERE guild_id = $1 AND user_id = $2;",
                        str(guild_id), str(user_id),
                    )
            else:
                def _q():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT intro_text FROM user_intros WHERE guild_id = ? AND user_id = ?;",
                        (str(guild_id), str(user_id)),
                    )
                    row = cur.fetchone()
                    conn.close()
                    return row[0] if row else None
                return await asyncio.to_thread(_q)
        except Exception as e:
            logger.debug(f"Errore get_user_intro: {e}")
            return None

    async def clear_user_intro(self, guild_id: str, user_id: str) -> None:
        """Rimuove l'intro vocale personalizzata dell'utente."""
        if not self._initialized:
            await self.initialize()
        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    await conn.execute(
                        "DELETE FROM user_intros WHERE guild_id = $1 AND user_id = $2;",
                        str(guild_id), str(user_id),
                    )
            else:
                def _d():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "DELETE FROM user_intros WHERE guild_id = ? AND user_id = ?;",
                        (str(guild_id), str(user_id)),
                    )
                    conn.commit()
                    conn.close()
                await asyncio.to_thread(_d)
        except Exception as e:
            logger.debug(f"Errore clear_user_intro: {e}")

    async def record_quiz_win(self, guild_id: str, user_id: str, user_name: str, points: int = 1) -> None:
        """Incrementa il punteggio quiz di un utente."""
        if not self._initialized:
            await self.initialize()
        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    await conn.execute(
                        "INSERT INTO quiz_scores (guild_id, user_id, user_name, points, correct_answers, updated_at) "
                        "VALUES ($1, $2, $3, $4, 1, CURRENT_TIMESTAMP) "
                        "ON CONFLICT (guild_id, user_id) DO UPDATE SET "
                        "user_name = EXCLUDED.user_name, points = quiz_scores.points + $4, correct_answers = quiz_scores.correct_answers + 1, updated_at = CURRENT_TIMESTAMP;",
                        str(guild_id), str(user_id), user_name, int(points),
                    )
            else:
                def _up():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "INSERT INTO quiz_scores (guild_id, user_id, user_name, points, correct_answers, updated_at) "
                        "VALUES (?, ?, ?, ?, 1, CURRENT_TIMESTAMP) "
                        "ON CONFLICT(guild_id, user_id) DO UPDATE SET "
                        "user_name = excluded.user_name, points = quiz_scores.points + ?, correct_answers = quiz_scores.correct_answers + 1, updated_at = CURRENT_TIMESTAMP;",
                        (str(guild_id), str(user_id), user_name, int(points), int(points)),
                    )
                    conn.commit()
                    conn.close()
                await asyncio.to_thread(_up)
        except Exception as e:
            logger.debug(f"Errore record_quiz_win: {e}")

    async def get_quiz_leaderboard(self, guild_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Restituisce la classifica del quiz nel server."""
        if not self._initialized:
            await self.initialize()
        try:
            if self._use_postgres and self._pg_pool:
                async with self._pg_pool.acquire() as conn:
                    rows = await conn.fetch(
                        "SELECT user_name, points, correct_answers FROM quiz_scores WHERE guild_id = $1 ORDER BY points DESC, correct_answers DESC LIMIT $2;",
                        str(guild_id), limit,
                    )
                    return [{"user_name": r["user_name"], "points": r["points"], "correct_answers": r["correct_answers"]} for r in rows]
            else:
                def _q():
                    conn = sqlite3.connect(SQLITE_PATH)
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT user_name, points, correct_answers FROM quiz_scores WHERE guild_id = ? ORDER BY points DESC, correct_answers DESC LIMIT ?;",
                        (str(guild_id), limit),
                    )
                    out = [{"user_name": r[0], "points": r[1], "correct_answers": r[2]} for r in cur.fetchall()]
                    conn.close()
                    return out
                return await asyncio.to_thread(_q)
        except Exception as e:
            logger.debug(f"Errore get_quiz_leaderboard: {e}")
            return []


# Istanza Singleton condivisa
hub = CentralKnowledgeHub()
