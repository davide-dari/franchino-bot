"""
test_sports_live_hub.py - Test Suite per risultati live, loghi squadre, statistiche e classifiche
"""

from collections import deque
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer

import sports_live_hub as slh
from web_ui import create_web_app


class TestSportsLiveHub(unittest.IsolatedAsyncioTestCase):
    def _make_mock_app(self):
        vc = SimpleNamespace(is_connected=lambda: False, is_playing=lambda: False, channel=None)
        player = SimpleNamespace(
            voice_client=vc, current=None, queue=deque(), volume=0.5,
            loop_mode="off", autoplay=False, audio_effect="off",
            _track_start_monotonic=0.0,
            is_playing=lambda: False, is_paused=lambda: False,
            get_favorites=lambda: [],
            text_channel=None,
            source_manager=SimpleNamespace(resolve_url_or_query=AsyncMock(return_value=[])),
            add_songs=AsyncMock(),
            speak_tts=AsyncMock(),
        )
        guild = SimpleNamespace(id=1, name="Test", voice_client=None, members=[], voice_channels=[])
        bot = SimpleNamespace(guilds=[guild], commands=[])
        pm = SimpleNamespace(get_player=lambda _g: player)
        return create_web_app(bot, pm)

    def test_parsers(self):
        stats = slh.parse_match_stats({
            "Stat": [
                {"Tnb": 1, "Pss": 60, "Xg": 1.45, "Shon": 6, "Cos": 4, "Ycs": 1},
                {"Tnb": 2, "Pss": 40, "Xg": 0.55, "Shon": 2, "Cos": 2, "Ycs": 3},
            ]
        })
        self.assertTrue(len(stats) >= 5)
        pss = next(s for s in stats if s["key"] == "Pss")
        self.assertEqual(pss["home"], "60%")
        self.assertEqual(pss["away"], "40%")
        self.assertEqual(pss["home_pct"], 60)

        incs = slh.parse_match_incidents({
            "Trh1": "1", "Trh2": "0",
            "Incs": {"1": [{"Min": 12, "Nm": 1, "Pn": "M. Pellegrino", "IT": 36, "Sc": [1, 0]}]},
        })
        self.assertEqual(incs["halftime"], "1 - 0")
        self.assertEqual(incs["events"][0]["icon"], "⚽")
        self.assertEqual(incs["events"][0]["score"], "1-0")

        lu = slh.parse_match_lineups({
            "Lu": [
                {"Tnb": 1, "Ps": [{"Fn": "David", "Ln": "de Gea", "Snu": 43, "Pon": "Goalkeeper"}]},
                {"Tnb": 2, "Ps": [{"Fn": "L.", "Ln": "Skorupski", "Snu": 1, "Pon": "Goalkeeper"}]},
            ]
        })
        self.assertEqual(lu["home"][0]["name"], "David de Gea")
        self.assertEqual(lu["away"][0]["num"], "1")

    async def test_endpoints_and_html_markers(self):
        fake_scores_raw = {
            "Stages": [{
                "Sid": "25458", "Cnm": "Italy", "Ccd": "italy", "Snm": "Serie A", "Scd": "serie-a",
                "Events": [{
                    "Eid": "1785466", "Eps": "67'", "Esd": 20261225204500, "Tr1": "2", "Tr2": "1",
                    "T1": [{"Nm": "Inter", "Img": "enet/8636.png", "Abr": "INT", "Fc": "010E80"}],
                    "T2": [{"Nm": "AC Milan", "Img": "enet/8564.png", "Abr": "MIL", "Fc": "FB090B"}],
                }],
            }]
        }
        fake_table_raw = {
            "Stages": [{
                "LeagueTable": {"L": [{"Tables": [{"team": [
                    {"rnk": 1, "Tnm": "Lazio", "Img": "enet/8543.png", "pld": 16, "win": 13, "drw": 3, "lst": 0, "gf": 40, "ga": 15, "gd": 25, "pts": 42},
                ]}]}]}
            }]
        }
        app = self._make_mock_app()
        with patch.object(slh, "_fetch_json", new=AsyncMock(side_effect=lambda url, ttl=30: (
            fake_scores_raw if "/date/" in url or "/live/" in url else
            fake_table_raw if "/stage/" in url else
            {"Stat": []} if "/statistics/" in url else
            {"Incs": {}} if "/incidents/" in url else
            {"Lu": []}
        ))):
            async with TestClient(TestServer(app)) as client:
                rs = await (await client.get("/api/sports/scores?sport=soccer&date=20261225")).json()
                self.assertTrue(rs["ok"])
                self.assertEqual(rs["live_count"], 1)
                ev = rs["stages"][0]["matches"][0]
                self.assertEqual(ev["score"], "2 - 1")
                self.assertTrue(ev["home_logo"].startswith(slh.LIVESCORE_BADGE_BASE))

                rt = await (await client.get("/api/sports/standings?league=serie-a")).json()
                self.assertTrue(rt["ok"])
                self.assertEqual(rt["rows"][0]["team"], "Lazio")
                self.assertEqual(rt["rows"][0]["pts"], 42)

                rm = await (await client.get("/api/sports/match?sport=soccer&eid=1785466")).json()
                self.assertTrue(rm["ok"])

                enriched = await slh.enrich_streaming_matches_with_logos([{"title": "Inter vs Milan", "is_live": True, "status": "20:45"}])
                self.assertTrue(enriched[0]["home_logo"].endswith("enet/8636.png"))
                self.assertEqual(enriched[0]["score"], "2 - 1")

                html = await (await client.get("/")).text()
                for m in ("sportMainTabs", "lsScoresOut", "lsStandingsOut", "matchDetailModal", "openMatchDetail", "loadLsStandings"):
                    self.assertIn(m, html)
