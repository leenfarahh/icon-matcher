"""The web page for people without Claude, on the connector's own service (connector.py adds it at /web). They sign in
with their Prezlab Microsoft account (entra.py), as in Proposals Hub; only accounts in Prezlab's tenant with an email on
ICON_ALLOWED_EMAIL_DOMAIN get in. Microsoft checks the password and MFA. Signed in, each Start opens a new run at its
private link, the same page Claude's panel shows. Off unless the ENTRA_ settings are set.

The routes, all under PATH so the cookies reach them:
- PATH: the sign-in page (a "Sign in with Microsoft" button), or once signed in the Start page;
- SIGNIN_PATH: remembers a new sign-in and sends the browser to Microsoft;
- CALLBACK_PATH: where Microsoft sends it back (registered on the app as its Web redirect URI). The sign-in finishes
  there and leads straight to a new run (or the usage page, for PATH?to=usage).

What the page keeps lives in this browser's cookies, sealed with AES-256-GCM under a key only the server holds
(KEY_FILE, made on first use on the service's disk), so there is no sign-in database:
- the sign-in (SESSION_DAYS): who signed in;
- the sign-in in progress (FLOW_MINUTES): its state, nonce and PKCE verifier, used once.
Deleting KEY_FILE signs every browser out."""
import base64
import hmac
import html
import json
import logging
import os
import time
from collections.abc import Callable
from urllib.parse import urlparse

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from . import auth, config, entra, pages

log = logging.getLogger("icon-connector.web")
PATH = "/web"
SIGNIN_PATH = PATH + "/signin"
CALLBACK_PATH = entra.REDIRECT_PATH
USAGE_PATH = PATH + "/usage"   # the usage page (usage_page.py), under PATH so the sign-in cookie reaches it
TO_USAGE = "usage"             # PATH?to=usage: sign in, then go to the usage page instead of starting a run
KEY_FILE = "web.key"   # in WORK_DIR, beside the runs (cleanup only deletes run folders)
SESSION, FLOW = "pi_session", "pi_flow"
# The sealed sign-in's kind. Changed from "session" when the page moved from Odoo to Microsoft, so sign-ins made with
# Odoo end and everyone signs in once with Microsoft.
SESSION_KIND = "session-entra"
SESSION_DAYS = 30
FLOW_MINUTES = 10
_keys: dict = {}


def enabled() -> bool:
    return bool(config.ENTRA_TENANT_ID or config.ENTRA_CLIENT_ID or config.ENTRA_CLIENT_SECRET)


def check():
    """Refuses settings that would leave the page half set up, or sign-ins on a plain http address. On Render, a
    service still set up for the old Odoo sign-in refuses to start too, so Render keeps the previous version (and its
    page) running until the Microsoft settings are in."""
    if not enabled() and config.LEGACY_ODOO_URL and os.getenv("RENDER"):
        raise RuntimeError("the web page now signs in with Microsoft: set ENTRA_TENANT_ID, ENTRA_CLIENT_ID and "
                           "ENTRA_CLIENT_SECRET (app/connector-setup.md), or delete ODOO_URL to turn the page off")
    if not enabled():
        return
    if not (config.ENTRA_TENANT_ID and config.ENTRA_CLIENT_ID and config.ENTRA_CLIENT_SECRET):
        raise RuntimeError("the web page's Microsoft sign-in needs ENTRA_TENANT_ID, ENTRA_CLIENT_ID and "
                           "ENTRA_CLIENT_SECRET, or none of them (app/connector-setup.md)")
    for name, value in (("ENTRA_TENANT_ID", config.ENTRA_TENANT_ID), ("ENTRA_CLIENT_ID", config.ENTRA_CLIENT_ID)):
        if not entra.GUID.fullmatch(value):
            raise RuntimeError(f"{name} must be the app registration's ID from its Overview page "
                               "(Directory (tenant) ID, Application (client) ID), e.g. 1a2b3c4d-...")
    url = urlparse(config.PUBLIC_URL)
    if url.scheme != "https" and url.hostname not in auth.LOCAL_HOSTS:
        raise RuntimeError("ICON_PUBLIC_URL must be an https address: Microsoft sends sign-ins back to it")


