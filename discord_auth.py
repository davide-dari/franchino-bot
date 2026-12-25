"""
discord_auth.py - Login OAuth2 tramite Discord (scope: identify)
================================================================
Autentica ogni utente tramite il proprio account Discord reale e salva
la sessione in un cookie firmato HMAC-SHA256 (HttpOnly, SameSite=Lax).

Variabili d'ambiente (.env):
  - DISCORD_CLIENT_ID      : Application ID dal Discord Developer Portal
  - DISCORD_CLIENT_SECRET  : Client Secret (OAuth2)
  - DISCORD_REDIRECT_URI   : (opzionale) URL callback; se vuoto viene ricavato
                             automaticamente dall'host della richiesta (es. tunnel HTTPS)
  - SESSION_SECRET         : (opzionale) chiave firma cookie; fallback su DISCORD_CLIENT_SECRET
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import aiohttp
from aiohttp import web

logger = logging.getLogger("Franchino.DiscordAuth")

SESSION_COOKIE = "franchino_discord_session"
STATE_COOKIE = "franchino_oauth_state"
SESSION_TTL = 60 * 60 * 24 * 30  # 30 giorni

DISCORD_AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
DISCORD_TOKEN_URL = "https://discord.com/api/v10/oauth2/token"
DISCORD_ME_URL = "https://discord.com/api/v10/users/@me"

_EPHEMERAL_SECRET = secrets.token_hex(32)


def _client_id() -> str:
    return os.getenv("DISCORD_CLIENT_ID", "").strip()


def _client_secret() -> str:
    return os.getenv("DISCORD_CLIENT_SECRET", "").strip()


def _signing_key() -> bytes:
    raw = (
        os.getenv("SESSION_SECRET", "").strip()
        or _client_secret()
        or _EPHEMERAL_SECRET
    )
    return raw.encode("utf-8")


def is_oauth_configured() -> bool:
    return bool(_client_id() and _client_secret())


def _is_https_request(request: web.Request) -> bool:
    xfp = (request.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    if xfp:
        return xfp == "https"
    return request.scheme == "https"


def get_redirect_uri(request: web.Request) -> str:
    override = os.getenv("DISCORD_REDIRECT_URI", "").strip()
    if override:
        return override
    proto = "https" if _is_https_request(request) else "http"
    host = request.headers.get("X-Forwarded-Host") or request.host
    return f"{proto}://{host}/auth/discord/callback"


def build_discord_avatar_url(user_id: str, avatar_hash: Optional[str]) -> str:
    uid = str(user_id or "0").strip()
    if avatar_hash:
        ext = "gif" if str(avatar_hash).startswith("a_") else "png"
        return f"https://cdn.discordapp.com/avatars/{uid}/{avatar_hash}.{ext}?size=128"
    try:
        idx = (int(uid) >> 22) % 6
    except Exception:
        idx = 0
    return f"https://cdn.discordapp.com/embed/avatars/{idx}.png"


def sign_session(payload: Dict[str, Any]) -> str:
    data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        pad = "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if float(payload.get("exp", 0)) < time.time():
            return None
        return payload
    except Exception:
        return None


def get_authenticated_user(request: web.Request) -> Optional[Dict[str, Any]]:
    token = request.cookies.get(SESSION_COOKIE)
    return verify_session(token)


def register_discord_auth_routes(app: web.Application) -> None:
    async def api_me(request: web.Request):
        user = get_authenticated_user(request)
        if not user:
            return web.json_response({
                "ok": True,
                "authenticated": False,
                "oauth_configured": is_oauth_configured(),
                "redirect_uri": get_redirect_uri(request),
            })
        return web.json_response({
            "ok": True,
            "authenticated": True,
            "oauth_configured": is_oauth_configured(),
            "user": {
                "id": str(user.get("id", "")),
                "name": user.get("name") or user.get("username") or "Utente",
                "username": user.get("username") or "",
                "avatar_url": user.get("avatar_url") or build_discord_avatar_url(user.get("id", "0"), None),
            },
        })

    async def auth_discord_start(request: web.Request):
        if not is_oauth_configured():
            return web.HTTPFound("/?auth_error=not_configured")
        state = secrets.token_urlsafe(24)
        redirect_uri = get_redirect_uri(request)
        qs = urlencode({
            "client_id": _client_id(),
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "identify",
            "state": state,
            "prompt": "consent",
        })
        resp = web.HTTPFound(f"{DISCORD_AUTHORIZE_URL}?{qs}")
        resp.set_cookie(
            STATE_COOKIE,
            state,
            max_age=300,
            httponly=True,
            samesite="Lax",
            secure=_is_https_request(request),
            path="/",
        )
        return resp

    async def auth_discord_callback(request: web.Request):
        err = request.query.get("error")
        if err:
            return web.HTTPFound(f"/?auth_error={err}")
        code = (request.query.get("code") or "").strip()
        state = (request.query.get("state") or "").strip()
        saved_state = request.cookies.get(STATE_COOKIE) or ""
        if not code or not state or not saved_state or not hmac.compare_digest(state, saved_state):
            return web.HTTPFound("/?auth_error=invalid_state")

        redirect_uri = get_redirect_uri(request)
        timeout = aiohttp.ClientTimeout(total=10.0)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    DISCORD_TOKEN_URL,
                    data={
                        "client_id": _client_id(),
                        "client_secret": _client_secret(),
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": redirect_uri,
                    },
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                ) as tr:
                    if tr.status != 200:
                        logger.warning(f"Discord OAuth token error HTTP {tr.status}: {await tr.text()}")
                        return web.HTTPFound("/?auth_error=token_failed")
                    tok_data = await tr.json()
                    access_token = tok_data.get("access_token")
                    if not access_token:
                        return web.HTTPFound("/?auth_error=no_token")

                async with session.get(
                    DISCORD_ME_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                ) as mr:
                    if mr.status != 200:
                        logger.warning(f"Discord OAuth /users/@me HTTP {mr.status}")
                        return web.HTTPFound("/?auth_error=profile_failed")
                    me = await mr.json()
        except Exception as e:
            logger.warning(f"Errore callback Discord OAuth: {e}")
            return web.HTTPFound("/?auth_error=exception")

        uid = str(me.get("id") or "")
        username = str(me.get("username") or "Utente")
        display_name = str(me.get("global_name") or username)
        avatar_url = build_discord_avatar_url(uid, me.get("avatar"))

        session_payload = {
            "id": uid,
            "name": display_name,
            "username": username,
            "avatar_url": avatar_url,
            "exp": time.time() + SESSION_TTL,
        }
        resp = web.HTTPFound("/")
        resp.del_cookie(STATE_COOKIE, path="/")
        resp.set_cookie(
            SESSION_COOKIE,
            sign_session(session_payload),
            max_age=SESSION_TTL,
            httponly=True,
            samesite="Lax",
            secure=_is_https_request(request),
            path="/",
        )
        return resp

    async def auth_logout(_request: web.Request):
        resp = web.json_response({"ok": True})
        resp.del_cookie(SESSION_COOKIE, path="/")
        return resp

    async def auth_logout_redirect(_request: web.Request):
        resp = web.HTTPFound("/")
        resp.del_cookie(SESSION_COOKIE, path="/")
        return resp

    app.router.add_get("/api/me", api_me)
    app.router.add_get("/auth/discord", auth_discord_start)
    app.router.add_get("/auth/discord/callback", auth_discord_callback)
    app.router.add_post("/auth/logout", auth_logout)
    app.router.add_get("/auth/logout", auth_logout_redirect)
