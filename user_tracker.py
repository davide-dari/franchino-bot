"""
user_tracker.py - Tracciamento Presenza, Ultime Frasi e Stati Muto degli Utenti
===============================================================================
Permette a Franchino di rispondere a domande come:
- "Franchino dov'è andato Marco?"
- "Che fine ha fatto Luca?"
- "Da quanto è mutato Andrea?"

Traccia passivamente (in RAM, zero impatto CPU/rete):
1. L'ultima cosa detta a voce o scritta in chat da ogni utente.
2. Il motivo dell'assenza estratto da frasi comuni italiane ("vado in bagno",
   "vado a mangiare", "torno subito", "vado a fumare", "al telefono", ...).
3. Da quanto tempo l'utente è mutato / sordomutato / uscito dal canale vocale.
"""

from dataclasses import dataclass
import re
import time
from typing import Any, Dict, Iterable, Optional, Tuple


@dataclass
class UserPresenceRecord:
    user_id: int
    display_name: str
    username: str = ""
    last_text: str = ""
    last_text_at: float = 0.0
    last_text_source: str = ""  # "voice" | "chat"
    away_reason: Optional[str] = None
    away_reason_at: float = 0.0
    muted_since: Optional[float] = None
    deafened_since: Optional[float] = None
    is_muted: bool = False
    is_deafened: bool = False
    left_voice_at: Optional[float] = None
    last_channel_name: str = ""
    current_channel_name: str = ""


# Regole italiane per capire dove è andato l'utente dall'ultima frase
_AWAY_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"\b(?:vado|sto andando|scappo|salto)\s+(?:un\s+attimo\s+|un\s+secondo\s+)?(?:in\s+bagno|al\s+bagno|al\s+cesso|a\s+fare\s+pip[ìi]|a\s+pisciare)\b", re.IGNORECASE), "è andato in bagno"),
    (re.compile(r"\b(?:vado|sto andando|scappo)\s+(?:un\s+attimo\s+)?(?:a\s+mangiare|a\s+cena|a\s+pranzo|a\s+cenare|a\s+pranzare|a\s+fare\s+colazione|a\s+fare\s+merenda|a\s+spuntino)\b", re.IGNORECASE), "è andato a mangiare"),
    (re.compile(r"\b(?:vado|sto andando|esco|scappo)\s+(?:un\s+attimo\s+)?(?:a\s+fumare|fuori\s+a\s+fumare|per\s+una\s+sigaretta|a\s+farmi\s+una\s+sigaretta|a\s+pausa\s+sigaretta)\b", re.IGNORECASE), "è andato a fumare"),
    (re.compile(r"\b(?:vado|sto andando)\s+(?:a\s+bere|a\s+prendere\s+(?:un\s+|il\s+)?caff[èe]|a\s+fare\s+(?:il\s+|un\s+)?caff[èe]|a\s+prendere\s+(?:l['’]|dell['’])?acqua|in\s+cucina)\b", re.IGNORECASE), "è andato in cucina a prendere da bere o un caffè"),
    (re.compile(r"\b(?:vado|sono)\s+(?:al\s+telefono|in\s+chiamata)|mi\s+chiamano|devo\s+rispondere\s+(?:al\s+telefono|a\s+una\s+chiamata)\b", re.IGNORECASE), "è al telefono / in chiamata"),
    (re.compile(r"\b(?:vado|sto andando)\s+(?:a\s+dormire|a\s+letto|a\s+nanna)|buonanotte\b", re.IGNORECASE), "è andato a dormire"),
    (re.compile(r"\b(?:porto|vado\s+a\s+portare)\s+fuori\s+il\s+cane\b", re.IGNORECASE), "è andato a portare fuori il cane"),
    (re.compile(r"\b(?:faccio|vado\s+a\s+fare)\s+la\s+doccia\b", re.IGNORECASE), "è andato a fare la doccia"),
    (re.compile(r"\b(?:faccio|vado\s+a\s+fare)\s+la\s+spesa\b", re.IGNORECASE), "è andato a fare la spesa"),
    (re.compile(r"\b(?:torno\s+subito|torno\s+tra\s+poco|un\s+attimo\s+che\s+torno|un\s+secondo\s+e\s+torno|\bafk\b|\bbrb\b|arrivo\s+subito)\b", re.IGNORECASE), "ha detto che torna subito"),
)

_GENERIC_AWAY_RE = re.compile(
    r"\b(?:vado|sono\s+andat[oa]|scappo|esco)\s+(?:un\s+attimo\s+|un\s+secondo\s+|subito\s+|via\s+)?((?:in|al|alla|allo|a|dal|dalla|da|fuori)\s+[\wàèéìòù'’]+(?:\s+[\wàèéìòù'’]+){0,3})",
    re.IGNORECASE,
)

