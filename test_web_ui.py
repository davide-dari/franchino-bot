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
            self.assertIn("ai-shell", html)
            self.assertNotIn("App di Franchino", html)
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
            self.assertIn("Link diretto:", kwargs["embed"].description or "")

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
                r = await client.get("/?app=sport")
                html = await r.text()
                self.assertIn("Sport Live", html)

                r2 = await client.get(
                    "/?app=music&title=Concerto&desc=Musica%20live%20su%20Discord"
                    "&image=https://example.com/cover.jpg"
                )
                html2 = await r2.text()
                self.assertIn('content="Concerto"', html2)
                self.assertIn("Musica live su Discord", html2)
                self.assertIn("example.com/cover.jpg", html2)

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
                self.assertNotIn("ai-shell", page)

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
                self.assertIn("ai-shell", home)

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


class TestWebExtras(unittest.IsolatedAsyncioTestCase):
    """Test per i 6 nuovi moduli: stato vocale, quiz, intro, playlist, market alerts, sondaggi."""

    def _make_mock(self):
        member = SimpleNamespace(
            id=99, display_name="Marco", name="marco", bot=False,
            voice=SimpleNamespace(self_mute=False, mute=False, self_deaf=True, deaf=False),
        )
        vc = SimpleNamespace(
            is_connected=lambda: True,
            channel=SimpleNamespace(name="PVP", members=[member]),
        )
        player = SimpleNamespace(
            voice_client=vc, current=None, queue=deque(), volume=0.5,
            loop_mode="off", autoplay=False, audio_effect="off",
            _track_start_monotonic=0.0,
            is_playing=lambda: False, is_paused=lambda: False,
            get_favorites=lambda: [],
            text_channel=SimpleNamespace(id=111, send=AsyncMock()),
            source_manager=SimpleNamespace(resolve_url_or_query=AsyncMock(return_value=[])),
            add_songs=AsyncMock(),
            speak_tts=AsyncMock(),
        )
        guild = SimpleNamespace(id=777, name="Solo Noi", voice_client=vc, members=[member])
        bot = SimpleNamespace(guilds=[guild], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: player)
        return bot, pm, player

    async def test_voice_members_and_extra_apis(self):
        import os, tempfile
        import web_extras

        bot, pm, _ = self._make_mock()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(web_extras, "PLAYLISTS_FILE", os.path.join(tmp, "pl.json")), \
                 patch.object(web_extras, "MARKET_ALERTS_FILE", os.path.join(tmp, "ma.json")), \
                 patch.object(web_extras, "POLLS_FILE", os.path.join(tmp, "polls.json")):
                app = create_web_app(bot, pm)
                async with TestClient(TestServer(app)) as client:
                    # 1. voice_members in /api/state
                    rs = await client.get("/api/state")
                    self.assertEqual(rs.status, 200)
                    st = await rs.json()
                    self.assertEqual(len(st["voice_members"]), 1)
                    self.assertEqual(st["voice_members"][0]["name"], "Marco")
                    self.assertTrue(st["voice_members"][0]["deafened"])

                    # 2. Quiz
                    rq = await client.get("/api/quiz/question")
                    self.assertEqual(rq.status, 200)
                    q = await rq.json()
                    self.assertTrue(q["ok"])
                    self.assertGreaterEqual(len(q["options"]), 2)

                    # 3. Playlists CRUD
                    rc = await client.post("/api/playlists/create", json={"name": "PVP Night", "user_name": "Marco"})
                    self.assertEqual(rc.status, 200)
                    pl_id = (await rc.json())["playlist"]["id"]

                    ra = await client.post("/api/playlists/add", json={"id": pl_id, "title": "Rock", "query": "rock song"})
                    self.assertEqual(ra.status, 200)
                    self.assertEqual(len((await ra.json())["playlist"]["tracks"]), 1)

                    rr = await client.post("/api/playlists/rename", json={"id": pl_id, "name": "Guild Night"})
                    self.assertEqual(rr.status, 200)
                    self.assertEqual((await rr.json())["playlists"][0]["name"], "Guild Night")

                    rd = await client.post("/api/playlists/delete", json={"id": pl_id})
                    self.assertEqual(rd.status, 200)
                    self.assertEqual(len((await rd.json())["playlists"]), 0)

                    # 4. UO Market Alerts CRUD
                    rm = await client.post("/api/uo/market_alerts/add", json={"item": "Aspect Core", "max_price": 1200})
                    self.assertEqual(rm.status, 200)
                    aid = (await rm.json())["alert"]["id"]
                    rl = await client.get("/api/uo/market_alerts")
                    self.assertEqual(len((await rl.json())["alerts"]), 1)
                    rdel = await client.post("/api/uo/market_alerts/delete", json={"id": aid})
                    self.assertEqual(len((await rdel.json())["alerts"]), 0)

                    # 5. Polls create / vote / close / delete
                    rp = await client.post("/api/polls/create", json={"question": "Stasera?", "options": ["UO", "LoL"], "user_name": "Marco"})
                    self.assertEqual(rp.status, 200)
                    pid = (await rp.json())["poll"]["id"]

                    rv = await client.post("/api/polls/vote", json={"id": pid, "option": 0, "user_name": "Marco"})
                    self.assertEqual(rv.status, 200)
                    self.assertEqual(len((await rv.json())["poll"]["options"][0]["votes"]), 1)

                    rcl = await client.post("/api/polls/close", json={"id": pid})
                    self.assertEqual(rcl.status, 200)
                    self.assertTrue((await rcl.json())["polls"][0]["closed"])

                    rpdel = await client.post("/api/polls/delete", json={"id": pid})
                    self.assertEqual(rpdel.status, 200)
                    self.assertEqual(len((await rpdel.json())["polls"]), 0)

                    # 6. HTML contiene le nuove sezioni (Intro in Profilo, Quiz setup, Diretta Sport)
                    html = await (await client.get("/")).text()
                    for marker in ("voiceMembersBar", "screen-quiz", "quizSetupBox", "Diretta Sport", "serverPlaylistsOut", "mktAlertsOut", "quizVoiceBadge", "appendPollComposerInAi"):
                        self.assertIn(marker, html)
                    self.assertNotIn('id="screen-polls"', html)
                    self.assertNotIn('id="screen-intro"', html)
                    self.assertNotIn('onclick="greetVoiceMember', html)

                    # 6b. Saluto vocale rapido dalla console utenti connessi
                    r_gr = await client.post("/api/voice/greet", json={"name": "Marco", "user_name": "Davide"})
                    self.assertEqual(r_gr.status, 200)
                    self.assertTrue((await r_gr.json())["ok"])

                    # 7. Richiesta sondaggio via Franchino AI apre il composer inline
                    r_ask = await client.post("/api/ask", json={"text": "Crea un sondaggio per stasera", "speak": False})
                    self.assertEqual(r_ask.status, 200)
                    ask_data = await r_ask.json()
                    self.assertEqual(ask_data.get("action"), "open_poll_composer")

                    # 8. Interazione vocale Quiz (sbagliata + giusta)
                    player_mock = pm.get_player(None)
                    player_mock.speak_tts = AsyncMock()
                    q_live = await (await client.get("/api/quiz/question?category=calcio&speak=0")).json()
                    entry = web_extras._ACTIVE_QUIZ[q_live["id"]]
                    right_opt = entry["options"][entry["answer"]]
                    wrong_opt = next(o for i, o in enumerate(entry["options"]) if i != entry["answer"])
                    u_wrong = SimpleNamespace(id=501, display_name="Luca")
                    u_right = SimpleNamespace(id=502, display_name="Davide")
                    with patch("central_hub.hub.record_quiz_win", new=AsyncMock()) as mock_win:
                        hit_w = await web_extras.try_handle_voice_quiz_answer(bot.guilds[0], player_mock, u_wrong, [wrong_opt])
                        self.assertTrue(hit_w)
                        mock_win.assert_not_awaited()
                        hit_r = await web_extras.try_handle_voice_quiz_answer(bot.guilds[0], player_mock, u_right, [right_opt])
                        self.assertTrue(hit_r)
                        mock_win.assert_awaited_once()
                    st_q = await (await client.get(f"/api/quiz/status?id={q_live['id']}")).json()
                    self.assertTrue(st_q["solved"])
                    self.assertEqual(st_q["winner"], "Davide")


