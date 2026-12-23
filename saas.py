"""Company registry, account authentication and isolated workspace selection."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import teamdesk as app

ENABLED = os.getenv("TEAMDESK_MODE") == "saas"
DATA = Path(os.getenv("TEAMDESK_SAAS_DATA", app.ROOT / "data" / "saas")).resolve()
PLANS = {"trial": 5, "starter": 10, "team": 50, "business": 150}
SESSION_SECONDS = 8 * 3600
WEBHOOK = re.compile(r"/webhook/(openwa|whatsapp)/([A-Za-z0-9_-]{32})")

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies(
    id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL, webhook TEXT NOT NULL UNIQUE,
    plan TEXT NOT NULL, expires INTEGER NOT NULL, provider TEXT NOT NULL DEFAULT 'meta',
    credentials BLOB, connection_id TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS accounts(
    company TEXT NOT NULL REFERENCES companies(id), staff INTEGER NOT NULL, email TEXT NOT NULL,
    password TEXT NOT NULL, PRIMARY KEY(company,email), UNIQUE(company,staff)
);
CREATE TABLE IF NOT EXISTS sessions(
    digest TEXT PRIMARY KEY, company TEXT NOT NULL, email TEXT NOT NULL, expires INTEGER NOT NULL,
    FOREIGN KEY(company,email) REFERENCES accounts(company,email)
);
CREATE TABLE IF NOT EXISTS google_accounts(
    subject TEXT PRIMARY KEY, company TEXT NOT NULL, email TEXT NOT NULL,
    UNIQUE(company,email), FOREIGN KEY(company,email) REFERENCES accounts(company,email)
);
CREATE TABLE IF NOT EXISTS google_pending(
    digest TEXT PRIMARY KEY, stage TEXT NOT NULL, payload TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts(
    key TEXT PRIMARY KEY, until INTEGER NOT NULL, count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS invites(
    digest TEXT PRIMARY KEY, company TEXT NOT NULL REFERENCES companies(id), staff INTEGER NOT NULL,
    email TEXT NOT NULL, expires INTEGER NOT NULL, UNIQUE(company,staff)
);
CREATE TABLE IF NOT EXISTS billing(
    company TEXT PRIMARY KEY REFERENCES companies(id), customer TEXT UNIQUE,
    subscription TEXT UNIQUE, checkout TEXT, status TEXT, checkout_attempt TEXT
);
CREATE TABLE IF NOT EXISTS operations(
    key TEXT PRIMARY KEY, updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_keys(
    company TEXT PRIMARY KEY REFERENCES companies(id), secret BLOB NOT NULL, trouble TEXT
);
CREATE TABLE IF NOT EXISTS whatsapp_onboarding(
    company TEXT PRIMARY KEY REFERENCES companies(id), provider TEXT NOT NULL,
    state TEXT NOT NULL, payload BLOB NOT NULL, expires INTEGER NOT NULL
);
"""


@contextmanager
def registry(write=False):
    db = sqlite3.connect(DATA / "registry.sqlite3", timeout=10)
    db.execute("PRAGMA foreign_keys=ON")
    db.row_factory = sqlite3.Row
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def init():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    with registry() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        company_ids = db.execute("SELECT id FROM companies").fetchall()
    for company in company_ids:
        path = workspace_path(company["id"])
        if not path.is_file():
            raise RuntimeError(f"Workspace database is missing for company {company['id']}.")
        with workspace({"id": company["id"], "provider": "meta", "credentials": {}}):
            app.init()


def cipher():
    from cryptography.fernet import Fernet
    return Fernet(os.environ["TEAMDESK_SECRET_KEY"].encode("ascii"))


def workspace_path(company_id):
    if not re.fullmatch(r"[a-f0-9]{32}", company_id):
        raise RuntimeError("Invalid company ID in registry.")
    return DATA / "companies" / company_id / "workspace.sqlite3"


@contextmanager
def workspace(company):
    config = company.get("credentials")
    if isinstance(config, bytes):
        config = json.loads(cipher().decrypt(config))
    token = app.WORKSPACE.set(dict(company) | {
        "database": workspace_path(company["id"]), "credentials": config or {},
    })
    try:
        yield
    finally:
        app.WORKSPACE.reset(token)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def clean_slug(value):
    value = app.required(value, "Workspace ID", 48).lower()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise app.Problem("Use letters, numbers, and hyphens for the workspace ID.")
    return value


def clean_email(value):
    value = app.required(value, "Email", 254).lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        raise app.Problem("Enter a valid email address.")
    return value


def hash_password(password, salt=None):
    if not isinstance(password, str) or not 14 <= len(password) <= 128:
        raise app.Problem("Use a password of 14 to 128 characters.")
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)
    return salt.hex() + ":" + key.hex()


def matches(password, stored):
    try:
        salt = bytes.fromhex(stored.split(":")[0]) if stored else bytes(16)
        candidate = hash_password(password, salt)
    except (TypeError, ValueError):
        return False
    return bool(stored and hmac.compare_digest(candidate, stored))


