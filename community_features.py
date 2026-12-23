"""
community_features.py - Funzionalità Community di Franchino
==========================================================
1. LiveMatchTracker: segui una squadra (es. Milan, Inter, Juventus, Napoli)
   e ricevi avvisi automatici in chat e in vocale per calcio d'inizio, gol e fischio finale.
2. FranchinoQuizManager: quiz interattivo multi-categoria (Musica/DJ, Calcio, UO Outlands)
   con pulsanti Discord e classifica salvata su Central Hub.
"""

import asyncio
import json
import logging
import os
import random
from typing import Any, Dict, List, Optional, Tuple

import discord

logger = logging.getLogger("Franchino.Community")

DATA_DIR = os.getenv("DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
FOLLOWED_TEAMS_PATH = os.path.join(DATA_DIR, "followed_teams.json")


class LiveMatchTracker:
    """Monitora le squadre seguite per ogni server e notifica gol/inizio/fine."""

    def __init__(self, storage_path: str = FOLLOWED_TEAMS_PATH):
        self.storage_path = storage_path
        # {guild_id_str: {"channel_id": int, "teams": [str, ...]}}
        self._followed: Dict[str, Dict[str, Any]] = {}
        # {(guild_id_str, match_id): {"score": str, "is_live": bool, "is_completed": bool}}
        self._last_state: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            if os.path.isfile(self.storage_path):
                with open(self.storage_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._followed = data
        except Exception as e:
            logger.debug(f"Impossibile caricare followed_teams.json: {e}")

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.storage_path), exist_ok=True)
            with open(self.storage_path, "w", encoding="utf-8") as f:
                json.dump(self._followed, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.debug(f"Impossibile salvare followed_teams.json: {e}")

    def follow_team(self, guild_id: int, channel_id: int, team_name: str) -> Tuple[bool, List[str]]:
        gid = str(guild_id)
        team = (team_name or "").strip()
        if not team:
            return False, self.list_followed(guild_id)
        entry = self._followed.setdefault(gid, {"channel_id": channel_id, "teams": []})
        entry["channel_id"] = channel_id
        teams: List[str] = entry.setdefault("teams", [])
        if any(t.lower() == team.lower() for t in teams):
            return False, list(teams)
        teams.append(team)
        self._save()
        return True, list(teams)

    def unfollow_team(self, guild_id: int, team_name: str) -> Tuple[bool, List[str]]:
        gid = str(guild_id)
        entry = self._followed.get(gid)
        if not entry:
            return False, []
        team_low = (team_name or "").strip().lower()
        teams: List[str] = entry.get("teams", [])
        new_teams = [t for t in teams if t.lower() != team_low]
        if len(new_teams) == len(teams):
            return False, list(teams)
        entry["teams"] = new_teams
        if not new_teams:
            self._followed.pop(gid, None)
        self._save()
        return True, new_teams

    def list_followed(self, guild_id: int) -> List[str]:
        entry = self._followed.get(str(guild_id)) or {}
        return list(entry.get("teams") or [])

    def has_any_followed(self) -> bool:
        return any(bool(v.get("teams")) for v in self._followed.values())

    def evaluate_events(self, guild_id: int, matches: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        """Confronta i match correnti con lo stato precedente e restituisce gli eventi da notificare."""
        gid = str(guild_id)
        teams = self.list_followed(guild_id)
        if not teams:
            return []

        alerts: List[Dict[str, str]] = []
        teams_low = [t.lower() for t in teams]

        for m in matches:
            title = m.get("title") or ""
            title_low = title.lower()
            if not any(t in title_low for t in teams_low):
                continue

            mid = str(m.get("id") or title_low)
            score = (m.get("score") or "").strip()
            is_live = bool(m.get("is_live"))
            is_completed = bool(m.get("is_completed"))
            league = m.get("league") or m.get("sport") or ""
            key = (gid, mid)
            prev = self._last_state.get(key)

            if prev is None:
                self._last_state[key] = {
                    "score": score,
                    "is_live": is_live,
                    "is_completed": is_completed,
                }
                continue

            if is_live and not prev["is_live"]:
                alerts.append({
                    "kind": "kickoff",
                    "title": f"⚽ Calcio d'inizio: {title}",
                    "league": league,
                    "score": score or "0-0",
                    "voice": f"Attenzione ragazzi! È appena iniziata {title.replace(' vs ', ' contro ')}! Magia!",
                })
            elif score and prev["score"] and score != prev["score"] and is_live:
                alerts.append({
                    "kind": "goal",
                    "title": f"🚨 GOOOL! {title}",
                    "league": league,
                    "score": score,
                    "voice": f"Gooool ragazzi! Aggiornamento risultato per {title.replace(' vs ', ' contro ')}: siamo {score}!",
                })
            elif is_completed and not prev["is_completed"]:
                alerts.append({
                    "kind": "fulltime",
                    "title": f"🏁 Fischio finale: {title}",
                    "league": league,
                    "score": score or "Finale",
                    "voice": f"Fischio finale ragazzi per {title.replace(' vs ', ' contro ')}! Risultato finale {score}!",
                })

            self._last_state[key] = {
                "score": score,
                "is_live": is_live,
                "is_completed": is_completed,
            }

        return alerts

    async def poll_once(self, bot: discord.Client, player_manager=None) -> int:
        """Esegue un controllo singolo su tutte le squadre seguite."""
        if not self.has_any_followed():
            return 0
        from sports_scraper import sports_scraper

        # Interroga i campionati principali + eventi live
        tasks = [
            sports_scraper.fetch_league_events(lk)
            for lk in ("serie_a", "champions_league", "premier_league", "la_liga", "bundesliga", "coppa_italia", "nba", "euroleague")
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        all_matches: List[Dict[str, Any]] = []
        for r in results:
            if isinstance(r, list):
                all_matches.extend(r)

        sent = 0
        for gid_str, cfg in list(self._followed.items()):
            if not cfg.get("teams"):
                continue
            try:
                gid = int(gid_str)
            except ValueError:
                continue
            alerts = self.evaluate_events(gid, all_matches)
            if not alerts:
                continue

            channel = bot.get_channel(int(cfg.get("channel_id", 0)))
            guild = bot.get_guild(gid)
            player = player_manager.get_player(guild) if (player_manager and guild) else None

            for al in alerts:
                if channel:
                    embed = discord.Embed(
                        title=al["title"],
                        description=f"**Risultato:** `{al['score']}`" + (f"\n🏆 *{al['league']}*" if al.get("league") else ""),
                        color=0xE74C3C if al["kind"] == "goal" else 0x2ECC71,
                    )
                    try:
                        await channel.send(embed=embed)
                        sent += 1
                    except Exception:
                        pass
                if player and player.voice_client and player.voice_client.is_connected() and not player.is_playing():
                    asyncio.create_task(player.speak_tts(al["voice"], wait=False, interrupt_music=False))
        return sent


# ==============================================================================
# QUIZ INTERATTIVO FRANCHINO (Musica, Calcio, UO Outlands)
# ==============================================================================
QUIZ_BANK: List[Dict[str, Any]] = [
    {
        "category": "musica",
        "question": "In quale celebre discoteca toscana degli anni '90 Franchino era il vocalist simbolo insieme a Ricky Le Roy e Mario Più?",
        "options": ["Jaiss / Insomnia", "Cocoricò", "Number One", "Pacha Ibiza"],
        "answer_idx": 0,
    },
    {
        "category": "musica",
        "question": "Qual è il celebre slogan-mantra che Franchino ripeteva nei suoi set?",
        "options": ["Vivere per vivere", "Non mollare mai", "Musica senza fine", "Balla fino all'alba"],
        "answer_idx": 0,
    },
    {
        "category": "musica",
        "question": "Quale genere musicale è stato portato in Italia dal collettivo Metempsicosi?",
        "options": ["Progressive / Techno", "Reggaeton", "Trap", "Metal"],
        "answer_idx": 0,
    },
    {
        "category": "musica",
        "question": "Quale strumento elettronico classico degli anni '80 è famoso per la linea di basso acida (303)?",
        "options": ["Roland TB-303", "Fender Stratocaster", "Yamaha DX7", "Korg M1"],
        "answer_idx": 0,
    },
    {
        "category": "calcio",
        "question": "Quante Champions League ha vinto il Milan nella sua storia?",
        "options": ["7", "5", "9", "3"],
        "answer_idx": 0,
    },
    {
        "category": "calcio",
        "question": "Quale nazionale ha vinto il Mondiale di calcio nel 2006 a Berlino?",
        "options": ["Italia", "Francia", "Brasile", "Germania"],
        "answer_idx": 0,
    },
    {
        "category": "calcio",
        "question": "Quale giocatore detiene il record di gol in una singola stagione di Serie A (36 gol)?",
        "options": ["Higuain / Immobile", "Totti", "Del Piero", "Baggio"],
        "answer_idx": 0,
    },
    {
        "category": "outlands",
        "question": "Su UO Outlands, qual è la skill necessaria per usare i Summon da mago potenziati?",
        "options": ["Spirit Speak", "Animal Taming", "Tracking", "Camping"],
        "answer_idx": 0,
    },
    {
        "category": "outlands",
        "question": "Su UO Outlands, come si chiama il sistema di progressione PvM basato su nuclei e distillati?",
        "options": ["Aspect", "Virtue", "Chivalry", "Bushido"],
        "answer_idx": 0,
    },
    {
        "category": "outlands",
        "question": "Quale dungeon di UO Outlands è famoso per i suoi scheletri, ossa e tema necromantico?",
        "options": ["Ossuary", "Inferno", "Pulma", "Nusero"],
        "answer_idx": 0,
    },
]


class QuizAnswerView(discord.ui.View):
    """Pulsanti interattivi A/B/C/D per il quiz di Franchino."""

    def __init__(self, question_data: Dict[str, Any], timeout: float = 25.0):
        super().__init__(timeout=timeout)
        self.question_data = question_data
        self.winner_id: Optional[int] = None
        self.winner_name: Optional[str] = None
        self.answered_users: set[int] = set()

        options = list(question_data["options"])
        correct_text = options[question_data["answer_idx"]]
        random.shuffle(options)
        self.correct_idx = options.index(correct_text)
        self.shuffled_options = options

        labels = ["A", "B", "C", "D"]
        for idx, opt in enumerate(options):
            btn = discord.ui.Button(
                label=f"{labels[idx]}: {opt}"[:80],
                style=discord.ButtonStyle.primary,
                custom_id=f"quiz_opt_{idx}",
            )
            btn.callback = self._make_callback(idx)
            self.add_item(btn)

    def _make_callback(self, idx: int):
        async def _cb(interaction: discord.Interaction):
            if self.winner_id is not None:
                await interaction.response.send_message("⏱️ Qualcuno ha già indovinato!", ephemeral=True)
                return
            if interaction.user.id in self.answered_users:
                await interaction.response.send_message("❌ Hai già provato a rispondere a questa domanda!", ephemeral=True)
                return
            self.answered_users.add(interaction.user.id)

            if idx == self.correct_idx:
                self.winner_id = interaction.user.id
                self.winner_name = interaction.user.display_name
                for child in self.children:
                    child.disabled = True
                self.stop()
                from central_hub import hub
                if interaction.guild:
                    await hub.record_quiz_win(
                        str(interaction.guild.id),
                        str(interaction.user.id),
                        interaction.user.display_name,
                        points=1,
                    )
                await interaction.response.edit_message(
                    content=f"🏆 **{interaction.user.display_name}** ha indovinato! Risposta esatta: **{self.shuffled_options[idx]}** (+1 punto!)",
                    view=self,
                )
            else:
                await interaction.response.send_message("❌ Risposta sbagliata! Riprova alla prossima domanda.", ephemeral=True)

        return _cb


def pick_quiz_question(category: Optional[str] = None) -> Dict[str, Any]:
    """Sceglie una domanda casuale, opzionalmente filtrata per categoria."""
    cat = (category or "").strip().lower()
    pool = [q for q in QUIZ_BANK if q["category"] == cat] if cat in ("musica", "calcio", "outlands") else QUIZ_BANK
    return random.choice(pool)


match_tracker = LiveMatchTracker()
