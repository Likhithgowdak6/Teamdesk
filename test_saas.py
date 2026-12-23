"""Regression checks for company isolation and authentication through WSGI."""
import io
import hashlib
import hmac
import json
import os
import sqlite3
import time
import tempfile
import unittest
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.fernet import Fernet

import answers
import drafting
import google_signin
import openwa_gateway as openwa
import production
import saas
import server
import teamdesk as app
import whatsapp
import whatsapp_connect as connect


class Workspaces(unittest.TestCase):
    def setUp(self):
        (app.ROOT / "data").mkdir(exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=app.ROOT / "data")
        self.addCleanup(directory.cleanup)
        self.enterContext(patch.multiple(saas, ENABLED=True, DATA=Path(directory.name)))
        self.enterContext(patch.object(app, "DEMO", False))
        self.enterContext(patch.object(server, "SECURE_COOKIE", True))
        self.enterContext(patch.dict(os.environ, {"TEAMDESK_SIGNUP": "1", "TEAMDESK_SECRET_KEY": Fernet.generate_key().decode(),
                                                  "TEAMDESK_PUBLIC_ORIGIN": "https://test.teamdesk.example"}))
        saas.init()

    def http(self, path, data=None, cookie="", expected=200, extra=None, raw=None):
        body = raw if raw is not None else json.dumps(data).encode() if data is not None else b""
        route, _, query = path.partition("?")
        environ = {"PATH_INFO": route, "QUERY_STRING": query, "REQUEST_METHOD": "POST" if data is not None or raw is not None else "GET",
                   "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": "application/json", "HTTP_COOKIE": cookie,
                   "REMOTE_ADDR": "192.0.2.1", "wsgi.input": io.BytesIO(body)} | (extra or {})
        line = []
        response = production.application(environ, lambda status, headers: line.extend((status, dict(headers))))
        assert line[0].startswith(f"{expected} "), (path, line, response)
        content = b"".join(response)
        value = json.loads(content) if content and line[1]["Content-Type"].startswith("application/json") else content
        return value, line[1]

    def create(self, slug):
        data = {"slug": slug, "company": slug, "name": "Owner", "phone": "919111222333",
                "email": "owner@example.com", "password": "long-example-password"}
        _, headers = self.http("/api/signup", data)
        self.assertIn("Secure", headers["Set-Cookie"])
        return headers["Set-Cookie"].partition(";")[0]

    def join(self, owner, staff, email):
        """Sign a team member in through an invitation."""
        invite, _ = self.http("/api/invite", {"staff": staff, "email": email}, owner)
        _, headers = self.http("/api/accept", {"invite": invite["invite"], "password": "long-employee-password"})
        return headers["Set-Cookie"].partition(";")[0]


