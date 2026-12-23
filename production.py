"""Production WSGI entry point and single-host worker/operations commands."""
import argparse
import getpass
import json
import logging
import os
import sqlite3
import threading
import time
import signal
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from email.message import Message
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request as URLRequest, urlopen

import saas
import billing
import server
import teamdesk as app
import whatsapp


class Request(server.Handler):
    def __init__(self, environ):
        self.command = environ["REQUEST_METHOD"]
        self.path = environ["PATH_INFO"] + ("?" + environ["QUERY_STRING"] if environ.get("QUERY_STRING") else "")
        self.client_address = (environ.get("REMOTE_ADDR", ""), 0)
        self.rfile = environ["wsgi.input"]
        self.headers = Message()
        for name, value in environ.items():
            if name.startswith("HTTP_"):
                self.headers[name[5:].replace("_", "-")] = value
        self.headers["Content-Type"] = environ.get("CONTENT_TYPE", "")
        self.headers["Content-Length"] = environ.get("CONTENT_LENGTH") or "0"

    def respond(self, status, payload=b"", content_type="application/json; charset=utf-8", extra=None):
        self.status = f"{status} {HTTPStatus(status).phrase}"
        self.payload = payload
        self.response_headers = [
            ("Content-Type", content_type), ("Content-Length", str(len(payload))), ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
             "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
        ] + list((extra or {}).items())


def application(environ, start_response):
    request = Request(environ)
    if request.command in {"GET", "POST"}:
        request.dispatch(request.command)
    else:
        request.respond(405, extra={"Allow": "GET, POST"})
    start_response(request.status, request.response_headers)
    return [request.payload]


def validate():
    if not saas.ENABLED:
        raise SystemExit("Set TEAMDESK_MODE=saas.")
    try:
        saas.cipher()
    except (ValueError, KeyError):
        raise SystemExit("Set TEAMDESK_SECRET_KEY to a valid Fernet key.") from None


def validate_billing():
    price_ids = list(billing.prices().values())
    key = os.getenv("STRIPE_SECRET_KEY", "")
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    if any((price_ids, key, secret)):
        if (not key.startswith(("sk_test_", "sk_live_", "rk_test_", "rk_live_"))
                or not secret.startswith("whsec_") or not price_ids or len(price_ids) != len(set(price_ids))):
            raise SystemExit("Set a Stripe key, signing secret, and a distinct recurring Stripe price for each enabled plan.")


def serve():
    from waitress import serve as waitress_serve
    validate()
    validate_billing()
    origin = urlsplit(os.getenv("TEAMDESK_PUBLIC_ORIGIN", ""))
    if origin.scheme != "https" or not origin.hostname or origin.username or origin.path not in ("", "/") or origin.query or origin.fragment or not server.SECURE_COOKIE:
        raise SystemExit("Production requires an HTTPS TEAMDESK_PUBLIC_ORIGIN and secure cookies.")
    saas.init()
    proxy = os.getenv("TEAMDESK_TRUSTED_PROXY")
    waitress_serve(application, host=server.HOST, port=server.PORT, threads=8,
                   max_request_body_size=6 * 1024 * 1024, channel_timeout=30, connection_limit=100,
                   trusted_proxy=proxy, trusted_proxy_count=1,
                   trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto"} if proxy else set(),
                   clear_untrusted_proxy_headers=True)


def check_release():
    origin = os.environ.get("TEAMDESK_PUBLIC_ORIGIN", "").rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.path or parsed.query or parsed.fragment:
        raise SystemExit("Release check requires a configured public HTTPS origin.")

    def check(path, status, predicate):
        request = URLRequest(origin + path, headers={"Accept": "*/*"})
        try:
            try:
                response = urlopen(request, timeout=10)
            except HTTPError as error:
                response = error
            with response:
                if response.geturl() != origin + path or response.code != status or not predicate(response):
                    raise SystemExit(f"Release check failed for {path}.")
        except (OSError, URLError, ValueError):
            raise SystemExit(f"Release check could not validate {path}.") from None

    check("/", 200, lambda response: bool(response.headers.get("Strict-Transport-Security"))
          and bool(response.headers.get("Content-Security-Policy")) and b"Teamdesk" in response.read(65536))
    check("/api/config", 200, lambda response: json.loads(response.read()).get("saas") is True)
    check("/healthz", 200, lambda response: json.loads(response.read()).get("status") == "ok")
    check("/api/workspace", 401, lambda response: bool(json.loads(response.read()).get("error")))
    check("/data/registry.sqlite3", 404, lambda response: response.headers.get("Content-Type", "").startswith("application/json"))
    print("Public HTTPS, SaaS mode, worker heartbeat, and unauthenticated access checks passed.")


