"""
test_improvements_suite.py - Test Suite per Router Chat+Voce, Memoria Conversazionale,
Cache Semantica Hub e Cache TTS Post-DSP.
"""

import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from brain import FranchinoBrain
from central_hub import CentralKnowledgeHub
import player as player_mod
from router import FranchinoRouter


class TestConversationalMemoryAndHubCache(unittest.IsolatedAsyncioTestCase):
    async def test_user_conversation_memory_max_turns_and_ttl(self):
        b = FranchinoBrain()
        try:
            b.record_user_turn("u1", "build del tamer", "Ecco la build tamer")
            b.record_user_turn("u1", "e per il magery?", "Ecco la build magery")
            b.record_user_turn("u1", "che skill servono?", "Servono Magery e Eval Int")
            b.record_user_turn("u1", "e per pvp?", "Usa Wrestling e Parry")

            msgs = b.get_user_history_messages("u1")
            # Max 3 turni -> 6 messaggi (user + assistant)
            self.assertEqual(len(msgs), 6)
            self.assertEqual(msgs[0]["content"], "e per il magery?")
            self.assertEqual(msgs[-1]["content"], "Usa Wrestling e Parry")

            # Verifica scadenza TTL
            b._history_ttl = 0.01
            time.sleep(0.02)
            self.assertEqual(b.get_user_history_messages("u1"), [])
        finally:
            await b.close()

    async def test_hub_intent_cache_and_few_shot(self):
        h = CentralKnowledgeHub()
        h._record_intent_cache(
            raw_query="metti una canzone tecno",
            intent="play_music",
            ai_response="Subito!",
            voice_summary="Parte la cassa!",
            metadata={"music_query": "techno mix"},
        )
        h._record_intent_cache(
            raw_query="spiegami la build del tamer su outlands",
            intent="wiki_guide",
            ai_response="Usa Animal Taming 100",
            voice_summary="Ecco la build tamer!",
            metadata={"wiki_topic": "tamer"},
        )

        hit = h.lookup_cached_intent("metti una canzone tecno")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["intent"], "play_music")
        self.assertEqual(hit["metadata"]["music_query"], "techno mix")

        examples = h.find_few_shot_examples("spiegami la build del bardo su outlands", limit=2, min_similarity=0.35)
        self.assertTrue(len(examples) >= 1)
        self.assertEqual(examples[0]["intent"], "wiki_guide")


class TestFranchinoRouter(unittest.IsolatedAsyncioTestCase):
    async def test_router_smart_assistant_time_and_math(self):
        r = FranchinoRouter()
        res_time = await r.route("che ore sono?", user_name="Marco", user_id="1", source="chat")
        self.assertTrue(res_time.handled)
        self.assertEqual(res_time.intent, "smart_time")
        self.assertIsNotNone(res_time.embed)

        res_math = await r.route("quanto fa 15 * 4?", user_name="Marco", user_id="1", source="chat")
        self.assertTrue(res_math.handled)
        self.assertEqual(res_math.intent, "smart_math")
        self.assertIn("60", res_math.voice_reply + res_math.chat_reply)

    async def test_router_sports_query(self):
        r = FranchinoRouter()
        fake_res = {
            "found": True,
            "matches": [{"title": "Milan vs Inter", "league": "Serie A", "status": "20:45", "url": "https://example.com"}],
            "voice_summary": "Stasera in campo c'è il fuoco ragazzi!",
            "palinsesto_url": "https://example.com",
        }
        with patch("sports_scraper.sports_scraper.search_event", new=AsyncMock(return_value=fake_res)):
            res = await r.route("chi gioca in serie a stasera?", user_name="Luca", user_id="2", source="chat")
        self.assertTrue(res.handled)
        self.assertEqual(res.intent, "sports_match")
        self.assertIsNotNone(res.embed)
        self.assertIn("fuoco", res.voice_reply.lower())

    async def test_router_brain_fallback_chat(self):
        r = FranchinoRouter()
        fake_decision = {
            "intent": "chat",
            "voice_reply": "Sempre carico in console fratello! Magia!",
            "chat_reply": "Sempre carico in console fratello! ✨",
        }
        with patch("brain.brain.process_user_speech", new=AsyncMock(return_value=fake_decision)):
            res = await r.route("come stai stasera?", user_name="Andrea", user_id="3", source="chat")
        self.assertTrue(res.handled)
        self.assertEqual(res.intent, "chat")
        self.assertIn("console", res.voice_reply.lower())


class TestTTSPostDSPCacheAndOverrides(unittest.TestCase):
    def test_find_cached_dsp_tts_and_voice_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_cache = player_mod.TTS_CACHE_DIR
            orig_override = player_mod.VOICE_OVERRIDES_DIR
            try:
                player_mod.TTS_CACHE_DIR = tmpdir
                override_dir = os.path.join(tmpdir, "custom")
                os.makedirs(override_dir, exist_ok=True)
                player_mod.VOICE_OVERRIDES_DIR = override_dir

                phrase = "Magia pura in console!"
                key = player_mod._tts_cache_key(phrase, False)
                override_file = os.path.join(override_dir, f"tts_{key}.mp3")
                with open(override_file, "wb") as f:
                    f.write(b"ID3" + b"\x00" * 200)

                found_path, used_gtts = player_mod.find_cached_tts(phrase, False)
                self.assertEqual(found_path, override_file)
                self.assertFalse(used_gtts)

                dsp_path = player_mod.tts_dsp_cache_path(phrase, dramatic_fable=False, vocalist_mode=True, gtts=False)
                with open(dsp_path, "wb") as f:
                    f.write(b"ID3" + b"\x00" * 200)

                found_dsp = player_mod.find_cached_dsp_tts(phrase, dramatic_fable=False, vocalist_mode=True)
                self.assertEqual(found_dsp, dsp_path)
            finally:
                player_mod.TTS_CACHE_DIR = orig_cache
                player_mod.VOICE_OVERRIDES_DIR = orig_override
