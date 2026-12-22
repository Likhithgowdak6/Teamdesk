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
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.fernet import Fernet

import google_signin
import openwa_gateway as openwa
import production
import saas
import server
import teamdesk as app
import whatsapp
import whatsapp_connect as connect


class SaaSTest(unittest.TestCase):
    def setUp(self):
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
                self.assertEqual([m["body"] for m in messages[-3:]],
                                 ["Ok, calling now", "help", app.command_help(ravi)])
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


if __name__ == "__main__":
    unittest.main()
