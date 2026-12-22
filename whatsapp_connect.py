"""Customer onboarding and provider callbacks. Credentials stay on the server."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request

import openwa_gateway as openwa
import saas
import teamdesk as app
import whatsapp

LOCKS = [threading.RLock() for _ in range(32)]
SESSION_EVENTS = ["session.status", "session.authenticated", "session.disconnected", "session.qr"]
WA_EVENTS = ["message.received", "poll.vote", *SESSION_EVENTS]


def lock(company):
    return LOCKS[int(company["id"][:8], 16) % len(LOCKS)]


def origin():
    base = os.getenv("TEAMDESK_PUBLIC_ORIGIN", "").rstrip("/")
    if not base.startswith("https://"):
        raise app.Problem("The deployment needs its public HTTPS address.", 503)
    return base


def gateway_key():
    name = os.getenv("OPENWA_ADMIN_KEY_FILE", "")
    if name:
        try:
            return Path(name).read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return ""


def meta_settings():
    return (os.getenv("META_APP_ID", ""), os.getenv("META_LOGIN_CONFIG_ID", ""), os.getenv("META_APP_SECRET", ""))


def meta_available():
    app_id, configuration, secret = meta_settings()
    return bool(app_id.isascii() and app_id.isdigit() and configuration.isascii() and configuration.isdigit()
                and secret and len(meta_verify_token()) >= 16)


def availability():
    return {"openwa": bool(gateway_key()), "meta": meta_available()}


def read_pending(company, provider):
    with saas.registry() as db:
        row = db.execute("SELECT * FROM whatsapp_onboarding WHERE company=? AND provider=?",
                         (company["id"], provider)).fetchone()
    if not row or row["expires"] <= int(time.time()):
        return None
    return json.loads(saas.cipher().decrypt(row["payload"])) | {"state": row["state"]}


def save_pending(company, provider, state, data, lifetime):
    with saas.registry(True) as db:
        db.execute("INSERT OR REPLACE INTO whatsapp_onboarding VALUES (?,?,?,?,?)",
                   (company["id"], provider, state, saas.cipher().encrypt(json.dumps(data).encode()), int(time.time()) + lifetime))


def activate(company, provider, identity, credentials, expected_state):
    encrypted = saas.cipher().encrypt(json.dumps(credentials).encode())
    try:
        with saas.registry(True) as db:
            removed = db.execute("DELETE FROM whatsapp_onboarding WHERE company=? AND provider=? AND state=? AND expires>?",
                                 (company["id"], provider, expected_state, int(time.time())))
            if not removed.rowcount:
                return False
            db.execute("UPDATE companies SET provider=?,credentials=?,connection_id=? WHERE id=?",
                       (provider, encrypted, provider + ":" + identity, company["id"]))
    except sqlite3.IntegrityError:
        raise app.Problem("This WhatsApp number is already connected to another workspace.", 409) from None
    return True


def gateway(path, data=None, method=None):
    key = gateway_key()
    if not key:
        raise app.Problem("OpenWA onboarding is unavailable until the gateway starts.", 503)
    body = None if data is None else json.dumps(data).encode()
    request = Request(openwa.URL.removesuffix("/api") + "/api/" + path, data=body, method=method,
                      headers={"X-API-Key": key, "Content-Type": "application/json"})
    try:
        with openwa.OPENER.open(request, timeout=10) as response:
            raw = response.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise ValueError
        return json.loads(raw) if raw else {}
    except (OSError, ValueError):
        raise app.Problem("The OpenWA gateway could not complete setup. Try Connect again.", 502) from None


def begin_openwa(company):
    callback = origin() + "/webhook/openwa/" + company["webhook"]
    with lock(company):
        pending = read_pending(company, "openwa")
        current = app.WORKSPACE.get()
        if not pending:
            old_credentials = current["credentials"] if current and current["provider"] == "openwa" else {}
            if old_credentials:
                session, key, secret = (old_credentials[name] for name in ("session", "api_key", "webhook_secret"))
            else:
                name = "teamdesk-" + company["id"]
                sessions = gateway("sessions?" + urlencode({"name":name, "limit":1}))
                existing = next((row for row in sessions if row.get("name") == name), None)
                session = (existing or gateway("sessions", {"name": name}))["id"]
                if not isinstance(session, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session):
                    raise app.Problem("OpenWA returned an invalid session identifier.", 502)
                key = gateway("auth/api-keys", {"name":name, "role":"operator", "allowedSessions":[session]})["apiKey"]
                secret = secrets.token_urlsafe(32)
            pending = {"session": session, "api_key": key, "webhook_secret": secret, "state": secrets.token_hex(16)}
            save_pending(company, "openwa", pending["state"], pending | {"status": "starting"}, 3600)
        session = pending["session"]
        endpoint = f"sessions/{session}/webhooks"
        webhooks = gateway(endpoint)
        existing = next((row for row in webhooks if row.get("url") == callback), None)
        subscription = {"url":callback, "secret":pending["webhook_secret"], "events":WA_EVENTS, "retryCount":5}
        if existing:
            gateway(endpoint + "/" + quote(existing["id"], safe=""), subscription | {"active":True}, "PUT")
        else:
            gateway(endpoint, subscription)
        status = gateway(f"sessions/{session}").get("status")
        if status == "ready":
            activate(company, "openwa", session, {key:pending[key] for key in
                     ("session", "api_key", "webhook_secret")}, pending["state"])
            return {"status": "ready"}
        if status in {"created", "disconnected", "failed", "action_required"}:
            gateway(f"sessions/{session}/start", {})
        if status == "qr_ready":
            save_pending(company, "openwa", pending["state"], pending | {"status":status}, 3600)
            return {"status": status}
    return {"status": "starting"}


def openwa_live(company):
    """Report whether the workspace's linked OpenWA phone is online, and its number."""
    if company["provider"] != "openwa" or not company["credentials"]:
        return None
    with saas.workspace(company):
        session = app.WORKSPACE.get()["credentials"].get("session")
    if not isinstance(session, str) or not session:
        return None
    try:
        row = gateway("sessions/" + quote(session, safe=""))
    except app.Problem:
        return {"status": "unreachable", "phone": ""}
    if not isinstance(row, dict):
        return {"status": "unknown", "phone": ""}
    return {"status": str(row.get("status") or "unknown")[:40],
            "phone": re.sub(r"\D", "", str(row.get("phone") or ""))[:20]}


