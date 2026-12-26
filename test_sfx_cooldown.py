import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp.test_utils import AioHTTPTestCase

import sfx_cooldown


class SfxCooldownUnitTests(unittest.TestCase):
    def setUp(self):
        sfx_cooldown.reset_sfx_cooldown()

    def tearDown(self):
        sfx_cooldown.reset_sfx_cooldown()

    def test_cooldown_blocks_then_expires_per_guild(self):
        allowed, rem, state = sfx_cooldown.check_sfx_cooldown("100", now=1000.0)
        self.assertTrue(allowed)
        self.assertEqual(rem, 0)
        self.assertFalse(state["active"])

        marked = sfx_cooldown.mark_sfx_used("100", cooldown_seconds=15.0, now=1000.0)
        self.assertTrue(marked["active"])
        self.assertEqual(marked["remaining_int"], 15)

        # Stessa gilda bloccata
        allowed2, rem2, state2 = sfx_cooldown.check_sfx_cooldown("100", now=1006.2)
        self.assertFalse(allowed2)
        self.assertEqual(rem2, 9)
        self.assertTrue(state2["active"])

        # Gilda diversa libera
        allowed_other, _, _ = sfx_cooldown.check_sfx_cooldown("200", now=1006.2)
        self.assertTrue(allowed_other)

        # Scaduto dopo 15s
        allowed3, rem3, state3 = sfx_cooldown.check_sfx_cooldown("100", now=1015.5)
        self.assertTrue(allowed3)
        self.assertEqual(rem3, 0)
        self.assertFalse(state3["active"])

    def test_format_messages(self):
        self.assertIn("1s", sfx_cooldown.format_cooldown_message(1))
        self.assertIn("secondo", sfx_cooldown.format_cooldown_message(1, voice=True))
        self.assertIn("secondi", sfx_cooldown.format_cooldown_message(8, voice=True))

    def test_html_has_animated_cooldown_markers(self):
        html_path = os.path.join(os.path.dirname(__file__), "web", "index.html")
        with open(html_path, "r", encoding="utf-8") as fh:
            html = fh.read()
        for marker in (
            "sfxCooldownBar",
            "sfxCooldownRing",
            "sfxCooldownFill",
            "citoTrayCooldownBar",
            "startSfxCooldown",
            "sfx-on-cooldown",
        ):
            self.assertIn(marker, html)


class SfxCooldownApiTests(AioHTTPTestCase):
    async def get_application(self):
        from web_ui import create_web_app

        sfx_cooldown.reset_sfx_cooldown()
        vc = SimpleNamespace(is_connected=lambda: True)
        self.guild = SimpleNamespace(id=777, name="TestGuild", members=[], voice_channels=[])
        self.player = SimpleNamespace(
            guild=self.guild,
            voice_client=vc,
            text_channel=None,
            play_sound_effect=AsyncMock(return_value="Airhorn"),
            speak_tts=AsyncMock(),
        )
        bot = SimpleNamespace(guilds=[self.guild], user=SimpleNamespace(id=999))
        pm = SimpleNamespace(get_player=lambda _g: self.player)
        with patch.dict(os.environ, {"DISCORD_AUTH_REQUIRED": "0", "SFX_COOLDOWN_SECONDS": "15"}):
            return create_web_app(bot, pm)

    async def asyncTearDown(self):
        sfx_cooldown.reset_sfx_cooldown()
        await super().asyncTearDown()

    async def test_api_sfx_enforces_cooldown_and_exposes_state(self):
        with patch.dict(os.environ, {"SFX_COOLDOWN_SECONDS": "15"}):
            r1 = await self.client.post("/api/sfx", json={"key": "airhorn", "guild_id": "777"})
            self.assertEqual(r1.status, 200)
            d1 = await r1.json()
            self.assertTrue(d1["ok"])
            self.assertTrue(d1["cooldown"]["active"])
            self.assertGreater(d1["cooldown"]["remaining"], 0)

            # GET /api/sfx riporta il timer attivo
            rg = await self.client.get("/api/sfx?guild_id=777")
            dg = await rg.json()
            self.assertTrue(dg["cooldown"]["active"])

            # Secondo tentativo immediato -> 429
            r2 = await self.client.post("/api/sfx", json={"key": "airhorn", "guild_id": "777"})
            self.assertEqual(r2.status, 429)
            d2 = await r2.json()
            self.assertFalse(d2["ok"])
            self.assertTrue(d2["cooldown"]["active"])

    async def test_citofono_send_sfx_respects_cooldown(self):
        with patch.dict(os.environ, {"SFX_COOLDOWN_SECONDS": "15"}):
            sfx_cooldown.mark_sfx_used("777", cooldown_seconds=15.0)
            r = await self.client.post(
                "/api/citofono/send_sfx",
                json={"key": "airhorn", "label": "Airhorn", "emoji": "📢", "target": "channel", "guild_id": "777"},
            )
            self.assertEqual(r.status, 429)
            d = await r.json()
            self.assertFalse(d["ok"])
            self.assertTrue(d["cooldown"]["active"])


class VoiceSfxCooldownTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        sfx_cooldown.reset_sfx_cooldown()

    def tearDown(self):
        sfx_cooldown.reset_sfx_cooldown()

    async def test_voice_sfx_command_blocked_by_cooldown(self):
        from voice_new_commands import try_handle_new_voice_command

        guild = SimpleNamespace(id=555)
        player = SimpleNamespace(
            guild=guild,
            voice_client=SimpleNamespace(is_connected=lambda: True),
            speak_tts=AsyncMock(),
        )
        sink = SimpleNamespace(player=player, _notify_channel=AsyncMock())
        sfx_cooldown.mark_sfx_used("555", cooldown_seconds=15.0)
        with patch("web_ui.find_and_play_sfx", new=AsyncMock(return_value="Airhorn")) as mock_play:
            handled = await try_handle_new_voice_command(
                sink=sink,
                user=SimpleNamespace(id=1, display_name="Mario"),
                command_part="avvia audio airhorn",
                cmd_lower="avvia audio airhorn",
            )
        self.assertTrue(handled)
        mock_play.assert_not_awaited()
        sink._notify_channel.assert_awaited()
        # speak_tts viene schedulato con create_task
        await __import__("asyncio").sleep(0)
        player.speak_tts.assert_awaited()


if __name__ == "__main__":
    unittest.main()
