"""Hub Wiki nativo UO Outlands per la dashboard web di Franchino.

Legge direttamente tutte le 2.200+ pagine e 1.300+ creature da
`data/outlands_knowledge.db` (FTS5) così l'utente naviga l'intera Wiki dentro
l'app senza uscire su siti esterni, e gestisce l'auto-aggiornamento in
background tramite `scripts/scrape_outlands_wiki.py`.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from aiohttp import web

logger = logging.getLogger("Franchino.WikiHub")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "outlands_knowledge.db")

_SYNC_STATE: Dict[str, Any] = {
    "running": False,
    "last_started": 0.0,
    "last_finished": 0.0,
    "last_error": "",
    "last_pages": 0,
}
_SYNC_TASK: Optional[asyncio.Task] = None
_AUTO_SYNC_LOOP_STARTED = False

_CATEGORY_SQL: Dict[str, Tuple[str, tuple]] = {
    "all": ("1=1", ()),
    "aspects": (
        "(LOWER(title) LIKE ? OR LOWER(categories) LIKE ? OR LOWER(title) LIKE ?)",
        ("%aspect%", "%aspect%", "%mastery chain%"),
    ),
    "skills": (
        "(LOWER(categories) LIKE ? OR LOWER(summary) LIKE ? OR LOWER(title) IN ("
        "'alchemy','anatomy','animal lore','animal taming','archery','arms lore','begging',"
        "'blacksmithy','camping','carpentry','cartography','chivalry','cooking','detecting hidden',"
        "'discordance','evaluating intelligence','fencing','fishing','forensic evaluation','healing',"
        "'herding','hiding','inscription','item identification','lockpicking','lumberjacking',"
        "'mace fighting','magery','meditation','mining','musicianship','necromancy','parrying',"
        "'peacemaking','poisoning','provocation','remove trap','resisting spells','snooping',"
        "'spirit speak','stealing','stealth','swordsmanship','tactics','tailoring','taste identification',"
        "'tinkering','tracking','veterinary','wrestling'))",
        ("%skill%", "%skill cap%"),
    ),
    "dungeons": (
        "(LOWER(title) LIKE ? OR LOWER(categories) LIKE ? OR LOWER(title) IN ("
        "'inferno','pulma','aegis keep','mount petram','the mausoleum','nusero','ossuary',"
        "'darkmire temple','prevalia sewer','shadowspire cathedral','time dungeon','cavernam',"
        "'wilderness','shrine'))",
        ("%dungeon%", "%dungeon%"),
    ),
    "items": (
        "(LOWER(title) LIKE ? OR LOWER(title) LIKE ? OR LOWER(title) LIKE ? OR "
        "LOWER(title) LIKE ? OR LOWER(title) LIKE ? OR LOWER(title) LIKE ? OR LOWER(title) LIKE ?)",
        ("%tome%", "%codex%", "%scroll%", "%potion%", "%orb%", "%ingot%", "%map%"),
    ),
    "systems": (
        "(LOWER(title) LIKE ? OR LOWER(title) LIKE ? OR LOWER(title) LIKE ? OR "
        "LOWER(title) LIKE ? OR LOWER(title) LIKE ? OR LOWER(title) LIKE ?)",
        ("%society%", "%societies%", "%echo%", "%housing%", "%ship%", "%guild%"),
    ),
}


def _open_db() -> Optional[sqlite3.Connection]:
    if not os.path.isfile(DB_PATH):
        return None
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


_ITEM_IMG_CACHE: Dict[str, str] = {}
_BAD_IMG_SUBSTRINGS = (
    "infobar", "info%20bar", "info bar", "banner", "gump", "warning",
    "phylacteries16", "aspectbook", "triumph", "outlandsmap", "menu",
    "screenshot", "header", "chart", "graph", "table",
)
# SOLO sprite puliti, verificati (quadrati / verticali, mai banner larghi o screenshot)
_VERIFIED_WIKI_SPRITES: List[Tuple[Tuple[str, ...], str]] = [
    (("arcane essence",), "https://wiki.uooutlands.com/Special:FilePath/arcaneessence.png"),
    (("arcane rune",), "https://wiki.uooutlands.com/Special:FilePath/arcanerunetome.jpg"),
    (("aspect core", "aspect extract", "aspect distillate", "aspect mould", "aspect item tome", "aspect core tome", "aspect extract tome", "aspect"), "https://wiki.uooutlands.com/Special:FilePath/aspectitemtome.jpg"),
    (("treasure map", "t-map", "tmap"), "https://wiki.uooutlands.com/Special:FilePath/treasuremaptome.png"),
    (("fishing map",), "https://wiki.uooutlands.com/Special:FilePath/fishingmaptome.jpg"),
    (("resource map", "blank map", "lumber map", "ore map", "skinning map"), "https://wiki.uooutlands.com/Special:FilePath/blankmap.png"),
    (("blank scroll", "skill mastery scroll", "arcane scroll", "recall scroll", "gate travel scroll", "scroll"), "https://wiki.uooutlands.com/Special:FilePath/blankscroll.png"),
    (("dye tome", "dye"), "https://wiki.uooutlands.com/Special:FilePath/dyestome.jpg"),
    (("collectable", "card tome"), "https://wiki.uooutlands.com/Special:FilePath/collectablecardtome.jpg"),
    (("codex", "grimoire", "tome"), "https://wiki.uooutlands.com/Special:FilePath/codexof.jpg"),
]


def _is_clean_item_image(url: str) -> bool:
    low = (url or "").lower()
    if not low.startswith("http"):
        return False
    return not any(bad in low for bad in _BAD_IMG_SUBSTRINGS)


def resolve_item_image_url(item_name: str) -> str:
    """Risolve l'immagine sprite pulita della Wiki UO Outlands (scarta banner/screenshot)."""
    clean = (item_name or "").strip()
    if not clean:
        return ""
    key = clean.lower()
    if key in _ITEM_IMG_CACHE:
        return _ITEM_IMG_CACHE[key]

    url = ""
    # 1. Cerca prima nello sprite mapping pulito e verificato (zero info-bar o banner!)
    for keywords, sprite_url in _VERIFIED_WIKI_SPRITES:
        if any(kw in key for kw in keywords):
            url = sprite_url
            break

    # 2. Altrimenti cerca thumbnail_url pulita in data/outlands_knowledge.db
    if not url:
        conn = _open_db()
        if conn:
            try:
                row = conn.execute(
                    "SELECT thumbnail_url FROM pages WHERE LOWER(title) = ? AND thumbnail_url IS NOT NULL AND thumbnail_url != '' AND thumbnail_url != 'None' LIMIT 1",
                    (key,),
                ).fetchone()
                if row and row[0] and _is_clean_item_image(str(row[0])):
                    url = str(row[0])
                else:
                    red = conn.execute(
                        "SELECT to_title FROM redirects WHERE LOWER(from_title) = ? LIMIT 1",
                        (key,),
                    ).fetchone()
                    if red and red[0]:
                        row2 = conn.execute(
                            "SELECT thumbnail_url FROM pages WHERE LOWER(title) = ? AND thumbnail_url IS NOT NULL AND thumbnail_url != '' AND thumbnail_url != 'None' LIMIT 1",
                            (str(red[0]).lower(),),
                        ).fetchone()
                        if row2 and row2[0] and _is_clean_item_image(str(row2[0])):
                            url = str(row2[0])
            except Exception:
                pass
            finally:
                conn.close()

    if len(_ITEM_IMG_CACHE) > 2000:
        _ITEM_IMG_CACHE.clear()
    _ITEM_IMG_CACHE[key] = url
    return url