def openwa_event(company, raw, signature):
    pending = read_pending(company, "openwa")
    with saas.workspace(company):
        existing = app.WORKSPACE.get()["credentials"] if company["provider"] == "openwa" else {}
    for connection in (pending or {}, existing):
        secret = connection.get("webhook_secret")
        if not secret or not signed(raw, signature, secret):
            continue
        try:
            event = json.loads(raw)
        except (ValueError, UnicodeError):
            raise app.Problem("Invalid OpenWA event body.", 400) from None
        if not isinstance(event, dict) or event.get("sessionId") != connection.get("session"):
            continue
        behavior = event.get("event")
        data = event.get("data")
        if not isinstance(data, dict):
            data = {}
        if pending and connection is pending and behavior in SESSION_EVENTS:
            status = {"session.qr":"qr_ready", "session.authenticated":"ready",
                      "session.disconnected":"disconnected"}.get(behavior, data.get("status", "starting"))
            with lock(company):
                fresh = read_pending(company, "openwa")
                if fresh and fresh["state"] == pending["state"]:
                    if status == "ready":
                        activate(company, "openwa", pending["session"], {key:pending[key] for key in
                                 ("session", "api_key", "webhook_secret")}, pending["state"])
                    elif status in {"starting", "initializing", "qr_ready", "authenticating", "failed", "disconnected", "action_required"}:
                        fresh["status"] = status
                        if behavior == "session.qr":
                            fresh["qr_version"] = secrets.token_hex(8)
                        save_pending(company, "openwa", pending["state"], fresh, 3600)
        if behavior in ("message.received", "poll.vote") and existing and existing.get("session") == event["sessionId"]:
            with saas.workspace(company):
                openwa.ingest(event)
        return
    raise app.Problem("Invalid OpenWA callback.", 401)


def qr_image(company):
    pending = read_pending(company, "openwa")
    if not pending or pending.get("status") != "qr_ready":
        raise app.Problem("The QR code is not ready yet.", 404)
    with saas.workspace(dict(company) | {"provider":"openwa", "credentials":pending}):
        result = openwa.call("qr", timeout=5)
    image = result.get("qrCode", "")
    if not image.startswith("data:image/png;base64,"):
        raise app.Problem("The gateway did not provide a QR code.", 502)
    try:
        return base64.b64decode(image.split(",", 1)[1], validate=True)
    except ValueError:
        raise app.Problem("OpenWA returned an invalid QR code.", 502) from None


def signed(raw, signature, secret):
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


def graph(path, token="", params=None, body=None):
    url = whatsapp.GRAPH + "/" + path
    if params:
        url += "?" + urlencode(params)
    try:
        raw = whatsapp.request(url, token, json.dumps(body).encode() if body is not None else None)
        result = json.loads(raw)
        if not isinstance(result, dict) or "error" in result:
            raise ValueError
        return result
    except (OSError, ValueError):
        raise app.Problem("Meta could not complete the connection. Check the app configuration and try again.", 502) from None


def begin_meta(company):
    if not meta_available():
        raise app.Problem("The operator has not configured Meta onboarding yet.", 503)
    app_id, configuration, _ = meta_settings()
    redirect = origin() + "/connect/meta/callback"
    state = secrets.token_urlsafe(32)
    with lock(company):
        save_pending(company, "meta", state, {"status":"authorization"}, 900)
    return {"url": f"https://www.facebook.com/{whatsapp.VERSION}/dialog/oauth?" + urlencode({
        "client_id": app_id, "config_id": configuration, "response_type": "code",
        "override_default_response_type": "true", "redirect_uri": redirect, "state":state,
    })}


