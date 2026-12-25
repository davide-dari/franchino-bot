"""
test_citofono.py - Test Suite per Citofono (vocale/testo), menu utente DM/sposta e icone Discord
"""

from collections import deque
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

import citofono
from web_ui import create_web_app


class TestCitofonoAndMemberActions(unittest.IsolatedAsyncioTestCase):
    def _make_mock(self):
        target_ch = SimpleNamespace(id=200, name="AFK")
        member = SimpleNamespace(
            id=111,
            display_name="Marco",
            name="marco",
            bot=False,
            avatar=None,
            display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/1.png"),
            voice=SimpleNamespace(self_mute=True, mute=False, self_deaf=False, deaf=False),
            send=AsyncMock(),
            move_to=AsyncMock(),
        )
        vc = SimpleNamespace(
            is_connected=lambda: True,
            is_playing=lambda: False,
            channel=SimpleNamespace(id=100, name="PVM", members=[member]),
        )
        player = SimpleNamespace(
            voice_client=vc, current=None, queue=deque(), volume=0.6,
            loop_mode="off", autoplay=False, audio_effect="off",
            _track_start_monotonic=0.0,
            is_playing=lambda: False, is_paused=lambda: False,
            get_favorites=lambda: [],
            text_channel=SimpleNamespace(id=1, send=AsyncMock()),
            source_manager=SimpleNamespace(resolve_url_or_query=AsyncMock(return_value=[])),
            add_songs=AsyncMock(),
            speak_tts=AsyncMock(),
        )
        guild = SimpleNamespace(
            id=99, name="Solo Noi", voice_client=vc,
            members=[member], voice_channels=[vc.channel, target_ch],
        )
        bot = SimpleNamespace(guilds=[guild], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: player)
        return bot, pm, player, member

    def test_pcm_to_wav(self):
        wav = citofono.pcm48k_stereo_to_wav(b"\x00\x00" * 4000)
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertIn(b"WAVE", wav[:16])

    async def test_citofono_and_voice_member_actions(self):
        bot, pm, player, member = self._make_mock()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(citofono, "CITOFONO_DIR", tmp), \
                 patch.object(citofono, "CITOFONO_INDEX", os.path.join(tmp, "index.json")):
                app = create_web_app(bot, pm)
                async with TestClient(TestServer(app)) as client:
                    # 1. /api/state include voice_channels
                    st = await (await client.get("/api/state")).json()
                    self.assertEqual(len(st["voice_channels"]), 2)

                    # 2. Citofono testo al canale
                    rt = await (await client.post("/api/citofono/send_text", json={
                        "text": "Arrivo tra 5 minuti!",
                        "target": "channel",
                        "user_id": "10",
                        "user_name": "Davide",
                    })).json()
                    self.assertTrue(rt["ok"])
                    mid = rt["entry"]["id"]

                    msgs = (await (await client.get("/api/citofono/messages")).json())["messages"]
                    self.assertEqual(len(msgs), 1)
                    self.assertEqual(msgs[0]["text"], "Arrivo tra 5 minuti!")

                    # 3. Citofono vocale upload + serve + delete
                    form = FormData()
                    form.add_field("user_id", "10")
                    form.add_field("user_name", "Davide")
                    form.add_field("target", "111")
                    form.add_field("file", b"RIFFfakewav", filename="nota.wav", content_type="audio/wav")
                    rv = await (await client.post("/api/citofono/send_voice", data=form)).json()
                    self.assertTrue(rv["ok"])
                    ra = await client.get(rv["entry"]["audio_url"])
                    self.assertEqual(ra.status, 200)
                    await client.post("/api/citofono/delete", json={"id": rv["entry"]["id"]})
                    await client.post("/api/citofono/delete", json={"id": mid})

                    # 4. DM & Move utente connesso
                    rdm = await (await client.post("/api/voice/dm", json={
                        "target_id": "111", "text": "Sei online?", "user_name": "Davide",
                    })).json()
                    self.assertTrue(rdm["ok"])
                    self.assertTrue(rdm["sent_dm"])
                    member.send.assert_awaited()

                    rmv = await (await client.post("/api/voice/move", json={
                        "target_id": "111", "channel_id": "200", "user_name": "Davide",
                    })).json()
                    self.assertTrue(rmv["ok"])
                    self.assertEqual(rmv["channel_name"], "AFK")
                    member.move_to.assert_awaited_once()

                    # 5. HTML markers (hub Citofono + Suoni unificato)
                    html = await (await client.get("/")).text()
                    for marker in (
                        "screen-citofono", "citoMainTabs", "citoPaneMessages", "citoPaneSounds",
                        "citoTargetsStrip", "citoQuickSfx", "citoRecBtn", "sfxTabs",
                        "sfxCustomSection", "sfxBaseSection", "memberActionModal",
                        "_discordVoiceIcon", "citoMessagesList",
                    ):
                        self.assertIn(marker, html)
                    self.assertNotIn('id="screen-sfx"', html)
