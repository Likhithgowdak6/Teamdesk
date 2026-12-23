"""Run with Python 3.11+ from the Teamdesk folder."""
import argparse
import json
import logging
import mimetypes
import os
import secrets
import threading
import time
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import teamdesk as app
import ai
import saas
import billing
import google_signin
import whatsapp
import whatsapp_connect as connect
import openwa_gateway as openwa
import updates
import visits

HOST = os.getenv("TEAMDESK_HOST", "127.0.0.1")
PORT = int(os.getenv("TEAMDESK_PORT", "8765"))
PASSWORD = os.getenv("TEAMDESK_ADMIN_PASSWORD", "")
SECURE_COOKIE = os.getenv("TEAMDESK_SECURE_COOKIE", "1" if saas.ENABLED else "0") == "1"
SESSIONS = {}
LOGIN_LIMIT = {}
LOCK = threading.Lock()
PAGES = {"/": "index.html", "/style.css": "style.css", "/main.js": "main.js", "/favicon.svg": "favicon.svg",
         "/google-g.png": "google-g.png", "/privacy": "privacy.html", "/icon-192.png": "icon-192.png",
         "/icon-512.png": "icon-512.png", "/apple-touch-icon.png": "apple-touch-icon.png",
         "/manifest.webmanifest": "manifest.webmanifest", "/.well-known/assetlinks.json": "assetlinks.json"}
mimetypes.add_type("application/manifest+json", ".webmanifest")
ATTENDANCE_COLUMNS = [
    ("day", "Date (IST)"), ("name", "Team member"), ("job", "Role"), ("clock_in", "Check in"),
    ("clock_out", "Check out"), ("worked_minutes", "Worked minutes"), ("status", "Status"), ("auto", "Auto-closed"),
]
TASK_COLUMNS = [("id", "Task ID"), ("title", "Task"), ("assignee", "Assignee"),
                ("due", "Due (IST)"), ("priority", "Priority"), ("status", "Status"),
                # New columns go at the end so spreadsheets built on the first six keep working.
                ("project_name", "Project"), ("client", "Client"), ("reviewer_name", "Reviewer"), ("review", "Review"),
                ("items_done", "Checklist done"), ("items", "Checklist items")]
REVIEW_LABELS = {"pending": "awaiting review", "changes": "changes requested", "approved": "approved"}