# --- sealed cookies ---------------------------------------------------------------------------------------------

def _key() -> bytes:
    """The sealing key, made on first use and kept on the disk, so sign-ins outlast restarts and deploys."""
    path = config.WORK_DIR / KEY_FILE
    if path not in _keys:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(os.urandom(32))
        except FileExistsError:
            pass
        key = path.read_bytes()
        if len(key) != 32:
            raise RuntimeError(f"{path} isn't a sealing key: delete it (every browser then signs in again)")
        _keys[path] = key
    return _keys[path]


def _seal(kind: str, data: dict, seconds: int) -> str:
    """data, readable only by this server, for this kind of cookie until it expires."""
    body = json.dumps({**data, "exp": int(time.time()) + seconds}).encode()
    nonce = os.urandom(12)
    sealed = nonce + AESGCM(_key()).encrypt(nonce, body, kind.encode())
    return base64.urlsafe_b64encode(sealed).decode().rstrip("=")


def _unseal(kind: str, token: str) -> dict | None:
    """What _seal sealed, or None when it's missing, forged, for another kind, or expired."""
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        data = json.loads(AESGCM(_key()).decrypt(raw[:12], raw[12:], kind.encode()))
    except Exception:
        return None
    return data if isinstance(data, dict) and data.get("exp", 0) > time.time() else None


def _set(response: Response, name: str, value: str, seconds: int):
    response.set_cookie(name, value, max_age=seconds, path=PATH, httponly=True, samesite="lax",
                        secure=urlparse(config.PUBLIC_URL).scheme == "https")


def _forget(response: Response, name: str):
    response.delete_cookie(name, path=PATH, httponly=True, samesite="lax",
                           secure=urlparse(config.PUBLIC_URL).scheme == "https")


def signed_in(request: Request) -> dict | None:
    """Who signed in on this browser ({"email", "name"}), while the sign-in lasts."""
    return _unseal(SESSION_KIND, request.cookies.get(SESSION, ""))


# --- pages ------------------------------------------------------------------------------------------------------

def _login_page(error: str = "", status: int = 200, note: str = "", to: str = "") -> Response:
    problem = f'<p class="bad" role="alert">{html.escape(error)}</p>' if error else ""
    note = f'<p class="note">{html.escape(note)}</p>' if note else ""
    target = SIGNIN_PATH + (f"?to={TO_USAGE}" if to == TO_USAGE else "")
    return pages.render(
        "<h1>Sign in</h1><p>Use your Prezlab Microsoft account, the same one you use for Outlook and Teams.</p>"
        f'{note}{problem}<a class="button" href="{target}">Sign in with Microsoft</a>'
        "<p><small>Microsoft checks your password and any sign-in approval; Prezlab Icons never sees them.</small></p>",
        status)


def is_usage_admin(user: dict | None) -> bool:
    """One of the tool's owners (ICON_USAGE_ADMINS), who may see the usage page (usage_page.py)."""
    return bool(user) and user["email"].lower() in config.USAGE_ADMINS


def _start_page(user: dict) -> Response:
    usage = (f'<a class="button secondary" href="{USAGE_PATH}">View usage</a>'   # owners only; the page checks too
             if is_usage_admin(user) else "")
    return pages.render(
        f"<h1>Place icons in a deck</h1><p>Signed in as {html.escape(user['name'])}.</p>"
        '<form method="post"><input type="hidden" name="start" value="1">'
        f'<button data-busy="Opening…">Start with a deck</button></form>{usage}'
        "<p><small>Each start opens a private page for your deck, where you can run it again with changes. The deck "
        "and its copy are deleted as soon as you leave or refresh that page, so download the copy first. In "
        "PowerPoint, save the deck before you upload it.</small></p>"
        f'<form method="post" class="quiet"><input type="hidden" name="signout" value="1"><p><small>Not '
        f'{html.escape(user["email"])}? <button class="link">Sign out</button></small></p></form>')


