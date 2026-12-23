"""
test_intros_and_cookies.py - Test Suite per Validazione Cookie YouTube e Intro Vocali Audio
"""

import os
import tempfile
import time
import unittest

import player as player_mod
from sources import _find_cookie_file, validate_youtube_cookies_file
import sources as sources_mod


class TestYouTubeCookieValidation(unittest.TestCase):
    def _write_cookies(self, tmpdir: str, lines) -> str:
        p = os.path.join(tmpdir, "cookies.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("# Netscape HTTP Cookie File\n")
            for ln in lines:
                f.write(ln + "\n")
        return p

    def test_missing_or_empty(self):
        ok, _ = validate_youtube_cookies_file("/non/esiste/cookies.txt")
        self.assertFalse(ok)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "empty.txt")
            open(p, "w").close()
            ok, _ = validate_youtube_cookies_file(p)
            self.assertFalse(ok)

    def test_socs_only_rejected(self):
        future = int(time.time()) + 36000
        with tempfile.TemporaryDirectory() as td:
            p = self._write_cookies(td, [
                f".youtube.com\tTRUE\t/\tTRUE\t{future}\tSOCS\tABC",
                f".youtube.com\tTRUE\t/\tTRUE\t{future}\t__Secure-BUCKET\tXYZ",
            ])
            ok, reason = validate_youtube_cookies_file(p)
            self.assertFalse(ok)
            self.assertIn("nessun cookie di autenticazione", reason)

    def test_missing_login_info_rejected(self):
        future = int(time.time()) + 36000
        with tempfile.TemporaryDirectory() as td:
            p = self._write_cookies(td, [
                f".youtube.com\tTRUE\t/\tTRUE\t{future}\t__Secure-3PSID\tABC",
            ])
            ok, reason = validate_youtube_cookies_file(p)
            self.assertFalse(ok)
            self.assertIn("LOGIN_INFO", reason)

    def test_expired_auth_rejected(self):
        past = int(time.time()) - 3600
        with tempfile.TemporaryDirectory() as td:
            p = self._write_cookies(td, [
                f".youtube.com\tTRUE\t/\tTRUE\t{past}\tLOGIN_INFO\tABC",
                f".youtube.com\tTRUE\t/\tTRUE\t{past}\t__Secure-3PSID\tXYZ",
            ])
            ok, reason = validate_youtube_cookies_file(p)
            self.assertFalse(ok)
            self.assertIn("scaduti", reason)

    def test_valid_cookies_accepted(self):
        future = int(time.time()) + 36000
        with tempfile.TemporaryDirectory() as td:
            p = self._write_cookies(td, [
                f".youtube.com\tTRUE\t/\tTRUE\t{future}\tLOGIN_INFO\tABC",
                f".youtube.com\tTRUE\t/\tTRUE\t{future}\t__Secure-3PSID\tXYZ",
            ])
            ok, reason = validate_youtube_cookies_file(p)
            self.assertTrue(ok)
            self.assertEqual(reason, "ok")

    def test_find_cookie_file_supports_singular_and_hot_reload(self):
        future = int(time.time()) + 36000
        with tempfile.TemporaryDirectory() as td:
            orig_candidates = sources_mod.COOKIE_FILE_CANDIDATES
            cookie_singular = os.path.join(td, "cookie.txt")
            try:
                sources_mod.COOKIE_FILE_CANDIDATES = (cookie_singular,)
                self.assertIsNone(_find_cookie_file())
                with open(cookie_singular, "w", encoding="utf-8") as f:
                    f.write(
                        "# Netscape HTTP Cookie File\n"
                        f".youtube.com\tTRUE\t/\tTRUE\t{future}\tLOGIN_INFO\tABC\n"
                        f".youtube.com\tTRUE\t/\tTRUE\t{future}\t__Secure-3PSID\tXYZ\n"
                    )
                self.assertEqual(_find_cookie_file(), cookie_singular)

                sm = sources_mod.SourceManager()
                sm._cookies_enabled = False
                sm._cookies_explicitly_disabled = True
                sm._cookies_mtime = 0.0
                sm._refresh_cookies_if_updated()
                self.assertTrue(sm._cookies_enabled)
                self.assertEqual(sm._cookies_path, cookie_singular)
            finally:
                sources_mod.COOKIE_FILE_CANDIDATES = orig_candidates


class TestAudioIntroFiles(unittest.TestCase):
    def test_get_and_remove_audio_intro(self):
        with tempfile.TemporaryDirectory() as td:
            orig = player_mod.USER_INTROS_DIR
            try:
                player_mod.USER_INTROS_DIR = td
                self.assertIsNone(player_mod.get_audio_intro_path(1, 2))
                fp = os.path.join(td, "1_2.mp3")
                with open(fp, "wb") as f:
                    f.write(b"ID3" + b"\x00" * 200)
                self.assertEqual(player_mod.get_audio_intro_path(1, 2), fp)
                self.assertEqual(player_mod.remove_audio_intro_files(1, 2), 1)
                self.assertIsNone(player_mod.get_audio_intro_path(1, 2))
            finally:
                player_mod.USER_INTROS_DIR = orig
