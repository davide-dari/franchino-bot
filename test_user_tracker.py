"""
test_user_tracker.py - Test Suite per il Tracciamento Presenza Utenti
====================================================================
Verifica:
1. Estrazione motivi di assenza ("vado in bagno", "vado a mangiare", ...)
2. Riconoscimento domande ("dov'è andato Marco?", "da quanto è mutato Luca?")
3. Tracciamento durata mute/deafen e uscita dalla vocale
4. Risposte complete su chat e voce (con o senza motivo esplicito)
5. Integrazione in FranchinoRouter
"""

import time
import unittest
from types import SimpleNamespace

from router import FranchinoRouter
from user_tracker import (
    UserPresenceTracker,
    detect_away_reason,
    extract_where_query_target,
    format_elapsed_it,
)


class TestUserTrackerHelpers(unittest.TestCase):
    def test_detect_away_reason(self):
        self.assertEqual(detect_away_reason("ragazzi vado un attimo in bagno"), "è andato in bagno")
        self.assertEqual(detect_away_reason("vado a mangiare ci sentiamo dopo"), "è andato a mangiare")
        self.assertEqual(detect_away_reason("scappo a fumare"), "è andato a fumare")
        self.assertEqual(detect_away_reason("torno subito ragazzi"), "ha detto che torna subito")
        self.assertEqual(detect_away_reason("vado a prendere il caffè"), "è andato in cucina a prendere da bere o un caffè")
        self.assertEqual(detect_away_reason("vado dal meccanico"), "è andato dal meccanico")
        self.assertIsNone(detect_away_reason("che bella canzone"))

    def test_extract_where_query_target(self):
        self.assertEqual(extract_where_query_target("dov'è andato Marco?"), "Marco")
        self.assertEqual(extract_where_query_target("dove è finito Luca adesso"), "Luca")
        self.assertEqual(extract_where_query_target("che fine ha fatto Andrea?"), "Andrea")
        self.assertEqual(extract_where_query_target("da quanto è mutato Davide?"), "Davide")
        self.assertEqual(extract_where_query_target("dov'è il capo?"), "capo")
        # Non deve intercettare query sportive o orari
        self.assertIsNone(extract_where_query_target("dove fanno vedere la partita del Milan?"))
        self.assertIsNone(extract_where_query_target("che ore sono?"))

    def test_format_elapsed_it(self):
        self.assertEqual(format_elapsed_it(1), "1 secondo")
        self.assertEqual(format_elapsed_it(42), "42 secondi")
        self.assertEqual(format_elapsed_it(60), "1 minuto")
        self.assertEqual(format_elapsed_it(125), "2 minuti e 5 secondi")
        self.assertEqual(format_elapsed_it(3600), "1 ora")


class TestUserPresenceTracker(unittest.TestCase):
    def _make_member(self, guild_id: int, user_id: int, name: str):
        return SimpleNamespace(
            id=user_id,
            display_name=name,
            name=name.lower(),
            bot=False,
            guild=SimpleNamespace(id=guild_id),
        )

    def _vs(self, channel_name="Generale", self_mute=False, mute=False, self_deaf=False, deaf=False):
        ch = SimpleNamespace(name=channel_name) if channel_name else None
        return SimpleNamespace(channel=ch, self_mute=self_mute, mute=mute, self_deaf=self_deaf, deaf=deaf)

    def test_reason_from_voice_and_mute_duration(self):
        tr = UserPresenceTracker()
        m = self._make_member(1, 10, "Marco")

        tr.record_utterance(1, 10, "Marco", "ragazzi vado in bagno un attimo", source="voice")
        tr.update_voice_state(m, self._vs(), self._vs(self_mute=True))
        # Simula 120 secondi di muto
        rec = tr.find_record(1, "Marco")
        rec.muted_since = time.monotonic() - 120

        res = tr.answer_where_is(1, "Marco")
        self.assertTrue(res["found"])
        self.assertIn("in bagno", res["voice_reply"].lower())
        self.assertIn("mutato da", res["voice_reply"].lower())
        self.assertIn("2 minuti", res["chat_reply"].lower())

    def test_unknown_reason_falls_back_to_mute_and_last_phrase(self):
        tr = UserPresenceTracker()
        m = self._make_member(1, 20, "Luca")

        tr.record_utterance(1, 20, "Luca", "questa traccia è una bomba", source="voice")
        tr.update_voice_state(m, self._vs(), self._vs(self_mute=True))
        rec = tr.find_record(1, "Luca")
        rec.muted_since = time.monotonic() - 95

        res = tr.answer_where_is(1, "Luca")
        self.assertTrue(res["found"])
        self.assertIsNone(res["reason"])
        self.assertIn("mutato da", res["voice_reply"].lower())
        self.assertIn("questa traccia è una bomba", res["chat_reply"].lower())

    def test_unmute_and_leave_channel(self):
        tr = UserPresenceTracker()
        m = self._make_member(1, 30, "Andrea")
        tr.update_voice_state(m, self._vs("Generale"), self._vs("Generale", self_mute=True))
        tr.update_voice_state(m, self._vs("Generale", self_mute=True), self._vs("Generale", self_mute=False))
        rec = tr.find_record(1, "Andrea")
        self.assertFalse(rec.is_muted)
        self.assertIsNone(rec.muted_since)

        tr.update_voice_state(m, self._vs("Generale"), self._vs(channel_name=None))
        res = tr.answer_where_is(1, "Andrea")
        self.assertIn("uscito", res["voice_reply"].lower())


class TestRouterWhereIsIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_router_answers_where_is_question(self):
        from user_tracker import user_tracker

        user_tracker.record_utterance(999, 77, "Giulia", "vado a prendere il caffè", source="chat")
        router = FranchinoRouter()
        res = await router.route("dov'è andata Giulia?", user_name="Marco", user_id="1", source="chat", guild_id=999)
        self.assertTrue(res.handled)
        self.assertEqual(res.intent, "where_is_user")
        self.assertIsNotNone(res.embed)
        self.assertIn("caffè", res.voice_reply.lower())