def _go(link: str) -> Response:
    return RedirectResponse(link, 303, headers=pages.PRIVATE)


def endpoint(start_run: Callable[[str], str]):
    """The page at PATH. start_run(email): opens a new run for whoever signed in and returns its private link
    (connector.py). Only a POST starts one, so a link preview (Teams, Outlook) opening the address never does.
    At PATH?to=usage (where the usage page sends people not signed in), signing in leads to the usage page instead."""
    async def web(request: Request) -> Response:
        user = signed_in(request)
        to = request.query_params.get("to", "")
        if request.method == "GET":
            if user and to == TO_USAGE:
                return _go(USAGE_PATH)
            return _start_page(user) if user else _login_page(to=to)
        form = await request.form(max_files=0, max_fields=4)
        if "signout" in form:
            response = _login_page(note="You're signed out.")
            _forget(response, SESSION)
            return response
        if "start" in form and user:
            return _go(start_run(user["email"]))
        return _login_page("Sign in first.", 403, to=to)
    return web


async def signin(request: Request) -> Response:
    """SIGNIN_PATH: a new sign-in, remembered in a sealed cookie for FLOW_MINUTES, then off to Microsoft. Opening it
    (a link preview too) only leads to Microsoft's sign-in page."""
    to = TO_USAGE if request.query_params.get("to") == TO_USAGE else ""
    flow, authorize_url = entra.start(to)
    response = _go(authorize_url)
    _set(response, FLOW, _seal("flow", flow, FLOW_MINUTES * 60), FLOW_MINUTES * 60)
    return response


def callback(start_run: Callable[[str], str]):
    """CALLBACK_PATH: Microsoft sends the browser back here with a code (or why it refused). The state ties the answer
    to a sign-in this browser started, so a code planted by someone else can't sign the visitor in as them. A sign-in
    in progress is used once, whatever the outcome. Signed in: straight to a new run, or to the usage page."""
    async def back(request: Request) -> Response:
        flow = _unseal("flow", request.cookies.get(FLOW, ""))
        to = (flow or {}).get("to", "")

        def refused(reason: str, status: int, detail: str = "") -> Response:
            if detail:
                log.warning("web sign-in refused (%s): %s", reason, detail)
            response = _login_page(entra.message(reason), status, to=to)
            _forget(response, FLOW)
            return response

        params = request.query_params
        if error := params.get("error"):   # Microsoft refused or the person cancelled
            description = (params.get("error_description") or "").splitlines()[:1]
            return refused("cancelled" if error == "access_denied" else "entra_failed", 400 if error ==
                           "access_denied" else 502, f"Microsoft returned {error}: {''.join(description)}"[:300])
        code, state = params.get("code", ""), params.get("state", "")
        if not flow or not code or not state or not hmac.compare_digest(state.encode(), str(flow["state"]).encode()):
            return refused("expired", 400)
        try:
            outcome = await entra.redeem(code, flow)
        except Exception:
            log.exception("web sign-in: unexpected failure talking to Microsoft")
            return refused("entra_failed", 502)
        if outcome.user is None:
            if outcome.reason == "bad_secret":
                log.error("web sign-in: Microsoft refused the client secret (%s); create a new one in the app "
                          "registration and set ENTRA_CLIENT_SECRET", outcome.detail)
            status = 401 if outcome.reason in ("no_email", "domain_not_allowed") else 502
            return refused(outcome.reason, status, outcome.detail)
        user = outcome.user
        log.info("signed in to the web page: %s", user.email)
        response = _go(USAGE_PATH if to == TO_USAGE else start_run(user.email))
        _set(response, SESSION, _seal(SESSION_KIND, {"email": user.email, "name": user.name}, SESSION_DAYS * 86400),
             SESSION_DAYS * 86400)
        _forget(response, FLOW)
        return response
    return back
