"""
test_christmas.py - Test Suite per Auguri Festivi (Vigilia, Natale, Capodanno)
e UI Lettore Musicale (copertina grande HD + barra minutaggio in diretta)
"""

import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
import wave

from christmas_utils import (
    CHRISTMAS_CLASSICS,
    VIGILIA_CLASSICS,
    detect_holiday_wish,
    get_christmas_clip_path,
    get_christmas_greeting,
    get_newyear_clip_path,
    get_vigilia_clip_path,
    is_christmas_wish,
)
from sources import SongInfo, build_progress_bar
from voice_new_commands import try_handle_new_voice_command


class TestChristmasAndHolidays(unittest.IsolatedAsyncioTestCase):
    def test_detect_holiday_wish(self):
        self.assertEqual(detect_holiday_wish("Buona Vigilia di Natale Franchino!"), "vigilia")
        self.assertEqual(detect_holiday_wish("buon vigilia a tutti"), "vigilia")
        self.assertEqual(detect_holiday_wish("Buon Natale Franchino!"), "christmas")
        self.assertEqual(detect_holiday_wish("merry christmas ragazzi"), "christmas")
        self.assertEqual(detect_holiday_wish("buon anno a tutti!"), "newyear")
        self.assertEqual(detect_holiday_wish("felice anno nuovo 2027"), "newyear")
        self.assertEqual(detect_holiday_wish("buon capodanno!"), "newyear")
        self.assertEqual(detect_holiday_wish("buon 2027"), "newyear")
        self.assertIsNone(detect_holiday_wish("metti una canzone tecno"))

        # Compatibilità
        self.assertTrue(is_christmas_wish("buon natale"))
        self.assertTrue(is_christmas_wish("buona vigilia"))
        self.assertFalse(is_christmas_wish("buon anno"))

    def test_greeting_contains_user_name(self):
        g = get_christmas_greeting("Marco")
        self.assertIn("Marco", g)
        self.assertGreater(len(g), 20)

    def test_all_holiday_wavs_generated_valid(self):
        for key in CHRISTMAS_CLASSICS:
            out_key, title, path = get_christmas_clip_path(key)
            self.assertEqual(out_key, key)
            self.assertTrue(os.path.isfile(path))
            with wave.open(path, "rb") as wf:
                self.assertEqual(wf.getframerate(), 44100)
                self.assertGreater(wf.getnframes() / 44100.0, 5.0)

        for key in VIGILIA_CLASSICS:
            out_key, title, path = get_vigilia_clip_path(key)
            self.assertEqual(out_key, key)
            self.assertTrue(os.path.isfile(path))
            with wave.open(path, "rb") as wf:
                self.assertGreater(wf.getnframes() / 44100.0, 5.0)

        ny_key, ny_title, ny_path = get_newyear_clip_path()
        self.assertEqual(ny_key, "capodanno_medley")
        self.assertIn("Spumante", ny_title)
        self.assertTrue(os.path.isfile(ny_path))
        with wave.open(ny_path, "rb") as wf:
            # Almeno 45s tra spumante + Auld Lang Syne + Radetzky + Inno alla Gioia
            self.assertGreater(wf.getnframes() / 44100.0, 45.0)

    async def test_voice_commands_trigger_all_holidays(self):
        player = SimpleNamespace(
            guild=SimpleNamespace(id=1),
            text_channel=SimpleNamespace(id=2),
            voice_client=None,
            speak_tts=AsyncMock(),
        )
        sink = SimpleNamespace(player=player, _notify_channel=AsyncMock())
        user = SimpleNamespace(id=3, display_name="Davide")

        self.assertTrue(await try_handle_new_voice_command(sink, user, "buona vigilia", "buona vigilia"))
        self.assertIn("Vigilia", sink._notify_channel.call_args.kwargs["embed"].title)

        sink._notify_channel.reset_mock()
        self.assertTrue(await try_handle_new_voice_command(sink, user, "buon natale", "buon natale"))
        self.assertIn("Natale", sink._notify_channel.call_args.kwargs["embed"].title)

        sink._notify_channel.reset_mock()
        self.assertTrue(await try_handle_new_voice_command(sink, user, "buon anno", "buon anno"))
        self.assertIn("Buon Anno", sink._notify_channel.call_args.kwargs["embed"].title)


class TestNowPlayingCoverAndProgressBar(unittest.TestCase):
    def test_youtube_cover_fallback_and_large_image(self):
        s = SongInfo(
            title="Test Song",
            webpage_url="https://www.youtube.com/watch?v=GaXuMC_GHEE",
            duration=200,
            thumbnail=None,
        )
        self.assertEqual(s.cover_url, "https://i.ytimg.com/vi/GaXuMC_GHEE/hqdefault.jpg")
        embed = s.create_embed(elapsed_sec=60)
        self.assertEqual(embed.image.url, "https://i.ytimg.com/vi/GaXuMC_GHEE/hqdefault.jpg")
        self.assertTrue(any("Minutaggio" in f.name for f in embed.fields))

    def test_progress_bar_formatting(self):
        bar = build_progress_bar(90, 180, paused=False)
        self.assertIn("01:30", bar)
        self.assertIn("03:00", bar)
        self.assertIn("50%", bar)
        self.assertIn("🔘", bar)

        bar_paused = build_progress_bar(30, 120, paused=True)
        self.assertIn("⏸️", bar_paused)

        bar_live = build_progress_bar(45, 0, paused=False)
        self.assertIn("LIVE", bar_live)