def _get_stats_sync() -> Dict[str, Any]:
    pages = 0
    creatures = 0
    redirects = 0
    last_updated = 0.0
    db_size_mb = 0.0
    if os.path.isfile(DB_PATH):
        db_size_mb = round(os.path.getsize(DB_PATH) / (1024 * 1024), 2)
        conn = _open_db()
        if conn:
            try:
                pages = int(conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0] or 0)
                creatures = int(conn.execute("SELECT COUNT(*) FROM creatures").fetchone()[0] or 0)
                redirects = int(conn.execute("SELECT COUNT(*) FROM redirects").fetchone()[0] or 0)
                row = conn.execute("SELECT MAX(updated_at) FROM pages").fetchone()
                if row and row[0]:
                    last_updated = float(row[0])
            except Exception as e:
                logger.debug(f"Errore lettura stats wiki: {e}")
            finally:
                conn.close()
    last_iso = ""
    if last_updated > 0:
        last_iso = datetime.datetime.fromtimestamp(last_updated).strftime("%d/%m/%Y %H:%M")
    return {
        "pages": pages,
        "creatures": creatures,
        "redirects": redirects,
        "db_size_mb": db_size_mb,
        "last_updated": last_updated,
        "last_updated_label": last_iso or "—",
        "auto_sync_hours": int(os.getenv("WIKI_AUTO_SYNC_HOURS", "168") or "168"),
        "sync": dict(_SYNC_STATE),
    }


