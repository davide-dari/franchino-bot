"""
test_voice_new_commands.py - Test Suite per i nuovi comandi vocali
(top, segui/unsegui/seguite, quiz, aspect/dps/echo, alert gilda)
"""

import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from community_features import LiveMatchTracker
from uo_guild_utils import GuildAlertManager
from voice_new_commands import try_handle_new_voice_command


class TestVoiceNewCommands(unittest.IsolatedAsyncioTestCase):
    def _make_sink(self, guild_id: int = 123):
        player = SimpleNamespace(
            guild=SimpleNamespace(id=guild_id),
            text_channel=SimpleNamespace(id=456),
            speak_tts=AsyncMock(),
        )
        sink = SimpleNamespace(
            player=player,
            _notify_channel=AsyncMock(),
        )
        user = SimpleNamespace(id=789, display_name="Marco")
        return sink, user

    async def test_voice_top_and_quiz(self):
        sink, user = self._make_sink()
        with patch("central_hub.hub.get_top_songs", new=AsyncMock(return_value=[{"title": "Song X", "plays": 5}])), \
             patch("central_hub.hub.get_top_djs", new=AsyncMock(return_value=[{"user_name": "Marco", "plays": 5}])):
            handled = await try_handle_new_voice_command(sink, user, "mostra la classifica", "mostra la classifica")
        self.assertTrue(handled)
        sink._notify_channel.assert_called()

        sink._notify_channel.reset_mock()
        handled_q = await try_handle_new_voice_command(sink, user, "fammi un quiz di musica", "fammi un quiz di musica")
        self.assertTrue(handled_q)
        sink._notify_channel.assert_called()

    async def test_voice_follow_unfollow_list(self):
        sink, user = self._make_sink()
        with tempfile.TemporaryDirectory() as td:
            tr = LiveMatchTracker(storage_path=os.path.join(td, "t.json"))
            with patch("community_features.match_tracker", tr):
                self.assertTrue(await try_handle_new_voice_command(sink, user, "segui il Milan", "segui il milan"))
                self.assertEqual(tr.list_followed(123), ["milan"])
                self.assertTrue(await try_handle_new_voice_command(sink, user, "che squadre seguiamo", "che squadre seguiamo"))
                self.assertTrue(await try_handle_new_voice_command(sink, user, "smetti di seguire il Milan", "smetti di seguire il milan"))
                self.assertEqual(tr.list_followed(123), [])

    async def test_voice_uo_calculators_and_alerts(self):
        sink, user = self._make_sink()
        self.assertTrue(await try_handle_new_voice_command(sink, user, "calcola aspect da 0 a 5", "calcola aspect da 0 a 5"))
        self.assertTrue(await try_handle_new_voice_command(sink, user, "calcola dps 120 aspect 10 links 4", "calcola dps 120 aspect 10 links 4"))
        self.assertTrue(await try_handle_new_voice_command(sink, user, "calcola echo 2", "calcola echo 2"))

        with tempfile.TemporaryDirectory() as td:
            mgr = GuildAlertManager(storage_path=os.path.join(td, "a.json"))
            with patch("uo_guild_utils.guild_alerts", mgr):
                self.assertTrue(await try_handle_new_voice_command(sink, user, "timer gilda 30 minuti Boss Omni", "timer gilda 30 minuti boss omni"))
                self.assertEqual(len(mgr.list_alerts(123)), 1)
                self.assertTrue(await try_handle_new_voice_command(sink, user, "alert di gilda", "alert di gilda"))
                self.assertTrue(await try_handle_new_voice_command(sink, user, "attiva il reset society", "attiva il reset society"))
                self.assertEqual(len(mgr.list_alerts(123)), 2)
                self.assertTrue(await try_handle_new_voice_command(sink, user, "cancella alert gilda 1", "cancella alert gilda 1"))
                self.assertEqual(len(mgr.list_alerts(123)), 1)

    async def test_unmatched_phrase_returns_false(self):
        sink, user = self._make_sink()
        self.assertFalse(await try_handle_new_voice_command(sink, user, "metti una canzone tecno", "metti una canzone tecno"))