def throttle(key, maximum, window):
    now = int(time.time())
    with registry(True) as db:
        db.execute("DELETE FROM attempts WHERE until<=?", (now,))
        row = db.execute("SELECT count FROM attempts WHERE key=?", (key,)).fetchone()
        if row and row["count"] >= maximum:
            raise app.Problem("Too many requests. Try again later.", 429)
        db.execute("INSERT INTO attempts VALUES (?,?,1) ON CONFLICT(key) DO UPDATE SET count=count+1",
                   (key, now + window))


def workspace_fields(data):
    slug = clean_slug(data.get("slug"))
    name = app.required(data.get("company"), "Company name", 70)
    owner = app.required(data.get("name"), "Owner name", 60)
    phone = app.phone(data.get("phone"))
    return slug, name, owner, phone


def create_workspace(db, fields, email, password):
    slug, name, owner, phone = fields
    company_id = secrets.token_hex(16)
    expiry = int(time.time()) + 7 * 86400
    result = db.execute("""
        INSERT INTO companies(id,slug,name,webhook,plan,expires) VALUES (?,?,?,?,?,?)
        ON CONFLICT(slug) DO NOTHING
    """, (company_id, slug, name, secrets.token_urlsafe(24), "trial", expiry))
    if not result.rowcount:
        raise app.Problem("This workspace ID is already in use.", 409)
    with workspace({"id": company_id, "provider": "meta", "credentials": {}}):
        app.init(owner, phone, name)
    db.execute("INSERT INTO accounts VALUES (?,?,?,?)", (company_id, 1, email, password))
    return company_id


def signup(data):
    fields = workspace_fields(data)
    email = clean_email(data.get("email"))
    password = hash_password(data.get("password"))
    with registry(True) as db:
        create_workspace(db, fields, email, password)
    return fields[0]


def issue_session(db, company, email, previous):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires<=? OR digest=?", (int(time.time()), digest(previous)))
    db.execute("INSERT INTO sessions VALUES (?,?,?,?)",
               (digest(token), company, email, int(time.time()) + SESSION_SECONDS))
    return token


def login(data, previous):
    slug, email = clean_slug(data.get("slug")), clean_email(data.get("email"))
    with registry() as db:
        row = db.execute("SELECT a.* FROM accounts a JOIN companies c ON c.id=a.company WHERE c.slug=? AND a.email=?",
                         (slug, email)).fetchone()
    if not matches(data.get("password"), row["password"] if row else None):
        raise app.Problem("Incorrect workspace ID, email, or password.", 401)
    with registry(True) as db:
        return issue_session(db, row["company"], email, previous)


def session(token):
    with registry() as db:
        row = db.execute("""
            SELECT c.*,a.staff FROM sessions s JOIN accounts a ON s.company=a.company AND s.email=a.email
            JOIN companies c ON c.id=s.company WHERE s.digest=? AND s.expires>?
        """, (digest(token), int(time.time()))).fetchone()
    if row is None:
        raise app.Problem("Sign in to your workspace.", 401)
    return dict(row)


def logout(token):
    with registry(True) as db:
        db.execute("DELETE FROM sessions WHERE digest=?", (digest(token),))


def reset_password(slug, email, password):
    encoded = hash_password(password)
    with registry(True) as db:
        row = db.execute("SELECT id FROM companies WHERE slug=?", (clean_slug(slug),)).fetchone()
        address = clean_email(email)
        if row is None or not db.execute("UPDATE accounts SET password=? WHERE company=? AND email=?",
                                        (encoded, row["id"], address)).rowcount:
            raise app.Problem("Account not found.", 404)
        db.execute("DELETE FROM sessions WHERE company=? AND email=?", (row["id"], address))


def invite(company, staff, email):
    email = clean_email(email)
    token = secrets.token_urlsafe(32)
    with registry(True) as db:
        if db.execute("SELECT 1 FROM accounts WHERE company=? AND (staff=? OR email=?)",
                      (company["id"], staff, email)).fetchone():
            raise app.Problem("That member or email already has an account.", 409)
        db.execute("DELETE FROM invites WHERE company=? AND staff=?", (company["id"], staff))
        db.execute("INSERT INTO invites VALUES (?,?,?,?,?)",
                   (digest(token), company["id"], staff, email, int(time.time()) + 86400))
    return token


def accept(data, previous):
    token = app.required(data.get("invite"), "Invite code", 100)
    password = hash_password(data.get("password"))
    with registry(True) as db:
        row = db.execute("SELECT * FROM invites WHERE digest=? AND expires>?", (digest(token), int(time.time()))).fetchone()
        if not row:
            raise app.Problem("This invite is invalid or expired.", 404)
        try:
            db.execute("INSERT INTO accounts VALUES (?,?,?,?)", (row["company"], row["staff"], row["email"], password))
        except sqlite3.IntegrityError:
            raise app.Problem("An account already exists for this invite.", 409) from None
        db.execute("DELETE FROM invites WHERE digest=?", (digest(token),))
        return issue_session(db, row["company"], row["email"], previous)


def active(company):
    return company["expires"] > int(time.time())


def webhook_company(key):
    with registry() as db:
        row = db.execute("SELECT * FROM companies WHERE webhook=?", (key,)).fetchone()
    if not row or not active(row):
        raise app.Problem("Webhook unavailable.", 404)
    return dict(row)
