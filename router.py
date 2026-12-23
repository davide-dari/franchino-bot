"""
router.py - Router Unificato Chat + Voce di Franchino Bot
=========================================================
Unifica la risoluzione delle richieste naturali provenienti sia dalla chat
testuale (`on_message` in main.py) che dal riconoscimento vocale
(`voice_commands.py`), sfruttando:
1. Smart Assistant deterministico (ora, meteo, matematica, dadi/moneta, barzellette, timer)
2. UO Outlands Wiki & Help (database SQLite locale sub-ms)
3. Motore Sportivo & Palinsesto (`sports_scraper`)
4. Cervello AI (`brain.process_user_speech`) con memoria conversazionale e cache Hub
"""

from dataclasses import dataclass, field
import asyncio
import logging
import re
from typing import Any, Dict, Optional

import discord

logger = logging.getLogger("Franchino.Router")


@dataclass
class RouteResult:
    """Risultato strutturato del routing di una richiesta naturale."""

    handled: bool
    intent: str
    chat_reply: str = ""
    voice_reply: str = ""
    embed: Optional[discord.Embed] = None
    view: Optional[discord.ui.View] = None
    extra: Dict[str, Any] = field(default_factory=dict)


class FranchinoRouter:
    """Router condiviso tra chat testuale e voce per domande e assistente."""

    @staticmethod
    def _is_sports_query(text: str) -> bool:
        t = (text or "").lower().strip()
        if any(
            k in t
            for k in (
                "chi gioca",
                "partite di",
                "match di",
                "palinsesto",
                "serie a",
                "champions",
                "europa league",
                "conference league",
                "premier league",
                "eurolega",
                "euroleague",
                "prossima gara",
                "prossimo gp",
                "quando corre",
                "formula 1",
                "motogp",
                "moto gp",
            )
        ):
            return True
        if re.search(r"\b(?:f1|nba|atp|wta|sinner|alcaraz|ferrari)\b", t) and any(
            w in t for w in ("quando", "chi", "partita", "partite", "gara", "match", "stasera", "oggi")
        ):
            return True
        return False

    async def _handle_smart_assistant(
        self,
        sa_intent: str,
        text: str,
        user_name: str,
        user_id: str,
        guild_id: int = 0,
        notify_channel=None,
    ) -> Optional[RouteResult]:
        from smart_assistant import (
            choose_option,
            evaluate_math_expression,
            extract_city_from_query,
            flip_coin,
            format_duration_italian,
            get_current_time_info,
            get_vocalist_joke,
            get_weather_info,
            is_timer_cancel_query,
            is_timer_status_query,
            parse_timer_request,
            roll_dice,
            timer_manager,
        )

        if sa_intent == "time":
            info = get_current_time_info(text)
            return RouteResult(
                handled=True,
                intent="smart_time",
                chat_reply=info.get("chat_reply") or "",
                voice_reply=info.get("voice_reply") or "",
                embed=info.get("embed"),
            )

        if sa_intent == "weather":
            city = extract_city_from_query(text)
            info = await get_weather_info(city)
            return RouteResult(
                handled=True,
                intent="smart_weather",
                chat_reply=info.get("chat_reply") or "",
                voice_reply=info.get("voice_reply") or "",
                embed=info.get("embed"),
            )

        if sa_intent == "math":
            info = evaluate_math_expression(text)
            return RouteResult(
                handled=True,
                intent="smart_math",
                chat_reply=info.get("chat_reply") or "",
                voice_reply=info.get("voice_reply") or "",
                embed=info.get("embed"),
            )

        if sa_intent == "random":
            t_low = text.lower()
            if "moneta" in t_low or "testa o croce" in t_low:
                info = flip_coin()
            elif "dado" in t_low or "dadi" in t_low:
                sides_match = re.search(r"(\d+)", t_low)
                sides = int(sides_match.group(1)) if sides_match else 6
                info = roll_dice(sides=max(2, min(1000, sides)))
            else:
                info = choose_option(text)
            return RouteResult(
                handled=True,
                intent="smart_random",
                chat_reply=info.get("chat_reply") or "",
                voice_reply=info.get("voice_reply") or "",
                embed=info.get("embed"),
            )

        if sa_intent == "joke":
            info = get_vocalist_joke()
            return RouteResult(
                handled=True,
                intent="smart_joke",
                chat_reply=info.get("chat_reply") or "",
                voice_reply=info.get("voice_reply") or "",
                embed=info.get("embed"),
            )

        if sa_intent == "timer":
            if is_timer_cancel_query(text):
                cancelled = timer_manager.cancel_timers(guild_id)
                if cancelled:
                    msg = f"⏹️ Timer annullato ({len(cancelled)} attivi rimossi)."
                    voice = "Timer annullato ragazzi! Reset completato!"
                else:
                    msg = "ℹ️ Non ci sono timer attivi al momento."
                    voice = "Non c'è nessun timer attivo in console!"
                return RouteResult(handled=True, intent="smart_timer_cancel", chat_reply=msg, voice_reply=voice)

            if is_timer_status_query(text):
                active = timer_manager.get_timers(guild_id)
                if not active:
                    return RouteResult(
                        handled=True,
                        intent="smart_timer_status",
                        chat_reply="ℹ️ Nessun timer attivo al momento.",
                        voice_reply="Non ci sono timer attivi in console!",
                    )
                lines = [
                    f"⏱️ **{t.label}**: mancano **{format_duration_italian(int(t.remaining_seconds()))}**"
                    for t in active
                ]
                voice = f"Mancano {format_duration_italian(int(active[0].remaining_seconds()))} per {active[0].label}!"
                return RouteResult(
                    handled=True,
                    intent="smart_timer_status",
                    chat_reply="\n".join(lines),
                    voice_reply=voice,
                )

            seconds, label = parse_timer_request(text)
            if seconds > 0:
                async def _on_expire(expired_timer):
                    if notify_channel is not None:
                        try:
                            await notify_channel.send(
                                f"⏰ **DRIIIIN!** È scaduto il timer **{expired_timer.label}** impostato da **{expired_timer.user_name}**!"
                            )
                        except Exception:
                            pass

                timer_manager.start_timer(
                    guild_id=guild_id,
                    user_id=int(user_id) if str(user_id).isdigit() else 0,
                    user_name=user_name,
                    seconds=seconds,
                    label=label,
                    on_expire_callback=_on_expire,
                )
                dur_it = format_duration_italian(seconds)
                return RouteResult(
                    handled=True,
                    intent="smart_timer_start",
                    chat_reply=f"⏱️ Timer **{label}** impostato per **{dur_it}**!",
                    voice_reply=f"Timer {label} impostato per {dur_it} ragazzi! Vi avviso io!",
                )

        return None

    async def _build_sports_result(self, query: str) -> Optional[RouteResult]:
        from sports_scraper import sports_scraper

        res = await sports_scraper.search_event(query)
        if not res or not res.get("found"):
            return None

        voice_summary = res.get("voice_summary") or "Ecco il palinsesto sportivo aggiornato in chat!"
        matches = res.get("matches") or []
        best = res.get("best_match")

        embed = discord.Embed(
            title="⚽🏀🏎️ Palinsesto Sportivo • Console Franchino",
            description=res.get("alternative_note") or f"🎙️ *\"{voice_summary}\"*",
            color=0x2ECC71,
        )
        if matches:
            lines = []
            for m in matches[:8]:
                title = m.get("title", "Evento")
                league = m.get("league") or m.get("sport") or ""
                status = m.get("status") or m.get("time") or ""
                url = m.get("url") or ""
                line = f"• **{title}** ({league}) — {status}"
                if url:
                    line += f" ([Info]({url}))"
                lines.append(line)
            embed.add_field(name="📅 Incontri in programma", value="\n".join(lines)[:1024], inline=False)
        elif best:
            embed.add_field(
                name=best.get("sport_name", "🏆 Evento"),
                value=f"**{best.get('title', '')}**\n{best.get('time', '')}",
                inline=False,
            )

        pal_url = res.get("palinsesto_url") or res.get("portal_url")
        if pal_url:
            embed.set_footer(text=f"Franchino Sports • {pal_url}")

        return RouteResult(
            handled=True,
            intent="sports_match",
            chat_reply=f"🎙️ {voice_summary}",
            voice_reply=voice_summary,
            embed=embed,
            extra={"sports_result": res},
        )

    async def route(
        self,
        text: str,
        user_name: str,
        user_id: str,
        source: str = "chat",
        current_song_title: Optional[str] = None,
        channel_name: Optional[str] = None,
        guild_id: int = 0,
        notify_channel=None,
        guild_members=None,
        bot=None,
    ) -> RouteResult:
        """Instrada una domanda naturale verso il motore più adatto (deterministico prima, poi LLM)."""
        cleaned = (text or "").strip()
        if not cleaned:
            return RouteResult(handled=False, intent="empty")

        # -1. "Che cosa sai fare?" (registro dinamico auto-aggiornato, 0 ms)
        try:
            from capabilities import build_capabilities_embed_and_voice, is_capabilities_question

            if is_capabilities_question(cleaned):
                embed, voice = build_capabilities_embed_and_voice(bot=bot)
                return RouteResult(
                    handled=True,
                    intent="capabilities",
                    chat_reply="",
                    voice_reply=voice,
                    embed=embed,
                )
        except Exception as e:
            logger.debug(f"Errore capabilities nel router: {e}")

        # 0. Presenza utenti ("dov'è andato Marco?" / "da quanto è mutato Luca?")
        try:
            from user_tracker import extract_where_query_target, user_tracker

            where_target = extract_where_query_target(cleaned)
            if where_target and guild_id:
                res_where = user_tracker.answer_where_is(guild_id, where_target, guild_members=guild_members)
                embed = discord.Embed(
                    title=f"🕵️ Dove è finito {res_where.get('name', where_target)}?",
                    description=res_where["chat_reply"],
                    color=0x3498DB if res_where.get("found") else 0x95A5A6,
                )
                return RouteResult(
                    handled=True,
                    intent="where_is_user",
                    chat_reply=res_where["chat_reply"],
                    voice_reply=res_where["voice_reply"],
                    embed=embed,
                    extra={"where_result": res_where},
                )
        except Exception as e:
            logger.debug(f"Errore user_tracker nel router: {e}")

        # 1. Smart Assistant (ora, meteo, matematica, dadi, barzellette, timer)
        try:
            from smart_assistant import detect_smart_assistant_intent

            sa_intent = detect_smart_assistant_intent(cleaned)
            if sa_intent:
                sa_res = await self._handle_smart_assistant(
                    sa_intent,
                    cleaned,
                    user_name=user_name,
                    user_id=user_id,
                    guild_id=guild_id,
                    notify_channel=notify_channel,
                )
                if sa_res is not None:
                    return sa_res
        except Exception as e:
            logger.debug(f"Errore Smart Assistant nel router: {e}")

        # 2. Sport (prima di UO Outlands per non confondere "partita" / "serie a" / "f1")
        if self._is_sports_query(cleaned):
            try:
                sp_res = await self._build_sports_result(cleaned)
                if sp_res is not None:
                    return sp_res
            except Exception as e:
                logger.debug(f"Errore sports_scraper nel router: {e}")

        # 3. UO Outlands Wiki / Help (sub-ms su SQLite locale)
        try:
            from outlands_wiki import (
                get_outlands_help_embed,
                is_help_question,
                is_wiki_question,
                query_outlands_wiki,
            )

            if is_help_question(cleaned):
                embed = get_outlands_help_embed()
                voice = "Ecco la guida rapida dei comandi di UO Outlands in chat ragazzi!"
                return RouteResult(
                    handled=True,
                    intent="outlands_help",
                    chat_reply="📜 Ecco la guida rapida ai comandi **UO Outlands**:",
                    voice_reply=voice,
                    embed=embed,
                )

            is_wiki, topic = is_wiki_question(cleaned)
            if is_wiki:
                wiki_res = await asyncio.wait_for(query_outlands_wiki(topic or cleaned), timeout=12.0)
                if wiki_res and wiki_res.get("found"):
                    voice = wiki_res.get("voice_summary") or "Ho trovato le info di UO Outlands in chat!"
                    return RouteResult(
                        handled=True,
                        intent="outlands_wiki",
                        chat_reply=wiki_res.get("chat_reply") or f"📚 **{wiki_res.get('title', 'UO Outlands')}**",
                        voice_reply=voice,
                        embed=wiki_res.get("embed"),
                        extra={"wiki_result": wiki_res},
                    )
        except Exception as e:
            logger.debug(f"Errore Outlands Wiki nel router: {e}")

        # 4. Cervello AI (Gemma 2 2B + Memoria Conversazionale + Hub Cache + Fallback)
        from brain import brain

        decision = await brain.process_user_speech(
            user_name=user_name,
            user_id=str(user_id),
            text=cleaned,
            current_song_title=current_song_title,
            channel_name=channel_name or ("Chat" if source == "chat" else "Voce"),
        )
        intent = decision.get("intent") or "chat"
        voice_reply = decision.get("voice_reply") or "Eccomi fratello! Dimmi pure!"
        chat_reply = decision.get("chat_reply") or voice_reply

        if intent == "sports_match":
            try:
                sp_res = await self._build_sports_result(decision.get("sport_query") or cleaned)
                if sp_res is not None:
                    return sp_res
            except Exception:
                pass

        if intent == "wiki_guide":
            try:
                from outlands_wiki import query_outlands_wiki

                wq = decision.get("wiki_topic") or cleaned
                wiki_res = await asyncio.wait_for(query_outlands_wiki(wq), timeout=12.0)
                if wiki_res and wiki_res.get("found"):
                    return RouteResult(
                        handled=True,
                        intent="wiki_guide",
                        chat_reply=wiki_res.get("chat_reply") or chat_reply,
                        voice_reply=wiki_res.get("voice_summary") or voice_reply,
                        embed=wiki_res.get("embed"),
                        extra={"decision": decision, "wiki_result": wiki_res},
                    )
            except Exception:
                pass

        if intent == "fable":
            try:
                fable = await brain.generate_live_fable(user_name)
                return RouteResult(
                    handled=True,
                    intent="fable",
                    chat_reply=f"🌙 *{fable}*",
                    voice_reply=fable,
                    extra={"decision": decision},
                )
            except Exception:
                pass

        return RouteResult(
            handled=True,
            intent=intent,
            chat_reply=chat_reply,
            voice_reply=voice_reply,
            extra={"decision": decision},
        )


franchino_router = FranchinoRouter()
