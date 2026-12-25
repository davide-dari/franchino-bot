"""
test_discord_auth.py - Test Suite per Discord OAuth2 e avatar utente nella Web App
"""

from collections import deque
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

import discord_auth
from web_ui import create_web_app


class TestDiscordAuth(unittest.IsolatedAsyncioTestCase):
    def _make_mock(self):
        member = SimpleNamespace(
            id=123456789012345678,
            display_name="Davide",
            name="davide",
            bot=False,
            avatar="abc123hash",
            display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatars/123456789012345678/abc123hash.png?size=128"),
            voice=SimpleNamespace(self_mute=False, mute=False, self_deaf=False, deaf=False),
        )
        vc = SimpleNamespace(
            is_connected=lambda: True,
            is_playing=lambda: False,
            channel=SimpleNamespace(name="PVM", members=[member]),
        )
        player = SimpleNamespace(
            voice_client=vc, current=None, queue=deque(), volume=0.5,
            loop_mode="off", autoplay=False, audio_effect="off",
            _track_start_monotonic=0.0,
            is_playing=lambda: False, is_paused=lambda: False,
            get_favorites=lambda: [],
            text_channel=SimpleNamespace(id=1, send=AsyncMock()),
            source_manager=SimpleNamespace(resolve_url_or_query=AsyncMock(return_value=[])),
            add_songs=AsyncMock(),
        )
        guild = SimpleNamespace(id=99, name="Solo Noi", voice_client=vc, members=[member])
        bot = SimpleNamespace(guilds=[guild], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: player)
        return bot, pm

    def test_avatar_url_and_session_signing(self):
        self.assertTrue(discord_auth.build_discord_avatar_url("42", "xyz").endswith("/42/xyz.png?size=128"))
        self.assertTrue(discord_auth.build_discord_avatar_url("42", "a_xyz").endswith("/42/a_xyz.gif?size=128"))
        self.assertIn("embed/avatars/", discord_auth.build_discord_avatar_url("42", None))

        payload = {"id": "42", "name": "Davide", "username": "dav", "avatar_url": "https://x/y.png", "exp": time.time() + 60}
        tok = discord_auth.sign_session(payload)
        self.assertEqual(discord_auth.verify_session(tok)["id"], "42")
        self.assertIsNone(discord_auth.verify_session(tok + "tampered"))

        expired = {**payload, "exp": time.time() - 10}
        self.assertIsNone(discord_auth.verify_session(discord_auth.sign_session(expired)))

    async def test_oauth_endpoints_and_state_avatars(self):
        bot, pm = self._make_mock()
        app = create_web_app(bot, pm)
        async with TestClient(TestServer(app)) as client:
            # 1. /api/state contiene avatar su members e voice_members
            st = await (await client.get("/api/state")).json()
            self.assertIn("cdn.discordapp.com/avatars/", st["members"][0]["avatar"])
            self.assertIn("cdn.discordapp.com/avatars/", st["voice_members"][0]["avatar"])

            # 2. /api/me non autenticato
            me = await (await client.get("/api/me")).json()
            self.assertFalse(me["authenticated"])

            # 3. /api/me con cookie valido firmato
            tok = discord_auth.sign_session({
                "id": "123456789012345678",
                "name": "Davide",
                "username": "davide_u",
                "avatar_url": "https://cdn.discordapp.com/avatars/123456789012345678/abc.png?size=128",
                "exp": time.time() + 3600,
            })
            client.session.cookie_jar.update_cookies({discord_auth.SESSION_COOKIE: tok})
            me2 = await (await client.get("/api/me")).json()
            self.assertTrue(me2["authenticated"])
            self.assertEqual(me2["user"]["name"], "Davide")

            # 4. Logout
            lo = await client.post("/auth/logout")
            self.assertEqual(lo.status, 200)

            # 5. Redirect /auth/discord quando configurato vs non configurato
            with patch.dict("os.environ", {"DISCORD_CLIENT_ID": "", "DISCORD_CLIENT_SECRET": ""}, clear=False):
                r_nc = await client.get("/auth/discord", allow_redirects=False)
                self.assertEqual(r_nc.status, 302)
                self.assertIn("auth_error=not_configured", r_nc.headers["Location"])

            with patch.dict("os.environ", {"DISCORD_CLIENT_ID": "111222", "DISCORD_CLIENT_SECRET": "sec333"}, clear=False):
                r_ok = await client.get("/auth/discord", allow_redirects=False)
                self.assertEqual(r_ok.status, 302)
                self.assertIn("discord.com/oauth2/authorize", r_ok.headers["Location"])
                self.assertIn("scope=identify", r_ok.headers["Location"])
                self.assertIn(discord_auth.STATE_COOKIE, r_ok.cookies)

            # 6. HTML markers
            html = await (await client.get("/")).text()
            for marker in ("userPillAvatar", "discordLoginBtn", "modalUserAvatar", "syncDiscordSession"):
                self.assertIn(marker, html)

    async def test_oauth_gate_blocks_when_configured_and_unlocks(self):
        bot, pm = self._make_mock()
        app = create_web_app(bot, pm)
        with patch.dict("os.environ", {"DISCORD_CLIENT_ID": "111222", "DISCORD_CLIENT_SECRET": "sec333"}, clear=False):
            async with TestClient(TestServer(app)) as client:
                # Non autenticato -> 401 con pagina di login Discord
                r = await client.get("/")
                self.assertEqual(r.status, 401)
                page = await r.text()
                self.assertIn("Accedi con Discord", page)
                self.assertNotIn("ai-shell", page)

                # API bloccate con 401
                r_api = await client.get("/api/state")
                self.assertEqual(r_api.status, 401)

                # Asset pubblici accessibili
                r_logo = await client.get("/assets/franchino.jpg")
                self.assertEqual(r_logo.status, 200)

                # Con cookie firmato valido -> accesso consentito
                tok = discord_auth.sign_session({
                    "id": "123456789012345678",
                    "name": "Davide",
                    "username": "davide_u",
                    "avatar_url": "https://cdn.discordapp.com/avatars/123456789012345678/abc.png?size=128",
                    "exp": time.time() + 3600,
                })
                client.session.cookie_jar.update_cookies({discord_auth.SESSION_COOKIE: tok})
                r_ok = await client.get("/")
                self.assertEqual(r_ok.status, 200)
                self.assertIn("ai-shell", await r_ok.text())
                r_api_ok = await client.get("/api/state")
                self.assertEqual(r_api_ok.status, 200)
