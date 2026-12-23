"""
test_community_features.py - Test Suite per Classifiche Console (/top),
Intro Personalizzate (/intro), LiveMatchTracker (/segui) e Quiz (/quiz).
"""

import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import central_hub as hub_mod
from community_features import LiveMatchTracker, QuizAnswerView, pick_quiz_question


class TestHubCommunityStorage(unittest.IsolatedAsyncioTestCase):
    async def test_song_history_intros_and_quiz_scores_sqlite(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_data = hub_mod.DATA_DIR
            orig_sql = hub_mod.SQLITE_PATH
            orig_pg = hub_mod.HAS_ASYNCPG
            try:
                hub_mod.DATA_DIR = tmpdir
                hub_mod.SQLITE_PATH = os.path.join(tmpdir, "test_hub.db")
                hub_mod.HAS_ASYNCPG = False

                h = hub_mod.CentralKnowledgeHub()
                await h.initialize()

                # 1. Song history & Top DJs
                await h.record_song_play("g1", "u1", "Marco", "Track A", "https://yt/a")
                await h.record_song_play("g1", "u1", "Marco", "Track A", "https://yt/a")
                await h.record_song_play("g1", "u2", "Luca", "Track B", "https://yt/b")

                top_songs = await h.get_top_songs("g1", limit=5)
                self.assertEqual(top_songs[0]["title"], "Track A")
                self.assertEqual(top_songs[0]["plays"], 2)

                top_djs = await h.get_top_djs("g1", limit=5)
                self.assertEqual(top_djs[0]["user_name"], "Marco")
                self.assertEqual(top_djs[0]["plays"], 2)

                # 2. User intros
                self.assertIsNone(await h.get_user_intro("g1", "u1"))
                await h.set_user_intro("g1", "u1", "Marco", "Ciao {user}!")
                self.assertEqual(await h.get_user_intro("g1", "u1"), "Ciao {user}!")
                await h.clear_user_intro("g1", "u1")
                self.assertIsNone(await h.get_user_intro("g1", "u1"))

                # 3. Quiz leaderboard
                await h.record_quiz_win("g1", "u1", "Marco", points=1)
                await h.record_quiz_win("g1", "u1", "Marco", points=2)
                await h.record_quiz_win("g1", "u2", "Luca", points=1)
                board = await h.get_quiz_leaderboard("g1", limit=5)
                self.assertEqual(board[0]["user_name"], "Marco")
                self.assertEqual(board[0]["points"], 3)
                self.assertEqual(board[0]["correct_answers"], 2)
            finally:
                hub_mod.DATA_DIR = orig_data
                hub_mod.SQLITE_PATH = orig_sql
                hub_mod.HAS_ASYNCPG = orig_pg


class TestLiveMatchTracker(unittest.TestCase):
    def test_follow_unfollow_and_goal_kickoff_fulltime_alerts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tracker = LiveMatchTracker(storage_path=os.path.join(tmpdir, "teams.json"))
            added, teams = tracker.follow_team(100, 200, "Milan")
            self.assertTrue(added)
            self.assertEqual(teams, ["Milan"])
            self.assertTrue(tracker.has_any_followed())

            # Prima scansione: inizializza stato senza falsi alert
            m1 = [{"id": "m1", "title": "Milan vs Inter", "league": "Serie A", "score": "0-0", "is_live": False, "is_completed": False}]
            self.assertEqual(tracker.evaluate_events(100, m1), [])

            # Calcio d'inizio
            m2 = [{"id": "m1", "title": "Milan vs Inter", "league": "Serie A", "score": "0-0", "is_live": True, "is_completed": False}]
            alerts2 = tracker.evaluate_events(100, m2)
            self.assertEqual(len(alerts2), 1)
            self.assertEqual(alerts2[0]["kind"], "kickoff")

            # Gol!
            m3 = [{"id": "m1", "title": "Milan vs Inter", "league": "Serie A", "score": "1-0", "is_live": True, "is_completed": False}]
            alerts3 = tracker.evaluate_events(100, m3)
            self.assertEqual(len(alerts3), 1)
            self.assertEqual(alerts3[0]["kind"], "goal")
            self.assertIn("1-0", alerts3[0]["score"])

            # Fischio finale
            m4 = [{"id": "m1", "title": "Milan vs Inter", "league": "Serie A", "score": "1-0", "is_live": False, "is_completed": True}]
            alerts4 = tracker.evaluate_events(100, m4)
            self.assertEqual(len(alerts4), 1)
            self.assertEqual(alerts4[0]["kind"], "fulltime")

            removed, rem_teams = tracker.unfollow_team(100, "Milan")
            self.assertTrue(removed)
            self.assertEqual(rem_teams, [])


class TestQuizView(unittest.IsolatedAsyncioTestCase):
    async def test_pick_quiz_question_and_view_buttons(self):
        q = pick_quiz_question("musica")
        self.assertEqual(q["category"], "musica")
        view = QuizAnswerView(q, timeout=10.0)
        self.assertEqual(len(view.children), 4)
        self.assertEqual(view.shuffled_options[view.correct_idx], q["options"][q["answer_idx"]])
