"""REST transport for the gateway at www.open-wa.org."""
import base64
import hashlib
import hmac
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import answers
from teamdesk import Problem, connection_id, document_filename, now, provider_option, save_tap, sent_at, stamp, transaction

URL = os.getenv("OPENWA_URL", "http://127.0.0.1:2785").strip().rstrip("/")
API_KEY = os.getenv("OPENWA_API_KEY", "").strip()
SESSION = os.getenv("OPENWA_SESSION_ID", "").strip()
WEBHOOK_SECRET = os.getenv("OPENWA_WEBHOOK_SECRET", "")
MAX_WEBHOOK_BYTES = 1536 * 1024
PHONE_JID = re.compile(r"([1-9][0-9]{7,14})(?:\.0)*(?::[0-9]+)?@(?:c\.us|s\.whatsapp\.net|hosted)")
LID_JID = re.compile(r"[0-9]+(?:\.0)*(?::[0-9]+)?@(?:lid|hosted\.lid)")


def configured():
    try:
        url = urlsplit(URL)
        url.port
    except ValueError:
        return False
    return bool(
        url.scheme in {"http", "https"} and url.hostname and url.username is None
        and not (url.query or url.fragment) and url.path in {"", "/api"}
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", provider_option('session', SESSION)) and provider_option('api_key', API_KEY) and len(provider_option('webhook_secret', WEBHOOK_SECRET)) >= 16
    )


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = build_opener(ProxyHandler({}), NoRedirect())


def call(path, payload=None, *, idempotency_key=None, timeout=15, method=None, kind=dict):
    base = URL.removesuffix("/api")
    headers = {"X-API-Key": provider_option('api_key', API_KEY), "Accept": "application/json"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    endpoint = f"{base}/api/sessions/{quote(provider_option('session', SESSION), safe='')}"
    request = Request(f"{endpoint}/{path}" if path else endpoint, data=body, headers=headers, method=method)
    with OPENER.open(request, timeout=timeout) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("OpenWA response exceeds the size limit.")
    result = json.loads(raw)
    if not isinstance(result, kind):
        raise ValueError("Unexpected OpenWA response.")
    return result


def send(row, idempotency_key, document=None):
    data = {"chatId": f"{row['phone']}@c.us"}
    path = "messages/send-text"
    if document:
        path = "messages/send-document"
        data.update(base64=base64.b64encode(document["content"]).decode(), mimetype="application/pdf",
                    filename=document_filename(document))
    else:
        data["text"] = row["body"][:4096]
        if row["choices"]:
            return send_buttons(row, data, idempotency_key)
    return deliver(path, data, idempotency_key)


def deliver(path, data, idempotency_key):
    message_id = call(path, data, idempotency_key=idempotency_key)["messageId"]
    if not isinstance(message_id, str) or not message_id:
        raise ValueError("Missing OpenWA message ID.")
    return message_id


def send_buttons(row, text, idempotency_key):
    ask, replies, separate = answers.buttons(row["id"], row["choices"])
    message = {"chatId": text["chatId"], "text": ask, "buttons": replies}
    if separate:
        # The message is too long to have buttons, so it goes first. It has arrived even if its answers can't.
        message_id = deliver("messages/send-text", text, f"{idempotency_key}-text")
        try:
            return deliver("messages/send-buttons", message, idempotency_key)
        except (OSError, ValueError, KeyError):
            return message_id
    try:
        return deliver("messages/send-buttons", message, idempotency_key)
    except HTTPError as error:
        if error.code not in {400, 404, 422, 501}:
            raise
    # The gateway refused the buttons without sending anything, so send the version that says what to type.
    return deliver("messages/send-text", text, f"{idempotency_key}-text")


def verified(raw, signature):
    if not provider_option('webhook_secret', WEBHOOK_SECRET):
        return False
    expected = "sha256=" + hmac.new(provider_option('webhook_secret', WEBHOOK_SECRET).encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


def sender_phone(sender):
    direct = PHONE_JID.fullmatch(sender)
    if direct:
        return direct[1]
    if not LID_JID.fullmatch(sender):
        return None
    try:
        result = call(f"contacts/{quote(sender, safe='')}/phone", timeout=5)
        phone = result.get("phone") or result.get("phoneNumber") or result.get("number") or ""
    except (OSError, ValueError, AttributeError):
        raise Problem("OpenWA could not resolve the sender yet.", 503) from None
    if isinstance(phone, str):
        if re.fullmatch(r"\+?[1-9][0-9]{7,14}", phone):
            return phone.lstrip("+")
        direct = PHONE_JID.fullmatch(phone)
        if direct:
            return direct[1]
    return None


ATTACHMENTS = {"image": "Photo", "video": "Video", "sticker": "Sticker", "location": "Location", "contact": "Contact card"}


def ingest(event):
    if event.get("sessionId") != provider_option('session', SESSION):
        return
    message = event.get("data")
    if event.get("event") != "message.received":
        return
    if not isinstance(message, dict) or message.get("fromMe") is not False or message.get("isGroup"):
        return
    message_id, sender = message.get("id"), message.get("from")
    if not isinstance(message_id, str) or not 0 < len(message_id) <= 512 or not isinstance(sender, str):
        return
    chat_id = message.get("chatId", sender)
    if not isinstance(chat_id, str) or not (PHONE_JID.fullmatch(chat_id) or LID_JID.fullmatch(chat_id)):
        return
    kind = message.get("type")
    if kind in ("text", "chat"):
        body = message.get("body")
        if not isinstance(body, str) or not body.strip():
            return
        kind, body = "text", body[:1200]
    elif kind in ("audio", "voice", "ptt"):
        media = message.get("media")
        kind, body = "openwa_audio", json.dumps(media) if isinstance(media, dict) else "{}"
    elif kind == "document":
        media = message.get("media")
        caption = message.get("caption") or message.get("body")
        kind, body = "openwa_document", json.dumps({"caption": caption, "media": media})
    elif kind in ATTACHMENTS:
        # The file itself stays on the company phone; the dashboard only shows that it arrived.
        caption = message.get("body") if kind in ("image", "video") else None
        body = ATTACHMENTS[kind] + (f": {caption.strip()[:1000]}" if isinstance(caption, str) and caption.strip() else "")
        kind = "note"
    else:
        return
    key = f"openwa:{provider_option('session', SESSION)}:{message_id}"
    with transaction() as db:
        if db.execute("SELECT 1 FROM inbound WHERE id=?", (key,)).fetchone():
            return
    phone = sender_phone(sender)
    if not phone:
        return
    with transaction() as db:
        staff = db.execute("SELECT id,role FROM staff WHERE phone=?", (phone,)).fetchone()
        tap = answers.tapped(message.get("button")) if kind == "text" else None
        if tap:
            question = db.execute("SELECT id,staff,choices FROM outbox WHERE id=? AND staff=? AND provider='openwa' AND connection_id IS ? "
                                  "AND choices IS NOT NULL", (tap[0], staff["id"] if staff else None, connection_id())).fetchone()
            if question and tap[1] < len(answers.labels(question["choices"])):
                save_tap(db, key, question, tap[1], sent_at(now(), message.get("timestamp")), "openwa")
            return
        if staff and kind == "openwa_document" and staff["role"] != "owner":
            kind, body = "note", "Document"
        if staff:
            db.execute("INSERT OR IGNORE INTO inbound(id,staff,kind,body,at,provider,connection_id) VALUES (?,?,?,?,?,'openwa',?)",
                       (key, staff["id"], kind, body, stamp(sent_at(now(), message.get("timestamp"))), connection_id()))