def finish_meta_auth(company, query):
    with lock(company):
        pending = read_pending(company, "meta")
        if (not pending or pending.get("status") != "authorization"
                or not hmac.compare_digest(pending["state"].encode(), query.get("state", "").encode())):
            raise app.Problem("This Meta authorization has expired. Start Connect Meta again.", 403)
        code = app.required(query.get("code"), "Meta authorization code", 4096)
        app_id, _, secret = meta_settings()
        auth = graph("oauth/access_token", params={"client_id":app_id, "client_secret":secret, "code":code,
                                                  "redirect_uri":origin()+"/connect/meta/callback"})
        token = auth.get("access_token")
        if not isinstance(token, str) or not token:
            raise app.Problem("Meta did not authorize a connection.", 422)
        info = graph("debug_token", app_id + "|" + secret, {"input_token":token}).get("data", {})
        scopes = {"whatsapp_business_management", "whatsapp_business_messaging"}
        if (info.get("is_valid") is not True or str(info.get("app_id")) != app_id
                or not scopes <= set(info.get("scopes") or [])):
            raise app.Problem("Meta did not grant the required WhatsApp permissions.", 403)
        wabas = {str(target) for scope in info.get("granular_scopes", []) if scope.get("scope") in scopes
                 for target in scope.get("target_ids", []) if re.fullmatch(r"[0-9]{4,32}", str(target))}
        candidates = []
        for waba in sorted(wabas):
            cursor = None
            while True:
                params = {"fields":"id,display_phone_number,verified_name", "limit":100}
                if cursor:
                    params["after"] = cursor
                page = graph(waba + "/phone_numbers", token, params)
                candidates.extend({"id":row["id"], "waba":waba, "label": row.get("display_phone_number") or row["id"]}
                                  for row in page.get("data", []) if re.fullmatch(r"[0-9]{4,32}", str(row.get("id"))))
                paging = page.get("paging", {})
                next_cursor = (paging.get("cursors") or {}).get("after")
                if not paging.get("next") or not next_cursor or cursor == next_cursor or len(candidates) >= 500:
                    break
                cursor = next_cursor
        if not candidates:
            raise app.Problem("No WhatsApp phone number was granted. Select a number in Meta and try again.", 422)
        save_pending(company, "meta", secrets.token_hex(16), {"status":"choose_number", "token":token,
                                                              "numbers":candidates}, 900)


def bind_meta(company, selected):
    with lock(company):
        data = read_pending(company, "meta")
        if not data or data["status"] != "choose_number":
            raise app.Problem("Start Connect Meta again.", 409)
        chosen = next((row for row in data["numbers"] if row["id"] == selected), None)
        if not chosen:
            raise app.Problem("Choose a phone number authorized by Meta.")
        phone, waba, token = chosen["id"], chosen["waba"], data["token"]
        with saas.registry() as db:
            if db.execute("SELECT 1 FROM companies WHERE connection_id=? AND id!=?", ("meta:"+phone, company["id"])).fetchone():
                raise app.Problem("This WhatsApp number is already connected to another workspace.", 409)
        if graph(waba + "/subscribed_apps", token, body={}).get("success") is not True:
            raise app.Problem("Meta did not confirm the WhatsApp webhook subscription.", 502)
        # A PIN stays stable for retries against the same phone and installation.
        if os.getenv("META_REGISTER_NEW_NUMBERS") == "1":
            material = hmac.new(os.environ["TEAMDESK_SECRET_KEY"].encode(), ("teamdesk-meta-registration:"+phone).encode(),
                                hashlib.sha256).digest()
            pin = f"{int.from_bytes(material[:8], 'big') % 1000000:06d}"
            graph(phone + "/register", token, body={"messaging_product":"whatsapp", "pin":pin})
        activate(company, "meta", phone, {"phone_id":phone, "waba":waba, "token":token, "managed":True,
                                         "template":os.getenv("META_NOTIFICATION_TEMPLATE", ""),
                                         "template_language":os.getenv("META_NOTIFICATION_LANGUAGE", "en_US")}, data["state"])


def meta_verify_token():
    return os.getenv("META_WEBHOOK_VERIFY_TOKEN", "")


def meta_events(payload):
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            phone = change.get("value", {}).get("metadata", {}).get("phone_number_id")
            if not phone:
                continue
            with saas.registry() as db:
                company = db.execute("SELECT * FROM companies WHERE connection_id=?", ("meta:"+str(phone),)).fetchone()
            if company and saas.active(company):
                with saas.workspace(dict(company)):
                    config = app.WORKSPACE.get()["credentials"]
                    if config.get("managed") and config.get("waba") == str(entry.get("id")):
                        whatsapp.ingest({"entry":[{"changes":[change]}]})
