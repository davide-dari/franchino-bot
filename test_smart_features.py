"""
test_smart_features.py - Test Suite per intelligenza avanzata e nuove funzionalità di Franchino
"""

from collections import deque
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

import smart_features
from web_ui import create_web_app


class TestSmartFeatures(unittest.IsolatedAsyncioTestCase):
    def _make_mock(self):
        vc = SimpleNamespace(
            is_connected=lambda: True,
            is_playing=lambda: False,
            channel=SimpleNamespace(name="PVM", members=[]),
        )
        player = SimpleNamespace(
            voice_client=vc,
            current=None,
            queue=deque(),
            volume=0.6,
            loop_mode="off",
            autoplay=False,
            audio_effect="off",
            eq_preset="normal",
            eq_gains={"bass": 0, "mid": 0, "treble": 0},
            _track_start_monotonic=0.0,
            is_playing=lambda: False,
            is_paused=lambda: False,
            get_favorites=lambda: [],
            set_eq=AsyncMock(return_value={"preset": "bass", "gains": {"bass": 8.0, "mid": -1.0, "treble": 1.0}}),
            text_channel=SimpleNamespace(id=1, send=AsyncMock()),
            source_manager=SimpleNamespace(resolve_url_or_query=AsyncMock(return_value=[])),
            add_songs=AsyncMock(),
            play_now=AsyncMock(),
            speak_tts=AsyncMock(),
        )
        guild = SimpleNamespace(id=42, name="Solo Noi", voice_client=vc, members=[])
        bot = SimpleNamespace(guilds=[guild], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: player)
        return bot, pm, player

    async def test_all_smart_endpoints_and_ai_actions(self):
        bot, pm, player = self._make_mock()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(smart_features, "USER_MEMORY_FILE", os.path.join(tmp, "mem.json")), \
                 patch.object(smart_features, "TIMERS_FILE", os.path.join(tmp, "timers.json")):
                app = create_web_app(bot, pm)
                async with TestClient(TestServer(app)) as client:
                    # 1. Memoria persistente via API e via /api/ask
                    r_mem = await client.post("/api/ask", json={
                        "text": "ricordati che gioco Tamer",
                        "user_id": "101",
                        "user_name": "Davide",
                        "speak": False,
                    })
                    self.assertEqual(r_mem.status, 200)
                    self.assertEqual((await r_mem.json())["intent"], "memory_save")
                    notes = (await (await client.get("/api/memory?user_id=101")).json())["notes"]
                    self.assertIn("gioco Tamer", notes)

                    # 2. Transcript stanza vocale & riepilogo via /api/ask
                    smart_features.record_transcript_line(42, "Davide", "Andiamo al dungeon Aegis")
                    r_tr = await client.post("/api/ask", json={"text": "cosa mi sono perso?", "user_id": "101", "user_name": "Davide"})
                    self.assertEqual(r_tr.status, 200)
                    self.assertIn("Aegis", (await r_tr.json())["reply"])

                    # 3. Timer via /api/ask + delete
                    r_tm = await client.post("/api/ask", json={"text": "metti un timer di 10 minuti pasta", "user_id": "101", "user_name": "Davide"})
                    self.assertEqual(r_tm.status, 200)
                    self.assertEqual((await r_tm.json())["intent"], "timer_set")
                    timers = (await (await client.get("/api/timers")).json())["timers"]
                    self.assertEqual(len(timers), 1)
                    await client.post("/api/timers/delete", json={"id": timers[0]["id"]})

                    # 4. Action-calling quiz & dado
                    rq = await client.post("/api/ask", json={"text": "lancia un quiz", "user_id": "101", "user_name": "Davide"})
                    self.assertEqual((await rq.json())["action"], "open_app_quiz")
                    rd = await client.post("/api/ask", json={"text": "tira un dado da 20", "user_id": "101", "user_name": "Davide"})
                    self.assertEqual((await rd.json())["intent"], "dice")

                    # 5. Mini-giochi
                    r_rps = await client.post("/api/games/rps", json={"choice": "sasso", "user_name": "Davide"})
                    self.assertEqual(r_rps.status, 200)
                    self.assertIn((await r_rps.json())["bot"], ("sasso", "carta", "forbici"))

                    r_t = await client.post("/api/games/teams", json={"players": ["A", "B", "C", "D"]})
                    self.assertEqual(r_t.status, 200)
                    td = await r_t.json()
                    self.assertEqual(len(td["team_a"]) + len(td["team_b"]), 4)

                    # 6. Statistiche overview + notifiche + EQ
                    r_st = await client.get("/api/stats/overview?user_id=101")
                    self.assertEqual(r_st.status, 200)
                    self.assertIn("ai_engine", await r_st.json())

                    smart_features.push_notification("Test", "Body", "info")
                    r_n = await client.get("/api/notifications/poll?since=0")
                    self.assertGreaterEqual(len((await r_n.json())["notifications"]), 1)

                    r_eq = await client.post("/api/audio/eq", json={"preset": "bass"})
                    self.assertEqual(r_eq.status, 200)
                    player.set_eq.assert_awaited_once()

                    # 7. HTML markers
                    html = await (await client.get("/")).text()
                    for marker in ("notifBtn", "timersDrawer", "statsDrawer", "eqPresets", "quizModeTabs", "guessSongInput"):
                        self.assertIn(marker, html)
