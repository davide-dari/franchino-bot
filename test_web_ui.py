"""
test_web_ui.py - Test Suite per la Web App Smartphone (Spotify Style) di Franchino
"""

from collections import deque
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

from voice_new_commands import try_handle_new_voice_command
from web_ui import build_web_ui_url_for_user, create_web_app, get_web_ui_url


class TestWebUIEndpoints(unittest.IsolatedAsyncioTestCase):
    def _make_mock_bot_and_manager(self):
        fake_song = SimpleNamespace(
            title="Caparezza - Fuori Dal Tunnel",
            webpage_url="https://www.youtube.com/watch?v=GaXuMC_GHEE",
            duration=225,
            thumbnail=None,
            cover_url="https://i.ytimg.com/vi/GaXuMC_GHEE/hqdefault.jpg",
            uploader="Caparezza",
            source_type="youtube",
            requester="Marco",
        )
        vc = SimpleNamespace(
            is_connected=lambda: True,
            channel=SimpleNamespace(name="PVP"),
            pause=lambda: None,
            resume=lambda: None,
        )
        player = SimpleNamespace(
            voice_client=vc,
            current=fake_song,
            queue=deque(),
            volume=0.6,
            loop_mode="off",
            autoplay=True,
            audio_effect="off",
            _track_start_monotonic=0.0,
            is_playing=lambda: True,
            is_paused=lambda: False,
            get_favorites=lambda: [],
            set_volume=AsyncMock(),
            set_effect=AsyncMock(),
            skip=AsyncMock(),
            stop=AsyncMock(),
            shuffle_queue=lambda: None,
            play_sound_effect=AsyncMock(return_value="Airhorn"),
            text_channel=SimpleNamespace(id=111, send=AsyncMock()),
            source_manager=SimpleNamespace(resolve_url_or_query=AsyncMock(return_value=[fake_song])),
            add_songs=AsyncMock(),
            play_now=AsyncMock(),
            speak_tts=AsyncMock(),
        )
        guild = SimpleNamespace(id=123, name="Solo Noi", voice_client=vc, members=[])
        bot = SimpleNamespace(guilds=[guild], commands=[SimpleNamespace(name="app", description="Web App")])
        pm = SimpleNamespace(get_player=lambda _g: player)
        return bot, pm, player

    async def test_web_ui_html_and_core_apis(self):
        bot, pm, player = self._make_mock_bot_and_manager()
        app = create_web_app(bot, pm)
        async with TestClient(TestServer(app)) as client:
            r_idx = await client.get("/")
            self.assertEqual(r_idx.status, 200)
            html = await r_idx.text()
            self.assertIn("Franchino", html)
            self.assertIn("app-grid", html)
            self.assertIn("sidebar", html)
            self.assertIn("music-layout", html)
            self.assertIn("stream-btn", html)
            self.assertIn("categoriesRow", html)
            self.assertIn("playlistsGrid", html)
            self.assertIn("musicTopSongs", html)
            self.assertIn("lastSongBox", html)
            self.assertIn("userPill", html)
            self.assertIn("/assets/franchino.jpg", html)
            self.assertIn("aiMicBtn", html)
            self.assertIn("uo-wiki", html)
            self.assertIn("uo-scripts", html)

            r_logo = await client.get("/assets/franchino.jpg")
            self.assertEqual(r_logo.status, 200)

            r_ins = await client.get("/api/music/insights")
            self.assertEqual(r_ins.status, 200)
            ins = await r_ins.json()
            self.assertGreater(len(ins["categories"]), 0)
            self.assertGreater(len(ins["playlists"]), 0)

            u_url = build_web_ui_url_for_user(42, "Davide")
            self.assertIn("uid=42", u_url)
            self.assertIn("u=Davide", u_url)

            r_state = await client.get("/api/state")
            self.assertEqual(r_state.status, 200)
            s = await r_state.json()
            self.assertTrue(s["connected"])
            self.assertEqual(s["current"]["title"], "Caparezza - Fuori Dal Tunnel")
            self.assertIn("hqdefault.jpg", s["current"]["cover"])

            r_rad = await client.get("/api/radios")
            self.assertEqual(r_rad.status, 200)
            radios = (await r_rad.json())["radios"]
            self.assertGreater(len(radios), 0)
            self.assertTrue(any("upload.wikimedia.org" in (x.get("logo") or "") for x in radios))

            r_sfx = await client.get("/api/sfx")
            self.assertEqual(r_sfx.status, 200)
            self.assertGreater(len((await r_sfx.json())["effects"]), 0)

            r_caps = await client.get("/api/capabilities")
            self.assertEqual(r_caps.status, 200)
            self.assertGreater(len((await r_caps.json())["sections"]), 0)

            r_calc = await client.post("/api/uo/calc", json={"kind": "aspect", "from_tier": 0, "to_tier": 3})
            self.assertEqual(r_calc.status, 200)
            self.assertEqual((await r_calc.json())["total_cores"], 18)

            r_ctrl = await client.post("/api/control", json={"action": "volume", "value": 80})
            self.assertEqual(r_ctrl.status, 200)
            player.set_volume.assert_awaited_once_with(0.8)
            player.text_channel.send.assert_awaited()

            fake_stream = SimpleNamespace(
                station="Radio m2o",
                homepage="https://www.m2o.it/",
                url="https://example.com/m2o.m3u8",
                favicon="",
                quality="128kbps",
            )
            with patch("radio.resolve_stream", new=AsyncMock(return_value=fake_stream)):
                r_rplay = await client.post("/api/radio", json={"key": "m2o", "user_name": "Davide"})
                self.assertEqual(r_rplay.status, 200)
                self.assertTrue((await r_rplay.json())["ok"])
                player.play_now.assert_awaited_once()

    async def test_voice_command_opens_app_button(self):
        player = SimpleNamespace(
            guild=SimpleNamespace(id=1, name="Solo Noi"),
            text_channel=SimpleNamespace(id=2),
            speak_tts=AsyncMock(),
        )
        sink = SimpleNamespace(player=player, _notify_channel=AsyncMock())
        user = SimpleNamespace(id=3, display_name="Davide")

        for phrase in (
            "apri l'app",
            "apri l’app",
            "apri lap",
            "apri lapp",
            "apri l'ap",
            "apri web app",
            "apri franchino app",
            "apri franchino web niente niente",
            "metti app",
            "metti web",
            "web",
            "dashboard",
            "apri web",
            "dammi la dashboard",
            "sito",
        ):
            sink._notify_channel.reset_mock()
            self.assertTrue(await try_handle_new_voice_command(sink, user, phrase, phrase), f"Failed for: {phrase}")
            kwargs = sink._notify_channel.call_args.kwargs
            self.assertIn("view", kwargs)
            self.assertEqual(kwargs["view"].children[0].custom_id, "franchino:open_web_app")
            self.assertNotIn("http", kwargs["embed"].description or "")

    async def test_voice_command_plays_soundboard_audio(self):
        vc = SimpleNamespace(is_connected=lambda: True)
        player = SimpleNamespace(
            guild=SimpleNamespace(id=1, name="Solo Noi"),
            voice_client=vc,
            text_channel=SimpleNamespace(id=2),
            speak_tts=AsyncMock(),
            play_sound_effect=AsyncMock(return_value="Applausi"),
        )
        sink = SimpleNamespace(player=player, _notify_channel=AsyncMock())
        user = SimpleNamespace(id=3, display_name="Davide")
        with patch("web_ui.find_and_play_sfx", new=AsyncMock(return_value="Risata Marco")) as mock_sfx:
            ok = await try_handle_new_voice_command(sink, user, "avvia audio risata marco", "avvia audio risata marco")
            self.assertTrue(ok)
            mock_sfx.assert_awaited_once_with(player, "risata marco")