# Pattern per riconoscere le domande "dov'è andato X?" / "da quanto è mutato X?"
_WHERE_QUERY_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"(?:dov['’]?\s*[èe]|dove\s+[èe])\s+(?:andat[oa]|finit[oa]|sparit[oa])\s+(.+?)(?:[?!.,]|$)", re.IGNORECASE),
    re.compile(r"che\s+fine\s+ha\s+fatto\s+(.+?)(?:[?!.,]|$)", re.IGNORECASE),
    re.compile(r"da\s+quanto(?:\s+tempo)?\s+(?:[èe]\s+mutat[oa]|si\s+[èe]\s+mutat[oa]|sta\s+mut[oa]|non\s+parla)\s+(.+?)(?:[?!.,]|$)", re.IGNORECASE),
    re.compile(r"da\s+quanto(?:\s+tempo)?\s+(.+?)\s+(?:[èe]\s+mutat[oa]|si\s+[èe]\s+mutat[oa]|non\s+parla|manca|non\s+c['’]?[èe])(?:[?!.,]|$)", re.IGNORECASE),
    re.compile(r"(?:dov['’]?\s*[èe]|dove\s+sta)\s+(.+?)(?:[?!.,]|$)", re.IGNORECASE),
)

_IGNORE_TARGETS = {
    "il", "la", "lo", "gli", "le", "franchino", "il bot", "la musica",
    "la canzone", "finito il tempo", "la partita", "stasera", "oggi",
    "qui", "lì", "la chat", "il server",
}


def detect_away_reason(text: str) -> Optional[str]:
    """Estrae il motivo dell'assenza da una frase italiana, se presente."""
    if not text:
        return None
    cleaned = text.strip()
    if len(cleaned) < 3:
        return None
    for pat, label in _AWAY_PATTERNS:
        if pat.search(cleaned):
            return label
    m = _GENERIC_AWAY_RE.search(cleaned)
    if m:
        dest = m.group(1).strip(" .,!?;:")
        # Evita falsi positivi troppo brevi o generici
        if len(dest) >= 4 and dest.lower() not in ("a vedere", "a fare", "a dire", "a chiedere"):
            return f"è andato {dest}"
    return None


def extract_where_query_target(text: str) -> Optional[str]:
    """Riconosce se una frase chiede dov'è andato o da quanto è mutato un utente."""
    if not text:
        return None
    t = text.strip()
    # Non intercettare domande sportive/meteo/orari
    t_low = t.lower()
    if any(k in t_low for k in ("dove fanno vedere", "dove vedere", "partita", "serie a", "champions", "ore sono")):
        return None

    for pat in _WHERE_QUERY_PATTERNS:
        m = pat.search(t)
        if m:
            raw_target = m.group(1).strip(" @?!.,:;-")
            # Rimuovi articoli iniziali
            raw_target = re.sub(r"^(?:il|lo|la|l['’]|gli|le)\s+", "", raw_target, flags=re.IGNORECASE).strip()
            # Rimuovi eventuali parole di coda come "adesso", "ora", "ragazzi"
            raw_target = re.sub(r"\s+(?:adesso|ora|ragazzi|secondo te|franchino)$", "", raw_target, flags=re.IGNORECASE).strip()
            if not raw_target or len(raw_target) < 2:
                continue
            if raw_target.lower() in _IGNORE_TARGETS:
                continue
            return raw_target
    return None


def format_elapsed_it(seconds: float) -> str:
    """Formatta una durata in italiano naturale (es. '3 minuti e 15 secondi')."""
    secs = max(0, int(round(seconds)))
    if secs < 60:
        return "1 secondo" if secs == 1 else f"{secs} secondi"
    minutes, rem_s = divmod(secs, 60)
    if minutes < 60:
        m_str = "1 minuto" if minutes == 1 else f"{minutes} minuti"
        if rem_s == 0:
            return m_str
        s_str = "1 secondo" if rem_s == 1 else f"{rem_s} secondi"
        return f"{m_str} e {s_str}"
    hours, rem_m = divmod(minutes, 60)
    h_str = "1 ora" if hours == 1 else f"{hours} ore"
    if rem_m == 0:
        return h_str
    m_str = "1 minuto" if rem_m == 1 else f"{rem_m} minuti"
    return f"{h_str} e {m_str}"