class Handler(BaseHTTPRequestHandler):
    server_version = "Teamdesk"
    sys_version = ""

    def respond(self, status, payload=b"", content_type="application/json; charset=utf-8", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def json(self, value, status=200, extra=None):
        self.respond(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), extra=extra)

    def session_key(self):
        name = "__Host-teamdesk" if saas.ENABLED and SECURE_COOKIE else "teamdesk"
        return self.cookie_value(name)

    def cookie_value(self, name):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except Exception:
            return ""
        return jar[name].value if name in jar else ""

    def actor(self, db):
        if saas.ENABLED:
            return app.person(db, app.WORKSPACE.get()["staff"])
        if app.DEMO:
            try:
                actor_id = int(self.headers.get("X-Demo-Actor", "1"))
            except ValueError:
                raise app.Problem("Choose a valid demo account.") from None
            return app.person(db, actor_id)
        key = self.session_key()
        with LOCK:
            expires = SESSIONS.get(key, 0)
            if expires <= time.monotonic():
                SESSIONS.pop(key, None)
                raise app.Problem("Sign in to your workspace.", 401)
        return dict(db.execute("SELECT id,name,phone,job,role FROM staff WHERE role='owner'").fetchone())

    def cookie(self, key, max_age):
        secure = "; Secure" if SECURE_COOKIE else ""
        name = "__Host-teamdesk" if saas.ENABLED and SECURE_COOKIE else "teamdesk"
        return {"Set-Cookie": f"{name}={key}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{secure}"}

    def google_cookie(self, key, max_age):
        return {"Set-Cookie": f"{google_signin.COOKIE}={key}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}; Secure"}

    def google_config(self):
        return google_signin.settings() if SECURE_COOKIE else None

    def login(self, data):
        candidate = data.get("password")
        address, clock = self.client_address[0], time.monotonic()
        with LOCK:
            for key in list(LOGIN_LIMIT):
                if LOGIN_LIMIT[key][0] <= clock:
                    del LOGIN_LIMIT[key]
            until, attempts = LOGIN_LIMIT.get(address, (clock + 60, 0))
            if attempts >= 8:
                raise app.Problem("Too many attempts. Try again in one minute.", 429)
            if not isinstance(candidate, str) or not whatsapp.equals(candidate, PASSWORD):
                LOGIN_LIMIT[address] = (until, attempts + 1)
                raise app.Problem("Incorrect password.", 401)
            LOGIN_LIMIT.pop(address, None)
            for key in list(SESSIONS):
                if SESSIONS[key] <= clock:
                    del SESSIONS[key]
            SESSIONS.pop(self.session_key(), None)
            token = secrets.token_urlsafe(32)
            SESSIONS[token] = clock + 28800
        self.json({"ok": True}, extra=self.cookie(token, 28800))

    def request_body(self, limit=262144):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise app.Problem("Invalid content length.") from None
        if not 0 <= length <= limit:
            raise app.Problem("Request body is too large.", 413)
        return self.rfile.read(length)

    @staticmethod
    def object_body(raw):
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError
            return value
        except (ValueError, UnicodeError):
            raise app.Problem("Send a JSON object.") from None

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def dispatch(self, method):
        try:
            self.route(method)
        except app.Problem as error:
            self.json({"error": str(error)}, error.status)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            logging.exception("Request failed")
            self.json({"error": "Something went wrong. Try again."}, 500)

    def route(self, method):
        if not saas.ENABLED:
            return self.workspace_route(method)
        path = urlsplit(self.path).path
        if path == "/healthz" and method == "GET":
            with saas.registry() as db:
                worker = db.execute("SELECT updated FROM operations WHERE key='worker'").fetchone()
            ready = bool(worker and int(time.time()) - worker["updated"] <= 45)
            return self.json({"status": "ok" if ready else "worker unavailable"}, 200 if ready else 503)
        if path == "/webhook/stripe" and method == "POST":
            if not billing.enabled():
                raise app.Problem("Webhook unavailable.", 404)
            raw = self.request_body(1024 * 1024)
            if not billing.verify(raw, self.headers.get("Stripe-Signature", "")):
                raise app.Problem("Invalid webhook signature.", 401)
            billing.reconcile(self.object_body(raw))
            return self.json({"ok": True})
        if path in PAGES or path == "/api/config":
            return self.workspace_route(method)
        if method == "GET" and path in {"/connect/google", google_signin.CALLBACK}:
            return self.google_redirect(path)
        if path == "/webhook/whatsapp":
            return self.managed_meta_callback(method)
        callback = saas.WEBHOOK.fullmatch(path)
        if callback:
            company = saas.webhook_company(callback[2])
            if callback[1] == "openwa" and method == "POST":
                raw = self.request_body(openwa.MAX_WEBHOOK_BYTES)
                connect.openwa_event(company, raw, self.headers.get("X-OpenWA-Signature", ""))
                return self.json({"ok": True})
            with saas.workspace(company):
                local_path = f"/webhook/{callback[1]}"
                query = urlsplit(self.path).query
                self.path = local_path + ("?" + query if query else "")
                return self.workspace_route(method)
        if path.startswith("/webhook/"):
            raise app.Problem("Webhook unavailable.", 404)
        if not path.startswith("/api/") and path != "/connect/meta/callback":
            raise app.Problem("Page not found.", 404)
        if method == "POST":
            origin = self.headers.get("Origin")
            expected = os.getenv("TEAMDESK_PUBLIC_ORIGIN", "").rstrip("/")
            if self.headers.get("Sec-Fetch-Site") == "cross-site" or (expected and origin and origin != expected):
                raise app.Problem("Cross-site requests are unavailable.", 403)
        if path in {"/api/login", "/api/signup", "/api/accept", "/api/logout", "/api/google-create", "/api/google-app"} and method == "POST":
            return self.saas_account(path)
        company = saas.session(self.session_key())
        if path == "/connect/meta/callback" or path.startswith("/api/whatsapp/connect/"):
            if not saas.active(company):
                raise app.Problem("Renew this workspace before connecting WhatsApp.", 402)
            return self.whatsapp_setup(method, path, company)
        if method == "POST" and path in {"/api/billing/checkout", "/api/billing/portal"}:
            return self.saas_billing(path, company)
        if method == "POST" and path == "/api/ai-key":
            return self.ai_key(company)
        if method != "GET" and path != "/api/conversation" and not saas.active(company):
            raise app.Problem("This workspace plan has expired. Contact the operator to renew.", 402)
        with saas.workspace(company):
            return self.workspace_route(method)

    def google_redirect(self, path):
        config = self.google_config()
        if not config:
            raise app.Problem("Google sign-in is unavailable.", 404)
        if path == "/connect/google":
            saas.throttle("google-start:" + self.client_address[0], 30, 60)
            url, token = google_signin.begin(config, parse_qs(urlsplit(self.path).query).get("app", [""])[0])
            return self.respond(303, extra={"Location": url} | self.google_cookie(token, google_signin.PENDING_SECONDS))
        query = parse_qs(urlsplit(self.path).query)
        try:
            stage, token = google_signin.finish(
                config, self.cookie_value(google_signin.COOKIE), query.get("state", [""])[0],
                query.get("code", [""])[0], self.session_key(),
            )
        except app.Problem:
            return self.respond(303, extra={"Location": "/#google-error"} | self.google_cookie("", 0))
        if stage == "app":
            link = f"{google_signin.APP_LINK}?code={token}"
            page = (app.ROOT / "app-return.html").read_text("utf-8").replace("{link}", link)
            return self.respond(200, page.encode(), "text/html; charset=utf-8", self.google_cookie("", 0))
        location, cookie = self.google_entry(stage, token)
        return self.respond(303, extra={"Location": location} | cookie)

    def google_entry(self, stage, token):
        if stage == "session":
            return "/", self.cookie(token, saas.SESSION_SECONDS)
        return "/#google-create", self.google_cookie(token, google_signin.PENDING_SECONDS)

    def managed_meta_callback(self, method):
        if not connect.meta_available():
            raise app.Problem("Webhook unavailable.", 404)
        if method == "GET":
            query = parse_qs(urlsplit(self.path).query)
            if (query.get("hub.mode", [""])[0] != "subscribe"
                    or not whatsapp.equals(query.get("hub.verify_token", [""])[0], connect.meta_verify_token())):
                raise app.Problem("Webhook verification failed.", 403)
            return self.respond(200, query.get("hub.challenge", [""])[0].encode(), "text/plain; charset=utf-8")
        raw = self.request_body(openwa.MAX_WEBHOOK_BYTES)
        if not connect.signed(raw, self.headers.get("X-Hub-Signature-256", ""), connect.meta_settings()[2]):
            raise app.Problem("Invalid webhook signature.", 403)
        connect.meta_events(self.object_body(raw))
        return self.json({"ok": True})

    def whatsapp_setup(self, method, path, company):
        with saas.workspace(company), app.transaction() as db:
            app.manager(self.actor(db), owner_only=True)
        if path == "/connect/meta/callback" and method == "GET":
            query = {key: values[0] for key, values in parse_qs(urlsplit(self.path).query).items()}
            connect.finish_meta_auth(company, query)
            return self.respond(303, extra={"Location":"/#settings"})
        if method == "GET" and path.endswith("/status"):
            pairing = connect.read_pending(company, "openwa")
            meta = connect.read_pending(company, "meta")
            return self.json({"status": pairing["status"] if pairing else None,
                              "qr_version": (pairing or {}).get("qr_version"),
                              "numbers": [{"id":row["id"],"label":row["label"]} for row in (meta or {}).get("numbers", [])],
                              "connected":bool(company["credentials"]), "provider":company["provider"],
                              "live": None if pairing else connect.openwa_live(company)})
        if method == "GET" and path.endswith("/qr"):
            return self.respond(200, connect.qr_image(company), "image/png")
        if method != "POST" or self.headers.get_content_type() != "application/json":
            raise app.Problem("Unsupported WhatsApp setup request.", 405)
        data = self.object_body(self.request_body(16384))
        saas.throttle("whatsapp-connect:" + company["id"], 8, 60)
        if path.endswith("/openwa"):
            with saas.workspace(company):
                return self.json(connect.begin_openwa(company))
        if path.endswith("/meta"):
            return self.json(connect.begin_meta(company))
        if path.endswith("/number"):
            connect.bind_meta(company, data.get("id"))
            return self.json({"ok":True})
        raise app.Problem("Page not found.", 404)

    def ai_key(self, company):
        """Save or remove the owner's AI key. Checking it calls the provider, so no database is held open meanwhile."""
        if self.headers.get_content_type() != "application/json":
            raise app.Problem("Send application/json.", 415)
        data = self.object_body(self.request_body(16384))
        with saas.workspace(company), app.transaction() as db:
            app.manager(self.actor(db), owner_only=True)
        if data.get("remove") is True:
            ai.remove(company["id"])
            return self.json(ai.status(company["id"]))
        if not saas.active(company):
            raise app.Problem("This workspace plan has expired. Contact the operator to renew.", 402)
        saas.throttle("ai-key:" + company["id"], 10, 600)
        ai.save(company["id"], ai.connect(data.get("key"), data.get("provider")))
        return self.json(ai.status(company["id"]))

    def saas_billing(self, path, company):
        if self.headers.get_content_type() != "application/json":
            raise app.Problem("Send application/json.", 415)
        data = self.object_body(self.request_body(16384))
        with saas.workspace(company), app.transaction() as db:
            app.manager(self.actor(db), owner_only=True)
        saas.throttle("billing:" + company["id"], 12, 60)
        url = billing.checkout(company["id"], data.get("plan")) if path.endswith("checkout") else billing.portal(company["id"])
        return self.json({"url": url})

    def saas_account(self, path):
        if self.headers.get_content_type() != "application/json":
            raise app.Problem("Send application/json.", 415)
        data = self.object_body(self.request_body(16384))
        previous = self.session_key()
        if path == "/api/logout":
            saas.logout(previous)
            return self.json({"ok": True}, extra=self.cookie("", 0))
        if path == "/api/google-app":
            if not self.google_config():
                raise app.Problem("Google sign-in is unavailable.", 404)
            saas.throttle("google-app:" + self.client_address[0], 30, 60)
            location, cookie = self.google_entry(*google_signin.finish_app(data.get("code"), data.get("verifier"), previous))
            return self.json({"next": location}, extra=cookie)
        if path == "/api/google-create":
            if not self.google_config():
                raise app.Problem("Google sign-in is unavailable.", 404)
            saas.throttle("google-create:" + self.client_address[0], 30, 60)
            token = google_signin.create(self.cookie_value(google_signin.COOKIE), data, previous)
            return self.json({"ok": True}, extra=self.cookie(token, saas.SESSION_SECONDS))
        if path == "/api/signup":
            if os.getenv("TEAMDESK_SIGNUP") != "1":
                raise app.Problem("Public signup is unavailable. Ask the operator to provision your workspace.", 403)
            saas.throttle("signup:" + self.client_address[0], 3, 3600)
            saas.signup(data)
        else:
            saas.throttle("auth:" + self.client_address[0], 24, 60)
            if path == "/api/login":
                slug = saas.clean_slug(data.get("slug"))
                email = saas.clean_email(data.get("email"))
                saas.throttle("account:" + saas.digest(slug + ":" + email), 10, 300)
        token = saas.accept(data, previous) if path == "/api/accept" else saas.login(data, previous)
        return self.json({"ok": True}, extra=self.cookie(token, saas.SESSION_SECONDS))

    def workspace_route(self, method):
        url = urlsplit(self.path)
        path = url.path
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        if path == "/webhook/openwa" and method == "POST":
            if not whatsapp.openwa_enabled():
                raise app.Problem("OpenWA is disabled.", 404)
            raw = self.request_body(openwa.MAX_WEBHOOK_BYTES)
            if not openwa.verified(raw, self.headers.get("X-OpenWA-Signature", "")):
                raise app.Problem("Invalid webhook signature.", 401)
            openwa.ingest(self.object_body(raw))
            return self.json({"ok": True})
        if path == "/webhook/whatsapp":
            if not whatsapp.meta_enabled():
                raise app.Problem("WhatsApp connection is disabled.", 404)
            if method == "GET":
                if query.get("hub.mode") != "subscribe" or not whatsapp.equals(query.get("hub.verify_token", ""), whatsapp.verify_token()):
                    raise app.Problem("Webhook verification failed.", 403)
                return self.respond(200, query.get("hub.challenge", "").encode(), "text/plain; charset=utf-8")
            raw = self.request_body()
            if not whatsapp.verified(raw, self.headers.get("X-Hub-Signature-256", "")):
                raise app.Problem("Invalid webhook signature.", 403)
            whatsapp.ingest(self.object_body(raw))
            return self.json({"ok": True})
        if method == "GET" and path in PAGES:
            file = app.ROOT / PAGES[path]
            content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if not content_type.startswith("image/"):
                content_type += "; charset=utf-8"
            return self.respond(200, file.read_bytes(), content_type)
        if method == "GET" and path == "/api/config":
            return self.json({"demo": app.DEMO, "saas": saas.ENABLED, "signup": os.getenv("TEAMDESK_SIGNUP") == "1",
                              "google_signin": bool(self.google_config()),
                              "whatsapp": whatsapp.connected(), "whatsapp_provider": app.provider()})
        if not path.startswith("/api/"):
            raise app.Problem("Page not found.", 404)
        data = {}
        if method == "POST":
            if self.headers.get_content_type() != "application/json":
                raise app.Problem("Send application/json.", 415)
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                raise app.Problem("Cross-site requests are unavailable.", 403)
            body_limit = 6 * 1024 * 1024 if path == "/api/documents" else 262144
            data = self.object_body(self.request_body(body_limit))
            if path == "/api/login" and not app.DEMO:
                return self.login(data)
            if path == "/api/logout" and not app.DEMO:
                with LOCK:
                    SESSIONS.pop(self.session_key(), None)
                return self.json({"ok": True}, extra=self.cookie("", 0))
        at = app.now()
        with app.transaction() as db:
            actor = self.actor(db)
            if method == "GET":
                if path == "/api/document":
                    document = app.find_document(db, actor, query.get("id"))
                    value, download = document["content"], app.document_filename(document)
                else:
                    value, download = self.read_api(db, actor, at, path, query)
            else:
                value, download = self.write_api(db, actor, at, path, data), None
        if download:
            is_document = isinstance(value, bytes)
            return self.respond(200, value if is_document else value.encode("utf-8"),
                                "application/pdf" if is_document else "text/csv; charset=utf-8",
                                {"Content-Disposition": f'attachment; filename="{download}"'})
        return self.json(value)

    def read_api(self, db, actor, at, path, query):
        if path == "/api/task-history":
            history = app.task_history(db, actor, query.get("id"))
            if query.get("details") == "1":
                return {"history": history, "worked_minutes": app.task_minutes(history, at)}, None
            return history, None
        if path == "/api/task":
            return app.task_details(db, actor, query.get("id"), at), None
        start, end = app.date_range(query.get("from"), query.get("to"), at)
        if path == "/api/workspace":
            value = app.workspace(db, actor, at, start, end)
            value["whatsapp"] = whatsapp.connected()
            value["whatsapp_provider"] = app.provider()
            if saas.ENABLED:
                company = app.WORKSPACE.get()
                value["plan"] = {"name": company["plan"], "expires": company["expires"],
                                 "active": saas.active(company), "seats": saas.PLANS[company["plan"]]}
                if actor["role"] == "owner":
                    value["ai"] = ai.status(company["id"])
                    value["whatsapp_onboarding"] = connect.availability()
                    account = billing.account(company["id"])
                    value["billing"] = {"plans": list(billing.prices()) if billing.enabled() else [],
                                        "portal": bool(billing.enabled() and account and account["customer"]),
                                        "subscribed": bool(account and account["subscription"] and account["status"] not in billing.TERMINAL)}
            if actor["role"] == "owner":
                value["documents"] = [dict(row) for row in db.execute(
                    "SELECT id,title,uploaded,length(content) AS size FROM documents WHERE staff=? ORDER BY id DESC",
                    (actor["id"],))]
                value["ledger"] = app.ledger_entries(db, actor, start, end)
            return value, None
        if path == "/api/attendance.csv":
            return app.csv_text(app.attendance_records(db, actor, start, end, at), ATTENDANCE_COLUMNS), "attendance.csv"
        if path == "/api/attendance-summary.csv":
            columns = [("name", "Team member"), ("present", "Present"), ("half_day", "Half days"),
                       ("short_leave", "Short leaves"), ("leave", "Leave"), ("absent", "Absent"),
                       ("shifts", "Recorded shifts"), ("worked_minutes", "Worked minutes"),
                       ("average_minutes", "Average worked minutes per shift")]
            return app.csv_text(app.attendance_totals(db, actor, start, end, at), columns), "attendance-summary.csv"
        if path == "/api/tasks.csv":
            tasks = app.filter_tasks(app.task_records(db, actor, at), actor, at, query)
            return app.csv_text([task | {"review": REVIEW_LABELS.get(task["review"], "")} for task in tasks], TASK_COLUMNS), "tasks.csv"
        if path == "/api/ledger.csv":
            rows = app.ledger_entries(db, actor, start, end)
            columns = [("day", "Date"), ("direction", "Direction"), ("description", "Description"), ("rupees", "Amount INR")]
            return app.csv_text([row | {"rupees": f"{row['paise'] // 100}.{row['paise'] % 100:02d}"}
                                 for row in rows], columns), "ledger.csv"
        if path == "/api/conversations":
            return app.conversations(db, actor), None
        raise app.Problem("Page not found.", 404)

    def write_api(self, db, actor, at, path, data):
        if path == "/api/chat" and app.DEMO:
            return {"reply": app.handle_chat(db, actor, data.get("message"), at)}
        if path == "/api/conversation":
            # A POST because opening a conversation marks its messages read.
            return app.conversation(db, actor, data.get("staff"))
        if path == "/api/messages":
            if not app.DEMO and not whatsapp.connected():
                raise app.Problem("Connect WhatsApp in Settings before sending messages.", 409)
            app.send_message(db, actor, data.get("staff"), data.get("message"), at)
            return app.conversation(db, actor, data.get("staff"))
        if path == "/api/attendance":
            action = data.get("action")
            if action not in ("check in", "check out", "start break", "end break"):
                raise app.Problem("Unknown attendance action.")
            return {"reply": app.attendance_action(db, actor, action, at)}
        if path == "/api/tasks":
            return {"id": app.make_task(db, actor, data, at)}
        if path == "/api/documents":
            return {"id": app.save_document(db, actor, data, at)}
        if path == "/api/task-note":
            app.task_note(db, actor, data.get("id"), data.get("note"), at)
            return {"ok": True}
        if path == "/api/task-repeat-stop":
            app.stop_repeating(db, actor, data.get("id"))
            return {"ok": True}
        if path == "/api/attendance-leave":
            app.record_leave(db, actor, data)
            return {"ok": True}
        if path == "/api/task-status":
            status = data.get("status")
            if status not in ("assigned", "started", "paused", "completed"):
                raise app.Problem("Unknown task status.")
            return {"ok": True, "review": app.change_task(db, actor, data.get("id"), status, at) == "review"}
        elif path == "/api/visit-step":
            visits.record_for(db, actor, data, at)
        elif path == "/api/visit-cancel":
            visits.cancel(db, actor, data.get("id"), at)
        elif path == "/api/update-sort":
            return {"reply": updates.decide(db, actor, data.get("id"), data.get("sort"), at)}
        elif path == "/api/update-handled":
            updates.handled(db, actor, data.get("id"))
        elif path == "/api/task-edit":
            app.edit_task(db, actor, data, at)
        elif path == "/api/task-check":
            app.check_item(db, actor, data.get("id"), data.get("item"), data.get("done"), at)
        elif path == "/api/task-reassign":
            app.reassign_task(db, actor, data.get("id"), data.get("staff"), at, data.get("from"))
        elif path == "/api/task-review":
            app.decide_review(db, actor, data.get("id"), data.get("decision"), at, data.get("note"), app.required_id(data.get("submission")))
        elif path == "/api/projects":
            return {"id": app.save_project(db, actor, data, at)}
        elif path == "/api/project-archive":
            app.archive_project(db, actor, data, at)
        elif path == "/api/templates":
            return {"id": app.save_template(db, actor, data, at)}
        elif path == "/api/template-delete":
            app.delete_template(db, actor, data.get("id"))
        elif path == "/api/notices":
            return app.save_notices(db, actor, data)
        elif path == "/api/reminders":
            return {"id": app.make_reminder(db, actor, data, at)}
        elif path == "/api/reminder-done":
            app.finish_reminder(db, actor, data.get("id"))
        elif path == "/api/staff":
            if saas.ENABLED and db.execute("SELECT count(*) FROM staff").fetchone()[0] >= saas.PLANS[app.WORKSPACE.get()["plan"]]:
                raise app.Problem("This workspace has reached its seat limit.", 409)
            return app.add_staff(db, actor, data)
        elif path == "/api/invite" and saas.ENABLED:
            app.manager(actor, owner_only=True)
            staff = app.person(db, data.get("staff"))
            return {"invite": saas.invite(app.WORKSPACE.get(), staff["id"], data.get("email"))}
        elif path == "/api/settings":
            return app.save_settings(db, actor, data)
        else:
            raise app.Problem("Page not found.", 404)
        return {"ok": True}

    def log_message(self, format_string, *args):
        # Avoid putting webhook verification tokens from query strings in logs.
        status = args[1] if len(args) > 1 else ""
        path = self.path.split("?", 1)[0]
        logging.info("%s %s %s", self.command, "/webhook" if path.startswith("/webhook/") else path, status)


