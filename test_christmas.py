"""
test_christmas.py - Test Suite per Auguri di Natale & Spezzoni Classici Natalizi
"""

import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
import wave

from christmas_utils import (
    CHRISTMAS_CLASSICS,
    get_christmas_clip_path,
    get_christmas_greeting,
    is_christmas_wish,
    play_christmas_response,
)
from voice_new_commands import try_handle_new_voice_command


class TestChristmasFeature(unittest.IsolatedAsyncioTestCase):
    def test_is_christmas_wish(self):
        self.assertTrue(is_christmas_wish("Buon Natale Franchino!"))
        self.assertTrue(is_christmas_wish("tanti auguri di natale a tutti"))
        self.assertTrue(is_christmas_wish("merry christmas ragazzi"))
        self.assertTrue(is_christmas_wish("buone feste"))
        self.assertFalse(is_christmas_wish("metti una canzone tecno"))

    def test_greeting_contains_user_name(self):
        g = get_christmas_greeting("Marco")
        self.assertIn("Marco", g)
        self.assertGreater(len(g), 20)

    def test_all_classic_wavs_generated_valid(self):
        for key in CHRISTMAS_CLASSICS:
            out_key, title, path = get_christmas_clip_path(key)
            self.assertEqual(out_key, key)
            self.assertTrue(len(title) > 0)
            self.assertTrue(os.path.isfile(path))
            self.assertGreater(os.path.getsize(path), 50000)
            with wave.open(path, "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getframerate(), 44100)
                self.assertGreater(wf.getnframes() / 44100.0, 5.0)

    async def test_voice_command_triggers_christmas(self):
        player = SimpleNamespace(
            guild=SimpleNamespace(id=1),
            text_channel=SimpleNamespace(id=2),
            voice_client=None,
            speak_tts=AsyncMock(),
        )
        sink = SimpleNamespace(player=player, _notify_channel=AsyncMock())
        user = SimpleNamespace(id=3, display_name="Davide")

        handled = await try_handle_new_voice_command(sink, user, "buon natale", "buon natale")
        self.assertTrue(handled)
        sink._notify_channel.assert_called_once()
        kwargs = sink._notify_channel.call_args.kwargs
        self.assertIn("embed", kwargs)
        self.assertIn("Natale", kwargs["embed"].title)
