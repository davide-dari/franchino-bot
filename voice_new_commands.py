"""
voice_new_commands.py - Handler Vocali per i Comandi Community & UO Outlands
============================================================================
Mantiene `voice_commands.py` leggero gestendo a voce tutti i comandi aggiunti:
- Top console / Classifica brani & DJ (`/top`)
- Segui / Unsegui / Seguite squadre (`/segui`, `/unsegui`, `/seguite`)
- Quiz interattivo & classifica quiz (`/quiz`, `/quiz_classifica`)
- Calcolatori UO Outlands (`/aspect`, `/dps`, `/echo`)
- Alert di gilda UO Outlands (`/gilda_timer`, `/gilda_society_reset`, `/gilda_timers`, `/gilda_timer_cancella`)
"""

import asyncio
import logging
import re
from typing import Any, Optional

import discord

logger = logging.getLogger("Franchino.VoiceNewCommands")


async def try_handle_new_voice_command(
    sink: Any,
    user: Any,
    command_part: str,
    cmd_lower: str,
) -> bool:
    """
    Se `cmd_lower` corrisponde a uno dei comandi community / gilda UO Outlands,
    lo esegue (embed in chat + risposta vocale TTS) e ritorna True.
    """
    player = sink.player
    guild = getattr(player, "guild", None)
    if not guild:
        return False
    gid = guild.id
    gid_str = str(gid)
    uname = getattr(user, "display_name", "Utente")
    channel_id = getattr(getattr(player, "text_channel", None), "id", 0)

    def _speak(text: str):
        if text:
            asyncio.create_task(player.speak_tts(text, wait=False, interrupt_music=True))

    # ------------------------------------------------------------------
    # -1.5 APRI FRANCHINO APP / SITO WEB ("web", "dashboard", "app", "apri l'app", "apri franchino app", "metti app")
    # ------------------------------------------------------------------
    cmd_no_wake = re.sub(r"\b(?:franchin[oaie]|frankin[oaie]|francin[oaie]|franhin[oaie]|hey|ehi|e)\b", " ", cmd_lower)
    cmd_no_wake = re.sub(r"\s+", " ", cmd_no_wake).strip(" .,!?")
    if (
        cmd_no_wake in (
            "web", "app", "l'app", "l’app", "lap", "lapp", "l'ap", "l’ap",
            "webapp", "web app", "dashboard", "sito", "ui", "pannello",
            "console web", "lettore web",
        )
        or re.search(
            r"\b(?:apri|metti|dammi|mostra(?:mi)?|manda(?:mi)?|invia(?:mi)?|passa(?:mi)?|aprimi|mettimi|link)\s+"
            r"(?:(?:il|la|lo|l['’]|dell['’])\s*)?(?:(?:link\s+(?:del(?:la)?\s+)?))?(?:app|lap|lapp|l['’]?ap|webapp|web\s*app|web|sito|dashboard|interfaccia|pannello|console\s+web|lettore\s+web)\b",
            cmd_no_wake,
        )
        or re.search(
            r"\b(?:lettore\s+web|interfaccia\s+web|pagina\s+web|pannello\s+web|dashboard\s+web|apri\s+(?:l['’]?\s*)?(?:app|lap|lapp|l['’]?ap|web|dashboard|sito))\b",
            cmd_no_wake,
        )
    ):
        from web_ui import get_web_ui_url, make_web_app_launcher_view
        base_url = get_web_ui_url()
        logger.info("📱 Comando vocale Web App attivato da %s (cmd='%s', norm='%s')", uname, cmd_lower, cmd_no_wake)
        embed = discord.Embed(
            title="📱 Franchino App • Console Web",
            description=f"🔗 **Link diretto:** {base_url}\nPremi il pulsante qui sotto per aprire l'interfaccia web!",
            color=0x1DB954,
        )
        view = make_web_app_launcher_view()
        await sink._notify_channel(embed=embed, view=view)
        _speak("Ti ho messo in chat il pulsante per aprire l'app web di Franchino!")
        return True

    # ------------------------------------------------------------------
    # -1.2 AVVIA AUDIO / SUONO SOUNDBOARD ("avvia audio <nome>", "metti suono <nome>")
    # ------------------------------------------------------------------
    m_sfx = re.match(
        r"^(?:avvia|metti|riproduci|fai\s+partire|lancia|suona|manda|play)\s+"
        r"(?:(?:l['’]|il|lo|la|un|una)\s+)?(?:audio|suono|effetto|sound|soundboard|soundbar)(?:\s+(?:della|dello|del|di|in|su|sulla))?\s+(.+)$",
        cmd_no_wake,
        flags=re.IGNORECASE,
    )
    if m_sfx:
        sfx_query = (m_sfx.group(1) or "").strip(" .,!?\"'")
        if sfx_query:
            from sfx_cooldown import check_sfx_cooldown, format_cooldown_message, mark_sfx_used
            from web_ui import find_and_play_sfx
            vc = getattr(player, "voice_client", None)
            if not vc or not vc.is_connected():
                await sink._notify_channel("⚠️ Non sono connesso in vocale!")
                return True
            gid = getattr(getattr(player, "guild", None), "id", None) or "default"
            uid = getattr(user, "id", None)
            allowed, rem_s, _ = check_sfx_cooldown(gid, user_name=uname, user_id=uid)
            if not allowed:
                await sink._notify_channel(f"⏳ {format_cooldown_message(rem_s)}")
                _speak(format_cooldown_message(rem_s, voice=True))
                return True
            played_label = await find_and_play_sfx(player, sfx_query)
            if played_label:
                mark_sfx_used(gid, user_name=uname, user_id=uid)
                logger.info("🔊 Audio Soundboard avviato a voce da %s: '%s' -> '%s'", uname, sfx_query, played_label)
                await sink._notify_channel(f"🔊 **{uname}** ha avviato **{played_label}** dalla Soundboard!")
            else:
                await sink._notify_channel(f"⚠️ Non ho trovato nessun suono chiamato **\"{sfx_query}\"** nella Soundboard.")
                _speak(f"Non ho trovato il suono {sfx_query} nella soundboard!")
            return True

    # ------------------------------------------------------------------
    # -1.15 LANCIA MAGIA UO OUTLANDS ("lancia un flamestrike", "casta un recall", "lancia una fireball")
    # ------------------------------------------------------------------
    m_magic = re.match(
        r"^(?:lancia|casta|scaglia|evoca|fai|usa)\s+"
        r"(?:(?:l['’]|il|lo|la|un|una|un['’])\s+)?(?:(?:magia|incantesimo|spell)(?:\s+(?:di|del|della|dello))?\s+)?(.+)$",
        cmd_no_wake,
        flags=re.IGNORECASE,
    )
    if m_magic:
        magic_query = (m_magic.group(1) or "").strip(" .,!?\"'")
        # Evita conflitti con "lancia un dado", "lancia una moneta", "lancia quiz", "lancia audio"
        if magic_query and not re.search(r"\b(dado|dadi|moneta|testa|croce|quiz|sondaggio|audio|suono|effetto|sound|soundboard|radio|canzone|musica|brano|playlist)\b", magic_query, re.I):
            from sfx_cooldown import check_sfx_cooldown, format_cooldown_message, mark_sfx_used
            from web_ui import find_and_play_uo_magic
            vc = getattr(player, "voice_client", None)
            if vc and vc.is_connected():
                gid = getattr(getattr(player, "guild", None), "id", None) or "default"
                uid = getattr(user, "id", None)
                allowed, rem_s, _ = check_sfx_cooldown(gid, user_name=uname, user_id=uid)
                if not allowed:
                    await sink._notify_channel(f"⏳ {format_cooldown_message(rem_s)}")
                    _speak(format_cooldown_message(rem_s, voice=True))
                    return True
                played_magic = await find_and_play_uo_magic(player, magic_query)
                if played_magic:
                    mark_sfx_used(gid, user_name=uname, user_id=uid)
                    logger.info("✨ Magia UO lanciata a voce da %s: '%s' -> '%s'", uname, magic_query, played_magic)
                    await sink._notify_channel(f"✨ **{uname}** ha lanciato **{played_magic}**!")
                    return True

    # ------------------------------------------------------------------
    # -1. CHE COSA SAI FARE? (elenco dinamico auto-aggiornato)
    # ------------------------------------------------------------------
    from capabilities import build_capabilities_embed_and_voice, is_capabilities_question
    if is_capabilities_question(cmd_lower):
        embed, voice = build_capabilities_embed_and_voice(bot=getattr(player, "bot", None))
        await sink._notify_channel(embed=embed)
        _speak(voice)
        return True

    # ------------------------------------------------------------------
    # -0.6 CHECK STORICO "IL SOLITO <NOME>" (es. "metti il solito sburo" -> "Sburoaround")
    # ------------------------------------------------------------------
    from personal_dj import extract_usual_song_hint, play_usual_song
    usual_hint = extract_usual_song_hint(cmd_lower)
    if usual_hint:
        await play_usual_song(
            player=player,
            guild_id=gid,
            user_id=getattr(user, "id", 0),
            user_name=uname,
            hint=usual_hint,
            requester=user,
            notify_coro=sink._notify_channel,
        )
        return True

    # ------------------------------------------------------------------
    # -0.5 DJ PERSONALE ("metti una canzone che mi piace", "genere che ascolto", "playlist per me")
    # ------------------------------------------------------------------
    from personal_dj import detect_personal_dj_mode, play_personalized_music
    dj_mode = detect_personal_dj_mode(cmd_lower)
    if dj_mode:
        await play_personalized_music(
            player=player,
            guild_id=gid,
            user_id=getattr(user, "id", 0),
            user_name=uname,
            mode=dj_mode,
            requester=user,
            notify_coro=sink._notify_channel,
        )
        return True

    # ------------------------------------------------------------------
    # 0. AUGURI FESTIVI (Vigilia di Natale, Natale, Capodanno con spumante)
    # ------------------------------------------------------------------
    from christmas_utils import detect_holiday_wish, play_holiday_response
    holiday_kind = detect_holiday_wish(cmd_lower)
    if holiday_kind:
        await play_holiday_response(player, user_name=uname, kind=holiday_kind, notify_coro=sink._notify_channel)
        return True

    # ------------------------------------------------------------------
    # 0.5 FRANCHINO WRAPPED ANNUALE ("wrapped", "wrapped del server", "riassunto musicale")
    # ------------------------------------------------------------------
    if re.search(r"\b(?:wrapped|wrapper|riassunto\s+(?:musicale|dell['’]anno)|anno\s+musicale)\b", cmd_lower):
        from central_hub import hub
        from wrapped_utils import build_wrapped_embed_and_voice, resolve_wrapped_year

        m_yr = re.search(r"\b(20\d{2})\b", cmd_lower)
        year = resolve_wrapped_year(int(m_yr.group(1)) if m_yr else None)
        is_server = any(k in cmd_lower for k in ("server", "tutti", "nostro", "console", "gruppo"))
        if is_server:
            stats = await hub.get_wrapped_stats(gid_str, year=year, user_id=None)
            scope = getattr(guild, "name", "Server")
        else:
            stats = await hub.get_wrapped_stats(gid_str, year=year, user_id=str(getattr(user, "id", 0)))
            scope = uname
        embed, voice = build_wrapped_embed_and_voice(stats, scope_name=scope, is_server=is_server)
        await sink._notify_channel(embed=embed)
        _speak(voice)
        return True

    # ------------------------------------------------------------------
    # 1. TOP CONSOLE / CLASSIFICA BRANI & TOP DJ
    # ------------------------------------------------------------------
    if re.search(
        r"\b(?:top\s+(?:brani|canzoni|tracce|console|dj)|classifica\s+(?:brani|canzoni|musica|console|dj)|brani\s+pi[ùu]\s+ascoltat[io]|canzoni\s+pi[ùu]\s+ascoltate|pi[ùu]\s+riprodott[io])\b",
        cmd_lower,
    ) or cmd_lower in ("top", "classifica", "mostra la classifica"):
        from central_hub import hub

        songs = await hub.get_top_songs(gid_str, limit=10)
        djs = await hub.get_top_djs(gid_str, limit=5)
        embed = discord.Embed(title="🏆 Top Console Franchino • Classifica del Server", color=0xF1C40F)
        if songs:
            embed.add_field(
                name="🎵 Brani più riprodotti",
                value="\n".join(f"`{i}.` **{s['title'][:60]}** — `{s['plays']}x`" for i, s in enumerate(songs, 1))[:1024],
                inline=False,
            )
            voice = f"In testa alla console c'è {songs[0]['title'][:50]} con {songs[0]['plays']} ascolti! Vi ho messo la classifica in chat!"
        else:
            embed.add_field(
                name="🎵 Brani più riprodotti",
                value="Nessuna traccia registrata ancora! Metti musica con `/play`.",
                inline=False,
            )
            voice = "La classifica della console è ancora vuota ragazzi! Mettiamo un po' di musica!"
        if djs:
            embed.add_field(
                name="🎧 Top DJ",
                value="\n".join(f"`{i}.` **{d['user_name']}** (`{d['plays']}` brani)" for i, d in enumerate(djs, 1))[:1024],
                inline=False,
            )
        await sink._notify_channel(embed=embed)
        _speak(voice)
        return True

    # ------------------------------------------------------------------
    # 2. SEGUI / UNSEGUI / SEGUITE (AVVISI LIVE GOL)
    # ------------------------------------------------------------------
    if re.search(r"\b(?:che\s+squadre\s+segui(?:amo)?|squadre\s+seguite|quali\s+squadre\s+segui(?:amo)?|lista\s+squadre)\b", cmd_lower):
        from community_features import match_tracker

        teams = match_tracker.list_followed(gid)
        if not teams:
            await sink._notify_channel("ℹ️ Nessuna squadra seguita al momento. Dì *\"Franchino segui il Milan\"*!")
            _speak("Non stiamo seguendo nessuna squadra al momento!")
        else:
            await sink._notify_channel(f"⚽🔔 Squadre seguite: **{', '.join(teams)}**")
            _speak(f"Stiamo seguendo: {', '.join(teams)}!")
        return True

    m_unfollow = re.match(
        r"^(?:smetti\s+di\s+seguire|non\s+seguire(?:\s+pi[ùu])?|unsegui|togli\s+dagli\s+avvisi|rimuovi\s+squadra)\s+(?:il\s+|la\s+|l['’]|lo\s+)?(.+)$",
        cmd_lower,
    )
    if m_unfollow:
        from community_features import match_tracker

        team = m_unfollow.group(1).strip(" .,!?")
        removed, teams = match_tracker.unfollow_team(gid, team)
        if removed:
            await sink._notify_channel(f"🔕 Rimossa **{team}** dagli avvisi live.")
            _speak(f"Ok! Ho smesso di seguire {team}!")
        else:
            await sink._notify_channel(f"ℹ️ **{team}** non era tra le squadre seguite.")
            _speak(f"Non stavo seguendo {team}!")
        return True

    m_follow = re.match(
        r"^(?:segui(?:\s+i\s+gol\s+del|\s+la\s+squadra)?|avvisami\s+(?:dei\s+gol\s+del|quando\s+gioca)|tieni\s+d['’]occhio)\s+(?:il\s+|la\s+|l['’]|lo\s+)?(.+)$",
        cmd_lower,
    )
    if m_follow:
        from community_features import match_tracker

        team = m_follow.group(1).strip(" .,!?")
        added, teams = match_tracker.follow_team(gid, channel_id, team)
        if added:
            await sink._notify_channel(f"⚽🔔 Squadra **{team}** aggiunta agli avvisi live! Seguite: {', '.join(teams)}")
            _speak(f"Perfetto! Da adesso seguo {team} e vi avviso sui gol e sull'inizio partita!")
        else:
            await sink._notify_channel(f"ℹ️ Stai già seguendo **{team}**.")
            _speak(f"Sto già seguendo {team}!")
        return True

    # ------------------------------------------------------------------
    # 3. QUIZ INTERATTIVO & CLASSIFICA QUIZ
    # ------------------------------------------------------------------
    if re.search(r"\b(?:classifica\s+(?:del\s+)?quiz|punteggio\s+quiz|chi\s+vince\s+il\s+quiz)\b", cmd_lower):
        from central_hub import hub

        board = await hub.get_quiz_leaderboard(gid_str, limit=10)
        if not board:
            await sink._notify_channel("🏆 Classifica quiz ancora vuota! Dì *\"Franchino fammi un quiz\"*!")
            _speak("La classifica del quiz è ancora vuota ragazzi!")
        else:
            lines = [f"`{i}.` **{r['user_name']}** — **{r['points']} pt** ({r['correct_answers']} corrette)" for i, r in enumerate(board, 1)]
            embed = discord.Embed(title="🏆 Classifica Quiz di Franchino", description="\n".join(lines), color=0xF1C40F)
            await sink._notify_channel(embed=embed)
            _speak(f"In testa al quiz c'è {board[0]['user_name']} con {board[0]['points']} punti! Classifica in chat!")
        return True

    if re.search(r"\b(?:quiz|fammi\s+una\s+domanda|inizia\s+un\s+quiz|lancia\s+un\s+quiz|nuovo\s+quiz)\b", cmd_lower):
        from community_features import QuizAnswerView, pick_quiz_question

        cat = None
        if "musica" in cmd_lower or "dj" in cmd_lower:
            cat = "musica"
        elif "calcio" in cmd_lower or "sport" in cmd_lower:
            cat = "calcio"
        elif "outlands" in cmd_lower or "uo" in cmd_lower or "ultima" in cmd_lower:
            cat = "outlands"
        q = pick_quiz_question(cat)
        view = QuizAnswerView(q, timeout=25.0)
        embed = discord.Embed(
            title=f"🧠 Quiz di Franchino • {q['category'].upper()}",
            description=f"**{q['question']}**\n\n⏱️ *Avete 25 secondi per rispondere cliccando un pulsante!*",
            color=0x9B59B6,
        )
        await sink._notify_channel(embed=embed, view=view)
        _speak(f"Quiz di {q['category']}! {q['question']} Rispondete con i pulsanti in chat!")
        return True

    # ------------------------------------------------------------------
    # 4. UO OUTLANDS: CALCOLATORI ASPECT / DPS / ECHO
    # ------------------------------------------------------------------
    m_aspect = re.search(r"\baspect\b.*?\bda\s+(\d+)\s+a\s+(\d+)\b", cmd_lower)
    if m_aspect or (re.search(r"\b(?:calcola|quanto\s+costa|costi)\b", cmd_lower) and "aspect" in cmd_lower):
        from uo_guild_utils import calculate_aspect_upgrade

        if m_aspect:
            da_t, a_t = int(m_aspect.group(1)), int(m_aspect.group(2))
        else:
            nums = [int(n) for n in re.findall(r"\d+", cmd_lower)]
            da_t = nums[0] if len(nums) >= 2 else 0
            a_t = nums[1] if len(nums) >= 2 else (nums[0] if nums else 10)
        res = calculate_aspect_upgrade(da_t, a_t)
        embed = discord.Embed(title=f"⚔️ Calcolatore Aspect Tier • T{res['from_tier']} → T{res['to_tier']}", color=0xE67E22)
        embed.add_field(name="📦 Totale Core (stima)", value=f"**{res['total_cores']}**", inline=True)
        embed.add_field(name="🧪 Totale Distillati (stima)", value=f"**{res['total_distillates']}**", inline=True)
        embed.add_field(name="✨ Totale XP", value=f"**{res['total_xp']:,}**", inline=True)
        if res["breakdown"]:
            embed.add_field(name="📊 Dettaglio per Tier", value="\n".join(res["breakdown"])[:1024], inline=False)
        await sink._notify_channel(embed=embed)
        _speak(f"Da tier {res['from_tier']} a tier {res['to_tier']} servono circa {res['total_cores']} core e {res['total_distillates']} distillati! Tutto in chat!")
        return True

    if "dps" in cmd_lower and re.search(r"\b(?:calcola|scaling|quanto|stima|fai)\b", cmd_lower):
        from uo_guild_utils import calculate_dps_estimate

        m_base = re.search(r"dps\s+(?:base\s+)?(\d+(?:[.,]\d+)?)", cmd_lower)
        base_dps = float(m_base.group(1).replace(",", ".")) if m_base else 100.0
        m_asp = re.search(r"(?:aspect|tier)\s*(\d+)", cmd_lower)
        asp_t = int(m_asp.group(1)) if m_asp else 0
        m_lnk = re.search(r"(?:link|links)\s*(\d+)", cmd_lower)
        links = int(m_lnk.group(1)) if m_lnk else 0
        m_sl = re.search(r"slayer\s*(\d+(?:[.,]\d+)?)", cmd_lower)
        slayer = float(m_sl.group(1).replace(",", ".")) if m_sl else 0.0
        res = calculate_dps_estimate(base_dps, aspect_tier=asp_t, link_count=links, slayer_pct=slayer)
        embed = discord.Embed(
            title="⚔️ Calcolatore DPS / Aspect / Mastery",
            description=(
                f"**DPS Base:** `{res['base_dps']:.1f}` • **Aspect T{res['aspect_tier']}:** `+{res['aspect_pct']:.1f}%`\n"
                f"**Links ({res['link_count']}):** `+{res['links_total_pct']:.1f}%` • **Slayer:** `+{res['slayer_pct']:.1f}%`\n"
                f"🔥 **Moltiplicatore:** `x{res['total_multiplier']:.2f}` → **`{res['final_dps']:.1f}` DPS**"
            ),
            color=0xE74C3C,
        )
        await sink._notify_channel(embed=embed)
        _speak(f"Con DPS base {res['base_dps']:.0f}, il risultato stimato è {res['final_dps']:.0f} DPS! Dettagli in chat!")
        return True

    if "echo" in cmd_lower and re.search(r"\b(?:calcola|costo|costa|quanto|stima)\b", cmd_lower):
        from uo_guild_utils import calculate_echo_upgrade

        nums = [int(n) for n in re.findall(r"\d+", cmd_lower)]
        owned = nums[0] if nums else 1
        res = calculate_echo_upgrade(owned)
        embed = discord.Embed(
            title=f"🔮 Calcolatore Echo • Slot #{res['next_slot']}",
            description=f"Stima per lo slot **#{res['next_slot']}**: **`{res['estimated_gold']:,} gp`** • Mastery XP: **`{res['mastery_xp_needed']:,}`**",
            color=0x9B59B6,
        )
        await sink._notify_channel(embed=embed)
        _speak(f"Per lo slot Echo numero {res['next_slot']} la stima è di circa {res['estimated_gold'] // 1_000_000} milioni di gold!")
        return True

    # ------------------------------------------------------------------
    # 5. UO OUTLANDS: ALERT GILDA / BOSS / SOCIETY RESET
    # ------------------------------------------------------------------
    if re.search(r"\b(?:attiva|imposta|metti)\b.*\b(?:society|reset\s+settimanale)\b", cmd_lower):
        from uo_guild_utils import guild_alerts

        entry = guild_alerts.add_weekly_society_reset(gid, channel_id, created_by=uname)
        ts_int = int(entry["trigger_ts"])
        await sink._notify_channel(f"🔁⚔️ Alert settimanale **#{entry['id']}** attivato: **{entry['label']}** (<t:{ts_int}:R>).")
        _speak("Perfetto! Ho attivato l'alert settimanale automatico per il reset Society Jobs!")
        return True

    if re.search(r"\b(?:alert|timer)\s+(?:di\s+)?gilda\b", cmd_lower) and not re.search(r"\b(?:cancella|elimina|rimuovi|togli|imposta|metti|crea|\d+)\b", cmd_lower):
        from uo_guild_utils import guild_alerts

        items = guild_alerts.list_alerts(gid)
        if not items:
            await sink._notify_channel("ℹ️ Nessun alert di gilda attivo.")
            _speak("Non ci sono alert di gilda attivi al momento!")
        else:
            lines = [f"`#{a['id']}` **{a['label']}** — <t:{int(a['trigger_ts'])}:R>" for a in items[:15]]
            await sink._notify_channel(embed=discord.Embed(title="⚔️ Alert di Gilda Attivi", description="\n".join(lines), color=0xE67E22))
            _speak(f"Ci sono {len(items)} alert di gilda attivi! Te li ho messi in chat!")
        return True

    m_del_alert = re.search(r"\b(?:cancella|elimina|rimuovi|togli)\s+(?:l['’]?)?(?:alert|timer)(?:\s+di\s+gilda|\s+gilda)?\s+(?:numero\s+|#)?(\d+)\b", cmd_lower)
    if m_del_alert:
        from uo_guild_utils import guild_alerts

        aid = int(m_del_alert.group(1))
        if guild_alerts.remove_alert(gid, aid):
            await sink._notify_channel(f"🗑️ Alert di gilda `#{aid}` rimosso!")
            _speak(f"Ho cancellato l'alert di gilda numero {aid}!")
        else:
            await sink._notify_channel(f"⚠️ Nessun alert trovato con ID `#{aid}`.")
            _speak(f"Non ho trovato nessun alert numero {aid}!")
        return True

    m_add_alert = re.search(
        r"\b(?:alert|timer)\s+(?:di\s+gilda|gilda|boss)\s+(?:tra\s+|fra\s+|di\s+)?(\d+)\s*(minuti?|min|ore?|ora|secondi?|sec)?\s*(.+)?$",
        cmd_lower,
    )
    if m_add_alert:
        from uo_guild_utils import guild_alerts

        qty = int(m_add_alert.group(1))
        unit = (m_add_alert.group(2) or "minuti").lower()
        label = (m_add_alert.group(3) or "Evento Gilda").strip(" .,!?")
        mult = 3600 if unit.startswith("or") else (1 if unit.startswith("sec") else 60)
        entry = guild_alerts.add_alert(gid, channel_id, label, delay_seconds=qty * mult, created_by=uname)
        ts_int = int(entry["trigger_ts"])
        await sink._notify_channel(f"⚔️⏰ Alert Gilda **#{entry['id']}** impostato: **{entry['label']}** (<t:{ts_int}:R>).")
        _speak(f"Alert gilda impostato: {entry['label']}, tra {qty} {unit}!")
        return True

    return False
