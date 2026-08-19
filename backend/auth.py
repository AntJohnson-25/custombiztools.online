"""
Single-operator gate for the beta.

The app has one tenant (see models.Settings — "single-row table for app-wide
settings"), so auth is one password, not a user table. That is the whole design:
the operator signs in, everyone else only ever sees a form link.

Two surfaces stay public, because the product does not work otherwise:
the customer-facing form and the endpoints it calls. Everything else — the
builder, the dashboard, every response, and the AI settings — is gated.

Fail-safe by default. With no password set the app still refuses every
non-loopback request, so a deploy that forgets the env var is locked shut rather
than silently wide open. Localhost keeps working with zero configuration.

When Clerk lands, it replaces the body of `is_signed_in()` and nothing else —
the public-path allowlist below is the part worth keeping either way.
"""
import hmac
import os
import re
import secrets
import time
from hashlib import sha256

from fastapi.responses import JSONResponse, RedirectResponse

COOKIE_NAME = "ci_session"
MAX_AGE = 14 * 24 * 3600  # a fortnight; the operator is not signing in daily

PASSWORD = (os.environ.get("CUSTOM_INQUIRIES_PASSWORD") or "").strip()

# A stable secret keeps sessions alive across restarts. Without one we mint a
# per-process secret, which is safe but signs everyone out on every deploy.
SECRET = (os.environ.get("CUSTOM_INQUIRIES_SECRET") or "").strip() or secrets.token_hex(32)
SECRET_IS_EPHEMERAL = not (os.environ.get("CUSTOM_INQUIRIES_SECRET") or "").strip()

# The customer-facing form and exactly what it fetches. Kept as data rather than
# scattered decorators so the whole public surface is auditable in one place.
_PUBLIC_EXACT = {"/signin", "/api/signin", "/api/signout", "/branding/logo", "/favicon.ico"}
_PUBLIC_PREFIXES = ("/static/", "/f/", "/branding/forms/")
_FORM_READ = re.compile(r"^/api/forms/[A-Za-z0-9_-]+$")
_FORM_SUBMIT = re.compile(r"^/api/forms/[A-Za-z0-9_-]+/submit$")


def is_public(method: str, path: str) -> bool:
    if path in _PUBLIC_EXACT or path.startswith(_PUBLIC_PREFIXES):
        return True
    # Method matters: reading a form to render it is public, but PUT and DELETE
    # on the same path are how you'd edit or destroy someone else's survey.
    if method == "GET" and _FORM_READ.match(path):
        return True
    if method == "POST" and _FORM_SUBMIT.match(path):
        return True
    return False


def _sign(expiry: int) -> str:
    mac = hmac.new(SECRET.encode(), str(expiry).encode(), sha256).hexdigest()
    return f"{expiry}.{mac}"


def issue_token() -> str:
    return _sign(int(time.time()) + MAX_AGE)


def _token_valid(token: str) -> bool:
    try:
        expiry_raw, mac = token.split(".", 1)
        expiry = int(expiry_raw)
    except (ValueError, AttributeError):
        return False
    if expiry < time.time():
        return False
    # compare_digest, not ==: a plain comparison leaks the correct prefix through
    # timing, which is enough to forge a session given patience.
    return hmac.compare_digest(_sign(expiry).split(".", 1)[1], mac)


def check_password(candidate: str) -> bool:
    if not PASSWORD:
        return False
    return hmac.compare_digest(PASSWORD, (candidate or "").strip())


def is_signed_in(request) -> bool:
    return _token_valid(request.cookies.get(COOKIE_NAME, ""))


def _is_loopback(request) -> bool:
    return bool(request.client) and request.client.host in ("127.0.0.1", "::1", "localhost")


async def middleware(request, call_next):
    path, method = request.url.path, request.method

    if is_public(method, path):
        return await call_next(request)

    if not PASSWORD:
        # No password configured: local development. Anything off-box is refused
        # rather than trusted, so this can never become an accidental prod hole.
        if _is_loopback(request):
            return await call_next(request)
        return JSONResponse(
            {"detail": "This deployment has no CUSTOM_INQUIRIES_PASSWORD set, so "
                       "remote access is disabled."},
            status_code=503,
        )

    if is_signed_in(request):
        return await call_next(request)

    # A fetch() should get JSON it can show in a toast; a typed URL should get
    # the sign-in page. Guessing wrong here produces a blank screen.
    wants_json = path.startswith("/api/") or "application/json" in request.headers.get("accept", "")
    if wants_json:
        return JSONResponse({"detail": "Please sign in again."}, status_code=401)
    return RedirectResponse(f"/signin?next={path}", status_code=303)


def report() -> None:
    """Say plainly, at startup, what the gate is doing. A silent auth layer is
    one nobody notices has failed open."""
    if not PASSWORD:
        print("[startup] AUTH: no CUSTOM_INQUIRIES_PASSWORD set — "
              "localhost only, remote requests refused with 503.")
        return
    print("[startup] AUTH: password gate active.")
    if SECRET_IS_EPHEMERAL:
        print("[startup] AUTH: no CUSTOM_INQUIRIES_SECRET set — "
              "sessions will drop on restart. Set one before launch.")
