"""
test_wrapped.py - Test Suite per Franchino Wrapped Annuale (Server & Utente)
"""

import os
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import central_hub as hub_mod
from voice_new_commands import try_handle_new_voice_command
from wrapped_utils import build_wrapped_embed_and_voice, format_listen_time


class TestWrappedStats(unittest.IsolatedAsyncioTestCase):
    async def test_wrapped_year_boundaries_user_and_server(self):
        with tempfile.TemporaryDirectory() as td:
            orig_data = hub_mod.DATA_DIR
            orig_sql = hub_mod.SQLITE_PATH
            orig_pg = hub_mod.HAS_ASYNCPG
            try:
                hub_mod.DATA_DIR = td
                hub_mod.SQLITE_PATH = os.path.join(td, "wrapped.db")
                hub_mod.HAS_ASYNCPG = False

                h = hub_mod.CentralKnowledgeHub()
                await h.initialize()

                # Inserisci ascolti con date esplicite (fine 2026 vs dal 1° gennaio 2027)
                conn = sqlite3.connect(hub_mod.SQLITE_PATH)
                cur = conn.cursor()
                rows = [
                    ("2026-12-31 23:55:00", "g1", "u1", "Marco", "Old Song 2026", "https://yt/0", "youtube", 180),
                    ("2027-01-01 00:05:00", "g1", "u1", "Marco", "Track Alpha", "https://yt/a", "youtube", 200),
                    ("2027-01-15 23:10:00", "g1", "u1", "Marco", "Track Alpha", "https://yt/a", "youtube", 200),
                    ("2027-02-03 23:30:00", "g1", "u2", "Luca", "Track Beta", "https://sc/b", "soundcloud", 240),
                ]
                cur.executemany(
                    "INSERT INTO song_history (played_at, guild_id, user_id, user_name, title, webpage_url, source_type, duration_sec) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
                    rows,
                )
                conn.commit()
                conn.close()

                # Wrapped 2027 Server (non deve includere Old Song 2026!)
                srv = await h.get_wrapped_stats("g1", year=2027, user_id=None)
                self.assertEqual(srv["total_plays"], 3)
                self.assertEqual(srv["total_seconds"], 640)
                self.assertEqual(srv["unique_tracks"], 2)
                self.assertEqual(srv["unique_users"], 2)
                self.assertEqual(srv["top_songs"][0]["title"], "Track Alpha")
                self.assertEqual(srv["top_songs"][0]["plays"], 2)
                self.assertEqual(srv["top_djs"][0]["user_name"], "Marco")
                self.assertEqual(srv["top_month"]["month"], 1)
                self.assertEqual(srv["top_hour"]["hour"], 23)
                self.assertEqual(srv["top_source"]["source_type"], "youtube")

                embed_srv, voice_srv = build_wrapped_embed_and_voice(srv, "Solo Noi", is_server=True)
                self.assertIn("Wrapped 2027", embed_srv.title)
                self.assertIn("Track Alpha", voice_srv)

                # Wrapped 2027 Utente u1
                usr = await h.get_wrapped_stats("g1", year=2027, user_id="u1")
                self.assertEqual(usr["total_plays"], 2)
                self.assertEqual(usr["total_seconds"], 400)
                embed_usr, voice_usr = build_wrapped_embed_and_voice(usr, "Marco", is_server=False)
                self.assertIn("Marco", embed_usr.title)
                self.assertIn("Track Alpha", voice_usr)

                # Anno vuoto (es. 2028) mostra messaggio con riferimento 1° gennaio
                empty = await h.get_wrapped_stats("g1", year=2028, user_id=None)
                embed_e, _ = build_wrapped_embed_and_voice(empty, "Solo Noi", is_server=True)
                self.assertIn("1° gennaio", embed_e.description)
            finally:
                hub_mod.DATA_DIR = orig_data
                hub_mod.SQLITE_PATH = orig_sql
                hub_mod.HAS_ASYNCPG = orig_pg

    def test_format_listen_time(self):
        self.assertEqual(format_listen_time(45), "45 sec")
        self.assertEqual(format_listen_time(180), "3 min")
        self.assertEqual(format_listen_time(3600), "1 ora")
        self.assertEqual(format_listen_time(3900), "1 ora e 5 min")

    async def test_voice_wrapped_command(self):
        player = SimpleNamespace(
            guild=SimpleNamespace(id=1, name="Solo Noi"),
            text_channel=SimpleNamespace(id=2),
            speak_tts=AsyncMock(),
        )
        sink = SimpleNamespace(player=player, _notify_channel=AsyncMock())
        user = SimpleNamespace(id=3, display_name="Davide")
        fake_stats = {
            "year": 2027,
            "total_plays": 10,
            "total_seconds": 1800,
            "unique_tracks": 5,
            "unique_users": 2,
            "top_songs": [{"title": "Magia Track", "plays": 4, "seconds": 720, "webpage_url": ""}],
            "top_djs": [{"user_id": "3", "user_name": "Davide", "plays": 10, "seconds": 1800}],
            "top_month": {"month": 1, "plays": 10},
            "top_source": {"source_type": "youtube", "plays": 10},
            "top_hour": {"hour": 22, "plays": 6},
        }
        with patch("central_hub.hub.get_wrapped_stats", new=AsyncMock(return_value=fake_stats)):
            self.assertTrue(await try_handle_new_voice_command(sink, user, "wrapped del server 2027", "wrapped del server 2027"))
        sink._notify_channel.assert_called_once()
        self.assertIn("Wrapped 2027", sink._notify_channel.call_args.kwargs["embed"].title)