class UserPresenceTracker:
    """Traccia in memoria ultime frasi, assenze dichiarate e tempi di muto per server."""

    def __init__(self):
        # {guild_id: {user_id: UserPresenceRecord}}
        self._records: Dict[int, Dict[int, UserPresenceRecord]] = {}

    def _get_or_create(self, guild_id: int, user_id: int, display_name: str, username: str = "") -> UserPresenceRecord:
        guild_map = self._records.setdefault(int(guild_id), {})
        rec = guild_map.get(int(user_id))
        if rec is None:
            rec = UserPresenceRecord(
                user_id=int(user_id),
                display_name=display_name or username or str(user_id),
                username=username or "",
            )
            guild_map[int(user_id)] = rec
        else:
            if display_name:
                rec.display_name = display_name
            if username:
                rec.username = username
        return rec

    def record_utterance(
        self,
        guild_id: int,
        user_id: int,
        display_name: str,
        text: str,
        source: str = "voice",
        username: str = "",
    ) -> Optional[str]:
        """Salva l'ultima frase detta/scritta dall'utente e ritorna il motivo away se rilevato."""
        if not guild_id or not user_id or not text:
            return None
        cleaned = text.strip()
        if not cleaned or len(cleaned) < 2:
            return None
        # Non sovrascrivere l'ultima frase se l'utente stava solo chiedendo dov'è qualcun altro
        if extract_where_query_target(cleaned) is not None:
            return None

        now = time.monotonic()
        rec = self._get_or_create(guild_id, user_id, display_name, username)
        rec.last_text = cleaned[:240]
        rec.last_text_at = now
        rec.last_text_source = source

        reason = detect_away_reason(cleaned)
        if reason:
            rec.away_reason = reason
            rec.away_reason_at = now
        return reason

    def update_voice_state(self, member: Any, before: Any, after: Any) -> None:
        """Aggiorna stato di muto, deafen e presenza vocale di un membro Discord."""
        if not member or getattr(member, "bot", False):
            return
        guild = getattr(member, "guild", None)
        if not guild:
            return

        now = time.monotonic()
        rec = self._get_or_create(
            guild.id,
            member.id,
            getattr(member, "display_name", "") or getattr(member, "name", ""),
            getattr(member, "name", ""),
        )

        # Stato mute (self_mute o server mute)
        is_muted_now = bool(getattr(after, "self_mute", False) or getattr(after, "mute", False))
        if is_muted_now and not rec.is_muted:
            rec.is_muted = True
            rec.muted_since = now
        elif not is_muted_now and rec.is_muted:
            rec.is_muted = False
            rec.muted_since = None

        # Stato deafen (self_deaf o server deaf)
        is_deaf_now = bool(getattr(after, "self_deaf", False) or getattr(after, "deaf", False))
        if is_deaf_now and not rec.is_deafened:
            rec.is_deafened = True
            rec.deafened_since = now
        elif not is_deaf_now and rec.is_deafened:
            rec.is_deafened = False
            rec.deafened_since = None

        # Entrata / uscita canale vocale
        after_ch = getattr(after, "channel", None)
        before_ch = getattr(before, "channel", None)
        if after_ch is not None:
            rec.current_channel_name = getattr(after_ch, "name", "")
            rec.last_channel_name = rec.current_channel_name
            rec.left_voice_at = None
        elif before_ch is not None:
            rec.last_channel_name = getattr(before_ch, "name", "") or rec.last_channel_name
            rec.current_channel_name = ""
            rec.left_voice_at = now

    def find_record(
        self,
        guild_id: int,
        target: str,
        guild_members: Optional[Iterable[Any]] = None,
    ) -> Optional[UserPresenceRecord]:
        """Trova il record dell'utente per menzione `<@id>`, nome esatto o parziale."""
        if not target:
            return None
        guild_map = self._records.get(int(guild_id), {})
        t_clean = target.strip()

        # 1. Menzione diretta <@123456>
        m_id = re.search(r"<@!?(\d+)>", t_clean)
        if m_id:
            uid = int(m_id.group(1))
            if uid in guild_map:
                return guild_map[uid]
            if guild_members:
                for mem in guild_members:
                    if getattr(mem, "id", None) == uid:
                        return self._sync_from_member(guild_id, mem)

        t_low = t_clean.lower()

        # 2. Match esatto sui record tracciati
        for rec in guild_map.values():
            if rec.display_name.lower() == t_low or rec.username.lower() == t_low:
                return rec

        # 3. Match parziale sui record tracciati (display_name / username)
        best_rec = None
        for rec in guild_map.values():
            dn = rec.display_name.lower()
            un = rec.username.lower()
            if t_low in dn or t_low in un or dn.startswith(t_low) or un.startswith(t_low):
                best_rec = rec
                break
        if best_rec is not None:
            return best_rec

        # 4. Fallback: controlla la lista dei membri del server Discord
        if guild_members:
            for mem in guild_members:
                if getattr(mem, "bot", False):
                    continue
                dn = (getattr(mem, "display_name", "") or "").lower()
                un = (getattr(mem, "name", "") or "").lower()
                if t_low == dn or t_low == un or t_low in dn or t_low in un:
                    return self._sync_from_member(guild_id, mem)

        return None

    def _sync_from_member(self, guild_id: int, member: Any) -> UserPresenceRecord:
        rec = self._get_or_create(
            guild_id,
            member.id,
            getattr(member, "display_name", "") or getattr(member, "name", ""),
            getattr(member, "name", ""),
        )
        vs = getattr(member, "voice", None)
        if vs is not None:
            ch = getattr(vs, "channel", None)
            if ch is not None:
                rec.current_channel_name = getattr(ch, "name", "")
                rec.last_channel_name = rec.current_channel_name
            is_m = bool(getattr(vs, "self_mute", False) or getattr(vs, "mute", False))
            if is_m and not rec.is_muted:
                rec.is_muted = True
                rec.muted_since = time.monotonic()
            is_d = bool(getattr(vs, "self_deaf", False) or getattr(vs, "deaf", False))
            if is_d and not rec.is_deafened:
                rec.is_deafened = True
                rec.deafened_since = time.monotonic()
        return rec

    def answer_where_is(
        self,
        guild_id: int,
        target: str,
        guild_members: Optional[Iterable[Any]] = None,
    ) -> Dict[str, Any]:
        """Costruisce la risposta parlata e testuale su dov'è andato o da quanto è mutato l'utente."""
        rec = self.find_record(guild_id, target, guild_members=guild_members)
        if rec is None:
            msg = f"Non ho ancora visto o sentito **{target}** in console, mi dispiace!"
            return {
                "found": False,
                "chat_reply": f"🤷 {msg}",
                "voice_reply": f"Non ho ancora visto o sentito {target} in console!",
                "reason": None,
                "muted_seconds": None,
                "last_text": "",
            }

        now = time.monotonic()
        name = rec.display_name
        parts_voice = []
        parts_chat = []

        # 1. Se ha dichiarato esplicitamente un motivo recente (ultimi 45 minuti)
        if rec.away_reason and (now - rec.away_reason_at) <= 2700.0:
            ago_str = format_elapsed_it(now - rec.away_reason_at)
            parts_voice.append(f"{name} {rec.away_reason} (lo ha detto {ago_str} fa).")
            parts_chat.append(f"📍 **{name}** {rec.away_reason} *(detto {ago_str} fa)*.")

        # 2. Stato muto / deafen
        muted_secs: Optional[float] = None
        if rec.is_muted and rec.muted_since is not None:
            muted_secs = now - rec.muted_since
            m_str = format_elapsed_it(muted_secs)
            if not parts_voice:
                parts_voice.append(f"Non so di preciso dove sia {name}, ma è mutato da {m_str}.")
            else:
                parts_voice.append(f"È mutato da {m_str}.")
            parts_chat.append(f"🔇 **Mutato da:** `{m_str}`" + (" *(e anche sordomutato)*" if rec.is_deafened else ""))
        elif rec.is_deafened and rec.deafened_since is not None:
            d_str = format_elapsed_it(now - rec.deafened_since)
            if not parts_voice:
                parts_voice.append(f"Non so di preciso dove sia {name}, ma ha disattivato l'audio da {d_str}.")
            parts_chat.append(f"🔕 **Audio disattivato da:** `{d_str}`")

        # 3. Se è uscito dal canale vocale
        if not rec.current_channel_name and rec.left_voice_at is not None:
            l_str = format_elapsed_it(now - rec.left_voice_at)
            ch_info = f" da **{rec.last_channel_name}**" if rec.last_channel_name else ""
            if not parts_voice:
                parts_voice.append(f"{name} è uscito dalla vocale {l_str} fa.")
            parts_chat.append(f"🚪 **Uscito{ch_info}** `{l_str}` fa.")
        elif rec.current_channel_name and not parts_voice:
            parts_voice.append(f"{name} è ancora nel canale {rec.current_channel_name}.")
            parts_chat.append(f"🎙️ **{name}** è nel canale **{rec.current_channel_name}**.")

        # 4. Ultima cosa detta/scritta
        if rec.last_text:
            ago_txt = format_elapsed_it(now - rec.last_text_at)
            src_label = "a voce" if rec.last_text_source == "voice" else "in chat"
            parts_chat.append(f"💬 **Ultima frase ({src_label}, {ago_txt} fa):** *\"{rec.last_text}\"*")
            if not rec.away_reason:
                parts_voice.append(f"L'ultima cosa che ha detto è stata: {rec.last_text[:90]}.")

        if not parts_voice:
            parts_voice.append(f"Non ho tracce recenti su dove sia andato {name}.")
            parts_chat.append(f"🤷 Non ho tracce recenti su **{name}**.")

        return {
            "found": True,
            "name": name,
            "chat_reply": "\n".join(parts_chat),
            "voice_reply": " ".join(parts_voice),
            "reason": rec.away_reason,
            "muted_seconds": muted_secs,
            "last_text": rec.last_text,
        }


user_tracker = UserPresenceTracker()
