"""
test_uo_guild_utils.py - Test Suite per Utility di Gilda UO Outlands
(Calcolatori Aspect/DPS/Echo e Gestore Alert Boss/Society/Eventi)
"""

import os
import tempfile
import time
import unittest

from uo_guild_utils import (
    GuildAlertManager,
    calculate_aspect_upgrade,
    calculate_dps_estimate,
    calculate_echo_upgrade,
)


class TestUOGuildCalculators(unittest.TestCase):
    def test_aspect_upgrade_calculator(self):
        res = calculate_aspect_upgrade(0, 3)
        self.assertEqual(res["from_tier"], 0)
        self.assertEqual(res["to_tier"], 3)
        self.assertEqual(res["total_cores"], 4 + 6 + 8)
        self.assertEqual(res["total_distillates"], 12 + 18 + 24)
        self.assertEqual(res["total_xp"], 0 + 1500 + 3000)
        self.assertEqual(len(res["breakdown"]), 3)

    def test_dps_estimate_calculator(self):
        res = calculate_dps_estimate(
            base_dps=100.0,
            aspect_tier=10,
            link_count=5,
            link_bonus_pct=2.0,
            mastery_pct=10.0,
            slayer_pct=20.0,
        )
        # aspect=50% + links=10% + mastery=10% => +70% => 1.70x; * 1.20 slayer => 2.04x
        self.assertAlmostEqual(res["total_multiplier"], 2.04, places=2)
        self.assertAlmostEqual(res["final_dps"], 204.0, places=2)

    def test_echo_upgrade_calculator(self):
        res = calculate_echo_upgrade(2)
        self.assertEqual(res["echoes_owned"], 2)
        self.assertEqual(res["next_slot"], 3)
        self.assertEqual(res["estimated_gold"], 3_000_000)


class TestGuildAlertManager(unittest.TestCase):
    def test_add_list_due_recurring_and_remove(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "guild_alerts.json")
            mgr = GuildAlertManager(storage_path=path)

            a1 = mgr.add_alert(100, 200, "Boss Omni", delay_seconds=60, repeat_seconds=0, created_by="Marco")
            a2 = mgr.add_alert(100, 200, "Society Reset", delay_seconds=60, repeat_seconds=3600, created_by="Gilda")

            self.assertEqual(len(mgr.list_alerts(100)), 2)

            # Simula scadenza di entrambi
            future_ts = time.time() + 120
            due = mgr.pop_due_alerts(now_ts=future_ts)
            self.assertEqual(len(due), 2)

            # Solo quello ricorrente deve rimanere riprogrammato
            remaining = mgr.list_alerts(100)
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0]["id"], a2["id"])
            self.assertGreater(remaining[0]["trigger_ts"], future_ts)

            self.assertTrue(mgr.remove_alert(100, a2["id"]))
            self.assertFalse(mgr.remove_alert(100, a1["id"]))
            self.assertEqual(mgr.list_alerts(100), [])

    def test_weekly_society_reset_alert(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "guild_alerts.json")
            mgr = GuildAlertManager(storage_path=path)
            entry = mgr.add_weekly_society_reset(1, 2, created_by="Admin")
            self.assertEqual(entry["repeat_seconds"], 7 * 24 * 3600)
            self.assertGreater(entry["trigger_ts"], time.time())