class TestFilmsSection(unittest.IsolatedAsyncioTestCase):
    """Sezione «Film e Serie TV»: UI presente, TMDB senza chiave gestito, dati normalizzati."""

    def _make_app(self):
        bot = SimpleNamespace(guilds=[], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: None)
        return create_web_app(bot, pm)

    def setUp(self):
        import films_service
        films_service._cache.clear()
        self._films = films_service

    async def test_films_ui_present(self):
        app = self._make_app()
        async with TestClient(TestServer(app)) as client:
            r = await client.get("/")
            self.assertEqual(r.status, 200)
            html = await r.text()
            for marker in (
                "screen-films", "filmChips", "filmsRows", "filmsGrid", "filmsArchive",
                "filmDetailModal", "filmPlayerModal", 'data-app="films"',
                "openApp('films')", "loadFilmsHome()", "watchArchive(",
                "filmsKeyInput", "saveTmdbKey()", 'data-film="home"',
                "loadFilmHome()", "showFilmEpisodes(",
            ):
                self.assertIn(marker, html)

    async def test_films_list_rows_come_from_tmdb(self):
        app = self._make_app()
        payload = {"results": [
            {"id": 1, "media_type": "movie", "title": "Ultimo Film", "release_date": "2026-01-01",
             "poster_path": "/x.jpg", "vote_average": 7.5},
        ]}
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": "fake"}, clear=False):
                with patch.object(self._films, "_tmdb", new=AsyncMock(return_value=payload)) as mocked:
                    for name in ("trending", "now_playing", "popular_movies", "on_the_air", "popular_tv"):
                        r = await client.get(f"/api/films/list?name={name}")
                        self.assertEqual(r.status, 200)
                        data = await r.json()
                        self.assertTrue(data["ok"], name)
                        self.assertEqual(data["name"], name)
                        self.assertEqual(data["items"][0]["title"], "Ultimo Film")
                    self.assertEqual(mocked.await_count, 5)

    async def test_films_list_unknown_name_is_400(self):
        app = self._make_app()
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": "fake"}, clear=False):
                r = await client.get("/api/films/list?name=inesistente")
                self.assertEqual(r.status, 400)
                data = await r.json()
                self.assertFalse(data["ok"])

    async def test_films_seasons_and_episodes(self):
        app = self._make_app()
        tv_payload = {"seasons": [
            {"season_number": 0, "name": "Speciali", "episode_count": 2},
            {"season_number": 1, "name": "Stagione 1", "episode_count": 8, "air_date": "2008-01-20"},
            {"season_number": 2, "name": "Stagione 2", "episode_count": 13, "air_date": "2009-03-08"},
        ]}
        season_payload = {"episodes": [
            {"episode_number": 1, "name": "Pilota", "overview": "Inizio", "runtime": 58, "air_date": "2008-01-20"},
            {"episode_number": 2, "name": "Il gatto", "overview": "", "runtime": 48, "air_date": "2008-01-27"},
        ]}
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": "fake"}, clear=False):
                with patch.object(self._films, "_tmdb", new=AsyncMock(side_effect=[tv_payload, season_payload])):
                    r = await client.get("/api/films/seasons?id=1396")
                    data = await r.json()
                    self.assertTrue(data["ok"])
                    seasons = data["items"]
                    self.assertEqual(len(seasons), 2)  # la stagione 0 (speciali) viene scartata
                    self.assertEqual(seasons[0]["season"], 1)
                    self.assertEqual(seasons[0]["year"], "2008")

                    r2 = await client.get("/api/films/episodes?id=1396&season=1")
                    data2 = await r2.json()
                    self.assertTrue(data2["ok"])
                    self.assertEqual(data2["items"][0]["name"], "Pilota")
                    self.assertEqual(data2["items"][0]["runtime"], 58)

    async def test_films_episodes_invalid_season_is_400(self):
        app = self._make_app()
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": "fake"}, clear=False):
                r = await client.get("/api/films/episodes?id=1396&season=abc")
                self.assertEqual(r.status, 400)
                data = await r.json()
                self.assertFalse(data["ok"])

    async def test_films_status_without_key(self):
        app = self._make_app()
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": ""}, clear=False):
                with patch.object(self._films, "SETTINGS_PATH", "/nonexistent/films_settings.json"):
                    r = await client.get("/api/films/status")
                    self.assertEqual(r.status, 200)
                    data = await r.json()
                    self.assertFalse(data["configured"])
                    self.assertEqual(data["source"], "none")
                    self.assertIn("TMDB_API_KEY", data["message"])

    async def test_films_trending_without_key_is_graceful(self):
        app = self._make_app()
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": ""}, clear=False):
                with patch.object(self._films, "SETTINGS_PATH", "/nonexistent/films_settings.json"):
                    r = await client.get("/api/films/trending?kind=movie")
                    self.assertEqual(r.status, 200)
                    data = await r.json()
                    self.assertFalse(data["ok"])
                    self.assertFalse(data["configured"])
                    self.assertEqual(data["items"], [])

    async def test_films_config_saves_key_from_dashboard(self):
        import os as _os
        import tempfile

        app = self._make_app()
        with tempfile.TemporaryDirectory() as tmp:
            path = _os.path.join(tmp, "films_settings.json")
            async with TestClient(TestServer(app)) as client:
                with patch.dict("os.environ", {"TMDB_API_KEY": ""}, clear=False):
                    with patch.object(self._films, "SETTINGS_PATH", path):
                        with patch.object(self._films, "_get_json", new=AsyncMock(return_value={})):
                            r = await client.post("/api/films/config", json={"tmdb_api_key": "abc123"})
                            self.assertEqual(r.status, 200)
                            data = await r.json()
                            self.assertTrue(data["ok"])
                            self.assertTrue(data["configured"])
                            self.assertEqual(data["source"], "settings")
                            self.assertEqual(self._films.tmdb_api_key(), "abc123")
                            self.assertTrue(_os.path.exists(path))
                            # secondo giro: la chiave salvata viene usata da status()
                            r2 = await client.get("/api/films/status")
                            data2 = await r2.json()
                            self.assertTrue(data2["configured"])
                            self.assertEqual(data2["source"], "settings")

    async def test_films_config_rejects_invalid_key(self):
        import os as _os
        import tempfile

        app = self._make_app()
        with tempfile.TemporaryDirectory() as tmp:
            path = _os.path.join(tmp, "films_settings.json")
            async with TestClient(TestServer(app)) as client:
                with patch.dict("os.environ", {"TMDB_API_KEY": ""}, clear=False):
                    with patch.object(self._films, "SETTINGS_PATH", path):
                        with patch.object(
                            self._films, "_get_json",
                            new=AsyncMock(side_effect=RuntimeError("HTTP 401")),
                        ):
                            r = await client.post("/api/films/config", json={"tmdb_api_key": "sbagliata"})
                            self.assertEqual(r.status, 400)
                            data = await r.json()
                            self.assertFalse(data["ok"])
                            self.assertIn("non valida", data["error"])
                            self.assertEqual(self._films.tmdb_api_key(), "")
                            self.assertFalse(_os.path.exists(path))

    async def test_films_config_empty_key_is_rejected(self):
        app = self._make_app()
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": ""}, clear=False):
                r = await client.post("/api/films/config", json={"tmdb_api_key": "   "})
                self.assertEqual(r.status, 400)
                data = await r.json()
                self.assertFalse(data["ok"])

    async def test_films_search_normalizes_tmdb(self):
        app = self._make_app()
        payload = {"results": [
            {"id": 603, "media_type": "movie", "title": "Matrix", "release_date": "1999-03-31",
             "poster_path": "/abc.jpg", "vote_average": 8.24, "overview": "Neo..."},
            {"id": 1396, "media_type": "tv", "name": "Breaking Bad", "first_air_date": "2008-01-20",
             "poster_path": None, "vote_average": 8.9},
            {"id": 9, "media_type": "person", "name": "Qualcuno"},
        ]}
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": "fake"}, clear=False):
                with patch.object(self._films, "_tmdb", new=AsyncMock(return_value=payload)) as mocked:
                    r = await client.get("/api/films/search?q=matrix&kind=all")
                    self.assertEqual(r.status, 200)
                    data = await r.json()
                    self.assertTrue(data["ok"])
                    items = data["items"]
                    self.assertEqual(len(items), 2)
                    self.assertEqual(items[0]["title"], "Matrix")
                    self.assertEqual(items[0]["year"], "1999")
                    self.assertIn("image.tmdb.org", items[0]["poster"])
                    self.assertEqual(items[1]["kind"], "tv")
                    self.assertIsNone(items[1]["poster"])
                    mocked.assert_awaited_once()

    async def test_films_detail_has_trailer_and_providers(self):
        app = self._make_app()
        payload = {
            "id": 603, "title": "Matrix", "release_date": "1999-03-31", "poster_path": "/p.jpg",
            "overview": "Trama", "vote_average": 8.2, "runtime": 136,
            "genres": [{"name": "Azione"}],
            "credits": {"cast": [{"name": "Keanu Reeves", "character": "Neo", "profile_path": None}]},
            "videos": {"results": [{"site": "YouTube", "type": "Trailer", "key": "TRAILERKEY"}]},
            "watch/providers": {"results": {"IT": {
                "link": "https://www.themoviedb.org/movie/603/watch?locale=IT",
                "flatrate": [{"provider_name": "Netflix", "logo_path": "/netflix.png"}],
            }}},
        }
        async with TestClient(TestServer(app)) as client:
            with patch.dict("os.environ", {"TMDB_API_KEY": "fake"}, clear=False):
                with patch.object(self._films, "_tmdb", new=AsyncMock(return_value=payload)):
                    r = await client.get("/api/films/detail?kind=movie&id=603")
                    data = await r.json()
                    self.assertTrue(data["ok"])
                    self.assertEqual(data["trailer_youtube"], "TRAILERKEY")
                    self.assertEqual(data["providers"]["flatrate"][0]["name"], "Netflix")
                    self.assertEqual(data["genres"], ["Azione"])
                    self.assertEqual(data["cast"][0]["name"], "Keanu Reeves")

    async def test_films_archive_search_and_stream(self):
        app = self._make_app()
        search = {"response": {"docs": [
            {"identifier": "night_of_the_living_dead", "title": "Night of the Living Dead",
             "year": "1968", "downloads": 123456},
        ]}}
        meta = {"files": [
            {"name": "cover.jpg", "format": "JPEG"},
            {"name": "night.webm", "format": "WebM", "size": "1000"},
            {"name": "night_512kb.mp4", "format": "MPEG4", "size": "500000000"},
        ]}
        async with TestClient(TestServer(app)) as client:
            with patch.object(self._films, "_get_json", new=AsyncMock(side_effect=[search, meta])):
                r = await client.get("/api/films/archive?q=zombie")
                data = await r.json()
                self.assertTrue(data["ok"])
                self.assertEqual(data["items"][0]["identifier"], "night_of_the_living_dead")
                self.assertIn("archive.org/services/img", data["items"][0]["thumb"])

                r2 = await client.get("/api/films/archive/stream?id=night_of_the_living_dead")
                data2 = await r2.json()
                self.assertTrue(data2["ok"])
                self.assertIn(
                    "archive.org/download/night_of_the_living_dead/night_512kb.mp4",
                    data2["url"],
                )

    async def test_films_archive_stream_without_video_is_400(self):
        app = self._make_app()
        meta = {"files": [{"name": "cover.jpg", "format": "JPEG"}]}
        async with TestClient(TestServer(app)) as client:
            with patch.object(self._films, "_get_json", new=AsyncMock(return_value=meta)):
                r = await client.get("/api/films/archive/stream?id=solo_immagini")
                self.assertEqual(r.status, 400)
                data = await r.json()
                self.assertFalse(data["ok"])


