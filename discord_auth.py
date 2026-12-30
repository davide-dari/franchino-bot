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


def render_discord_login_page(error_code: str = "") -> str:
    err_map = {
        "access_denied": "Accesso annullato su Discord. Riprova per entrare.",
        "invalid_state": "Sessione scaduta. Riprova ad accedere con Discord.",
        "token_failed": "Impossibile completare l'accesso con Discord. Riprova.",
        "profile_failed": "Impossibile leggere il tuo profilo Discord.",
        "exception": "Errore di connessione con Discord. Riprova.",
        "not_configured": "Login Discord non configurato sul server.",
    }
    err_html = ""
    if error_code:
        msg = err_map.get(error_code, "Accesso non riuscito. Riprova.")
        err_html = (
            f'<div style="background:rgba(255,69,58,.16);border:1px solid rgba(255,69,58,.4);'
            f'color:#ff9a94;padding:10px 14px;border-radius:12px;font-size:13px;margin-bottom:16px">{msg}</div>'
        )
    return f"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0a0a0d">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" type="image/png" href="/icons/icon-192.png">
<link rel="apple-touch-icon" href="/icons/icon-192.png">
<title>Accedi • Franchino App</title>
<style>
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0; padding: 0; min-height: 100%;
    background: radial-gradient(circle at 20% 15%, #1d1530 0%, #09090d 55%, #07160d 100%);
    color: #f5f5f7;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    display: flex; align-items: center; justify-content: center;
  }}
  .card {{
    width: min(390px, 92vw);
    padding: 34px 28px 28px;
    border-radius: 28px;
    background: rgba(24,24,30,.72);
    border: 1px solid rgba(255,255,255,.11);
    backdrop-filter: blur(28px); -webkit-backdrop-filter: blur(28px);
    box-shadow: 0 28px 80px rgba(0,0,0,.55), inset 0 1px 0 rgba(255,255,255,.1);
    text-align: center;
  }}
  .logo {{
    width: 104px; height: 104px; border-radius: 50%; object-fit: cover;
    border: 2.5px solid rgba(255,255,255,.22);
    box-shadow: 0 14px 40px rgba(88,101,242,.32), 0 0 0 8px rgba(255,255,255,.04);
    margin-bottom: 18px;
  }}
  h1 {{ margin: 0 0 8px; font-size: 24px; font-weight: 800; letter-spacing: -.03em; }}
  p {{ margin: 0 0 22px; font-size: 13.5px; color: rgba(235,235,245,.66); line-height: 1.45; }}
  .btn {{
    display: inline-flex; align-items: center; justify-content: center; gap: 10px;
    width: 100%; padding: 13px 18px; border-radius: 14px;
    background: #5865F2; color: #fff; text-decoration: none;
    font-weight: 700; font-size: 15px;
    box-shadow: 0 10px 26px rgba(88,101,242,.42);
    transition: background .15s ease, transform .12s ease;
  }}
  .btn:hover {{ background: #4752C4; }}
  .btn:active {{ transform: scale(.97); }}
  .btn svg {{ width: 21px; height: 21px; fill: currentColor; }}
  .foot {{ margin-top: 16px; font-size: 11.5px; color: rgba(235,235,245,.42); }}
</style>
</head>
<body>
  <div class="card">
    <img class="logo" src="/assets/franchino.jpg" alt="Franchino">
    <h1>Franchino App</h1>
    <p>Per accedere alla console devi effettuare l'accesso con il tuo account Discord.</p>
    {err_html}
    <a class="btn" href="/auth/discord">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.317 4.37a19.79 19.79 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994a.076.076 0 0 0-.041-.106 13.1 13.1 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.928 1.793 8.18 1.793 12.062 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.3 12.3 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.84 19.84 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.028zM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418z"/></svg>
      Accedi con Discord
    </a>
    <div class="foot">Accesso riservato tramite autenticazione ufficiale Discord</div>
  </div>
</body>
</html>"""


@web.middleware
async def discord_auth_middleware(request: web.Request, handler):
    """Se Discord OAuth2 è configurato, blocca dashboard e API finché l'utente non effettua il login."""
    if not is_oauth_configured():
        return await handler(request)
    path = request.path
    if (
        path in (
            "/auth",
            "/auth/discord",
            "/auth/discord/callback",
            "/auth/logout",
            "/api/me",
            "/manifest.webmanifest",
            "/sw.js",
            "/assets/franchino.jpg",
            "/assets/uo_outlands.png",
            "/assets/uo_franchino.png",
            "/assets/default_cover.jpg",
            "/assets/uo_outlands_map.jpg",
        )
        or path.startswith("/icons/")
    ):
        return await handler(request)
    if get_authenticated_user(request) is not None:
        return await handler(request)
    if path.startswith("/api/"):
        return web.json_response({"ok": False, "error": "Devi accedere con Discord"}, status=401)
    return web.Response(
        text=render_discord_login_page((request.query.get("auth_error") or "").strip()),
        status=401,
        content_type="text/html",
        charset="utf-8",
        headers={"Cache-Control": "no-store"},
    )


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