@contextmanager
def worker_lock():
    lock = (saas.DATA / "worker.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        lock.close()


def run_company(company, first_run):
    try:
        with saas.workspace(company):
            with app.transaction() as db:
                if first_run:
                    db.execute("UPDATE outbox SET status='uncertain',detail='Worker restarted during delivery.' "
                               "WHERE status='sending'")
                app.tick(db, app.now())
            if whatsapp.connected():
                whatsapp.process_incoming()
                whatsapp.deliver()
                whatsapp.sort_waiting()
    except Exception:
        logging.exception("Worker failed for workspace %s", company["id"])


def work():
    saas.init()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    seen = set()
    with worker_lock(), ThreadPoolExecutor(max_workers=4) as pool:
        try:
            while not stop.is_set():
                with saas.registry(True) as db:
                    db.execute("INSERT OR REPLACE INTO operations VALUES ('worker',?)", (int(time.time()),))
                    companies = [dict(row) for row in db.execute("SELECT * FROM companies WHERE expires>?", (int(time.time()),))]
                outcomes = [pool.submit(run_company, company, company["id"] not in seen) for company in companies]
                for outcome in outcomes:
                    while not stop.is_set():
                        try:
                            outcome.result(timeout=5)
                            break
                        except TimeoutError:
                            # A current heartbeat reflects scheduler progress, even during a provider call.
                            with saas.registry(True) as db:
                                db.execute("UPDATE operations SET updated=? WHERE key='worker'", (int(time.time()),))
                seen.update(company["id"] for company in companies)
                stop.wait(4)
        except KeyboardInterrupt:
            stop.set()
        finally:
            with saas.registry(True) as db:
                db.execute("DELETE FROM operations WHERE key='worker'")


def backup(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    # Run with signup and administrative changes paused for a consistent company list.
    with saas.registry() as source:
        source.execute("BEGIN")
        companies = source.execute("SELECT id FROM companies").fetchall()
        copy_database(source, root / "registry.sqlite3")
    for row in companies:
        path = saas.workspace_path(row["id"])
        if not path.is_file():
            raise RuntimeError(f"Missing workspace {row['id']}.")
        source = sqlite3.connect(path)
        try:
            copy_database(source, root / "companies" / row["id"] / path.name)
        finally:
            source.close()


def copy_database(source, destination):
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
        if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("Backup integrity check failed.")
    finally:
        target.close()


def check_backup(root):
    registry_path = root / "registry.sqlite3"
    if not registry_path.is_file():
        raise RuntimeError("Backup registry was not found.")
    with closing(sqlite3.connect(f"{registry_path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("Backup registry is corrupt.")
        companies = db.execute("SELECT id,credentials FROM companies").fetchall()
        # Backups made before AI keys could be saved don't have this table.
        keys = db.execute("SELECT secret FROM ai_keys").fetchall() if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_keys'").fetchone() else []
    for secret, in keys:
        saas.cipher().decrypt(secret)
    for company_id, credentials in companies:
        path = root / saas.workspace_path(company_id).relative_to(saas.DATA)
        if not path.is_file():
            raise RuntimeError(f"Backup is missing company {company_id}.")
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError(f"Backup company {company_id} is corrupt.")
        if credentials:
            saas.cipher().decrypt(credentials)
    return len(companies)


def restore(source, target):
    count = check_backup(source)
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    with closing(sqlite3.connect(f"{(source / 'registry.sqlite3').resolve().as_uri()}?mode=ro", uri=True)) as db:
        company_ids = [row[0] for row in db.execute("SELECT id FROM companies")]
        copy_database(db, target / "registry.sqlite3")
    with closing(sqlite3.connect(target / "registry.sqlite3")) as db, db:
        for table in ("sessions", "invites", "attempts", "operations"):
            db.execute(f"DELETE FROM {table}")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='google_pending'").fetchone():
            db.execute("DELETE FROM google_pending")
    for company_id in company_ids:
        location = saas.workspace_path(company_id).relative_to(saas.DATA)
        with closing(sqlite3.connect(f"{(source / location).resolve().as_uri()}?mode=ro", uri=True)) as db:
            copy_database(db, target / location)
    if check_backup(target) != count:
        raise RuntimeError("Restored workspace count does not match the backup.")
    return count


def cli():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("serve")
    actions.add_parser("worker")
    actions.add_parser("check-release")
    provision = actions.add_parser("provision")
    for name in ("slug", "company", "name", "email", "phone"):
        provision.add_argument(name)
    plan = actions.add_parser("plan")
    plan.add_argument("slug")
    plan.add_argument("plan", choices=list(saas.PLANS))
    plan.add_argument("days", type=int)
    reset = actions.add_parser("reset-password")
    reset.add_argument("slug")
    reset.add_argument("email")
    backup_action = actions.add_parser("backup")
    backup_action.add_argument("destination", type=Path)
    check = actions.add_parser("check-backup")
    check.add_argument("source", type=Path)
    restore_action = actions.add_parser("restore")
    restore_action.add_argument("source", type=Path)
    restore_action.add_argument("destination", type=Path)
    options = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    if options.action == "check-release":
        return check_release()
    validate()
    if options.action == "serve":
        return serve()
    if options.action == "worker":
        return work()
    if options.action == "check-backup":
        print(f"Backup verified for {check_backup(options.source)} workspace(s).")
        return
    if options.action == "restore":
        print(f"Restored {restore(options.source, options.destination)} workspace(s) into a fresh directory.")
        return
    saas.init()
    if options.action == "provision":
        password = getpass.getpass("Initial owner password: ")
        print(saas.signup(vars(options) | {"password": password}))
    elif options.action == "plan":
        if not 0 <= options.days <= 3660:
            parser.error("Days must be between 0 and 3660.")
        with saas.registry(True) as db:
            if not db.execute("UPDATE companies SET plan=?,expires=? WHERE slug=?",
                              (options.plan, int(time.time()) + options.days * 86400, options.slug)).rowcount:
                parser.error("Workspace not found.")
    elif options.action == "reset-password":
        saas.reset_password(options.slug, options.email, getpass.getpass("New account password: "))
    else:
        backup(options.destination)


if __name__ == "__main__":
    cli()