class TestWebPwaPinAndOpenGraph(unittest.IsolatedAsyncioTestCase):
    """PWA (manifest, service worker, icone), meta OpenGraph e accesso con PIN."""

    def _make_app(self):
        bot = SimpleNamespace(guilds=[], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: None)
        return create_web_app(bot, pm)

    async def test_pwa_assets_are_served(self):
        app = self._make_app()
        async with TestClient(TestServer(app)) as client:
            r_man = await client.get("/manifest.webmanifest")
            self.assertEqual(r_man.status, 200)
            manifest = await r_man.json()
            self.assertIn("Franchino", manifest["name"])
            self.assertEqual(manifest["display"], "standalone")
            sizes = {icon["sizes"] for icon in manifest["icons"]}
            self.assertIn("192x192", sizes)
            self.assertIn("512x512", sizes)

            r_sw = await client.get("/sw.js")
            self.assertEqual(r_sw.status, 200)
            sw = await r_sw.text()
            self.assertIn("addEventListener('fetch'", sw)
            self.assertNotIn("caches.open", sw)  # nessuna cache dell'HTML

            r_icon = await client.get("/icons/icon-192.png")
            self.assertEqual(r_icon.status, 200)
            self.assertEqual(r_icon.content_type, "image/png")

            r_missing = await client.get("/icons/nope.png")
            self.assertEqual(r_missing.status, 404)

    async def test_index_has_pwa_hooks_and_og_meta(self):
        with patch.dict("os.environ", {"WEB_UI_PIN": ""}, clear=False):
            app = self._make_app()
            async with TestClient(TestServer(app)) as client:
                r = await client.get("/")
                self.assertEqual(r.status, 200)
                html = await r.text()
                self.assertIn('rel="manifest"', html)
                self.assertIn("/sw.js", html)
                self.assertIn("serviceWorker", html)
                self.assertIn('property="og:title"', html)
                self.assertIn("og:image", html)
                self.assertIn("twitter:card", html)

    async def test_og_meta_follows_query(self):
        with patch.dict("os.environ", {"WEB_UI_PIN": ""}, clear=False):
            app = self._make_app()
            async with TestClient(TestServer(app)) as client:
                r = await client.get("/?app=films")
                html = await r.text()
                self.assertIn("Film e Serie TV", html)

                r2 = await client.get(
                    "/?app=films&title=Matrix&desc=Neo%20scopre%20la%20verit%C3%A0"
                    "&image=https://image.tmdb.org/t/p/w500/x.jpg"
                )
                html2 = await r2.text()
                self.assertIn('content="Matrix"', html2)
                self.assertIn("Neo scopre la verità", html2)
                self.assertIn("image.tmdb.org", html2)

    async def test_og_meta_escapes_html(self):
        with patch.dict("os.environ", {"WEB_UI_PIN": ""}, clear=False):
            app = self._make_app()
            async with TestClient(TestServer(app)) as client:
                r = await client.get("/?title=%22%3E%3Cscript%3Ealert(1)%3C/script%3E")
                html = await r.text()
                self.assertNotIn("<script>alert(1)</script>", html)

    async def test_pin_blocks_and_unlocks(self):
        with patch.dict("os.environ", {"WEB_UI_PIN": "4821"}, clear=False):
            app = self._make_app()
            async with TestClient(TestServer(app)) as client:
                r = await client.get("/", allow_redirects=False)
                self.assertEqual(r.status, 401)
                page = await r.text()
                self.assertIn("PIN", page)
                self.assertNotIn("app-grid", page)

                r_api = await client.get("/api/state")
                self.assertEqual(r_api.status, 401)
                data = await r_api.json()
                self.assertFalse(data["ok"])

                r_bad = await client.post("/auth", data={"pin": "0000"}, allow_redirects=False)
                self.assertEqual(r_bad.status, 401)

                r_ok = await client.post("/auth", data={"pin": "4821"}, allow_redirects=False)
                self.assertEqual(r_ok.status, 302)
                self.assertIn("franchino_pin", r_ok.cookies)

                r_home = await client.get("/")
                self.assertEqual(r_home.status, 200)
                home = await r_home.text()
                self.assertIn("app-grid", home)

                # gli asset PWA restano pubblici (servono anche alla pagina di login)
                r_man = await client.get("/manifest.webmanifest")
                self.assertEqual(r_man.status, 200)

    async def test_without_pin_everything_is_open(self):
        with patch.dict("os.environ", {"WEB_UI_PIN": ""}, clear=False):
            app = self._make_app()
            async with TestClient(TestServer(app)) as client:
                r = await client.get("/")
                self.assertEqual(r.status, 200)
                r_api = await client.get("/api/state")
                self.assertEqual(r_api.status, 200)
