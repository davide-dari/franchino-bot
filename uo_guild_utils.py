"""
uo_guild_utils.py - Utility di Gilda UO Outlands (Calcolatori & Alert Timer)
============================================================================
1. Calcolatore Aspect Tier (Cores / Distillates) e DPS / Mastery / Link scaling.
2. Gestore Alert Boss / Society / Eventi di Gilda con persistenza JSON e
   notifiche automatiche in chat e in vocale.
"""

import asyncio
from datetime import datetime, timedelta
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import discord

logger = logging.getLogger("Franchino.UOGuild")

ROME_TZ = ZoneInfo("Europe/Rome")
DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
GUILD_ALERTS_PATH = os.path.join(DATA_DIR, "guild_alerts.json")


# ==============================================================================
# 1. CALCOLATORI UO OUTLANDS (Aspect Tier, DPS, Mastery Link, Echoes)
# ==============================================================================
# Progressione costi per passaggio da tier N-1 -> N (valori di riferimento wiki UO Outlands)
# Ogni voce: (cores_per_piece_set_or_weapon, distillates_per_upgrade)
ASPECT_TIER_STEPS: Dict[int, Dict[str, int]] = {
    1: {"cores": 4, "distillates": 12, "xp": 0},
    2: {"cores": 6, "distillates": 18, "xp": 1500},
    3: {"cores": 8, "distillates": 24, "xp": 3000},
    4: {"cores": 10, "distillates": 30, "xp": 4500},
    5: {"cores": 12, "distillates": 36, "xp": 6000},
    6: {"cores": 14, "distillates": 42, "xp": 7500},
    7: {"cores": 16, "distillates": 48, "xp": 9000},
    8: {"cores": 18, "distillates": 54, "xp": 10500},
    9: {"cores": 20, "distillates": 60, "xp": 12000},
    10: {"cores": 22, "distillates": 66, "xp": 13500},
    11: {"cores": 24, "distillates": 72, "xp": 15000},
    12: {"cores": 26, "distillates": 78, "xp": 16500},
    13: {"cores": 28, "distillates": 84, "xp": 18000},
    14: {"cores": 30, "distillates": 90, "xp": 19500},
    15: {"cores": 32, "distillates": 96, "xp": 21000},
}


def calculate_aspect_upgrade(from_tier: int = 0, to_tier: int = 10) -> Dict[str, Any]:
    """Calcola il totale stimato di Aspect Cores, Distillates e XP da `from_tier` a `to_tier`."""
    start = max(0, min(14, int(from_tier)))
    end = max(start + 1, min(15, int(to_tier)))

    total_cores = 0
    total_distillates = 0
    total_xp = 0
    breakdown = []

    for tier in range(start + 1, end + 1):
        step = ASPECT_TIER_STEPS[tier]
        total_cores += step["cores"]
        total_distillates += step["distillates"]
        total_xp += step["xp"]
        breakdown.append(f"T{tier}: `{step['cores']}` Core / `{step['distillates']}` Distillati")

    return {
        "from_tier": start,
        "to_tier": end,
        "total_cores": total_cores,
        "total_distillates": total_distillates,
        "total_xp": total_xp,
        "breakdown": breakdown,
    }


def calculate_dps_estimate(
    base_dps: float,
    aspect_tier: int = 0,
    link_count: int = 0,
    link_bonus_pct: float = 1.5,
    mastery_pct: float = 0.0,
    slayer_pct: float = 0.0,
) -> Dict[str, Any]:
    """
    Calcola lo scaling DPS stimato combinando:
    - Aspect Tier (stima +5% medio per tier fino a T15)
    - Mastery Links (`link_count * link_bonus_pct`)
    - Bonus extra Mastery / Buff (`mastery_pct`)
    - Slayer / Tome (`slayer_pct`)
    """
    base = max(0.0, float(base_dps))
    tier = max(0, min(15, int(aspect_tier)))
    links = max(0, min(30, int(link_count)))

    aspect_pct = tier * 5.0
    links_total_pct = links * max(0.0, float(link_bonus_pct))
    additive_pct = aspect_pct + links_total_pct + max(0.0, float(mastery_pct))
    mult_core = 1.0 + (additive_pct / 100.0)
    mult_slayer = 1.0 + (max(0.0, float(slayer_pct)) / 100.0)
    final_dps = base * mult_core * mult_slayer

    return {
        "base_dps": base,
        "aspect_tier": tier,
        "aspect_pct": aspect_pct,
        "link_count": links,
        "links_total_pct": links_total_pct,
        "mastery_pct": max(0.0, float(mastery_pct)),
        "slayer_pct": max(0.0, float(slayer_pct)),
        "total_multiplier": mult_core * mult_slayer,
        "final_dps": final_dps,
    }


def calculate_echo_upgrade(echoes_owned: int = 1) -> Dict[str, Any]:
    """Stima i punti/gold di riferimento per sbloccare il prossimo slot Echo su UO Outlands."""
    owned = max(1, min(10, int(echoes_owned)))
    next_slot = owned + 1
    # Stima progressiva tipica in gold equivalent per slot successivo
    estimated_gold = next_slot * 1_000_000
    mastery_xp_needed = next_slot * 100_000
    return {
        "echoes_owned": owned,
        "next_slot": next_slot,
        "estimated_gold": estimated_gold,
        "mastery_xp_needed": mastery_xp_needed,
    }


