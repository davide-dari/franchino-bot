"""
test_personal_dj_and_capabilities.py - Test Suite per DJ Personale & Registro Dinamico Funzionalità
"""

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from capabilities import (
    build_capabilities_embed_and_voice,
    discover_extra_commands,
    is_capabilities_question,
)
from personal_dj import (
    build_recommendation_query,
    build_taste_profile,
    detect_personal_dj_mode,
    extract_artist_and_genre,
    play_personalized_music,
)
from router import FranchinoRouter
from voice_new_commands import try_handle_new_voice_command


class TestPersonalDJ(unittest.IsolatedAsyncioTestCase):
    def test_detect_personal_dj_mode(self):
        self.assertEqual(detect_personal_dj_mode("metti una canzone che mi piace"), "song")
        self.assertEqual(detect_personal_dj_mode("consigliami una canzone"), "song")
        self.assertEqual(detect_personal_dj_mode("metti un genere che ascolto di frequente"), "genre")
        self.assertEqual(detect_personal_dj_mode("metti una playlist che mi potrebbe piacere"), "playlist")
        self.assertEqual(detect_personal_dj_mode("fammi una playlist per me"), "playlist")
        self.assertIsNone(detect_personal_dj_mode("metti caparezza fuori dal tunnel"))

    def test_extract_artist_and_genre(self):
        artist, genre = extract_artist_and_genre("Caparezza - Fuori Dal Tunnel (Official Video)")
        self.assertEqual(artist, "Caparezza")
        self.assertEqual(genre, "rap")

        artist2, genre2 = extract_artist_and_genre("Ricky Le Roy - Metempsicosi Techno Set")
        self.assertEqual(artist2, "Ricky Le Roy")
        self.assertEqual(genre2, "techno")

    def test_taste_profile_and_recommendation_queries(self):
        history = [
            {"title": "Caparezza - Fuori Dal Tunnel", "webpage_url": "https://yt/1"},
            {"title": "Caparezza - Vengo Dalla Luna", "webpage_url": "https://yt/2"},
            {"title": "Salmo - 90min (Official Video)", "webpage_url": "https://yt/3"},
        ]
        profile = build_taste_profile(history)
        self.assertEqual(profile["top_artists"][0], "Caparezza")
        self.assertEqual(profile["top_genres"][0], "rap")

        q_song, _ = build_recommendation_query(profile, mode="song")
        self.assertTrue(any(a in q_song for a in profile["top_artists"]))
        q_genre, _ = build_recommendation_query(profile, mode="genre")
        self.assertIn("rap", q_genre.lower())
        q_pl, _ = build_recommendation_query(profile, mode="playlist")
        self.assertIn("playlist", q_pl.lower())

        # Profilo vuoto usa firma Franchino
        q_empty, _ = build_recommendation_query(build_taste_profile([]), mode="song")
        self.assertIn("progressive", q_empty.lower())

    async def test_play_personalized_music_and_voice_trigger(self):
        fake_song = SimpleNamespace(title="Caparezza - Ti Fa Stare Bene", webpage_url="https://yt/4", duration=240)
        player = SimpleNamespace(
            guild=SimpleNamespace(id=1, name="Solo Noi"),
            text_channel=SimpleNamespace(id=2),
            voice_client=SimpleNamespace(is_connected=lambda: True),
            source_manager=SimpleNamespace(resolve_url_or_query=AsyncMock(return_value=[fake_song])),
            add_songs=AsyncMock(),
            speak_tts=AsyncMock(),
        )
        sink = SimpleNamespace(player=player, _notify_channel=AsyncMock())
        user = SimpleNamespace(id=99, display_name="Marco")

        history = [{"title": "Caparezza - Fuori Dal Tunnel", "webpage_url": "https://yt/1"}]
        with patch("central_hub.hub.get_user_song_history", new=AsyncMock(return_value=history)):
            handled = await try_handle_new_voice_command(
                sink, user, "metti una canzone che mi piace", "metti una canzone che mi piace"
            )
        self.assertTrue(handled)
        player.add_songs.assert_awaited_once()
        sink._notify_channel.assert_called_once()


class TestCapabilitiesRegistry(unittest.IsolatedAsyncioTestCase):
    def test_is_capabilities_question(self):
        self.assertTrue(is_capabilities_question("Franchino che cosa sai fare?"))
        self.assertTrue(is_capabilities_question("cosa sai fare"))
        self.assertTrue(is_capabilities_question("elenca le tue funzionalità"))
        self.assertFalse(is_capabilities_question("che ore sono?"))

    def test_auto_discovery_of_new_commands(self):
        fake_bot = SimpleNamespace(
            commands=[
                SimpleNamespace(name="play", description="Riproduce musica"),
                SimpleNamespace(name="comando_futuro_figo", description="Nuova magia automatica"),
            ]
        )
        extras = discover_extra_commands(fake_bot)
        self.assertTrue(any("comando_futuro_figo" in e for e in extras))
        self.assertFalse(any("`/play`" in e for e in extras))

        embed, voice = build_capabilities_embed_and_voice(bot=fake_bot)
        self.assertIn("2 comandi", embed.description)
        self.assertTrue(any("Altri / Nuovi Comandi" in f.name for f in embed.fields))
        self.assertIn("Wrapped", voice)

    async def test_router_handles_capabilities_question(self):
        fake_bot = SimpleNamespace(commands=[SimpleNamespace(name="super_nuovo", description="Test")])
        r = FranchinoRouter()
        res = await r.route("che cosa sai fare?", user_name="Marco", user_id="1", source="chat", bot=fake_bot)
        self.assertTrue(res.handled)
        self.assertEqual(res.intent, "capabilities")
        self.assertIsNotNone(res.embed)