class TestSportsWhereToWatch(unittest.IsolatedAsyncioTestCase):
    """Sport Live: tasto «Guarda» → link ufficiali «dove vederla», nessuno stream incorporato."""

    def _make_app(self):
        bot = SimpleNamespace(guilds=[], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: None)
        return create_web_app(bot, pm)

    def test_watch_links_dazn_sky_for_serie_a(self):
        from sports_broadcasters import PROVIDERS, watch_links

        links = watch_links({
            "tv_channels": "DAZN (tutti i 10 match) • Sky Sport / NOW (3 match in co-esclusiva)",
            "league": "Serie A",
            "title": "Inter vs Juventus",
        })
        names = [link["name"] for link in links]
        self.assertEqual(links[0]["url"], PROVIDERS["dazn"]["url"])
        self.assertIn("Sky Sport / NOW", names)
        self.assertIn("Guida TV Sky", names)

    def test_watch_links_mediaset_for_coppa_italia(self):
        from sports_broadcasters import PROVIDERS, watch_links

        links = watch_links({
            "tv_channels": "Mediaset (Canale 5, Italia 1, Mediaset Infinity in chiaro)",
            "league": "Coppa Italia",
        })
        self.assertEqual(links[0]["url"], PROVIDERS["mediaset"]["url"])

    def test_watch_links_never_points_to_madplay(self):
        from sports_broadcasters import watch_links

        links = watch_links({
            "tv_channels": "Sky Sport / NOW",
            "palinsesto_url": "https://web01.madplay77.ru/it/football.html",
        })
        for link in links:
            self.assertNotIn("madplay", link["url"].lower())

    def test_watch_links_fallback_is_sky_guide(self):
        from sports_broadcasters import GUIDA_TV, watch_links

        links = watch_links({"sport_name": "Curling", "title": "Italia vs Svezia"})
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["url"], GUIDA_TV["url"])

    async def test_api_sports_exposes_official_watch_links_only(self):
        app = self._make_app()
        fake_matches = [{
            "id": "espn-1",
            "sport_name": "Calcio",
            "title": "Inter vs Juventus",
            "league": "Serie A",
            "status": "20:45",
            "is_live": True,
            "tv_channels": "DAZN (tutti i 10 match) • Sky Sport / NOW",
            "palinsesto_url": "https://www.legaseriea.it/it/serie-a/calendario-e-risultati",
        }]
        async with TestClient(TestServer(app)) as client:
            with patch("sports_scraper.sports_scraper.get_tonight_matches", new=AsyncMock(return_value={"matches": fake_matches})) as mocked:
                with patch("sports_live_hub.enrich_streaming_matches_with_logos", new=AsyncMock(side_effect=lambda m: m)):
                    r = await client.get("/api/sports")
                    self.assertEqual(r.status, 200)
                    data = await r.json()
                    # il palinsesto della dashboard non usa più MadPlay
                    self.assertTrue(mocked.await_args.kwargs.get("include_madplay") is False)
                    match = data["matches"][0]
                    self.assertIn("dazn.com", match["watch_url"])
                    self.assertEqual(match["watch"][0]["name"], "DAZN")
                    self.assertIn("guide_url", data)
                    # i vecchi campi delle fonti streaming non ci sono più
                    for legacy in ("url", "match_url", "is_madplay", "stream_page"):
                        self.assertNotIn(legacy, match if legacy != "stream_page" else data)

    async def test_sports_sources_endpoint_is_gone(self):
        app = self._make_app()
        async with TestClient(TestServer(app)) as client:
            r = await client.get("/api/sports/sources?match_id=1")
            self.assertEqual(r.status, 404)

    def test_watch_links_for_league_from_livescore_name(self):
        from sports_broadcasters import PROVIDERS, watch_links_for_league

        links = watch_links_for_league("Italy • Serie A")
        self.assertTrue(links)
        self.assertEqual(links[0]["url"], PROVIDERS["dazn"]["url"])
        self.assertIn("Sky Sport / NOW", [l["name"] for l in links])

    def test_watch_links_for_league_ignores_foreign_lookalikes(self):
        from sports_broadcasters import GUIDA_TV, watch_links_for_league

        for name in ("Israel • Liga Leumit", "Libya • Premier League: Group A", "Japan • Emperor's Cup"):
            links = watch_links_for_league(name)
            self.assertEqual([l["url"] for l in links], [GUIDA_TV["url"]], name)

    def test_attach_watch_links_annotates_livescore_payload(self):
        from sports_live_hub import attach_watch_links

        payload = {"stages": [{
            "title": "Serie A",
            "matches": [
                {"eid": "1", "sport": "soccer", "league": "Italy • Serie A",
                 "home": "Inter", "away": "Juventus", "is_live": True},
                {"eid": "2", "sport": "soccer", "league": "Australia • A-League",
                 "home": "Sydney", "away": "Melbourne", "is_live": False},
            ],
        }]}
        out = attach_watch_links(payload)
        serie_a = out["stages"][0]["matches"][0]
        self.assertIn("dazn.com", serie_a["watch_url"])
        self.assertEqual(serie_a["watch_label"], "Guarda su DAZN")
        other = out["stages"][0]["matches"][1]
        self.assertIn("sport.sky.it/guida-tv", other["watch_url"])
