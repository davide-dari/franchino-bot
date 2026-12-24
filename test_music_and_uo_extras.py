"""
test_music_and_uo_extras.py - Test Suite per extra Musica/Audio e UO Outlands/Gaming
"""

from collections import deque
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

import music_and_uo_extras as m_uo
from web_ui import create_web_app


class TestMusicAndUOExtras(unittest.IsolatedAsyncioTestCase):
    def _make_mock(self):
        fake_song = SimpleNamespace(title="Queen - Bohemian Rhapsody", webpage_url="", duration=354, uploader="Queen", source_type="youtube", cover_url="")
        members = [
            SimpleNamespace(id=1, display_name="Davide", bot=False),
            SimpleNamespace(id=2, display_name="Marco", bot=False),
        ]
        vc = SimpleNamespace(
            is_connected=lambda: True,
            is_playing=lambda: True,
            channel=SimpleNamespace(name="PVM", members=members),
        )
        player = SimpleNamespace(
            voice_client=vc,
            current=fake_song,
            queue=deque(),
            volume=0.6,
            loop_mode="off",
            autoplay=False,
            audio_effect="off",
            _track_start_monotonic=0.0,
            is_playing=lambda: True,
            is_paused=lambda: False,
            get_favorites=lambda: [],
            set_volume=AsyncMock(),
            skip=AsyncMock(),
            stop=AsyncMock(),
            text_channel=SimpleNamespace(id=1, send=AsyncMock()),
            source_manager=SimpleNamespace(resolve_url_or_query=AsyncMock(return_value=[])),
            add_songs=AsyncMock(),
            play_now=AsyncMock(),
            speak_tts=AsyncMock(),
        )
        guild = SimpleNamespace(id=555, name="Solo Noi", voice_client=vc, members=members)
        bot = SimpleNamespace(guilds=[guild], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: player)
        return bot, pm, player

    def test_lrc_parser(self):
        lines = m_uo._parse_lrc("[00:12.50] Is this the real life?\n[01:02.00] Mama")
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["time"], 12.5)
        self.assertEqual(lines[1]["time"], 62.0)

    async def test_all_music_and_uo_endpoints(self):
        bot, pm, player = self._make_mock()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(m_uo, "LOOT_FILE", os.path.join(tmp, "loot.json")), \
                 patch.object(m_uo, "SPAWNS_FILE", os.path.join(tmp, "spawns.json")), \
                 patch.object(m_uo, "NOTES_FILE", os.path.join(tmp, "notes.json")):
                app = create_web_app(bot, pm)
                async with TestClient(TestServer(app)) as client:
                    # 1. Lyrics (mock LRCLIB)
                    fake_res = {"ok": True, "track": "Bohemian Rhapsody", "artist": "Queen", "synced": [{"time": 0, "text": "Is this the real life?"}], "plain": ""}
                    with patch.object(m_uo, "fetch_lyrics_lrclib", new=AsyncMock(return_value=fake_res)):
                        rl = await client.get("/api/music/lyrics")
                        self.assertEqual(rl.status, 200)
                        self.assertEqual((await rl.json())["artist"], "Queen")

                    # 2. Sleep timer set / get / cancel
                    rs = await client.post("/api/music/sleep", json={"minutes": 30, "user_name": "Davide"})
                    self.assertEqual(rs.status, 200)
                    self.assertTrue((await rs.json())["active"])
                    rc = await client.post("/api/music/sleep/cancel", json={})
                    self.assertFalse((await rc.json())["active"])

                    # 3. Vote-Skip (2 humans -> needed=2)
                    rv1 = await (await client.post("/api/music/voteskip", json={"user_name": "Davide"})).json()
                    self.assertFalse(rv1["skipped"])
                    self.assertEqual(rv1["count"], 1)
                    self.assertEqual(rv1["needed"], 2)
                    rv2 = await (await client.post("/api/music/voteskip", json={"user_name": "Marco"})).json()
                    self.assertTrue(rv2["skipped"])
                    player.skip.assert_awaited_once()

                    # 4. Split Loot CRUD
                    rloot = await (await client.post("/api/uo/loot", json={"dungeon": "Pulma", "gold": 100000, "items_value": 20000, "players": 4})).json()
                    self.assertTrue(rloot["ok"])
                    self.assertEqual(rloot["entry"]["per_player"], 30000)
                    await client.post("/api/uo/loot/delete", json={"id": rloot["entry"]["id"]})
                    self.assertEqual(len((await (await client.get("/api/uo/loot")).json())["entries"]), 0)

                    # 5. Spawn Timers CRUD
                    rsp = await (await client.post("/api/uo/spawns", json={"label": "Aegis Boss", "minutes": 60, "emoji": "🐉"})).json()
                    self.assertTrue(rsp["ok"])
                    await client.post("/api/uo/spawns/delete", json={"id": rsp["spawn"]["id"]})
                    self.assertEqual(len((await (await client.get("/api/uo/spawns")).json())["spawns"]), 0)

                    # 6. Guild Notes CRUD
                    rn = await (await client.post("/api/uo/notes", json={"title": "Spot", "body": "Inferno lvl 2", "category": "Farming"})).json()
                    self.assertTrue(rn["ok"])
                    await client.post("/api/uo/notes/delete", json={"id": rn["note"]["id"]})
                    self.assertEqual(len((await (await client.get("/api/uo/notes")).json())["notes"]), 0)

                    # 7. HTML markers
                    html = await (await client.get("/")).text()
                    for marker in ("lyricsCard", "sleepBar", "btnVoteSkip", "uo-loot", "uo-spawns", "uo-notes"):
                        self.assertIn(marker, html)