# ==============================================================================
# 2. GESTORE ALERT BOSS / SOCIETY / EVENTI DI GILDA
# ==============================================================================
class GuildAlertManager:
    """Gestisce timer one-shot e ricorrenti per Boss, Society e reset settimanali UO Outlands."""

    def __init__(self, storage_path: str = GUILD_ALERTS_PATH):
        self.storage_path = storage_path
        # Lista di dict: {"id", "guild_id", "channel_id", "label", "trigger_ts", "repeat_seconds", "created_by"}
        self._alerts: List[Dict[str, Any]] = []
        self._next_id = 1
        self._load()

    def _load(self) -> None:
        try:
            if os.path.isfile(self.storage_path):
                with open(self.storage_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._alerts = data.get("alerts", [])
                    self._next_id = int(data.get("next_id", len(self._alerts) + 1))
        except Exception as e:
            logger.debug(f"Impossibile caricare guild_alerts.json: {e}")

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.storage_path), exist_ok=True)
            with open(self.storage_path, "w", encoding="utf-8") as f:
                json.dump({"next_id": self._next_id, "alerts": self._alerts}, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.debug(f"Impossibile salvare guild_alerts.json: {e}")

    def add_alert(
        self,
        guild_id: int,
        channel_id: int,
        label: str,
        delay_seconds: float,
        repeat_seconds: float = 0.0,
        created_by: str = "Gilda",
    ) -> Dict[str, Any]:
        alert_id = self._next_id
        self._next_id += 1
        entry = {
            "id": alert_id,
            "guild_id": int(guild_id),
            "channel_id": int(channel_id),
            "label": label.strip()[:120],
            "trigger_ts": time.time() + max(10.0, float(delay_seconds)),
            "repeat_seconds": max(0.0, float(repeat_seconds)),
            "created_by": created_by,
        }
        self._alerts.append(entry)
        self._save()
        return entry

    def add_weekly_society_reset(self, guild_id: int, channel_id: int, created_by: str = "Gilda") -> Dict[str, Any]:
        """Imposta un alert ricorrente ogni settimana per il reset Society Jobs (Lunedì 00:00 Europe/Rome)."""
        now = datetime.now(ROME_TZ)
        days_until_monday = (7 - now.weekday()) % 7
        if days_until_monday == 0:
            days_until_monday = 7
        next_monday = (now + timedelta(days=days_until_monday)).replace(hour=0, minute=0, second=0, microsecond=0)
        delay = max(60.0, (next_monday - now).total_seconds())
        return self.add_alert(
            guild_id=guild_id,
            channel_id=channel_id,
            label="Reset Settimanale Society Jobs (UO Outlands)",
            delay_seconds=delay,
            repeat_seconds=7 * 24 * 3600,
            created_by=created_by,
        )

    def list_alerts(self, guild_id: int) -> List[Dict[str, Any]]:
        gid = int(guild_id)
        items = [a for a in self._alerts if a.get("guild_id") == gid]
        items.sort(key=lambda x: x.get("trigger_ts", 0))
        return items

    def remove_alert(self, guild_id: int, alert_id: int) -> bool:
        gid = int(guild_id)
        before = len(self._alerts)
        self._alerts = [a for a in self._alerts if not (a.get("guild_id") == gid and a.get("id") == int(alert_id))]
        changed = len(self._alerts) != before
        if changed:
            self._save()
        return changed

    def pop_due_alerts(self, now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
        """Restituisce gli alert scaduti e riprogramma automaticamente quelli ricorrenti."""
        now = time.time() if now_ts is None else now_ts
        due: List[Dict[str, Any]] = []
        remaining: List[Dict[str, Any]] = []
        changed = False

        for a in self._alerts:
            if float(a.get("trigger_ts", 0)) <= now:
                due.append(dict(a))
                changed = True
                rep = float(a.get("repeat_seconds", 0))
                if rep > 0:
                    a["trigger_ts"] = now + rep
                    remaining.append(a)
            else:
                remaining.append(a)

        if changed:
            self._alerts = remaining
            self._save()
        return due

    async def process_due_alerts(self, bot: discord.Client, player_manager=None) -> int:
        due = self.pop_due_alerts()
        if not due:
            return 0
        sent = 0
        for a in due:
            channel = bot.get_channel(int(a.get("channel_id", 0)))
            guild = bot.get_guild(int(a.get("guild_id", 0)))
            player = player_manager.get_player(guild) if (player_manager and guild) else None
            is_recurring = float(a.get("repeat_seconds", 0)) > 0

            if channel:
                embed = discord.Embed(
                    title=f"⚔️⏰ Alert Gilda UO Outlands: {a['label']}",
                    description=(
                        f"Richiesto da **{a.get('created_by', 'Gilda')}**."
                        + ("\n🔁 *Timer ricorrente automaticamente riprogrammato.*" if is_recurring else "")
                    ),
                    color=0xE67E22,
                )
                try:
                    await channel.send(embed=embed)
                    sent += 1
                except Exception:
                    pass

            if player and player.voice_client and player.voice_client.is_connected() and not player.is_playing():
                voice_msg = f"Attenzione gilda! Alert UO Outlands: {a['label']}!"
                asyncio.create_task(player.speak_tts(voice_msg, wait=False, interrupt_music=False))
        return sent


guild_alerts = GuildAlertManager()
