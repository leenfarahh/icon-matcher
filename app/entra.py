"""Microsoft sign-in for the web page (web.py): Entra ID, OpenID Connect authorization code flow with PKCE, against a
single-tenant app registration, as in Proposals Hub (its lib/entra.ts). Microsoft checks the password and MFA; this
service never sees either.

1. start(): a fresh state, nonce and PKCE verifier (web.py seals them in a short-lived cookie), and the address on
   login.microsoftonline.com to send the browser to.
2. Microsoft sends the browser back to REDIRECT_PATH with a code. redeem() trades it, with the client secret and the
   verifier, for an ID token, server to server.
3. The ID token is checked: issued by Microsoft for ENTRA_TENANT_ID (so only Prezlab's tenant gets in), for this app
   (ENTRA_CLIENT_ID), for this sign-in (nonce), not expired. Then the email must be on ICON_ALLOWED_EMAIL_DOMAIN, which
   keeps out guest accounts invited into the tenant.

The token comes straight from Microsoft's token endpoint over TLS in exchange for the client secret, so its signature
isn't checked again (OpenID Connect Core 3.1.3.7, step 6), as in Proposals Hub.

The client secret expires (24 months at most). When it does, every sign-in fails with "bad_secret" until a new one is
created in the app registration and set as ENTRA_CLIENT_SECRET."""
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx2

from . import config

log = logging.getLogger("icon-connector.entra")
REDIRECT_PATH = "/web/callback"   # web.CALLBACK_PATH; registered in Entra as <ICON_PUBLIC_URL>/web/callback
SCOPES = "openid profile email"
CLOCK_SKEW = 300   # seconds of clock difference allowed between this server and Microsoft
TIMEOUT = 10.0
GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
TRANSPORT = None   # tests swap in an httpx2.MockTransport standing in for Microsoft

MESSAGES = {   # what the sign-in page says; {domain} is ICON_ALLOWED_EMAIL_DOMAIN
    "cancelled": "Sign-in was cancelled. Sign in again when you're ready.",
    "expired": "That sign-in expired or was started in another tab. Sign in again.",
    "entra_failed": "Microsoft couldn't complete the sign-in. Try again; if it keeps failing, tell the tool's owners.",
    "bad_secret": "Microsoft sign-in isn't set up correctly on this service. Tell the tool's owners.",
    "unreachable": "Microsoft isn't responding right now. Try again in a moment.",
    "no_email": "Your Microsoft account has no email address on it.",
    "domain_not_allowed": "Only Prezlab staff accounts (@{domain}) can sign in.",
}


def message(reason: str) -> str:
    return MESSAGES.get(reason, MESSAGES["entra_failed"]).format(domain=config.ALLOWED_EMAIL_DOMAIN or "prezlab.com")


@dataclass
class Identity:
    email: str
    name: str
    oid: str   # Entra object id: stable for the life of the account, unlike the email


@dataclass
class Outcome:
    """A signed-in user, or a reason (a key of MESSAGES). detail is for the log only."""
    user: Identity | None = None
    reason: str = ""
    detail: str = ""


def _authority() -> str:
    return f"https://login.microsoftonline.com/{config.ENTRA_TENANT_ID}"


def redirect_uri() -> str:
    """Must match a Web redirect URI on the app registration exactly."""
    return config.PUBLIC_URL + REDIRECT_PATH


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def start(to: str = "") -> tuple[dict, str]:
    """A new sign-in: (what to keep until Microsoft sends the browser back, where to send the browser now).
    to: where the sign-in leads afterwards (web.TO_USAGE, or "" for a new run)."""
    flow = {"state": secrets.token_urlsafe(32), "nonce": secrets.token_urlsafe(32),
            "verifier": secrets.token_urlsafe(48), "to": to}
    challenge = _b64url(hashlib.sha256(flow["verifier"].encode()).digest())
    query = urlencode({
        "client_id": config.ENTRA_CLIENT_ID,
        "response_type": "code",
        # Query, not form_post: the callback is then a top-level GET, the one cross-site request that carries a
        # SameSite=Lax cookie (the sealed flow).
        "response_mode": "query",
        "redirect_uri": redirect_uri(),
        "scope": SCOPES,
        "state": flow["state"],
        "nonce": flow["nonce"],
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return flow, f"{_authority()}/oauth2/v2.0/authorize?{query}"


async def redeem(code: str, flow: dict) -> Outcome:
    """Step 2: trade the code for an ID token, and read who signed in."""
    try:
        async with httpx2.AsyncClient(transport=TRANSPORT, timeout=TIMEOUT) as client:
            response = await client.post(f"{_authority()}/oauth2/v2.0/token", data={
                "client_id": config.ENTRA_CLIENT_ID,
                "client_secret": config.ENTRA_CLIENT_SECRET,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri(),
                "code_verifier": flow["verifier"],
                "scope": SCOPES,
            })
    except httpx2.HTTPError as e:
        return Outcome(reason="unreachable", detail=repr(e)[:200])
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    payload = payload if isinstance(payload, dict) else {}
    if response.status_code != 200:
        error = str(payload.get("error") or f"HTTP {response.status_code}")
        description = str(payload.get("error_description") or "").splitlines()[:1]   # the AADSTS code; not the trace
        # A wrong or expired client secret (AADSTS7000215 / AADSTS7000222).
        return Outcome(reason="bad_secret" if error == "invalid_client" else "entra_failed",
                       detail=f"{error}: {''.join(description)}"[:300])
    if not isinstance(payload.get("id_token"), str):
        return Outcome(reason="entra_failed", detail="the token response had no id_token")
    return read_id_token(payload["id_token"], flow["nonce"])


def read_id_token(id_token: str, nonce: str) -> Outcome:
    """Step 3: the ID token's checks, then who it names."""
    claims = _payload(id_token)
    if claims is None:
        return Outcome(reason="entra_failed", detail="unreadable ID token")

    def text(key: str) -> str:
        return claims[key].strip() if isinstance(claims.get(key), str) else ""

    tenant = config.ENTRA_TENANT_ID
    problems = []
    if text("iss").lower() != f"https://login.microsoftonline.com/{tenant}/v2.0":
        problems.append(f"issuer {text('iss')}")
    if text("tid").lower() != tenant:
        problems.append(f"tenant {text('tid')}")
    if text("aud").lower() != config.ENTRA_CLIENT_ID.lower():
        problems.append(f"audience {text('aud')}")
    if not hmac.compare_digest(text("nonce").encode(), nonce.encode()):
        problems.append("nonce mismatch")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or exp + CLOCK_SKEW < time.time():
        problems.append("expired")
    if not text("oid"):
        problems.append("no object id")
    if problems:
        return Outcome(reason="entra_failed", detail=", ".join(problems))

    # `email` is the mailbox address when the account has one; otherwise the sign-in name, which for Prezlab
    # accounts is the same address. Both are set by the tenant's admins.
    email = next((v.lower() for v in (text("email"), text("preferred_username")) if EMAIL.fullmatch(v)), "")
    if not email:
        return Outcome(reason="no_email", detail=f"no usable email for oid {text('oid')}")
    domain = config.ALLOWED_EMAIL_DOMAIN
    if domain and not email.endswith("@" + domain):
        return Outcome(reason="domain_not_allowed", detail=email)
    return Outcome(user=Identity(email, text("name") or email, text("oid")))


def _payload(token: str) -> dict | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
