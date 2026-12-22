"""Google OpenID Connect sign-in and public workspace registration."""
import base64
import hashlib
import json
import os
import re
import secrets
import time
from functools import partial
from urllib.parse import urlencode, urlsplit

import saas
import teamdesk as app

COOKIE = "__Host-teamdesk-google"
PENDING_SECONDS = 900
CALLBACK = "/connect/google/callback"
APP_LINK = "org.duckdns.teamdeskapp://login"


def settings():
    client = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    origin = os.getenv("TEAMDESK_PUBLIC_ORIGIN", "").rstrip("/")
    url = urlsplit(origin)
    if (saas.ENABLED and client and secret and url.scheme == "https" and url.hostname
            and not (url.username or url.path or url.query or url.fragment)):
        return client, secret, origin + CALLBACK
    return None


def save_pending(db, stage, payload):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute("DELETE FROM google_pending WHERE expires<=?", (now,))
    db.execute("INSERT INTO google_pending VALUES (?,?,?,?)", (
        saas.digest(token), stage, json.dumps(payload), now + PENDING_SECONDS,
    ))
    return token


def pending(db, token, stage):
    row = db.execute("SELECT payload FROM google_pending WHERE digest=? AND stage=? AND expires>?",
                     (saas.digest(token), stage, int(time.time()))).fetchone()
    if row is None:
        raise app.Problem("Your Google sign-in expired. Select Continue with Google to try again.", 401)
    return json.loads(row["payload"])


def s256(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def begin(config, app_challenge=""):
    """Start sign-in. The Android app passes the hash of a secret that only it can later present."""
    client, _, redirect = config
    if app_challenge and not re.fullmatch(r"[A-Za-z0-9_-]{43}", app_challenge):
        raise app.Problem("Open the Teamdesk app and try again.")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    with saas.registry(True) as db:
        token = save_pending(db, "authorize", {"state": state, "nonce": nonce, "verifier": verifier, "app": app_challenge})
    query = urlencode({
        "client_id": client, "redirect_uri": redirect, "response_type": "code",
        "scope": "openid email", "state": state, "nonce": nonce,
        "code_challenge": s256(verifier), "code_challenge_method": "S256", "prompt": "select_account",
    })
    return "https://accounts.google.com/o/oauth2/v2/auth?" + query, token


def identity(config, code, flow):
    from google.auth import exceptions
    from google.auth.transport.requests import Request
    from google.oauth2 import id_token
    import requests

    client, secret, redirect = config
    try:
        response = requests.post("https://oauth2.googleapis.com/token", data={
            "client_id": client, "client_secret": secret, "redirect_uri": redirect,
            "grant_type": "authorization_code", "code": code, "code_verifier": flow["verifier"],
        }, timeout=10, allow_redirects=False)
        if response.status_code != 200:
            raise ValueError
        encoded = response.json().get("id_token")
        if not isinstance(encoded, str):
            raise ValueError
        claims = id_token.verify_oauth2_token(encoded, partial(Request(), timeout=10), client)
    except (requests.RequestException, exceptions.GoogleAuthError, ValueError, AttributeError):
        raise app.Problem("Google sign-in could not be verified.", 401) from None
    subject = claims.get("sub")
    if (claims.get("nonce") != flow["nonce"] or claims.get("email_verified") is not True
            or not isinstance(subject, str) or not 1 <= len(subject) <= 255):
        raise app.Problem("Google sign-in could not be verified.", 401)
    return {"subject": subject, "email": saas.clean_email(claims.get("email"))}


def finish(config, token, state, code, previous):
    """Return the next stage ("session", "create", or "app") and its token."""
    with saas.registry(True) as db:
        flow = pending(db, token, "authorize")
        if not secrets.compare_digest(state.encode(), flow["state"].encode()):
            raise app.Problem("Google sign-in could not be verified.", 401)
        db.execute("DELETE FROM google_pending WHERE digest=?", (saas.digest(token),))
    if not code or len(code) > 4096:
        raise app.Problem("Google sign-in was cancelled.", 401)
    profile = identity(config, code, flow)
    with saas.registry(True) as db:
        if flow.get("app"):
            return "app", save_pending(db, "app", {"challenge": flow["app"], "profile": profile})
        return enter(db, profile, previous)


def enter(db, profile, previous):
    account = find_account(db, profile["subject"])
    if account:
        return "session", saas.issue_session(db, account["company"], account["email"], previous)
    return "create", save_pending(db, "create", profile)


def finish_app(code, verifier, previous):
    """Exchange the browser's one-time code for a sign-in inside the Android app."""
    if not isinstance(code, str) or not isinstance(verifier, str) or len(code) > 100 or len(verifier) > 100:
        raise app.Problem("Google sign-in could not be verified.", 401)
    with saas.registry(True) as db:
        flow = pending(db, code, "app")
        db.execute("DELETE FROM google_pending WHERE digest=?", (saas.digest(code),))
    if not secrets.compare_digest(s256(verifier), flow["challenge"]):
        raise app.Problem("Google sign-in could not be verified.", 401)
    with saas.registry(True) as db:
        return enter(db, flow["profile"], previous)


def find_account(db, subject):
    return db.execute("SELECT company,email FROM google_accounts WHERE subject=?", (subject,)).fetchone()


def create(token, data, previous):
    with saas.registry(True) as db:
        profile = pending(db, token, "create")
        account = find_account(db, profile["subject"])
        if account:
            company, email = account["company"], account["email"]
        else:
            email = profile["email"]
            company = saas.create_workspace(db, saas.workspace_fields(data), email, "")
            db.execute("INSERT INTO google_accounts VALUES (?,?,?)", (profile["subject"], company, email))
        db.execute("DELETE FROM google_pending WHERE digest=?", (saas.digest(token),))
        return saas.issue_session(db, company, email, previous)