def _clean_preview(text: str, max_len: int = 130) -> str:
    if not text:
        return ""
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    s = re.sub(r"\*([^*]+)\*", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    return s


def _browse_sync(q: str = "", cat: str = "all", page: int = 1, limit: int = 24) -> Dict[str, Any]:
    conn = _open_db()
    if not conn:
        return {"items": [], "total": 0, "page": page, "pages_total": 0, "cat": cat}
    q_clean = (q or "").strip()
    cat_key = (cat or "all").strip().lower()
    page = max(1, int(page or 1))
    limit = max(1, min(48, int(limit or 24)))
    offset = (page - 1) * limit

    try:
        # Categoria dedicata Creature (da tabella strutturata)
        if cat_key == "creatures":
            if q_clean:
                like_q = f"%{q_clean.lower()}%"
                total = int(conn.execute(
                    "SELECT COUNT(*) FROM creatures WHERE LOWER(name) LIKE ? OR LOWER(location) LIKE ? OR LOWER(slayer) LIKE ?",
                    (like_q, like_q, like_q),
                ).fetchone()[0] or 0)
                rows = conn.execute(
                    "SELECT name, is_tameable, min_taming, control_slots, hits, min_dmg, max_dmg, slayer, location, gold_value, difficulty "
                    "FROM creatures WHERE LOWER(name) LIKE ? OR LOWER(location) LIKE ? OR LOWER(slayer) LIKE ? "
                    "ORDER BY CASE WHEN LOWER(name) LIKE ? THEN 0 ELSE 1 END, difficulty DESC LIMIT ? OFFSET ?",
                    (like_q, like_q, like_q, f"{q_clean.lower()}%", limit, offset),
                ).fetchall()
            else:
                total = int(conn.execute("SELECT COUNT(*) FROM creatures").fetchone()[0] or 0)
                rows = conn.execute(
                    "SELECT name, is_tameable, min_taming, control_slots, hits, min_dmg, max_dmg, slayer, location, gold_value, difficulty "
                    "FROM creatures ORDER BY difficulty DESC, name ASC LIMIT ? OFFSET ?",
                    (limit, offset),
                ).fetchall()
            items = []
            for r in rows:
                tame_txt = f"Tame {r['min_taming']}" if r["is_tameable"] else "Selvatica"
                items.append({
                    "title": r["name"],
                    "kind": "creature",
                    "preview": _clean_preview(f"{r['location'] or 'Outlands'} • {r['slayer'] or 'Nessuno'} • {tame_txt}"),
                    "hits": r["hits"],
                    "tameable": bool(r["is_tameable"]),
                    "slots": r["control_slots"],
                    "slayer": r["slayer"] or "",
                    "location": r["location"] or "",
                })
            return {
                "items": items,
                "total": total,
                "page": page,
                "pages_total": max(1, (total + limit - 1) // limit) if total else 0,
                "cat": cat_key,
            }

        # Pagine Wiki (con FTS5 se presente query)
        if q_clean:
            fts_terms = [t for t in re.findall(r"[A-Za-z0-9]+", q_clean) if t]
            if fts_terms:
                fts_q = " AND ".join(f"{t}*" for t in fts_terms[:6])
                try:
                    total = int(conn.execute(
                        "SELECT COUNT(*) FROM pages_fts WHERE pages_fts MATCH ?", (fts_q,)
                    ).fetchone()[0] or 0)
                    rows = conn.execute(
                        "SELECT p.title, p.categories, p.summary, p.thumbnail_url "
                        "FROM pages_fts f JOIN pages p ON p.page_id = f.rowid "
                        "WHERE pages_fts MATCH ? "
                        "ORDER BY CASE WHEN LOWER(p.title) = ? THEN 0 WHEN LOWER(p.title) LIKE ? THEN 1 ELSE 2 END, p.title ASC "
                        "LIMIT ? OFFSET ?",
                        (fts_q, q_clean.lower(), f"{q_clean.lower()}%", limit, offset),
                    ).fetchall()
                except sqlite3.OperationalError:
                    like_q = f"%{q_clean.lower()}%"
                    total = int(conn.execute(
                        "SELECT COUNT(*) FROM pages WHERE LOWER(title) LIKE ? OR LOWER(summary) LIKE ?",
                        (like_q, like_q),
                    ).fetchone()[0] or 0)
                    rows = conn.execute(
                        "SELECT title, categories, summary, thumbnail_url FROM pages "
                        "WHERE LOWER(title) LIKE ? OR LOWER(summary) LIKE ? "
                        "ORDER BY CASE WHEN LOWER(title) LIKE ? THEN 0 ELSE 1 END, title ASC LIMIT ? OFFSET ?",
                        (like_q, like_q, f"{q_clean.lower()}%", limit, offset),
                    ).fetchall()
            else:
                total, rows = 0, []
        else:
            where_sql, params = _CATEGORY_SQL.get(cat_key, _CATEGORY_SQL["all"])
            total = int(conn.execute(f"SELECT COUNT(*) FROM pages WHERE {where_sql}", params).fetchone()[0] or 0)
            rows = conn.execute(
                f"SELECT title, categories, summary, thumbnail_url FROM pages WHERE {where_sql} "
                "ORDER BY title ASC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()

        items = [
            {
                "title": r["title"],
                "kind": "page",
                "preview": _clean_preview(r["summary"] or ""),
                "categories": (r["categories"] or "")[:80],
                "thumbnail_url": r["thumbnail_url"] or "",
            }
            for r in rows
        ]
        return {
            "items": items,
            "total": total,
            "page": page,
            "pages_total": max(1, (total + limit - 1) // limit) if total else 0,
            "cat": cat_key,
        }
    finally:
        conn.close()


def _get_page_sync(title: str) -> Optional[Dict[str, Any]]:
    conn = _open_db()
    if not conn:
        return None
    t_clean = (title or "").strip()
    if not t_clean:
        return None
    try:
        # Cerca titolo esatto o case-insensitive
        row = conn.execute(
            "SELECT * FROM pages WHERE LOWER(title) = ? LIMIT 1", (t_clean.lower(),)
        ).fetchone()
        if not row:
            # Controlla redirect
            red = conn.execute(
                "SELECT to_title FROM redirects WHERE LOWER(from_title) = ? LIMIT 1", (t_clean.lower(),)
            ).fetchone()
            if red:
                row = conn.execute(
                    "SELECT * FROM pages WHERE LOWER(title) = ? LIMIT 1", (str(red[0]).lower(),)
                ).fetchone()

        cr_row = conn.execute(
            "SELECT * FROM creatures WHERE LOWER(name) = ? LIMIT 1",
            ((row["title"] if row else t_clean).lower(),),
        ).fetchone()

        if not row and not cr_row:
            # Fallback LIKE
            row = conn.execute(
                "SELECT * FROM pages WHERE LOWER(title) LIKE ? ORDER BY LENGTH(title) ASC LIMIT 1",
                (f"%{t_clean.lower()}%",),
            ).fetchone()
            if not row:
                return None

        creature_stats = None
        if cr_row:
            creature_stats = {
                "name": cr_row["name"],
                "tameable": bool(cr_row["is_tameable"]),
                "min_taming": cr_row["min_taming"],
                "control_slots": cr_row["control_slots"],
                "creature_class": cr_row["creature_class"] or "",
                "combat_type": cr_row["combat_type"] or "",
                "hits": cr_row["hits"],
                "min_dmg": cr_row["min_dmg"],
                "max_dmg": cr_row["max_dmg"],
                "armor": cr_row["armor"],
                "magic_resist": cr_row["magic_resist"],
                "slayer": cr_row["slayer"] or "",
                "gold_value": cr_row["gold_value"],
                "difficulty": cr_row["difficulty"],
                "location": cr_row["location"] or "",
                "abilities": cr_row["abilities"] or "",
            }

        sections: List[Dict[str, str]] = []
        if row and row["sections_json"]:
            try:
                parsed = json.loads(row["sections_json"])
                if isinstance(parsed, list):
                    sections = [
                        {"title": str(s.get("title") or s.get("heading") or ""), "content": str(s.get("content") or s.get("text") or "")}
                        for s in parsed
                        if isinstance(s, dict) and (s.get("content") or s.get("text"))
                    ]
            except Exception:
                sections = []

        # Articoli correlati basati sulla prima parola significativa del titolo
        page_title = row["title"] if row else cr_row["name"]
        first_word = next((w for w in re.findall(r"[A-Za-z]{4,}", page_title) if w.lower() not in ("the", "and", "with")), "")
        related: List[str] = []
        if first_word:
            rel_rows = conn.execute(
                "SELECT title FROM pages WHERE LOWER(title) LIKE ? AND LOWER(title) != ? ORDER BY title ASC LIMIT 8",
                (f"%{first_word.lower()}%", page_title.lower()),
            ).fetchall()
            related = [r[0] for r in rel_rows]

        return {
            "title": page_title,
            "categories": (row["categories"] or "") if row else "Creature",
            "summary": (row["summary"] or "") if row else "",
            "content": (row["content"] or "") if row else "",
            "sections": sections,
            "url": (row["url"] if row else cr_row["url"]) or f"https://wiki.uooutlands.com/{page_title.replace(' ', '_')}",
            "thumbnail_url": (row["thumbnail_url"] or "") if row else "",
            "updated_at": float(row["updated_at"]) if (row and row["updated_at"]) else 0.0,
            "creature_stats": creature_stats,
            "related": related,
        }
    finally:
        conn.close()


async def run_wiki_sync() -> Dict[str, Any]:
    """Esegue lo scraping completo della Wiki di UO Outlands in background."""
    if _SYNC_STATE["running"]:
        return {"ok": False, "error": "Aggiornamento già in corso", "sync": dict(_SYNC_STATE)}

    _SYNC_STATE["running"] = True
    _SYNC_STATE["last_started"] = time.time()
    _SYNC_STATE["last_error"] = ""
    try:
        from scripts.scrape_outlands_wiki import scrape_and_save_all
        await asyncio.to_thread(scrape_and_save_all)
        try:
            from outlands_wiki import clear_query_cache
            clear_query_cache()
        except Exception:
            pass
        st = _get_stats_sync()
        _SYNC_STATE["last_pages"] = st["pages"]
        _SYNC_STATE["last_finished"] = time.time()
        logger.info(f"✅ Sync Wiki Outlands completato: {st['pages']} pagine, {st['creatures']} creature.")
        return {"ok": True, "stats": st}
    except Exception as e:
        _SYNC_STATE["last_error"] = str(e)
        logger.error(f"❌ Errore sync Wiki Outlands: {e}")
        return {"ok": False, "error": str(e), "sync": dict(_SYNC_STATE)}
    finally:
        _SYNC_STATE["running"] = False


async def _auto_sync_loop() -> None:
    await asyncio.sleep(45)
    while True:
        try:
            hours = max(12, int(os.getenv("WIKI_AUTO_SYNC_HOURS", "168") or "168"))
            st = _get_stats_sync()
            age_hours = (time.time() - float(st["last_updated"] or 0.0)) / 3600.0
            if (st["pages"] == 0 or age_hours >= hours) and not _SYNC_STATE["running"]:
                logger.info(f"🔄 Auto-aggiornamento Wiki Outlands avviato (età DB: {age_hours:.1f}h, soglia: {hours}h)...")
                await run_wiki_sync()
        except Exception as e:
            logger.debug(f"Auto-sync loop Wiki: {e}")
        await asyncio.sleep(6 * 3600)


def register_wiki_routes(app: web.Application) -> None:
    global _AUTO_SYNC_LOOP_STARTED

    async def api_wiki_stats(_request: web.Request):
        stats = await asyncio.to_thread(_get_stats_sync)
        return web.json_response({"ok": True, **stats})

    async def api_wiki_browse(request: web.Request):
        q = (request.query.get("q") or "").strip()
        cat = (request.query.get("cat") or "all").strip().lower()
        try:
            page = int(request.query.get("page") or "1")
        except ValueError:
            page = 1
        try:
            limit = int(request.query.get("limit") or "24")
        except ValueError:
            limit = 24
        res = await asyncio.to_thread(_browse_sync, q, cat, page, limit)
        return web.json_response({"ok": True, **res})

    async def api_wiki_page(request: web.Request):
        title = (request.query.get("title") or "").strip()
        if not title:
            return web.json_response({"ok": False, "error": "Titolo mancante"}, status=400)
        page_data = await asyncio.to_thread(_get_page_sync, title)
        if not page_data:
            return web.json_response({"ok": False, "error": f"Pagina '{title}' non trovata"}, status=404)
        return web.json_response({"ok": True, "page": page_data})

    async def api_wiki_sync(_request: web.Request):
        global _SYNC_TASK
        if _SYNC_STATE["running"]:
            return web.json_response({"ok": True, "started": False, "message": "Aggiornamento già in corso...", "sync": dict(_SYNC_STATE)})
        _SYNC_TASK = asyncio.create_task(run_wiki_sync())
        return web.json_response({"ok": True, "started": True, "message": "Aggiornamento Wiki avviato in background!", "sync": dict(_SYNC_STATE)})

    async def _on_startup(_app: web.Application):
        global _AUTO_SYNC_LOOP_STARTED
        if not _AUTO_SYNC_LOOP_STARTED and os.getenv("WIKI_AUTO_SYNC", "1") != "0":
            _AUTO_SYNC_LOOP_STARTED = True
            asyncio.create_task(_auto_sync_loop())

    app.router.add_get("/api/uo/wiki/stats", api_wiki_stats)
    app.router.add_get("/api/uo/wiki/browse", api_wiki_browse)
    app.router.add_get("/api/uo/wiki/page", api_wiki_page)
    app.router.add_post("/api/uo/wiki/sync", api_wiki_sync)
    app.on_startup.append(_on_startup)