def main():
    parser = argparse.ArgumentParser(description="Run the Teamdesk workspace.")
    parser.add_argument("--open", action="store_true", help="Open the workspace in the default browser.")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if saas.ENABLED:
        from production import serve
        return serve()
    if os.getenv("TEAMDESK_MODE", "demo") not in {"demo", "live"}:
        raise SystemExit("TEAMDESK_MODE must be demo or live.")
    if app.WHATSAPP_PROVIDER not in {"meta", "openwa"}:
        raise SystemExit("TEAMDESK_WHATSAPP_PROVIDER must be meta or openwa.")
    if app.DEMO and HOST not in {"127.0.0.1", "localhost"}:
        raise SystemExit("Demo mode is restricted to localhost.")
    if not app.DEMO and len(PASSWORD) < 14:
        raise SystemExit("Set TEAMDESK_ADMIN_PASSWORD to at least 14 characters.")
    app.init()
    with ThreadingHTTPServer((HOST, PORT), Handler) as server:
        stop, worker = whatsapp.start_worker()
        address = f"http://{HOST}:{PORT}/"
        print(f"Teamdesk is running at {address} ({'demo' if app.DEMO else 'live workspace'}).", flush=True)
        if options.open:
            threading.Thread(target=webbrowser.open, args=(address,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            worker.join(timeout=14)


if __name__ == "__main__":
    main()

