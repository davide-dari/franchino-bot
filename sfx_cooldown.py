"""Gestione centralizzata del cooldown (timer) per i suoni della Soundboard / Citofono.

Applicato in modo coerente per singolo server Discord su:
- Web App / Citofono (tab Suoni e tray rapido in chat)
- Comandi testuali Discord (`/playaudio`, `!avvia_audio`, `/sfx`)
- Comandi vocali Discord ("avvia audio <nome>", parole chiave effetti sonori)
- Azioni AI (`/api/ask`)
"""

from __future__ import annotations

import math
import os
import time
from typing import Any, Dict, Optional, Tuple

DEFAULT_SFX_COOLDOWN_SECONDS = 0.0
RESTRICTED_SFX_COOLDOWN_SECONDS = 15.0
RESTRICTED_SFX_USERS = tuple(
    u.strip().lower()
    for u in os.getenv("SFX_COOLDOWN_USERS", "ema,emanuele").split(",")
    if u.strip()
)

# Mappa chiave (guild_id o guild_id:user_key) -> timestamp epoch di scadenza cooldown
_COOLDOWN_EXPIRES: Dict[str, float] = {}


def _norm_guild_id(guild_id: Any) -> str:
    if guild_id is None or guild_id == "":
        return "default"
    return str(guild_id)


def is_user_cooldown_restricted(user_name: Any = None, user_id: Any = None) -> bool:
    """Restituisce True solo per gli utenti soggetti a cooldown (es. Ema / Emanuele)."""
    raw_name = str(user_name or "").strip().lower()
    if raw_name:
        for pat in RESTRICTED_SFX_USERS:
            if raw_name == pat or raw_name.startswith(pat) or pat in raw_name.split():
                return True
    raw_id = str(user_id or "").strip()
    if raw_id and raw_id in RESTRICTED_SFX_USERS:
        return True
    return False


def _state_key(guild_id: Any, user_name: Any = None, user_id: Any = None) -> str:
    gid = _norm_guild_id(guild_id)
    if user_id:
        return f"{gid}:u:{user_id}"
    if user_name:
        return f"{gid}:n:{str(user_name).strip().lower()}"
    return gid


def get_sfx_cooldown_seconds(user_name: Any = None, user_id: Any = None) -> float:
    if is_user_cooldown_restricted(user_name=user_name, user_id=user_id):
        raw = os.getenv("SFX_RESTRICTED_COOLDOWN_SECONDS", str(RESTRICTED_SFX_COOLDOWN_SECONDS)).strip()
        try:
            return max(0.0, min(300.0, float(raw)))
        except ValueError:
            return RESTRICTED_SFX_COOLDOWN_SECONDS
    raw = os.getenv("SFX_COOLDOWN_SECONDS", str(DEFAULT_SFX_COOLDOWN_SECONDS)).strip()
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_SFX_COOLDOWN_SECONDS
    return max(0.0, min(300.0, val))


def get_sfx_cooldown_state(
    guild_id: Any = None,
    *,
    user_name: Any = None,
    user_id: Any = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    skey = _state_key(guild_id, user_name=user_name, user_id=user_id)
    total = get_sfx_cooldown_seconds(user_name=user_name, user_id=user_id)
    cur = time.time() if now is None else float(now)
    exp = float(_COOLDOWN_EXPIRES.get(skey, 0.0) or 0.0)
    rem = max(0.0, exp - cur)
    if total <= 0.0 or rem <= 0.0:
        _COOLDOWN_EXPIRES.pop(skey, None)
        return {
            "active": False,
            "remaining": 0.0,
            "remaining_int": 0,
            "total": total,
            "expires_at": 0.0,
        }
    return {
        "active": True,
        "remaining": round(rem, 2),
        "remaining_int": int(math.ceil(rem)),
        "total": total,
        "expires_at": round(exp, 3),
    }


def check_sfx_cooldown(
    guild_id: Any = None,
    *,
    user_name: Any = None,
    user_id: Any = None,
    now: Optional[float] = None,
) -> Tuple[bool, int, Dict[str, Any]]:
    state = get_sfx_cooldown_state(guild_id, user_name=user_name, user_id=user_id, now=now)
    if state["active"]:
        return False, int(state["remaining_int"]), state
    return True, 0, state


def mark_sfx_used(
    guild_id: Any = None,
    *,
    user_name: Any = None,
    user_id: Any = None,
    cooldown_seconds: Optional[float] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    skey = _state_key(guild_id, user_name=user_name, user_id=user_id)
    total = get_sfx_cooldown_seconds(user_name=user_name, user_id=user_id) if cooldown_seconds is None else max(0.0, float(cooldown_seconds))
    cur = time.time() if now is None else float(now)
    if total <= 0.0:
        _COOLDOWN_EXPIRES.pop(skey, None)
        return {
            "active": False,
            "remaining": 0.0,
            "remaining_int": 0,
            "total": 0.0,
            "expires_at": 0.0,
        }
    exp = cur + total
    _COOLDOWN_EXPIRES[skey] = exp
    return {
        "active": True,
        "remaining": round(total, 2),
        "remaining_int": int(math.ceil(total)),
        "total": total,
        "expires_at": round(exp, 3),
    }


def reset_sfx_cooldown(guild_id: Any = None) -> None:
    if guild_id is None:
        _COOLDOWN_EXPIRES.clear()
        return
    gid = _norm_guild_id(guild_id)
    for k in [k for k in _COOLDOWN_EXPIRES if k == gid or k.startswith(f"{gid}:")]:
        _COOLDOWN_EXPIRES.pop(k, None)


def format_cooldown_message(remaining_int: int, *, voice: bool = False) -> str:
    sec = max(1, int(remaining_int))
    unit = "secondo" if sec == 1 else "secondi"
    if voice:
        return f"Aspetta ancora {sec} {unit} prima di lanciare un altro suono!"
    return f"Attendi {sec}s prima di avviare un altro suono."