class SaaSTest(Workspaces):
    def test_company_boundaries_and_role_restriction(self):
        alpha, beta = self.create("alpha"), self.create("beta")
        self.http("/api/workspace", expected=401, extra={"HTTP_X_DEMO_ACTOR": "1"})
        data, _ = self.http("/api/staff", {"name":"Alma", "phone":"919111222334"}, alpha)
        staff = data["id"]
        task, _ = self.http("/api/tasks", {"title": "Alpha private task", "staff": staff}, alpha)
        self.http(f"/api/task-history?id={task['id']}", cookie=beta, expected=404)
        value, _ = self.http("/api/workspace", cookie=beta)
        self.assertEqual(value["settings"]["organization"], "beta")
        self.assertEqual(value["tasks"], [])
        invite, _ = self.http("/api/invite", {"staff": staff, "email":"alma@example.com"}, alpha)
        login = {"invite": invite["invite"], "password":"long-employee-password"}
        _, headers = self.http("/api/accept", login)
        employee = headers["Set-Cookie"].partition(";")[0]
        self.http("/api/accept", login, expected=404)
        workspace, _ = self.http("/api/workspace", cookie=employee)
        self.assertEqual(workspace["actor"]["role"], "employee")
        self.assertEqual(len(workspace["tasks"]), 1)
        self.assertNotIn("ledger", workspace)
        self.http("/api/settings", {}, employee, expected=403)
        self.http("/api/logout", {}, employee)
        self.http("/api/workspace", cookie=employee, expected=401)

    def test_plan_limits_and_csrf(self):
        cookie = self.create("limited")
        self.http("/api/staff", {"name":"Test", "phone":"919111222335"}, cookie, expected=403,
                  extra={"HTTP_ORIGIN":"https://other.example"})
        for index in range(4):
            self.http("/api/staff", {"name":f"Staff {index}", "phone":f"91911122234{index}"}, cookie)
        self.http("/api/staff", {"name":"Extra", "phone":"919111222350"}, cookie, expected=409)
        with saas.registry(True) as db:
            db.execute("UPDATE companies SET expires=0 WHERE slug='limited'")
        self.http("/api/staff", {"name":"Extra", "phone":"919111222350"}, cookie, expected=402)
        self.http("/api/tasks.csv", cookie=cookie)

    def test_provider_secret_encryption_and_webhook_scope(self):
        alpha, beta = self.create("alpha"), self.create("beta")
        session = "openwa-demo-session"
        key = "session-scoped-key"
        registration = {}

        def gateway(path, payload=None):
            if path.startswith("sessions?"):
                return []
            if path == "sessions":
                return {"id":session}
            if path == "auth/api-keys":
                self.assertEqual(payload["allowedSessions"], [session])
                self.assertEqual(payload["role"], "operator")
                return {"apiKey":key}
            if path == f"sessions/{session}/webhooks":
                if payload is None:
                    return []
                registration.update(payload)
                return {}
            if path == f"sessions/{session}":
                return {"status":"created"}
            self.assertEqual(path, f"sessions/{session}/start")
            return {}

        with patch.object(connect, "gateway", side_effect=gateway):
            result, _ = self.http("/api/whatsapp/connect/openwa", {}, alpha)
            self.assertEqual(result, {"status":"starting"})
        callback = urlsplit(registration["url"]).path
        secret = registration["secret"]
        self.assertIn("message.received", registration["events"])
        self.http(callback, {}, expected=401)
        self.http("/webhook/openwa", {}, expected=404)
        self.http("/api/provider", {}, alpha, expected=404)

        def webhook(event, expected=200):
            raw = json.dumps(event).encode()
            signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            self.http(callback, raw=raw, expected=expected, extra={"HTTP_X_OPENWA_SIGNATURE":signature})

        webhook({"event":"session.qr", "sessionId":"other-session"}, 401)
        webhook({"event":"session.qr", "sessionId":session})
        result, _ = self.http("/api/whatsapp/connect/status", cookie=alpha)
        self.assertEqual(result["status"], "qr_ready")
        with patch("openwa_gateway.call", return_value={"qrCode":"data:image/png;base64,cG5n"}):
            value, headers = self.http("/api/whatsapp/connect/qr", cookie=alpha)
            self.assertEqual((value, headers["Content-Type"]), (b"png", "image/png"))
            self.http("/api/whatsapp/connect/qr", cookie=beta, expected=404)
        webhook({"event":"session.status", "sessionId":session, "data":{"status":"ready"}})
        with saas.registry() as db:
            company = dict(db.execute("SELECT * FROM companies WHERE slug='alpha'").fetchone())
            self.assertNotIn(key.encode(), company["credentials"])
            self.assertNotIn(secret.encode(), company["credentials"])
        result, _ = self.http("/api/workspace", cookie=alpha)
        self.assertNotIn(key, json.dumps(result))
        self.assertNotIn(secret, json.dumps(result))
        event = {"event":"message.received", "sessionId":session, "data":{
            "id":"sample", "from":"919111222333@c.us", "fromMe":False, "type":"text", "body":"My tasks"}}
        for _ in range(2):
            webhook(event)
        with saas.workspace(company):
            whatsapp.process_incoming()
            with app.transaction() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM inbound WHERE done=1").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], 1)
        beta_state, _ = self.http("/api/workspace", cookie=beta)
        self.assertEqual(beta_state["chats"], [])

    def test_team_inbox(self):
        cookie = self.create("alpha")
        self.create("beta")
        for name, number, role in (("Asha", "9222233333", "manager"), ("Ravi", "9333344444", "employee")):
            self.http("/api/staff", {"name": name, "phone": number, "role": role}, cookie)
        self.http("/api/messages", {"staff": 3, "message": "Hello"}, cookie, 409)
        self.http("/api/conversations", expected=401)
        with saas.registry(True) as db:
            company = dict(db.execute("SELECT * FROM companies WHERE slug='alpha'").fetchone())
        credentials = {"session": "s", "key": "k", "webhook_secret": "w"}
        company |= {"provider": "openwa", "credentials": credentials}

        def receive(number, body, key, kind="text", **extra):
            with patch.object(openwa, "sender_phone", return_value=number):
                openwa.ingest({"event": "message.received", "sessionId": "s", "data": {
                    "id": key, "from": f"{number}@c.us", "fromMe": False, "type": kind, "body": body} | extra})
            whatsapp.process_incoming()

        with saas.workspace(company):
            receive("919333344444", "In", "one")
            receive("919999999999", "Not on the team", "two")
            receive("919333344444", "At the client site", "three", "image")
            with app.transaction() as db:
                owner, asha, ravi = (app.person(db, number) for number in (1, 2, 3))
                rows = app.conversations(db, owner)
                self.assertEqual([(row["name"], row["unread"]) for row in rows], [("Ravi", 2), ("Asha", 0)])
                self.assertEqual([row["name"] for row in app.conversations(db, asha)], ["Ravi"])
                messages = app.conversation(db, owner, 3)
                self.assertEqual([(m["side"], m["status"]) for m in messages], [("user", None), ("bot", "pending"), ("user", None)])
                self.assertEqual(messages[-1]["body"], "Photo: At the client site")
                self.assertEqual(app.conversations(db, owner)[0]["unread"], 0)
                self.assertEqual(app.conversations(db, asha)[0]["unread"], 2)
                for actor, staff in ((ravi, 3), (asha, 1), (asha, 2), (owner, 1)):
                    with self.assertRaises(app.Problem):
                        app.conversation(db, actor, staff)
                    with self.assertRaises(app.Problem):
                        app.send_message(db, actor, staff, "Hello", app.now())
                app.send_message(db, owner, 3, "Please call me", app.now())
                sent = app.conversation(db, owner, 3)[-1]
                self.assertEqual((sent["body"], sent["sender"], sent["status"]), ("Please call me", "Owner", "pending"))
            with patch.object(openwa, "send", return_value="message-id") as send:
                whatsapp.deliver()
                self.assertEqual(send.call_args.args[0]["body"], "Please call me")
            receive("919333344444", "Ok, calling now", "four")
            receive("919333344444", "help", "five")
            with app.transaction() as db:
                messages = app.conversation(db, owner, 3)
                self.assertEqual([m["status"] for m in messages if m["sender"]], ["accepted"])
                self.assertEqual([m["body"] for m in messages[-3:]], ["Ok, calling now", "help", "What would you like to do?"])
                self.assertIn("My tasks", messages[-1]["answers"])
        self.assertEqual(self.http("/api/workspace", cookie=cookie)[0]["unread"], 0)

    def test_google_sign_in_returns_to_the_android_app(self):
        self.enterContext(patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "client", "GOOGLE_CLIENT_SECRET": "secret"}))
        verifier = "v" * 43

        def browser(challenge):
            _, headers = self.http(f"/connect/google?app={challenge}", expected=303)
            cookie = headers["Set-Cookie"].partition(";")[0]
            state = parse_qs(urlsplit(headers["Location"]).query)["state"][0]
            with patch.object(google_signin, "identity", return_value={"subject": "one", "email": "asha@example.com"}):
                page, headers = self.http(f"/connect/google/callback?state={state}&code=x", cookie=cookie, expected=200)
            self.assertNotIn("__Host-teamdesk=", headers["Set-Cookie"])
            return page.decode().partition("login?code=")[2].partition('"')[0]

        self.http("/connect/google?app=short", expected=400)
        challenge = google_signin.s256(verifier)
        code = browser(challenge)
        self.http("/api/google-app", {"code": code, "verifier": "w" * 43}, expected=401)
        self.http("/api/google-app", {"code": code, "verifier": verifier}, expected=401)
        self.http("/api/google-app", {"code": code}, expected=401)
        result, headers = self.http("/api/google-app", {"code": browser(challenge), "verifier": verifier})
        self.assertEqual(result, {"next": "/#google-create"})
        workspace = {"slug": "alpha", "company": "alpha", "name": "Asha", "phone": "9111222333"}
        self.http("/api/google-create", workspace, headers["Set-Cookie"].partition(";")[0])
        code = browser(challenge)
        result, headers = self.http("/api/google-app", {"code": code, "verifier": verifier})
        self.assertEqual(result, {"next": "/"})
        state, _ = self.http("/api/workspace", cookie=headers["Set-Cookie"].partition(";")[0])
        self.assertEqual(state["actor"]["name"], "Asha")
        self.http("/api/google-app", {"code": code, "verifier": verifier}, expected=401)

    def test_chat_columns_are_added_to_existing_workspaces(self):
        cookie = self.create("alpha")
        with saas.registry() as db:
            path = saas.workspace_path(db.execute("SELECT id FROM companies").fetchone()["id"])
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""DROP TABLE chats; DROP TABLE chat_reads; CREATE TABLE chats (
                id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), side TEXT NOT NULL,
                body TEXT NOT NULL, at TEXT NOT NULL, channel TEXT NOT NULL);
                INSERT INTO staff(name,phone,role,job) VALUES ('Ravi','919333344444','employee','Developer');
                INSERT INTO chats(staff,side,body,at,channel) VALUES (2,'user','In','2026-12-22T14:46:01+05:30','whatsapp');""")
        saas.init()
        rows, _ = self.http("/api/conversations", cookie=cookie)
        self.assertEqual((rows[0]["body"], rows[0]["unread"]), ("In", 1))
        messages, _ = self.http("/api/conversation", {"staff": 2}, cookie)
        self.assertEqual(messages[0]["body"], "In")

    def test_meta_automatic_subscription_and_signed_callback(self):
        alpha, beta = self.create("alpha"), self.create("beta")
        secret, token, waba, phone = "app-signing-secret", "server-access-token", "222200", "111100"
        self.enterContext(patch.dict(os.environ, {"META_APP_ID":"1234", "META_LOGIN_CONFIG_ID":"5678",
                                                  "META_APP_SECRET":secret, "META_REGISTER_NEW_NUMBERS":"0",
                                                  "META_WEBHOOK_VERIFY_TOKEN":"private-test-verify-token"}))
        result, _ = self.http("/api/whatsapp/connect/meta", {}, alpha)
        state = parse_qs(urlsplit(result["url"]).query)["state"][0]
        callback = "/connect/meta/callback?" + urlencode({"state":state, "code":"example-code"})
        self.http(callback, cookie=beta, expected=403)
        answers = {
            "oauth/access_token":{"access_token":token},
            "debug_token":{"data":{"is_valid":True, "app_id":"1234",
                                   "scopes":["whatsapp_business_management", "whatsapp_business_messaging"],
                                   "granular_scopes":[{"scope":"whatsapp_business_management", "target_ids":[waba]}]}},
            waba + "/phone_numbers":{"data":[{"id":phone, "display_phone_number":"+91 11111 00000"}]},
            waba + "/subscribed_apps":{"success":True},
        }
        with patch.object(connect, "graph", side_effect=lambda path, *args, **kwargs: answers[path]) as graph:
            _, headers = self.http(callback, cookie=alpha, expected=303)
            self.assertEqual(headers["Location"], "/#settings")
            result, _ = self.http("/api/whatsapp/connect/status", cookie=alpha)
            self.assertEqual(result["numbers"], [{"id":phone, "label":"+91 11111 00000"}])
            self.assertNotIn(token, json.dumps(result))
            self.http("/api/whatsapp/connect/number", {"id":"12345"}, alpha, expected=400)
            self.http("/api/whatsapp/connect/number", {"id":phone}, alpha)
            graph.assert_called_with(waba + "/subscribed_apps", token, body={})

        endpoint = "/webhook/whatsapp"
        verify = urlencode({"hub.mode":"subscribe", "hub.verify_token":connect.meta_verify_token(), "hub.challenge":"hello"})
        self.assertEqual(self.http(endpoint + "?" + verify)[0], b"hello")
        self.http(endpoint, {}, expected=403)
        change = {"field":"messages", "value":{"metadata":{"phone_number_id":phone}, "messages":[
            {"id":"example-message", "from":"919111222333", "type":"text", "text":{"body":"My tasks"}}]}}
        for account in ("unrelated", waba, waba):
            change["value"]["messages"][0]["id"] = "example-" + account
            raw = json.dumps({"entry":[{"id":account, "changes":[change]}]}).encode()
            signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            self.http(endpoint, raw=raw, extra={"HTTP_X_HUB_SIGNATURE_256":signature})
        with saas.registry() as db:
            companies = {row["slug"]:dict(row) for row in db.execute("SELECT * FROM companies")}
        for slug, expected in (("alpha", ["example-" + waba]), ("beta", [])):
            with saas.workspace(companies[slug]), app.transaction() as db:
                self.assertEqual([row[0] for row in db.execute("SELECT id FROM inbound")], expected)

    def test_indian_phone_defaults(self):
        for typed in ("9876543210", "98765 43210", "09876543210", "+91 98765-43210", "919876543210", "0091 9876543210"):
            self.assertEqual(app.phone(typed), "919876543210", typed)
        for typed in ("12345", "5876543210", "+1 415 555 0100", "98765432101"):
            with self.assertRaises(app.Problem, msg=typed):
                app.phone(typed)

    def test_backup_integrity(self):
        cookie = self.create("backup")
        backup = saas.DATA / "backup-output"
        production.backup(backup)
        self.assertEqual(production.check_backup(backup), 1)
        with closing(sqlite3.connect(backup / "registry.sqlite3")) as db:
            company_id = db.execute("SELECT id FROM companies").fetchone()[0]
        with closing(sqlite3.connect(backup / "companies" / company_id / "workspace.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT name FROM staff").fetchone()[0], "Owner")
        restored = saas.DATA / "restored"
        self.assertEqual(production.restore(backup, restored), 1)
        with patch.object(saas, "DATA", restored):
            self.http("/api/workspace", cookie=cookie, expected=401)
            _, headers = self.http("/api/login", {"slug":"backup", "email":"owner@example.com",
                                                  "password":"long-example-password"})
            revived = headers["Set-Cookie"].split(";", 1)[0]
            result, _ = self.http("/api/workspace", cookie=revived)
            self.assertEqual(result["settings"]["organization"], "backup")

    def test_worker_readiness(self):
        self.http("/healthz", expected=503)
        with saas.registry(True) as db:
            db.execute("INSERT INTO operations VALUES ('worker',?)", (int(time.time()),))
        self.http("/healthz")

    def test_checkout_subscription_and_cancellation(self):
        cookie = self.create("paying")
        with saas.registry() as db:
            company = db.execute("SELECT id FROM companies WHERE slug='paying'").fetchone()[0]
        self.enterContext(patch.dict(os.environ, {"STRIPE_SECRET_KEY":"sk_test_example", "STRIPE_WEBHOOK_SECRET":"whsec_example",
                                                  "STRIPE_PRICE_STARTER":"price_starter"}))
        checkout = {"id":"cs_test_first", "url":"https://checkout.stripe.com/example", "status":"open"}
        subscription = {"id":"sub_example", "status":"active", "customer":"cus_example",
                        "metadata":{"teamdesk_company": company}, "latest_invoice":{"status":"paid"},
                        "items":{"data":[{"price":{"id":"price_starter"}, "quantity":1,"current_period_end":int(time.time())+86400}]}}

        def webhook(event_type, obj, valid=True):
            raw = json.dumps({"type":event_type, "livemode":False, "data":{"object":obj}}).encode()
            ts = str(int(time.time()))
            signature = hmac.new(b"whsec_example", ts.encode()+b"."+raw, hashlib.sha256).hexdigest() if valid else "invalid"
            return self.http("/webhook/stripe", raw=raw, expected=200 if valid else 401,
                             extra={"HTTP_STRIPE_SIGNATURE":f"t={ts},v1={signature}"})

        with patch("billing.request", return_value=checkout) as provider:
            result, _ = self.http("/api/billing/checkout", {"plan":"starter"}, cookie)
            self.assertEqual(result["url"], checkout["url"])
            self.http("/api/billing/checkout", {"plan":"starter"}, cookie)
            self.assertEqual(provider.call_args.args, ("checkout/sessions/cs_test_first",))
        receipt = {"client_reference_id":company, "id":"cs_test_first", "subscription":"sub_example"}
        webhook("checkout.session.completed", receipt, valid=False)
        with patch("billing.request", return_value=subscription):
            for _ in range(2):
                webhook("checkout.session.completed", receipt)
        data, _ = self.http("/api/workspace", cookie=cookie)
        self.assertEqual(data["plan"]["name"], "starter")
        self.assertTrue(data["plan"]["active"])
        self.http("/api/billing/checkout", {"plan":"starter"}, cookie, expected=409)
        with patch("billing.request", return_value={"url":"https://billing.stripe.com/example"}):
            self.http("/api/billing/portal", {}, cookie)
        with patch("billing.request", return_value=subscription | {"status":"canceled"}):
            webhook("customer.subscription.deleted", subscription)
        self.http("/api/tasks", {"title":"Blocked", "staff":1}, cookie, expected=402)


OWNER, ASHA, RAVI, MEERA = 1, 2, 3, 4


class TeamWorkspace(Workspaces):
    """An owner, a manager and two employees on Tuesday 22 December 2026, 2:30 pm in India."""

    def setUp(self):
        super().setUp()
        self.clock(22, 14, 30)
        self.enterContext(patch.object(app, "now", lambda: self.at))
        self.enterContext(patch.object(whatsapp, "now", lambda: self.at))
        self.owner = self.team("alpha")
        with saas.registry() as db:
            self.company = dict(db.execute("SELECT * FROM companies WHERE slug='alpha'").fetchone())

    def clock(self, day, hour, minute=0):
        self.at = datetime(2026, 12, day, hour, minute, tzinfo=app.ZONE)

    def team(self, slug):
        """A workspace whose WhatsApp messages queue but never leave the test."""
        cookie = self.create(slug)
        with saas.registry(True) as db:
            db.execute("UPDATE companies SET provider='openwa',credentials=? WHERE slug=?", (
                saas.cipher().encrypt(json.dumps({"session": "s", "key": "k", "webhook_secret": "w"}).encode()), slug))
        for name, number, role in (("Asha Rao", "9222233333", "manager"), ("Ravi Kumar", "9333344444", "employee"),
                                   ("Meera Patel", "9444455555", "employee")):
            self.http("/api/staff", {"name": name, "phone": number, "role": role}, cookie)
        return cookie

    @contextmanager
    def db(self, company=None):
        with saas.workspace(company or self.company), app.transaction() as db:
            yield db

    def say(self, staff, text, sent=None, **options):
        with self.db() as db:
            return app.handle_chat(db, app.person(db, staff), text, self.at, "whatsapp", sent=sent, **options)

    def task(self, **fields):
        value, _ = self.http("/api/tasks", {"title": "Design the poster", "staff": RAVI} | fields, self.owner)
        return value["id"]

    def details(self, task, cookie=None):
        return self.http(f"/api/task?id={task}", cookie=cookie or self.owner)[0]

    def tick(self):
        with self.db() as db:
            app.tick(db, self.at)

    def sent(self, staff, *kinds):
        """What is waiting to go to someone on WhatsApp, oldest first."""
        with self.db() as db:
            return [row["body"] for row in db.execute("SELECT * FROM outbox WHERE staff=? AND status='pending' ORDER BY id", (staff,))
                    if row["kind"] in kinds]

    def notices(self, *agreed, **settings):
        values = {"morning_agenda": False, "agenda_time": "09:00", "remind_before": 0, "escalate_after": 0, "escalate_to": None}
        return self.http("/api/notices", values | settings | {"recipients": list(agreed)}, self.owner)[0]

    def receive(self, staff, body, kind="text"):
        with self.db() as db:
            db.execute("INSERT INTO inbound(id,staff,kind,body,at,provider,connection_id) VALUES (?,?,?,?,?,'openwa',?)",
                       (os.urandom(8).hex(), staff, kind, body, app.stamp(self.at), app.connection_id()))
        with saas.workspace(self.company):
            whatsapp.process_incoming()
        return self.sent(staff, "reply")[-1]

    def offered(self, staff, kind=None):
        """The newest message someone can answer by tapping."""
        with self.db() as db:
            row = dict(db.execute("SELECT * FROM outbox WHERE staff=? AND choices IS NOT NULL AND (? IS NULL OR kind=?) ORDER BY id DESC LIMIT 1",
                                  (staff, kind, kind)).fetchone())
        return row | {"labels": answers.labels(row["choices"])}

    def press(self, message, label, **changes):
        """What the gateway reports when someone taps a button on a message that has reached them."""
        with self.db() as db:
            db.execute("UPDATE outbox SET status='accepted' WHERE id=?", (message["id"],))
        self.presses = getattr(self, "presses", 0) + 1
        return {"event": "message.received", "sessionId": "s", "data": {
            "id": f"3EB0{self.presses:012X}", "from": "111222333@lid", "chatId": "111222333@lid", "fromMe": False, "type": "text", "body": label,
            "button": {"id": f"teamdesk:{message['id']}:{message['labels'].index(label)}", "text": label},
            "timestamp": int(self.at.timestamp())} | changes}

    def tap(self, staff, label, message=None, voter=None, event=None):
        """Tap an answer and return the reply, or None if nothing happened."""
        message = message or self.offered(staff)
        self.assertIn(label, message["labels"])
        with self.db() as db:
            phone = db.execute("SELECT phone FROM staff WHERE id=?", (voter or staff,)).fetchone()["phone"]
            before = db.execute("SELECT max(id) FROM outbox").fetchone()[0]
        event = event or self.press(message, label)
        with saas.workspace(self.company), patch.object(openwa, "now", lambda: self.at), patch.object(openwa, "sender_phone", return_value=phone):
            openwa.ingest(event)
            whatsapp.process_incoming()
        with self.db() as db:
            reply = db.execute("SELECT body FROM outbox WHERE id>? AND staff=? AND kind='reply' ORDER BY id DESC", (before, staff)).fetchone()
        return reply["body"] if reply else None


class TaskTest(TeamWorkspace):
    """Projects, checklists, reviews, notices and drafts."""

    def test_older_workspace_is_upgraded_in_place(self):
        path = saas.workspace_path(self.company["id"])
        for suffix in ("", "-wal", "-shm"):
            Path(f"{path}{suffix}").unlink(missing_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript((Path(__file__).parent / "fixtures" / "workspace-before-projects.sql").read_text(encoding="utf-8"))
            tables = ("tasks", "task_history", "task_schedules", "staff", "chats", "outbox", "drafts", "attendance", "settings")
            before = {table: db.execute(f"SELECT * FROM {table}").fetchall() for table in tables}
        for _ in range(3):  # The app and the worker each run this whenever they start.
            saas.init()
        with closing(sqlite3.connect(path)) as db:
            for table, rows in before.items():
                self.assertEqual([row[:len(rows[0])] for row in db.execute(f"SELECT * FROM {table}")], rows, table)
            # The previous release writes these without naming columns, so their shape has to stay the same.
            db.execute("INSERT OR REPLACE INTO drafts VALUES (1,'{}')")
            db.execute("INSERT OR REPLACE INTO settings VALUES ('organization','\"Sample\"')")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.clock(14, 16, 30)
        content, _ = self.http("/api/tasks.csv", cookie=self.owner)
        rows = [line.split(",") for line in content.decode("utf-8-sig").splitlines()]
        self.assertEqual([row[:6] for row in rows], [
            ["Task ID", "Task", "Assignee", "Due (IST)", "Priority", "Status"],
            ["4", "Call the paper supplier", "Ravi", "2026-12-14T16:00:00+05:30", "low", "started"],
            ["3", "'=Order printer ink", "Asha", "", "normal", "assigned"],
            ["2", "Post the daily offer", "Ravi", "2026-12-15T11:00:00+05:30", "normal", "assigned"],
            ["1", "Design the lobby poster", "Ravi", "2026-12-15T17:00:00+05:30", "high", "completed"]])
        self.assertEqual([self.details(number)["worked_minutes"] for number in (1, 2, 3, 4)], [135, 0, 0, 90])
        self.assertEqual((self.details(1)["project"], self.details(1)["review"], self.details(1)["checklist"]), (None, None, []))
        self.tick()
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], len(before["outbox"]))
        self.clock(16, 9, 30)
        self.tick()
        self.tick()
        repeated = self.details(5)
        self.assertEqual((repeated["title"], repeated["due"], repeated["staff"]), ("Post the daily offer", "2026-12-16T11:00:00+05:30", 3))
        self.http("/api/task?id=6", cookie=self.owner, expected=404)
        self.assertEqual(self.http("/api/tasks", {"title": "Next", "staff": 3}, self.owner)[0]["id"], 6)

    def test_workspaces_with_the_same_ids_stay_apart(self):
        beta = self.team("beta")
        for cookie, name in ((self.owner, "alpha"), (beta, "beta")):
            self.assertEqual(self.http("/api/projects", {"name": f"{name} project"}, cookie)[0]["id"], 1)
            self.assertEqual(self.http("/api/templates", {"name": f"{name} template", "title": "T"}, cookie)[0]["id"], 1)
            self.assertEqual(self.http("/api/tasks", {"title": f"{name} task", "staff": RAVI, "project": 1, "reviewer": OWNER,
                                                      "checklist": [f"{name} item"], "request": "same-token"}, cookie)[0]["id"], 1)
        ravi = self.join(self.owner, RAVI, "ravi@example.com")
        self.http("/api/task-check", {"id": 1, "item": 1, "done": True}, ravi)
        self.http("/api/task-status", {"id": 1, "status": "completed"}, ravi)
        self.http("/api/task-review", {"id": 1, "decision": "approve", "submission": self.details(1)["submission"]}, self.owner)
        self.http("/api/projects", {"id": 1, "name": "renamed"}, self.owner)
        self.http("/api/project-archive", {"id": 1, "archived": True}, self.owner)
        self.http("/api/template-delete", {"id": 1}, self.owner)
        other = self.details(1, beta)
        self.assertEqual((other["title"], other["project_name"], other["status"], other["review"], other["items_done"], other["group"]),
                         ("beta task", "beta project", "assigned", None, 0, None))
        self.assertEqual(self.http("/api/workspace", cookie=beta)[0]["templates"][0]["name"], "beta template")
        self.http("/api/task-review", {"id": 1, "decision": "approve", "submission": 1}, beta, expected=409)
        self.assertEqual(self.http("/api/tasks.csv", cookie=beta)[0].count(b"alpha"), 0)

    def test_projects_filters_and_counts_respect_visibility(self):
        project = self.http("/api/projects", {"name": "Website", "client": "Acme"}, self.owner)[0]["id"]
        self.http("/api/projects", {"name": "website", "client": "ACME"}, self.owner, expected=409)
        late = self.task(title="Late", due="2026-12-22T14:30", project=project)
        soon = self.task(title="Soon", due="2026-12-22T23:59", priority="high")
        self.task(title="Tomorrow", due="2026-12-23T00:00", staff=MEERA, project=project)
        self.task(title="Undated", staff=ASHA)
        asha, ravi = self.join(self.owner, ASHA, "asha@example.com"), self.join(self.owner, RAVI, "ravi@example.com")

        def titles(query, cookie=self.owner):
            content, _ = self.http("/api/tasks.csv?" + query, cookie=cookie)
            return [line.split(",")[1] for line in content.decode("utf-8-sig").splitlines()[1:]]

        self.assertEqual(titles("due=overdue"), ["Late"])
        self.assertEqual(titles("due=today"), ["Soon"])
        self.assertEqual(titles("due=none"), ["Undated"])
        self.assertEqual(titles("due=dates&due_from=2026-12-23&due_to=2026-12-23"), ["Tomorrow"])
        self.assertEqual(titles(f"project={project}"), ["Tomorrow", "Late"])
        self.assertEqual(titles("project=none&status=open&priority=high"), ["Soon"])
        self.assertEqual(titles("assignee=me", asha), ["Undated"])
        self.assertEqual(titles("", asha), titles(""))
        self.assertEqual(titles("", ravi), ["Soon", "Late"])
        self.assertEqual(titles(f"assignee={MEERA}", ravi), [])
        for query in ("status=other", "due=soon", "project=x", "due=dates&due_from=22-12-2026"):
            self.http("/api/tasks.csv?" + query, cookie=self.owner, expected=400)
        state, _ = self.http("/api/workspace", cookie=ravi)
        self.assertEqual({task["id"]: task["group"] for task in state["tasks"]}, {late: "overdue", soon: "today"})
        self.assertEqual((state["projects"], state["templates"]), ([], []))
        for path, data in (("/api/projects", {"name": "Mine"}), ("/api/project-archive", {"id": project, "archived": True}),
                           ("/api/templates", {"name": "Mine", "title": "T"}), ("/api/template-delete", {"id": 1}),
                           ("/api/task-edit", {"id": late, "title": "Mine"}), ("/api/task-reassign", {"id": late, "staff": MEERA}),
                           ("/api/tasks", {"title": "Mine", "staff": RAVI}), ("/api/notices", {})):
            self.http(path, data, ravi, expected=403)
        self.http("/api/notices", {}, asha, expected=403)
        self.http("/api/project-archive", {"id": project, "archived": True}, asha)
        self.assertEqual(self.details(late)["project_name"], "Website")
        self.http("/api/tasks", {"title": "New", "staff": RAVI, "project": project}, self.owner, expected=400)
        self.http("/api/task-edit", {"id": soon, "project": project}, self.owner, expected=400)
        self.http("/api/task-edit", {"id": late, "project": project, "title": "Later"}, self.owner)
        self.assertEqual(len(self.details(late)["history"]), 2)

    def test_checklist_belongs_to_the_assignee(self):
        task = self.task(checklist=["Draft", "Proofread", "Print"])
        ravi, meera = self.join(self.owner, RAVI, "ravi@example.com"), self.join(self.owner, MEERA, "meera@example.com")
        draft, proof, printed = (item["id"] for item in self.details(task)["checklist"])
        self.http("/api/task-check", {"id": task, "item": draft, "done": True}, self.owner, expected=403)
        self.http("/api/task-check", {"id": task, "item": draft, "done": True}, meera, expected=404)
        for _ in range(2):  # A repeated request changes nothing and isn't recorded twice.
            self.http("/api/task-check", {"id": task, "item": draft, "done": True}, ravi)
        value = self.details(task, ravi)
        self.assertEqual((value["status"], value["items_done"], value["items"]), ("assigned", 1, 3))
        self.assertEqual((value["checklist"][0]["changed_by"], value["checklist"][0]["changed_at"]), ("Ravi Kumar", app.stamp(self.at)))
        self.assertEqual([row["note"] for row in value["history"] if row["kind"] == "checklist"], ["Ticked: Draft"])
        rows = [{"id": printed, "title": "Print"}, {"id": draft, "title": "Draft copy"}, {"title": "Deliver"}]
        self.http("/api/task-edit", {"id": task, "known": [draft, proof], "checklist": rows}, self.owner, expected=409)
        self.http("/api/task-edit", {"id": task, "known": [draft, proof, printed], "checklist": rows}, self.owner)
        self.assertEqual([(item["title"], item["done"]) for item in self.details(task)["checklist"]],
                         [("Print", 0), ("Draft copy", 1), ("Deliver", 0)])
        self.http("/api/task-check", {"id": task, "item": proof, "done": True}, ravi, expected=404)
        self.assertIn("○ 1. Print", self.say(RAVI, f"task {task} checklist"))
        self.assertIn("2 of 3 done", self.say(RAVI, f"Task {task} check 1"))
        self.assertIn("1 of 3 done", self.say(RAVI, f"Task {task} uncheck 1"))
        self.assertIn("Only the person assigned", self.say(ASHA, f"task {task} check 1"))
        self.http("/api/task-status", {"id": task, "status": "completed"}, ravi)
        self.assertEqual((self.details(task)["status"], self.details(task)["items_done"]), ("completed", 1))
        self.http("/api/task-check", {"id": task, "item": printed, "done": True}, ravi, expected=409)

    def test_templates_and_recurring_tasks_copy_their_checklist(self):
        project = self.http("/api/projects", {"name": "Website"}, self.owner)[0]["id"]
        template = {"name": "Handoff", "title": "Prepare handoff", "description": "Use the shared folder.", "priority": "high",
                    "checklist": ["Export files", "Write summary"]}
        number = self.http("/api/templates", template, self.owner)[0]["id"]
        saved = self.http("/api/workspace", cookie=self.owner)[0]["templates"][0]
        fields = {key: saved[key] for key in ("title", "description", "priority", "checklist")}
        first = self.task(**fields, project=project, reviewer=OWNER, due="2026-12-22T18:00", repeat="daily")
        second = self.task(**fields)
        self.http("/api/templates", template | {"id": number, "title": "Changed", "checklist": []}, self.owner)
        ravi = self.join(self.owner, RAVI, "ravi@example.com")
        self.http("/api/task-check", {"id": first, "item": self.details(first)["checklist"][0]["id"], "done": True}, ravi)
        self.assertEqual([(self.details(task)["title"], self.details(task)["items_done"], self.details(task)["items"])
                          for task in (first, second)], [("Prepare handoff", 1, 2), ("Prepare handoff", 0, 2)])
        self.clock(23, 9, 30)
        self.tick()
        copy = self.details(3)
        self.assertEqual([copy[key] for key in ("title", "description", "priority", "project", "reviewer", "review", "status", "due")],
                         ["Prepare handoff", "Use the shared folder.", "high", project, OWNER, None, "assigned", "2026-12-23T18:00:00+05:30"])
        self.assertEqual([(item["title"], item["done"]) for item in copy["checklist"]], [("Export files", 0), ("Write summary", 0)])
        self.assertFalse({item["id"] for item in copy["checklist"]} & {item["id"] for item in self.details(first)["checklist"]})
        self.http("/api/project-archive", {"id": project, "archived": True}, self.owner)
        self.clock(24, 9, 30)
        self.tick()
        self.assertEqual((self.details(4)["title"], self.details(4)["project"]), ("Prepare handoff", None))

    def test_a_repeated_request_creates_one_task(self):
        first = self.task(request="token-1")
        self.assertEqual(self.task(request="token-1"), first)
        self.assertNotEqual(self.task(request="token-2"), first)
        self.assertEqual(len(self.sent(RAVI, "task")), 2)

    def test_reassigning_moves_visibility_and_keeps_history(self):
        task = self.task(due="2026-12-22T18:00", checklist=["Draft"])
        ravi, meera = self.join(self.owner, RAVI, "ravi@example.com"), self.join(self.owner, MEERA, "meera@example.com")
        self.http("/api/task-status", {"id": task, "status": "started"}, ravi)
        self.clock(22, 15, 30)
        self.http("/api/task-reassign", {"id": task, "staff": MEERA, "from": ASHA}, self.owner, expected=409)
        self.http("/api/task-reassign", {"id": task, "staff": MEERA, "from": RAVI}, self.owner)
        self.http("/api/task-reassign", {"id": task, "staff": MEERA, "from": RAVI}, self.owner, expected=409)
        self.http(f"/api/task?id={task}", cookie=ravi, expected=404)
        self.http("/api/task-status", {"id": task, "status": "completed"}, ravi, expected=404)
        self.clock(22, 16, 30)
        value = self.details(task, meera)
        self.assertEqual((value["status"], value["worked_minutes"]), ("paused", 60))
        self.assertEqual([(row["status"], row["kind"], row["note"]) for row in value["history"]], [
            ("assigned", None, None), ("started", None, None), ("paused", None, None),
            ("paused", "reassigned", "Ravi Kumar → Meera Patel")])
        self.assertIn("gave you this task", self.sent(MEERA, "task")[0])
        self.assertIn("moved from Ravi Kumar to Meera Patel", self.sent(RAVI, "task_update")[0])
        self.http("/api/task-status", {"id": task, "status": "started"}, meera)
        self.clock(22, 18, 1)
        self.assertEqual(self.details(task)["worked_minutes"], 151)
        self.tick()
        self.assertEqual((len(self.sent(MEERA, "task_due")), self.sent(RAVI, "task_due")), (1, []))
        self.http("/api/task-status", {"id": task, "status": "completed"}, meera)
        self.http("/api/task-reassign", {"id": task, "staff": RAVI}, self.owner, expected=409)

    def test_reassigning_on_whatsapp_asks_first(self):
        self.http("/api/staff", {"name": "Ravi Shah", "phone": "9555566666"}, self.owner)
        task = self.task(staff=MEERA)
        self.assertIn("could be Ravi Kumar", self.say(ASHA, f"Reassign task {task} to Ravi"))
        self.assertIn("I can’t find", self.say(ASHA, f"Reassign task {task} to Farhan"))
        self.assertIn("access", self.say(MEERA, f"Reassign task {task} to Asha"))
        self.assertIn("from Meera Patel to Ravi Shah?", self.say(ASHA, f"Reassign task {task} to Ravi Shah"))
        self.assertEqual(self.details(task)["staff"], MEERA)
        self.assertEqual(self.say(ASHA, "cancel"), "Nothing changed.")
        self.assertIn("no task or ledger draft", self.say(ASHA, "confirm"))
        self.say(ASHA, f"Reassign task {task} to Ravi Shah")
        self.assertIn("reassigned to Ravi Shah", self.say(ASHA, "confirm"))
        self.assertEqual(self.details(task)["assignee"], "Ravi Shah")
        self.say(ASHA, f"move task {task} to Meera")
        self.http("/api/task-reassign", {"id": task, "staff": RAVI}, self.owner)
        self.assertIn("now belongs to Ravi Kumar", self.say(ASHA, "confirm"))
        self.assertEqual(self.details(task)["staff"], RAVI)

    def test_completion_review(self):
        self.http("/api/tasks", {"title": "T", "staff": ASHA, "reviewer": ASHA}, self.owner, expected=400)
        self.http("/api/tasks", {"title": "T", "staff": RAVI, "reviewer": MEERA}, self.owner, expected=400)
        plain, task = self.task(title="Plain"), self.task(title="Poster", reviewer=ASHA)
        asha, ravi = self.join(self.owner, ASHA, "asha@example.com"), self.join(self.owner, RAVI, "ravi@example.com")
        self.assertFalse(self.http("/api/task-status", {"id": plain, "status": "completed"}, ravi)[0]["review"])
        self.assertEqual((self.details(plain)["status"], self.details(plain)["review"]), ("completed", None))
        decide = {"id": task, "decision": "approve", "submission": 1}
        self.http("/api/task-review", decide, asha, expected=409)
        self.http("/api/task-status", {"id": task, "status": "started"}, ravi)
        self.clock(22, 15)
        for _ in range(2):  # Tapping twice sends it once.
            self.assertTrue(self.http("/api/task-status", {"id": task, "status": "completed"}, ravi)[0]["review"])
        self.assertEqual(len(self.sent(ASHA, "task_review")), 1)
        self.clock(22, 16)
        value = self.details(task)
        self.assertEqual((value["status"], value["review"], value["group"], value["worked_minutes"]), ("paused", "pending", "review", 30))
        self.http("/api/task-status", {"id": task, "status": "started"}, ravi, expected=409)
        self.http("/api/task-reassign", {"id": task, "staff": MEERA}, self.owner, expected=409)
        first = value["submission"]
        self.http("/api/task-review", {"id": task, "decision": "approve"}, asha, expected=400)
        for cookie in (self.owner, ravi):
            self.http("/api/task-review", decide | {"submission": first}, cookie, expected=403)
        self.http("/api/task-review", {"id": task, "decision": "changes", "submission": first, "note": " "}, asha, expected=400)
        self.http("/api/task-review", {"id": task, "decision": "changes", "submission": first, "note": "Use the new logo"}, asha)
        self.assertEqual((self.details(task)["status"], self.details(task)["review"]), ("paused", "changes"))
        self.assertIn("Use the new logo", self.sent(RAVI, "task_update")[-1])
        self.http("/api/task-review", decide | {"submission": first}, asha, expected=409)
        self.http("/api/task-status", {"id": task, "status": "completed"}, ravi)
        self.http("/api/task-review", decide | {"submission": first}, asha, expected=409)
        self.http("/api/task-review", decide | {"submission": self.details(task)["submission"]}, asha)
        self.http("/api/task-review", decide | {"submission": first}, asha, expected=409)
        value = self.details(task)
        self.assertEqual((value["status"], value["review"], value["worked_minutes"]), ("completed", "approved", 30))
        self.assertEqual([row["kind"] for row in value["history"]], [None, None, "submitted", "changes", "submitted", "approved"])
        content, _ = self.http("/api/tasks.csv?status=completed", cookie=self.owner)
        self.assertIn("Poster,Ravi Kumar,,normal,completed,,,Asha Rao,approved,0,0", content.decode())

    def test_review_on_whatsapp(self):
        task = self.task(reviewer=ASHA, checklist=["Draft"])
        self.assertEqual(self.say(RAVI, f"task {task} done"), f"Task #{task} sent to Asha Rao for review.")
        self.assertIn("Checklist: 0 of 1 done", self.sent(ASHA, "task_review")[0])
        self.assertIn("Only Asha Rao can review", self.say(OWNER, f"Approve task {task}"))
        self.assertIn("Only Asha Rao can review", self.say(RAVI, f"Approve task {task}"))
        self.assertIn("not found", self.say(MEERA, f"Approve task {task}"))
        self.assertIn("What should change", self.say(ASHA, f"Request changes on task {task}"))
        self.assertEqual(self.say(ASHA, f"Request changes on task {task}: Attach the revised file"), f"Changes requested on task #{task}.")
        self.assertIn("Attach the revised file", self.sent(RAVI, "task_update")[-1])
        written = self.at  # An approval written now but delivered after the next submission was about the older version.
        self.clock(22, 15)
        self.say(RAVI, f"task {task} done")
        self.assertIn("sent for review again", self.say(ASHA, f"Approve task {task}", sent=written))
        with saas.workspace(self.company), patch.object(openwa, "now", lambda: self.at):  # The gateway was offline for a while.
            openwa.ingest({"event": "message.received", "sessionId": "s", "data": {
                "id": "late", "from": "919222233333@c.us", "fromMe": False, "type": "text", "body": f"Approve task {task}",
                "timestamp": int(written.timestamp())}})
            whatsapp.process_incoming()
        self.assertIn("sent for review again", self.sent(ASHA, "reply")[-1])
        self.assertIn("approved and completed", self.say(ASHA, f"Approve task {task}", sent=self.at))
        self.assertIn("already approved", self.say(ASHA, f"Approve task {task}", sent=self.at))
        self.assertIn("doesn’t need a review", self.say(ASHA, f"Approve task {self.task()}"))

    def test_agendas(self):
        self.assertIn("You have no open tasks.", self.say(RAVI, "My agenda"))
        self.task(title="Undated")
        self.assertIn("You have 1 other open task.", self.say(RAVI, "my agenda"))
        self.task(title="Overdue one", due="2026-12-21T18:00")
        self.task(title="Tonight", due="2026-12-22T23:59")
        self.task(title="After midnight", due="2026-12-23T00:00")
        self.task(title="Meera’s", staff=MEERA, due="2026-12-22T17:00", reviewer=ASHA)
        waiting = self.task(title="Waiting", staff=MEERA, due="2026-12-21T10:00", reviewer=ASHA)
        self.say(MEERA, f"task {waiting} done")
        mine = self.say(RAVI, "My agenda")
        self.assertIn("Overdue (1)\n#2 Overdue one", mine)
        self.assertIn("Due today (1)\n#3 Tonight · 11:59 PM", mine)
        self.assertNotRegex(mine, "Meera|After midnight|Undated")
        self.assertIn("For you to review (1)\n#6 Waiting · from Meera Patel", self.say(ASHA, "my agenda"))
        team = self.say(ASHA, "Team agenda")
        for line in ("Overdue (1)", "Due today (2)", "Awaiting review (1)\n#6 Waiting · Meera Patel · with Asha Rao"):
            self.assertIn(line, team)
        self.assertIn("access", self.say(RAVI, "Team agenda"))
        self.clock(23, 0, 0)  # Midnight in India, still the previous evening in UTC.
        self.assertIn("Overdue (3)", self.say(RAVI, "agenda"))
        self.assertIn("Daily team summary · 23 Dec", self.say(OWNER, "Daily summary"))

    def test_optional_notices_are_off_until_people_agree(self):
        self.task(due="2026-12-22T15:00", reviewer=ASHA)
        for day, hour, minute in ((22, 14, 45), (23, 9, 0), (24, 12, 0)):
            self.clock(day, hour, minute)
            self.tick()
        self.assertEqual([self.sent(staff, "agenda", "task_soon", "task_overdue") for staff in (OWNER, ASHA, RAVI, MEERA)], [[]] * 4)
        self.http("/api/notices", {"morning_agenda": True, "agenda_time": "25:00"}, self.owner, expected=400)
        with self.assertRaisesRegex(AssertionError, "400"):
            self.notices(escalate_after=4)
        with self.assertRaisesRegex(AssertionError, "400"):
            self.notices(RAVI, escalate_after=4, escalate_to=RAVI)
        self.notices(morning_agenda=True, remind_before=60)  # On, but nobody has agreed.
        self.clock(26, 9, 0)
        self.tick()
        self.assertEqual(self.sent(RAVI, "agenda"), [])

    def test_morning_agenda_is_sent_once(self):
        self.notices(RAVI, MEERA, ASHA, morning_agenda=True, agenda_time="08:30")
        self.task(due="2026-12-23T17:00")
        self.task(due="2026-12-27T17:00", title="Sunday")
        self.task(staff=MEERA, due="2026-12-23T17:00")
        self.http("/api/attendance-leave", {"staff": MEERA, "day": "2026-12-23", "kind": "leave"}, self.owner)
        for hour, minute, expected in ((8, 29, 0), (8, 30, 1), (8, 30, 1), (9, 10, 1)):
            self.clock(23, hour, minute)
            saas.init()  # The worker restarts.
            self.tick()
            self.assertEqual(len(self.sent(RAVI, "agenda")), expected)
        self.assertEqual((self.sent(MEERA, "agenda"), self.sent(ASHA, "agenda"), self.sent(OWNER, "agenda")), ([], [], []))
        self.clock(24, 13, 0)  # The worker was down all morning.
        self.tick()
        self.clock(27, 8, 30)  # Sunday is a day off.
        self.tick()
        self.assertEqual(len(self.sent(RAVI, "agenda")), 1)

    def test_deadline_reminders_follow_the_task(self):
        self.notices(RAVI, MEERA, remind_before=60)
        task = self.task(due="2026-12-22T17:00")
        self.task(title="Given at the last minute", due="2026-12-22T15:00")
        self.tick()
        self.assertEqual(self.sent(RAVI, "task_soon"), [])
        self.clock(22, 16, 0)
        for _ in range(3):
            saas.init()
            self.tick()
        self.assertEqual(len(self.sent(RAVI, "task_soon")), 1)
        self.assertEqual(len(self.sent(RAVI, "task_due")), 1)  # Only for the task due at 3 pm.
        self.http("/api/task-edit", {"id": task, "due": "2026-12-22T20:00"}, self.owner)
        self.assertEqual(self.sent(RAVI, "task_soon"), [])  # The unsent reminder named the old deadline.
        self.clock(22, 17, 0)
        self.tick()
        self.assertEqual(len(self.sent(RAVI, "task_due")), 1)
        self.http("/api/task-reassign", {"id": task, "staff": MEERA}, self.owner)
        self.clock(22, 19, 0)
        self.tick()
        self.assertEqual((len(self.sent(MEERA, "task_soon")), self.sent(RAVI, "task_soon")), (1, []))
        self.clock(22, 20, 0)
        self.tick()
        self.tick()
        self.assertEqual((len(self.sent(MEERA, "task_due")), len(self.sent(RAVI, "task_due"))), (1, 1))
        for due in ("2026-12-22T21:00", "2026-12-22T20:00"):  # Moved, then put back to a deadline already announced.
            self.http("/api/task-edit", {"id": task, "due": due}, self.owner)
            self.tick()
        self.assertEqual(self.sent(MEERA, "task_due"), [])

    def test_overdue_alerts_reach_the_right_manager_once(self):
        self.notices(OWNER, ASHA, escalate_after=1, escalate_to=OWNER)
        reviewed = self.task(title="Reviewed", due="2026-12-22T15:00", reviewer=ASHA)
        plain = self.task(title="Plain", due="2026-12-22T15:00")
        done = self.task(title="Done", due="2026-12-22T15:00")
        self.say(RAVI, f"task {done} done")
        self.clock(22, 15, 59)
        self.tick()
        self.assertEqual(self.sent(OWNER, "task_overdue"), [])
        self.clock(22, 16, 0)
        for _ in range(3):
            saas.init()
            self.tick()
        self.assertEqual([len(self.sent(staff, "task_overdue")) for staff in (OWNER, ASHA, RAVI)], [1, 1, 0])
        self.assertIn(f"#{plain} Plain", self.sent(OWNER, "task_overdue")[0])
        self.assertNotIn("Done", self.sent(OWNER, "task_overdue")[0])
        self.assertIn(f"#{reviewed} Reviewed", self.sent(ASHA, "task_overdue")[0])
        self.http("/api/task-edit", {"id": reviewed, "reviewer": OWNER}, self.owner)
        self.tick()
        self.assertEqual([len(self.sent(staff, "task_overdue")) for staff in (OWNER, ASHA)], [2, 1])
        self.http("/api/task-edit", {"id": plain, "due": "2026-12-22T20:00"}, self.owner)
        self.clock(22, 22, 0)  # After hours, so it waits for the next working morning.
        self.tick()
        self.assertEqual(len(self.sent(OWNER, "task_overdue")), 2)
        self.clock(23, 9, 30)
        self.tick()
        self.assertEqual(len(self.sent(OWNER, "task_overdue")), 3)

    def test_stopping_updates(self):
        self.notices(RAVI, morning_agenda=True)
        self.task()
        self.assertIn("updates are off", self.say(RAVI, "Stop updates"))
        self.assertEqual(self.sent(RAVI, "task"), [])
        self.task(title="Another")
        self.assertEqual(self.sent(RAVI, "task"), [])
        self.assertIn("Another", self.say(RAVI, "My tasks"))
        self.http("/api/notices", {"morning_agenda": True, "agenda_time": "09:00", "remind_before": 0, "escalate_after": 0,
                                   "escalate_to": None, "recipients": [RAVI]}, self.owner, expected=409)
        self.assertIn("updates are on", self.say(RAVI, "start updates"))
        self.task(title="Third")
        self.assertEqual(len(self.sent(RAVI, "task")), 1)

    def test_drafts_in_english_hindi_and_kannada(self):
        self.http("/api/staff", {"name": "Ravi Shah", "phone": "9555566666"}, self.owner)
        five = "2026-12-23T17:00:00+05:30"
        for message, title in (
            ("Assign Meera to send the report by tomorrow at 5 pm", "send the report"),
            ("hey can you please ask Meera to send the report tomorrow 5 pm", "send the report"),
            ("I need Meera to send the report by 5 pm tomorrow", "send the report"),
            ("Meera should send the report by tomorrow at 5 pm.", "send the report"),
            ("मीरा को कल शाम 5 बजे तक रिपोर्ट भेजने के लिए कहो", "रिपोर्ट भेजने"),
            ("Meera ko kal shaam 5 baje tak report bhejne ko bolo", "report bhejne"),
            ("ಮೀರಾಗೆ ನಾಳೆ ಸಂಜೆ 5 ಗಂಟೆಗೆ ವರದಿ ಕಳುಹಿಸಲು ಹೇಳಿ", "ವರದಿ ಕಳುಹಿಸಲು"),
            ("Meera ge naale sanje 5 gantege report kaluhisalu heli", "report kaluhisalu"),
        ):
            with self.subTest(message):
                reply = self.say(ASHA, message)
                self.assertIn("Task draft for Meera Patel", reply)
                with self.db() as db:
                    draft = json.loads(db.execute("SELECT data FROM drafts WHERE staff=?", (ASHA,)).fetchone()[0])
                    self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
                self.assertEqual((draft["title"], draft["staff"], draft["due"], draft["ask"]), (title, MEERA, five, []))
        self.assertIn("command", self.say(RAVI, "Ask Meera to send the report").lower() + " command")
        with self.db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM drafts WHERE staff=?", (RAVI,)).fetchone())
        self.assertIn("assigned", self.say(ASHA, "ಹೌದು"))
        self.assertEqual((self.details(1)["title"], self.details(1)["due"]), ("report kaluhisalu", five))

    def test_unclear_drafts_ask_instead_of_guessing(self):
        self.http("/api/staff", {"name": "Ravi Shah", "phone": "9555566666"}, self.owner)
        for client in ("Acme", "Birla"):
            self.http("/api/projects", {"name": "Website", "client": client}, self.owner)
        reply = self.say(ASHA, "Ask Ravi to fix the header by Friday or Saturday for the website project")
        self.assertIn("Who do you mean by “Ravi”?", reply)
        self.assertIn("Who do you mean", self.say(ASHA, "confirm"))
        self.assertIn("deadline", self.say(ASHA, "2"))
        self.assertIn("Which project", self.say(ASHA, "tomorrow at 4 pm"))
        self.assertIn("Project: Website · Birla", self.say(ASHA, "2"))
        self.assertIn("assigned", self.say(ASHA, "confirm"))
        value = self.details(1)
        self.assertEqual((value["assignee"], value["client"], value["due"]), ("Ravi Shah", "Birla", "2026-12-23T16:00:00+05:30"))
        self.assertIn("already passed", self.say(ASHA, "Ask Meera to call the bank by 2 pm today"))
        self.assertEqual(self.say(ASHA, "cancel"), "Task draft cancelled.")
        self.assertIn("I can’t find", self.say(ASHA, "Assign Farhan to call the bank"))
        self.say(ASHA, "Ask Meera to call the bank by 3 pm today")
        self.clock(22, 15, 1)  # The deadline passes before the draft is confirmed.
        self.assertIn("already passed", self.say(ASHA, "confirm"))
        self.assertIn("Task draft", self.say(ASHA, "no deadline"))
        self.assertIn("assigned", self.say(ASHA, "yes"))
        self.say(ASHA, "Ask Meera to update the banner for the Acme project")
        self.http("/api/project-archive", {"id": 1, "archived": True}, self.owner)
        self.assertIn("is archived", self.say(ASHA, "confirm"))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 2)

    def test_voice_notes_become_drafts(self):
        note = json.dumps({"data": "UklGRg==", "mimetype": "audio/ogg; codecs=opus"})
        self.assertIn("Voice notes aren't set up here yet. Send your command as text", self.receive(ASHA, note, "openwa_audio"))
        self.enterContext(patch.object(whatsapp, "TRANSCRIBE_KEY", "test-key"))
        transcript = "मीरा को कल शाम 5 बजे तक रिपोर्ट भेजने के लिए कहो"
        with patch.object(whatsapp, "request", return_value=json.dumps({"text": transcript}).encode()) as provider, \
                self.assertNoLogs(level="INFO"):
            reply = self.receive(ASHA, note, "openwa_audio")
            self.assertEqual(provider.call_count, 1)
        self.assertIn(f"Heard: “{transcript}”\nTask draft for Meera Patel", reply)
        with patch.object(whatsapp, "request", side_effect=OSError("offline")):
            self.assertIn("I couldn't read that voice note. Send your command as text", self.receive(ASHA, note, "openwa_audio"))
            self.assertIn("“Task 5 done”", self.receive(RAVI, note, "openwa_audio"))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
            self.assertEqual({row["body"] for row in db.execute("SELECT body FROM inbound")}, {""})
        self.assertIn("assigned", self.say(ASHA, "confirm"))

    def test_optional_parser_only_fills_checked_fields(self):
        message = "the stock numbers need sorting, Meera is best for it"
        fields = {"confident": True, "title": "Sort the stock numbers", "member": "Meera", "due": "2026-12-23 17:00",
                  "priority": "high", "project": ""}

        def answer(**changes):
            text = json.dumps(fields | changes)
            return json.dumps({"status": "completed", "output": [{"content": [{"type": "output_text", "text": text}]}]}).encode()

        with patch.object(whatsapp, "request", return_value=answer()) as provider:
            self.assertIn("My tasks", self.receive(ASHA, message))  # Off unless it is configured.
            provider.assert_not_called()
            self.enterContext(patch.multiple(whatsapp, TRANSCRIBE_KEY="test-key", AI_TASKS=True))
            self.receive(RAVI, message)
            self.receive(ASHA, "Assign Meera to call the bank")
            provider.assert_not_called()
            reply = self.receive(ASHA, message)
            self.assertIn("Task draft for Meera Patel\nSort the stock numbers\nDue 23 Dec, 05:00 PM IST\nPriority high", reply)
            payload = provider.call_args.args[2].decode()
            self.assertNotRegex(payload, "Patel|Ravi|9194444")
        for changes in ({"confident": False}, {"due": "soon"}, {"title": ""}, {"priority": "critical"}, {"member": 5}, {"title": "x" * 151}):
            with self.subTest(changes), patch.object(whatsapp, "request", return_value=answer(**changes)):
                self.assertIn("My tasks", self.receive(ASHA, message))
        with patch.object(whatsapp, "request", return_value=answer(member="Farhan")):
            self.assertIn("I can’t find “Farhan”", self.receive(ASHA, message))
        with patch.object(whatsapp, "request", side_effect=OSError("offline")), self.assertLogs(level="INFO") as logs:
            self.assertIn("My tasks", self.receive(ASHA, message))
        self.assertNotIn("stock", "".join(logs.output))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)

    def test_a_task_can_be_done_entirely_by_tapping(self):
        task = self.task(checklist=["Draft", "Final"])
        given = self.offered(RAVI)
        self.assertEqual(given["labels"], ["Start", "Done", "Checklist (0 of 2)"])
        self.assertIn(f"Reply “task {task} started”", given["body"])  # Typing still works, and is what goes out if buttons can't.
        self.assertEqual(json.loads(given["choices"])["ask"], f"Task #{task}: Design the poster.")
        self.assertEqual(self.tap(RAVI, "Start"), f"Task #{task} marked started.")
        self.assertEqual(self.offered(RAVI)["labels"], ["Pause", "Done", "Checklist (0 of 2)"])
        self.assertEqual((self.details(task)["status"], self.details(task)["history"][-1]["name"]), ("started", "Ravi Kumar"))
        self.tap(RAVI, "Checklist (0 of 2)")
        listed = self.offered(RAVI)
        self.assertEqual(listed["labels"], ["1. Draft", "2. Final", "Done"])
        self.assertIn("1 of 2 done", self.tap(RAVI, "1. Draft"))
        self.assertEqual(self.offered(RAVI)["labels"], ["2. Final", "Done"])
        self.assertIn("2 of 2 done", self.tap(RAVI, "2. Final", listed))  # The first list still works.
        self.assertEqual(self.offered(RAVI)["labels"], ["Pause", "Done", "Write an update"])
        self.assertIn("What’s your update", self.tap(RAVI, "Write an update"))
        self.assertEqual(self.say(RAVI, "Assign new colours to the header."), f"Progress saved on task #{task}.")
        self.assertEqual(self.details(task)["history"][-1]["note"], "Assign new colours to the header.")
        self.assertIn("Assign new colours", self.sent(OWNER, "task_update")[-1])
        self.assertEqual(self.tap(RAVI, "Done"), f"Task #{task} marked completed.")
        self.assertIn("cannot move", self.tap(RAVI, "Start", given))
        self.assertEqual(self.details(task)["status"], "completed")

    def test_taps_count_once_and_only_from_the_recipient(self):
        task = self.task()
        message = self.offered(RAVI)
        self.assertIsNone(self.tap(RAVI, "Start", message, voter=MEERA))
        self.assertIsNone(self.tap(RAVI, "Start", message, event=self.press(message, "Start", button={"id": f"teamdesk:{message['id']}:9", "text": "Start"})))
        self.assertIsNone(self.tap(RAVI, "Start", message, event=self.press(message, "Start", button={"id": "teamdesk:99999:0", "text": "Start"})))
        self.assertIsNone(self.tap(RAVI, "Start", message, event=self.press(message, "Start", fromMe=True)))
        self.assertIsNone(self.tap(RAVI, "Start", message, event=self.press(message, "Start") | {"sessionId": "other"}))
        self.assertEqual(self.details(task)["status"], "assigned")
        # A button from somewhere else is only what its label says.
        for button in ({"id": "cancel", "text": "My tasks"}, "teamdesk:1:0", {"id": None}, None):
            self.assertIn("Design the poster", self.tap(RAVI, "Start", message, event=self.press(message, "Start", body="My tasks", button=button)))
        self.assertEqual(self.details(task)["status"], "assigned")
        event = self.press(message, "Start")
        self.assertEqual(self.tap(RAVI, "Start", message, event=event), f"Task #{task} marked started.")
        self.assertIsNone(self.tap(RAVI, "Start", message, event=event))  # The gateway delivers at least once.
        self.assertEqual(self.tap(RAVI, "Done", message), f"Task #{task} marked completed.")  # Another button on the same message.
        # The same tap through the signed callback, and a forged one.
        other = self.task()
        event = self.press(self.offered(RAVI), "Start", **{"from": "919333344444@c.us", "chatId": "919333344444@c.us"})
        path, raw = f"/webhook/openwa/{self.company['webhook']}", json.dumps(event).encode()
        self.http(path, raw=raw, expected=401, extra={"HTTP_X_OPENWA_SIGNATURE": "sha256=" + "0" * 64})
        self.http(path, raw=raw, extra={"HTTP_X_OPENWA_SIGNATURE": "sha256=" + hmac.new(b"w", raw, hashlib.sha256).hexdigest()})
        with saas.workspace(self.company):
            whatsapp.process_incoming()
        self.assertEqual(self.details(other)["status"], "started")

    def test_old_answers_cannot_settle_something_newer(self):
        self.say(ASHA, "Assign Ravi to book the hall")
        first = self.offered(ASHA)
        self.assertEqual(first["labels"], ["Assign", "Cancel"])
        self.say(ASHA, "Assign Meera to print the banners")
        self.assertEqual(self.tap(ASHA, "Assign", first), "That isn’t waiting for an answer any more.")
        self.assertEqual(self.tap(ASHA, "Cancel", first), "That isn’t waiting for an answer any more.")
        second = self.offered(ASHA)
        self.assertEqual(self.tap(ASHA, "Assign", second), "Task #1 assigned.")
        self.assertEqual(self.tap(ASHA, "Assign", second), "That isn’t waiting for an answer any more.")
        self.assertEqual((self.details(1)["title"], self.details(1)["assignee"]), ("print the banners", "Meera Patel"))
        # Approving from the first message must not approve work that was sent again since.
        task = self.task(reviewer=ASHA)
        self.assertIn("Send for review", self.offered(RAVI)["labels"])
        self.tap(RAVI, "Send for review")
        first = self.offered(ASHA, "task_review")
        self.assertEqual(first["labels"], ["Approve", "Request changes", "Details"])
        self.assertIn("What should change", self.tap(ASHA, "Request changes", first))
        self.assertEqual(self.say(ASHA, "Give Ravi’s logo more space."), f"Changes requested on task #{task}.")
        self.assertIn("Give Ravi’s logo more space.", self.offered(RAVI, "task_update")["body"])
        self.clock(22, 15)
        self.tap(RAVI, "Send for review", self.offered(RAVI, "task_update"))
        self.assertIn("sent for review again", self.tap(ASHA, "Approve", first))
        self.assertIn("awaiting review", self.tap(ASHA, "Details", self.offered(ASHA, "task_review")))
        self.assertIn("approved and completed", self.tap(ASHA, "Approve"))

    def test_a_note_is_only_taken_from_the_next_message(self):
        task = self.task()
        self.tap(RAVI, "Write an update")
        self.assertEqual(self.say(RAVI, "cancel"), "Nothing was sent.")
        self.tap(RAVI, "Write an update", self.offered(RAVI, "task"))
        self.assertIn("marked started", self.say(RAVI, f"task {task} started"))  # A command replaces the question.
        self.assertIn("Is this a work update", self.say(RAVI, "Nearly there"))
        self.tap(RAVI, "Write an update", self.offered(RAVI, "task"))
        self.tap(RAVI, "Done", self.offered(RAVI, "task"))
        self.assertIn("Is this a work update", self.say(RAVI, "All finished"))
        self.task()
        self.tap(RAVI, "Write an update")
        self.clock(22, 15, 31)
        self.assertIn("Is this a work update", self.say(RAVI, "Back to it"))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM task_history WHERE note IS NOT NULL").fetchone()[0], 0)

    def test_no_word_has_to_be_typed(self):
        """Messages with buttons don't also ask for a fixed word, which stays in the version for when buttons can't be sent."""
        def asked(staff, *labels):
            message = self.offered(staff)
            ask = json.loads(message["choices"])["ask"]
            self.assertEqual(message["labels"], list(labels))
            self.assertNotRegex(ask, "“(?!Ravi)|(?i:reply|send) .*(?:confirm|cancel|no deadline)")
            self.assertIn("“", message["body"])
            return ask
        task = self.task()
        given = self.offered(RAVI)
        for _ in range(2):
            self.tap(RAVI, "Write an update", given)
            self.assertEqual(asked(RAVI, "Cancel"), f"What’s your update on task #{task}? Send it as your next message.")
            self.clock(22, 14, self.at.minute + 1)
        with self.db() as db:
            earlier = dict(db.execute("SELECT * FROM outbox WHERE body LIKE 'What’s your update%' ORDER BY id").fetchone())
        self.say(RAVI, "yes")
        self.assertEqual(asked(RAVI, "Cancel"), f"Send your message about task #{task}.")
        self.assertEqual(self.tap(RAVI, "Cancel", earlier | {"labels": ["Cancel"]}), "Nothing was sent.")  # Asked twice, cancelled from the first.
        self.assertIn("Is this a work update", self.say(RAVI, "Nearly there"))  # So this isn't taken as the update.
        self.assertEqual(self.tap(RAVI, "Cancel", earlier | {"labels": ["Cancel"]}), "That isn’t waiting for an answer any more.")
        self.assertEqual(self.details(task)["history"][-1]["note"], None)
        self.say(RAVI, f"task {task} check 4")
        self.assertEqual(asked(RAVI, "See checklist"), f"Task #{task} has 0 checklist items.")
        self.say(RAVI, "my agenda")
        self.assertIn("1 other open task.", asked(RAVI, "My tasks"))
        self.assertIn("Design the poster", self.tap(RAVI, "My tasks"))
        self.say(RAVI, "stop updates")
        asked(RAVI, "Start updates")
        self.assertIn("updates are on", self.tap(RAVI, "Start updates"))
        asked(RAVI, "Stop updates")

        self.task(reviewer=ASHA)
        self.tap(RAVI, "Send for review", self.offered(RAVI, "task"))
        self.tap(ASHA, "Request changes", self.offered(ASHA, "task_review"))
        asked(ASHA, "Cancel")
        self.assertEqual(self.tap(ASHA, "Cancel"), "Nothing was sent.")
        self.assertEqual(self.details(2)["review"], "pending")
        self.say(ASHA, "my agenda")
        self.assertNotIn("Team agenda", json.loads(self.offered(ASHA)["choices"])["ask"])
        self.assertIn("Send “Team agenda”", self.offered(ASHA)["body"])
        self.say(ASHA, "Ask Meera to call the bank by 2 pm today")
        self.assertIn("already passed", json.loads(self.offered(ASHA)["choices"])["ask"])
        self.assertEqual(self.offered(ASHA)["labels"], ["No deadline", "Cancel"])
        self.assertIn("Task draft for Meera", self.tap(ASHA, "No deadline"))
        self.say(ASHA, "Ask Meera to call the bank every day")
        self.assertEqual(self.offered(ASHA)["labels"], ["Cancel"])
        self.assertNotIn("no deadline", self.offered(ASHA)["body"])
        self.assertEqual(self.tap(ASHA, "Cancel"), "Task draft cancelled.")

        self.say(RAVI, "in")
        working = self.offered(RAVI)
        self.say(RAVI, "out")
        self.clock(23, 10)
        with self.db() as db:
            app.log_chat(db, RAVI, "bot", "Are you in today?", self.at, "team")  # A tap is answered during a conversation too.
        self.assertIn("earlier day", self.tap(RAVI, "Check out", working))
        self.assertEqual(asked(RAVI, "See today’s options"), "That was for an earlier day.")
        self.tap(RAVI, "See today’s options")
        self.assertEqual(self.offered(RAVI)["labels"], ["Check in", "My tasks", "My agenda"])

    def test_attendance_by_tapping(self):
        self.say(RAVI, "hi")
        self.assertEqual(self.offered(RAVI)["labels"], ["Check in", "My tasks", "My agenda"])
        self.assertIn("Checked in", self.tap(RAVI, "Check in"))
        working = self.offered(RAVI)
        self.assertEqual(working["labels"], ["My tasks", "Start break", "Check out"])
        self.assertIn("Break started", self.tap(RAVI, "Start break"))
        self.assertEqual(self.offered(RAVI)["labels"], ["Back from break", "Check out"])
        self.assertIn("Break ended", self.tap(RAVI, "Back from break"))
        self.assertIn("Your shift ends at 06:30 PM", self.tap(RAVI, "Check out"))  # A slip here couldn't be undone.
        self.assertEqual(self.tap(RAVI, "Keep working"), "OK, your shift is still running.")
        self.assertIn("Checked out", self.tap(RAVI, "Yes, check out", self.offered(RAVI)))
        self.clock(23, 10)
        self.say(RAVI, "in")
        self.assertIn("earlier day", self.tap(RAVI, "Check out", working))

    def test_scheduled_messages_can_be_answered_by_tapping(self):
        task = self.task(due="2026-12-22T15:00")
        self.http("/api/reminders", {"title": "Call the client", "due": "2026-12-22T15:00"}, self.owner)
        self.clock(22, 15, 1)
        self.tick()
        self.assertEqual(self.offered(RAVI, "task_due")["labels"], ["Done", "Start now", "I need help"])
        self.tap(RAVI, "I need help")
        self.assertIn("I need help with this", self.sent(OWNER, "task_update")[-1])
        self.say(RAVI, f"task {task} started")
        self.assertIn("I’ll remind you again on 22 Dec at 04:01 PM", self.tap(OWNER, "In 1 hour", self.offered(OWNER, "reminder")))
        self.clock(22, 16, 2)
        self.tick()
        self.assertEqual(len(self.sent(OWNER, "reminder")), 1)
        self.assertIn("marked done", self.tap(OWNER, "Done", self.offered(OWNER, "reminder")))
        self.clock(23, 18, 31)
        self.tick()
        asked = self.offered(RAVI, "task_followup")
        self.assertEqual(asked["labels"], ["Done", "Still working on it", "I need help"])
        self.assertIn("Progress saved", self.tap(RAVI, "Still working on it", asked))
        self.assertEqual(self.offered(OWNER, "daily_summary")["labels"], ["Team tasks", "Team agenda"])
        self.task(title="Print the banners")
        self.say(RAVI, "my tasks")
        self.assertEqual(self.offered(RAVI)["labels"], ["#2 Print the banners", "#1 Design the poster"])
        self.assertIn("Ravi Kumar · started", self.tap(RAVI, "#1 Design the poster"))
        self.say(RAVI, "done")
        self.assertIn("completed", self.tap(RAVI, "#1 Design the poster"))
        with self.db() as db:  # Whatever was sent has to be something WhatsApp accepts.
            for row in db.execute("SELECT choices FROM outbox WHERE choices IS NOT NULL").fetchall():
                text, buttons, _ = answers.buttons(1, row["choices"])
                self.assertTrue(0 < len(text) <= 1024 and 1 <= len(buttons) <= 10 and len({button["text"] for button in buttons}) == len(buttons))
                self.assertTrue(all(0 < len(button["text"]) <= 100 for button in buttons))

    def test_buttons_fall_back_to_text(self):
        calls, refuse = [], {}

        def call(path, payload=None, *, idempotency_key=None, timeout=15, method=None, kind=dict):
            calls.append((path, payload, idempotency_key))
            if path in refuse:
                raise HTTPError("http://gateway", refuse[path], "", None, None)
            return {"messageId": f"3EB0{len(calls):012X}"}

        def deliver():
            calls.clear()
            with saas.workspace(self.company), patch.object(openwa, "call", side_effect=call):
                whatsapp.deliver()
            return [path for path, _, _ in calls]

        self.task()
        self.assertEqual(deliver(), ["messages/send-buttons"])
        self.assertEqual(calls[0][1], {"chatId": "919333344444@c.us", "text": "Task #1: Design the poster.", "buttons": [
            {"id": f"teamdesk:{self.offered(RAVI)['id']}:{place}", "text": text} for place, text in enumerate(["Start", "Done", "Write an update"])]})
        self.say(RAVI, "daily summary")
        self.assertEqual(deliver(), ["messages/send-text"])  # Nothing to answer.
        with self.db() as db:
            app.reply_whatsapp(db, RAVI, answers.tappable("Long. " * 300, [answers.option("Menu", "menu")]), self.at)
        self.assertEqual(deliver(), ["messages/send-text", "messages/send-buttons"])
        self.assertEqual((calls[1][1]["text"], len(calls[1][1]["buttons"])), ("Choose an answer", 1))
        self.assertEqual(len({key for _, _, key in calls}), 2)
        for code in (404, 501):  # A gateway without the button route, and one on an engine that can't send them.
            refuse["messages/send-buttons"] = code
            task = self.task()
            self.assertEqual(deliver(), ["messages/send-buttons", "messages/send-text"])
            self.assertIn(f"Reply “task {task} started”", calls[-1][1]["text"])
        refuse["messages/send-buttons"] = 503  # Not ready yet, so the buttons themselves are tried again later.
        self.task()
        self.assertEqual(deliver(), ["messages/send-buttons"])
        self.assertEqual(len(self.sent(RAVI, "task")), 1)

    def test_buttons_on_meta(self):
        meta = self.company | {"provider": "meta", "connection_id": "m", "credentials": {
            "phone_id": "77", "token": "t", "app_secret": "a", "template": "", "template_language": "en"}}
        self.company = meta
        task = self.task(checklist=["Draft"])
        self.task(title="Print")
        with self.db() as db:
            rows = [dict(row) | {"phone": "919333344444", "last_message": app.stamp(self.at)} for row in db.execute(
                "SELECT * FROM outbox WHERE staff=? ORDER BY id", (RAVI,))]
            db.execute("UPDATE outbox SET provider='meta',connection_id='m',detail='wamid.'||id")
        with saas.workspace(meta):
            sent = [whatsapp.delivery_payload(row, self.at)["interactive"]["action"]["buttons"] for row in rows]
            self.assertEqual([[button["reply"]["title"] for button in buttons] for buttons in sent],
                             [["Start", "Done", "Checklist (0 of 1)"], ["Start", "Done", "Write an update"]])
            for names in (["A", "B", "C", "D"], ["A button name Meta has no room for"]):
                listed = answers.interactive(answers.encode(answers.tappable("Which?", [answers.option(name, "menu") for name in names])))
                self.assertEqual((listed["type"], len(listed["action"]["sections"][0]["rows"])), ("list", len(names)))
            self.assertIsNone(whatsapp.delivery_payload(rows[0] | {"last_message": None}, self.at))  # Outside the 24-hour window.

            def press(sender, key, question=rows[0]["id"], number="0"):
                whatsapp.ingest({"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "77"}, "messages": [{
                    "from": sender, "id": key, "type": "interactive", "timestamp": str(int(self.at.timestamp())),
                    "context": {"id": f"wamid.{question}"}, "interactive": {"type": "list_reply", "list_reply": {"id": number, "title": "Start"}}}]}}]}]})
                whatsapp.process_incoming()

            press("919444455555", "a")
            press("919333344444", "b", number="9")
            press("919333344444", "c", question=999)
            self.assertEqual(self.details(task)["status"], "assigned")
            press("919333344444", "d")
            press("919333344444", "d")
        self.assertEqual([event["status"] for event in self.details(task)["history"]], ["assigned", "started"])

    def test_message_times(self):
        moment = self.at - timedelta(minutes=5)
        for given, expected in ((int(moment.timestamp()), moment), (str(int(moment.timestamp())), moment), (None, self.at), ("x", self.at),
                                (0, self.at), (int(self.at.timestamp()) + 60, self.at), (int(self.at.timestamp()) * 1000, self.at)):
            self.assertEqual(app.sent_at(self.at, given), expected, given)

    def test_names_match_across_scripts(self):
        people = [{"id": 1, "name": "Rahul Sharma", "phone": "919000000001"}, {"id": 2, "name": "Meera Patel", "phone": "919000000002"},
                  {"id": 3, "name": "Rahul Verma", "phone": "919000000003"}]
        for spoken, expected in (("Meera", [2]), ("meera ji", [2]), ("मीरा", [2]), ("ಮೀರಾ", [2]), ("राहुल", [1, 3]), ("Rahul Verma", [3]),
                                 ("ರಾಹುಲ್ ವರ್ಮಾ", [3]), ("Rahul 0001", [1]), ("Farhan", []), ("", [])):
            self.assertEqual([member["id"] for member in drafting.match(people, spoken)], expected, spoken)


if __name__ == "__main__":
    unittest.main()
