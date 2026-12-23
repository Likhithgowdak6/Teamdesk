"""Teamdesk workspace, attendance, task and chat rules."""
import base64
import csv
import hashlib
from calendar import monthrange
import io
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import answers
import drafting
import updates
import visits
from answers import option, tappable

ZONE = timezone(timedelta(hours=5, minutes=30), "IST")
DEMO = os.getenv("TEAMDESK_MODE", "demo") == "demo"
WHATSAPP_PROVIDER = os.getenv("TEAMDESK_WHATSAPP_PROVIDER", "meta").strip().lower()
ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.getenv("TEAMDESK_DB", ROOT / "data" / ("demo.sqlite3" if DEMO else "workspace.sqlite3")))
WORKSPACE = ContextVar("teamdesk_workspace", default=None)
MANAGERS = {"owner", "manager"}
STATUSES = {"assigned", "started", "paused", "completed"}
TRANSITIONS = {
    "assigned": {"started", "completed"},
    "started": {"paused", "completed"},
    "paused": {"started", "completed"},
    "completed": set(),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT UNIQUE NOT NULL,
    role TEXT NOT NULL, job TEXT NOT NULL, last_message TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attendance (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id),
    day TEXT NOT NULL, clock_in TEXT NOT NULL, clock_out TEXT, auto INTEGER DEFAULT 0,
    UNIQUE(staff, day)
);
CREATE TABLE IF NOT EXISTS breaks (
    id INTEGER PRIMARY KEY, attendance INTEGER NOT NULL REFERENCES attendance(id),
    start TEXT NOT NULL, end TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, staff INTEGER NOT NULL REFERENCES staff(id),
    creator INTEGER NOT NULL REFERENCES staff(id), due TEXT, priority TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'assigned', created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_history (
    id INTEGER PRIMARY KEY, task INTEGER NOT NULL REFERENCES tasks(id),
    actor INTEGER NOT NULL REFERENCES staff(id), status TEXT NOT NULL, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_followups (task INTEGER PRIMARY KEY REFERENCES tasks(id));
CREATE TABLE IF NOT EXISTS daily_task_prompts (
    task INTEGER PRIMARY KEY REFERENCES tasks(id), day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_summaries (day TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS task_schedules (
    id INTEGER PRIMARY KEY REFERENCES tasks(id), cadence TEXT NOT NULL, next_due TEXT NOT NULL,
    anchor_day INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS attendance_leave (
    staff INTEGER NOT NULL REFERENCES staff(id), day TEXT NOT NULL, kind TEXT NOT NULL,
    PRIMARY KEY (staff, day)
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id),
    title TEXT NOT NULL, name_key TEXT NOT NULL, uploaded TEXT NOT NULL, content BLOB NOT NULL,
    UNIQUE(staff, name_key)
);
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), direction TEXT NOT NULL,
    paise INTEGER NOT NULL, description TEXT NOT NULL, day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), title TEXT NOT NULL,
    due TEXT NOT NULL, done INTEGER DEFAULT 0, notified INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), side TEXT NOT NULL,
    body TEXT NOT NULL, at TEXT NOT NULL, channel TEXT NOT NULL,
    sender INTEGER REFERENCES staff(id), delivery INTEGER REFERENCES outbox(id)
);
CREATE TABLE IF NOT EXISTS chat_reads (
    viewer INTEGER NOT NULL REFERENCES staff(id), staff INTEGER NOT NULL REFERENCES staff(id),
    last INTEGER NOT NULL, PRIMARY KEY (viewer, staff)
);
CREATE TABLE IF NOT EXISTS drafts (staff INTEGER PRIMARY KEY REFERENCES staff(id), data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbound (
    id TEXT PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id),
    kind TEXT NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL, done INTEGER DEFAULT 0,
    provider TEXT NOT NULL DEFAULT 'meta', connection_id TEXT
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), kind TEXT NOT NULL,
    body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER DEFAULT 0,
    next_try TEXT NOT NULL, detail TEXT, provider TEXT NOT NULL DEFAULT 'meta', request_key TEXT, connection_id TEXT
);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, client TEXT, creator INTEGER NOT NULL REFERENCES staff(id),
    created TEXT NOT NULL, archived TEXT
);
CREATE TABLE IF NOT EXISTS task_checklist (
    id INTEGER PRIMARY KEY AUTOINCREMENT, task INTEGER NOT NULL REFERENCES tasks(id), position INTEGER NOT NULL,
    title TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, changed_by INTEGER REFERENCES staff(id), changed_at TEXT
);
CREATE TABLE IF NOT EXISTS task_templates (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, title TEXT NOT NULL, description TEXT, priority TEXT NOT NULL,
    checklist TEXT NOT NULL, creator INTEGER NOT NULL REFERENCES staff(id), updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (key TEXT PRIMARY KEY, at TEXT NOT NULL, ref INTEGER);
CREATE TABLE IF NOT EXISTS visits (
    task INTEGER PRIMARY KEY REFERENCES tasks(id), place TEXT, stage TEXT NOT NULL DEFAULT 'planned', since TEXT,
    expected TEXT NOT NULL, asks INTEGER NOT NULL DEFAULT 0, asked TEXT, answered TEXT, confirmed TEXT, late TEXT, tell TEXT, given TEXT
);
CREATE TABLE IF NOT EXISTS updates (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), chat INTEGER REFERENCES chats(id), task INTEGER REFERENCES tasks(id),
    body TEXT NOT NULL, summary TEXT, sort TEXT NOT NULL, problem INTEGER NOT NULL DEFAULT 0, source TEXT, at TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0, tried TEXT
);
CREATE INDEX IF NOT EXISTS updates_sort ON updates(sort, id);
CREATE INDEX IF NOT EXISTS checklist_task ON task_checklist(task, position);
CREATE INDEX IF NOT EXISTS attendance_day ON attendance(day);
CREATE INDEX IF NOT EXISTS tasks_staff ON tasks(staff, status);
CREATE INDEX IF NOT EXISTS chats_staff ON chats(staff, id);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox(status, next_try);
"""

# Columns added since the first release. Each allows NULL or has a default, so older versions can still use the database.
ADDED_COLUMNS = (
    ("inbound", "provider", "TEXT NOT NULL DEFAULT 'meta'"), ("inbound", "connection_id", "TEXT"),
    ("outbox", "provider", "TEXT NOT NULL DEFAULT 'meta'"), ("outbox", "connection_id", "TEXT"),
    ("outbox", "request_key", "TEXT"), ("outbox", "task", "INTEGER"), ("outbox", "choices", "TEXT"),
    ("task_history", "note", "TEXT"), ("task_history", "kind", "TEXT"),
    ("chats", "sender", "INTEGER REFERENCES staff(id)"), ("chats", "delivery", "INTEGER REFERENCES outbox(id)"),
    ("tasks", "description", "TEXT"), ("tasks", "project", "INTEGER REFERENCES projects(id)"),
    ("tasks", "reviewer", "INTEGER REFERENCES staff(id)"), ("tasks", "review", "TEXT"),
    ("staff", "alerts", "TEXT"),
)

DEFAULTS = {
    "organization": "My workspace", "start": "09:30", "end": "18:30",
    "weekly_off": [6], "holidays": [], "auto_checkout": True,
    "daily_summary": True, "daily_followups": True,
    "morning_agenda": False, "agenda_time": "09:00", "remind_before": 0, "escalate_after": 0, "escalate_to": None,
}
REMIND_MINUTES = (0, 15, 30, 60, 120, 1440)
ESCALATE_HOURS = (0, 1, 4, 24, 48)


def now():
    return datetime.now(ZONE)


def stamp(at):
    return at.isoformat(timespec="seconds")


def sent_at(at, seconds):
    """When a message was written, if its provider says so. It may arrive much later."""
    try:
        return min(at, datetime.fromtimestamp(int(seconds), ZONE)) if int(seconds) > 10 ** 9 else at
    except (TypeError, ValueError, OSError, OverflowError):
        return at


def parse(value):
    return datetime.fromisoformat(value)


class Problem(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def connect():
    scope = WORKSPACE.get()
    db = sqlite3.connect(scope["database"] if scope else DATABASE, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def provider():
    scope = WORKSPACE.get()
    return scope["provider"] if scope else WHATSAPP_PROVIDER


def provider_option(name, default):
    scope = WORKSPACE.get()
    return scope["credentials"].get(name, "") if scope else default


def connection_id():
    scope = WORKSPACE.get()
    return scope.get("connection_id") if scope else None


@contextmanager
def transaction():
    db = connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def required(value, label, limit=150):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise Problem(f"{label} must contain 1 to {limit} characters.")
    return value.strip()


def phone(value):
    """Normalize an Indian mobile number to 91XXXXXXXXXX; a bare 10-digit number gets +91."""
    digits = re.sub(r"[\s().+-]", "", required(value, "Phone", 30))
    if digits.startswith("0091"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        digits = "91" + digits
    if not re.fullmatch(r"91[6-9]\d{9}", digits):
        raise Problem("Enter a 10-digit Indian mobile number.")
    return digits


def local_datetime(value):
    try:
        parsed = datetime.fromisoformat(value)
        if "T" not in value:
            raise ValueError
        return parsed.astimezone(ZONE) if parsed.tzinfo else parsed.replace(tzinfo=ZONE)
    except (TypeError, ValueError):
        raise Problem("Enter a valid date and time.") from None


def person(db, person_id):
    if type(person_id) is not int or not 0 < person_id < 2 ** 63:
        raise Problem("Choose a valid team member.")
    row = db.execute("SELECT id,name,phone,role,job FROM staff WHERE id=?", (person_id,)).fetchone()
    if row is None:
        raise Problem("Team member not found.", 404)
    return dict(row)


def required_id(value):
    if type(value) is not int:
        raise Problem("Open the task again before deciding.")
    return value


def manager(actor, owner_only=False):
    if actor["role"] not in ({"owner"} if owner_only else MANAGERS):
        raise Problem("You don’t have access to this action.", 403)


def get_settings(db):
    return DEFAULTS | {row["key"]: json.loads(row["value"]) for row in db.execute("SELECT * FROM settings")}


def set_settings(db, values):
    db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)", (
        (key, json.dumps(value)) for key, value in values.items()
    ))


def save_settings(db, actor, data):
    manager(actor, owner_only=True)
    organization = required(data.get("organization"), "Workspace name", 70)
    start, end = data.get("start"), data.get("end")
    if any(not isinstance(v, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", v) for v in (start, end)):
        raise Problem("Enter valid working hours.")
    if start >= end:
        raise Problem("End time must follow start time on the same day.")
    days, holidays = data.get("weekly_off"), data.get("holidays")
    if not isinstance(days, list) or any(type(day) is not int or day not in range(7) for day in days):
        raise Problem("Choose valid weekly days off.")
    try:
        if not isinstance(holidays, list) or len(holidays) > 365:
            raise ValueError
        holiday_days = sorted({date.fromisoformat(day).isoformat() for day in holidays})
    except (TypeError, ValueError):
        raise Problem("Enter holidays as YYYY-MM-DD dates.") from None
    settings = {
        "organization": organization, "start": start, "end": end, "weekly_off": sorted(set(days)),
        "holidays": holiday_days, "auto_checkout": data.get("auto_checkout") is True,
        "daily_summary": data.get("daily_summary", get_settings(db)["daily_summary"]) is True,
        "daily_followups": data.get("daily_followups", get_settings(db)["daily_followups"]) is True,
    }
    set_settings(db, settings)
    return settings


def save_notices(db, actor, data):
    """Choose the optional WhatsApp notices and who has agreed to receive them."""
    manager(actor, owner_only=True)
    agenda_time = data.get("agenda_time")
    if not isinstance(agenda_time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", agenda_time):
        raise Problem("Enter a valid time for the morning agenda.")
    before, after, target = data.get("remind_before"), data.get("escalate_after"), data.get("escalate_to")
    if type(before) is not int or before not in REMIND_MINUTES or type(after) is not int or after not in ESCALATE_HOURS:
        raise Problem("Choose one of the listed times.")
    recipients = data.get("recipients")
    if not isinstance(recipients, list) or len(recipients) > 1000:
        raise Problem("Choose who receives these notices.")
    agreed = {person(db, staff)["id"] for staff in recipients}
    for row in db.execute("SELECT id,name,alerts FROM staff").fetchall():
        if row["alerts"] == "off" and row["id"] in agreed:
            raise Problem(f"{row['name']} turned off WhatsApp messages. They can send “Start updates” to turn them back on.", 409)
        if row["alerts"] != "off":
            db.execute("UPDATE staff SET alerts=? WHERE id=?", ("on" if row["id"] in agreed else None, row["id"]))
    if target is not None:
        contact = person(db, target)
        manager_role(contact)
        if after and target not in agreed:
            raise Problem(f"Tick {contact['name']} as a recipient too, once they agree to get overdue alerts.")
    elif after:
        raise Problem("Choose who gets overdue alerts for tasks without a reviewer.")
    settings = {"morning_agenda": data.get("morning_agenda") is True, "agenda_time": agenda_time,
                "remind_before": before, "escalate_after": after, "escalate_to": target}
    set_settings(db, settings)
    return settings


def manager_role(member):
    if member["role"] not in MANAGERS:
        raise Problem(f"{member['name']} isn’t an owner or manager.")


def set_updates(db, actor, wanted, at):
    """Someone's own choice about automatic messages, which nobody else can override."""
    db.execute("UPDATE staff SET alerts=? WHERE id=?", ("on" if wanted else "off", actor["id"]))
    if wanted:
        return tappable("WhatsApp updates are on.", [option("Stop updates", "stop updates")],
                        "WhatsApp updates are on. Send “Stop updates” at any time to turn them off.")
    db.execute("UPDATE outbox SET status='blocked',detail='Recipient turned off updates.' "
               "WHERE staff=? AND status='pending' AND kind NOT IN ('reply','document')", (actor["id"],))
    ask = "WhatsApp updates are off. You’ll still get replies to your own messages."
    return tappable(ask, [option("Start updates", "start updates")], f"{ask} Send “Start updates” to turn them back on.")


def add_staff(db, actor, data):
    manager(actor)
    role = data.get("role", "employee")
    if role not in ("employee", "manager") or (role == "manager" and actor["role"] != "owner"):
        raise Problem("This role is unavailable.")
    try:
        cursor = db.execute("INSERT INTO staff(name,phone,role,job) VALUES (?,?,?,?)", (
            required(data.get("name"), "Name", 60), phone(data.get("phone")), role,
            required(data.get("job") or "Team member", "Job title", 60),
        ))
    except sqlite3.IntegrityError:
        raise Problem("That WhatsApp number is already registered.", 409) from None
    return person(db, cursor.lastrowid)


def log_chat(db, staff, side, body, at, channel, sender=None, delivery=None):
    return db.execute("INSERT INTO chats(staff,side,body,at,channel,sender,delivery) VALUES (?,?,?,?,?,?,?)", (
        staff, side, body, stamp(at), channel, sender, delivery,
    )).lastrowid


def queue_whatsapp(db, staff, kind, body, at, task=None):
    scope = WORKSPACE.get()
    if scope and not scope["credentials"]:
        return None
    return db.execute("INSERT INTO outbox(staff,kind,body,next_try,provider,connection_id,task,choices) VALUES (?,?,?,?,?,?,?,?)", (
        staff, kind, str(body), stamp(at), provider(), connection_id(), task, answers.encode(body),
    )).lastrowid


def reply_whatsapp(db, staff, body, at, document=None):
    text = body if len(body) <= 4000 else body[:4000]
    delivery = queue_whatsapp(db, staff, "document" if document else "reply", document or text, at)
    log_chat(db, staff, "bot", answers.shown(body) if delivery else str(body), at, "whatsapp", delivery=delivery)


def alerts(db, staff):
    """'on' if this person agreed to optional notices, 'off' if they opted out of every automatic message."""
    return db.execute("SELECT alerts FROM staff WHERE id=?", (staff,)).fetchone()["alerts"]


def notify(db, staff, kind, body, at, task=None):
    delivery = None if DEMO or alerts(db, staff) == "off" else queue_whatsapp(db, staff, kind, body, at, task)
    log_chat(db, staff, "bot", answers.shown(body) if delivery else str(body), at, "notice", delivery=delivery)


def once(db, key, at, ref=None):
    """Claim an event. The key is stored with whatever it triggers, so restarts and repeated ticks can't trigger it twice."""
    return db.execute("INSERT OR IGNORE INTO events VALUES (?,?,?)", (key, stamp(at), ref)).rowcount == 1


def cancel_reminders(db, task):
    """Drop reminders still waiting to be sent once a task changes, because they describe how it used to be."""
    db.execute("UPDATE outbox SET status='blocked',detail='The task changed before this was sent.' "
               "WHERE task=? AND status='pending'", (task,))


def conversation_roles(actor):
    """Owners can open every team member's conversation; managers only those of employees."""
    manager(actor)
    return ("manager", "employee") if actor["role"] == "owner" else ("employee",)


def conversations(db, actor):
    """List conversations by the latest message a person wrote; automatic replies don't count."""
    roles = conversation_roles(actor)
    return [dict(row) for row in db.execute(f"""
        SELECT s.id,s.name,s.job,s.phone,(SELECT max(id) FROM chats WHERE staff=s.id) AS last,c.side,substr(c.body,1,90) AS body,c.at,
            (SELECT count(*) FROM chats u WHERE u.staff=s.id AND u.side='user' AND u.id>COALESCE(
                (SELECT last FROM chat_reads WHERE viewer=? AND staff=s.id),0)) AS unread
        FROM staff s LEFT JOIN chats c ON c.id=(
            SELECT max(id) FROM chats WHERE staff=s.id AND (side='user' OR sender IS NOT NULL))
        WHERE s.role IN ({",".join("?" * len(roles))}) ORDER BY c.id IS NULL,c.id DESC,s.name
    """, (actor["id"], *roles))]


def conversation_member(db, actor, staff):
    roles = conversation_roles(actor)
    member = person(db, staff)
    if member["role"] not in roles:
        raise Problem("You don’t have access to this conversation.", 403)
    return member


def conversation(db, actor, staff):
    """Return a team member's latest messages, oldest first, and mark them read for this viewer."""
    member = conversation_member(db, actor, staff)
    messages = [dict(row) for row in db.execute("""
        SELECT * FROM (SELECT c.id,c.side,c.body,c.at,c.channel,s.name AS sender,o.status,o.choices
        FROM chats c LEFT JOIN staff s ON s.id=c.sender LEFT JOIN outbox o ON o.id=c.delivery
        WHERE c.staff=? ORDER BY c.id DESC LIMIT 200) ORDER BY id
    """, (member["id"],))]
    for message in messages:
        message["answers"] = answers.labels(message.pop("choices"))
    if messages:
        db.execute("INSERT OR REPLACE INTO chat_reads(viewer,staff,last) VALUES (?,?,?)",
                   (actor["id"], member["id"], messages[-1]["id"]))
    return messages


def send_message(db, actor, staff, message, at):
    member = conversation_member(db, actor, staff)
    message = required(message, "Message", 1200)
    if alerts(db, member["id"]) == "off":
        raise Problem(f"{member['name']} turned off WhatsApp messages. They can send “Start updates” to turn them back on.", 409)
    delivery = None if DEMO else queue_whatsapp(db, member["id"], "message", message, at)
    log_chat(db, member["id"], "bot", message, at, "team", sender=actor["id"], delivery=delivery)


def in_conversation(db, staff, at):
    """Whether someone wrote to this team member from the dashboard in the last day."""
    return db.execute("SELECT 1 FROM chats WHERE staff=? AND channel='team' AND at>? LIMIT 1",
                      (staff, stamp(at - timedelta(days=1)))).fetchone() is not None


def init(owner_name=None, owner_phone=None, organization=None):
    scope = WORKSPACE.get()
    database = scope["database"] if scope else DATABASE
    database.parent.mkdir(parents=True, exist_ok=True)
    db = connect()
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
    finally:
        db.close()
    with transaction() as db:
        for table, column, kind in ADDED_COLUMNS:
            if column not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        if db.execute("SELECT 1 FROM staff LIMIT 1").fetchone():
            return
        if DEMO and not scope:
            seed(db)
        else:
            db.execute("INSERT INTO staff(name,phone,role,job) VALUES (?,?,'owner','Workspace owner')", (
                required(owner_name or os.getenv("TEAMDESK_OWNER_NAME", "Workspace owner"), "Owner name", 60),
                phone(owner_phone or os.getenv("TEAMDESK_OWNER_PHONE")),
            ))
            set_settings(db, {"organization": organization or os.getenv("TEAMDESK_ORG", "My workspace")})


def seed(db):
    at = now()
    db.executemany("INSERT INTO staff(name,phone,role,job) VALUES (?,?,?,?)", [
        ("Likhith Gowda", "919000000001", "owner", "Workspace owner"),
        ("Ananya Rao", "919000000002", "manager", "Operations lead"),
        ("Rahul Sharma", "919000000003", "employee", "Product designer"),
        ("Meera Patel", "919000000004", "employee", "Client success"),
        ("Arjun Nair", "919000000005", "employee", "Developer"),
    ])
    for staff, minutes, ended in [(2, 150, False), (3, 105, False), (4, 200, True)]:
        start = max(at.replace(hour=0, minute=0, second=0), at - timedelta(minutes=minutes))
        end = max(start, at - timedelta(minutes=20)) if ended else None
        row = db.execute("INSERT INTO attendance(staff,day,clock_in,clock_out) VALUES (?,?,?,?)", (
            staff, at.date().isoformat(), stamp(start), stamp(end) if end else None,
        ))
        if staff == 3:
            db.execute("INSERT INTO breaks(attendance,start) VALUES (?,?)", (
                row.lastrowid, stamp(max(start, at - timedelta(minutes=12))),
            ))
    # Let demo participants try a full shift even when examining the app after hours.
    set_settings(db, {"auto_checkout": False, "weekly_off": []})
    examples = [
        ("Review homepage wireframes", 3, "high", "started", 2),
        ("Send follow-up to Acme team", 4, "normal", "assigned", 4),
        ("Update onboarding checklist", 5, "normal", "completed", 28),
        ("Prepare Friday client handoff", 2, "high", "assigned", 48),
    ]
    for title, staff, priority, status, hours in examples:
        task = make_task(db, person(db, 1), {
            "title": title, "staff": staff, "priority": priority, "due": stamp(at + timedelta(hours=hours)),
        }, at, announce=False)
        if status != "assigned":
            change_task(db, person(db, staff), task, status, at, announce=False)
    db.execute("INSERT INTO reminders(staff,title,due) VALUES (1,?,?)", (
        "Call the vendor about the new quote", stamp(at + timedelta(hours=2)),
    ))
    trips = [
        ("Sharma Residence", 3, "12 Hill Road, Bandra West", "Family portrait. Carry the backdrop stand.", -70, (("confirmed", 160), ("coming", 110), ("reached", 66), ("working", 58))),
        ("Acme product shoot", 5, "Unit 4, Sun Mill Compound", None, -45, (("coming", 80), ("reached", 44), ("working", 40), ("stopped", 12))),
        ("Lakeview Convention Hall", 4, None, "Check the stage and the power points before the wedding.", -30, ()),
        ("Patel engagement", 3, "Green Park Banquets", None, 240, (("confirmed", 100),)),
    ]
    for title, staff, place, description, due, steps in trips:
        task = make_task(db, person(db, 1), {"title": title, "staff": staff, "due": stamp(at + timedelta(minutes=due)), "visit": True, "place": place,
                                             "description": description}, at - timedelta(minutes=180), announce=False, repeated=True)
        for step, minutes in steps:
            visits.step(db, person(db, staff), task, step, at - timedelta(minutes=minutes))
        if not steps:
            db.execute("UPDATE visits SET asks=2,asked=? WHERE task=?", (stamp(at + timedelta(minutes=due)), task))
        if title == "Acme product shoot":
            visits.give_reason(db, person(db, staff), task, "Client asked to wait", at - timedelta(minutes=11))
    updates.save(db, 3, "Lights are set, first family is here. We need one more hour because two people are late", at - timedelta(minutes=35),
                 "work", "ai", summary="Lights are set. The shoot needs one more hour because two people are late.", problem=True)
    updates.save(db, 4, "Collected the album samples from the printer", at - timedelta(minutes=130), "work", "person")
    updates.save(db, 5, "Hi, how are you doing? My day was good", at - timedelta(minutes=150), "chat", "ai")
    updates.save(db, 4, "The hall manager called about tomorrow", at - timedelta(minutes=20), "unsure", "ai")


def off_day(day, settings):
    return day.weekday() in settings["weekly_off"] or day.isoformat() in settings["holidays"]


def finish_attendance(db, attendance, at, automatic=False):
    value = stamp(at)
    db.execute("UPDATE breaks SET end=? WHERE attendance=? AND end IS NULL", (value, attendance))
    db.execute("UPDATE attendance SET clock_out=?,auto=? WHERE id=?", (value, int(automatic), attendance))


def current_attendance(db, staff, at):
    row = db.execute("SELECT * FROM attendance WHERE staff=? AND (day=? OR clock_out IS NULL) ORDER BY day DESC LIMIT 1", (
        staff, at.date().isoformat(),
    )).fetchone()
    return dict(row) if row else None


def attendance_action(db, actor, action, at):
    row = current_attendance(db, actor["id"], at)
    if action == "check in":
        settings = get_settings(db)
        if row:
            raise Problem("You already have an attendance record for this shift.")
        if off_day(at.date(), settings):
            raise Problem("Today is a scheduled day off.")
        if settings["auto_checkout"] and at.time() >= time.fromisoformat(settings["end"]):
            raise Problem("Today’s shift has ended.")
        db.execute("INSERT INTO attendance(staff,day,clock_in) VALUES (?,?,?)", (
            actor["id"], at.date().isoformat(), stamp(at),
        ))
        return f"Checked in at {at:%I:%M %p} IST."
    if not row or row["clock_out"]:
        raise Problem("Check in before using this command.")
    active_break = db.execute("SELECT id FROM breaks WHERE attendance=? AND end IS NULL", (row["id"],)).fetchone()
    if action == "start break":
        if active_break:
            raise Problem("Your break is already running.")
        db.execute("INSERT INTO breaks(attendance,start) VALUES (?,?)", (row["id"], stamp(at)))
        return "Break started. Send “back from break” when you return."
    if action == "end break":
        if not active_break:
            raise Problem("You’re currently working.")
        db.execute("UPDATE breaks SET end=? WHERE id=?", (stamp(at), active_break["id"]))
        return "Break ended. Work time has resumed."
    finish_attendance(db, row["id"], at)
    return f"Checked out at {at:%I:%M %p} IST."


def attendance_records(db, actor, start, end, at, staff=None):
    filters = ["a.day BETWEEN ? AND ?"]
    args = [start, end]
    target = staff if actor["role"] in MANAGERS else actor["id"]
    if target is not None:
        filters.append("a.staff=?")
        args.append(target)
    query = """
        SELECT a.*,s.name, s.job, b.id AS break_id, b.start AS break_start, b.end AS break_end
        FROM attendance a JOIN staff s ON s.id=a.staff
        LEFT JOIN breaks b ON a.id=b.attendance
        WHERE """ + " AND ".join(filters) + " ORDER BY a.day DESC,s.name,a.id,b.id"
    records = {}
    for row in db.execute(query, args):
        if row["id"] not in records:
            record = dict(row)
            for field in ("break_id", "break_start", "break_end"):
                record.pop(field)
            record["break_seconds"] = 0
            record["status"] = "checked out" if row["clock_out"] else "working"
            records[row["id"]] = record
        record = records[row["id"]]
        if row["break_start"]:
            break_end = parse(row["break_end"] or row["clock_out"]) if row["break_end"] or row["clock_out"] else at
            record["break_seconds"] += max(0, (break_end - parse(row["break_start"])).total_seconds())
            if not row["break_end"] and not row["clock_out"]:
                record["status"] = "on break"
    for record in records.values():
        elapsed = (parse(record["clock_out"]) if record["clock_out"] else at) - parse(record["clock_in"])
        record["worked_minutes"] = max(0, int((elapsed.total_seconds() - record.pop("break_seconds")) / 60))
    return list(records.values())


def record_leave(db, actor, data):
    manager(actor)
    member = person(db, data.get("staff"))
    if actor["role"] != "owner" and member["role"] == "owner":
        raise Problem("Only the owner can change their attendance classification.", 403)
    try:
        day = date.fromisoformat(data.get("day")).isoformat()
    except (TypeError, ValueError):
        raise Problem("Choose a valid date.") from None
    kind = data.get("kind")
    if kind not in ("leave", "half day", "short leave", "clear"):
        raise Problem("Choose a valid attendance classification.")
    if kind == "clear":
        db.execute("DELETE FROM attendance_leave WHERE staff=? AND day=?", (member["id"], day))
    else:
        db.execute("INSERT OR REPLACE INTO attendance_leave VALUES (?,?,?)", (member["id"], day, kind))


def attendance_totals(db, actor, start, end, at, target=None, records=None):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    settings = get_settings(db)
    scope = target if actor["role"] in MANAGERS else actor["id"]
    members = db.execute("SELECT id,name FROM staff WHERE ? IS NULL OR id=? ORDER BY name", (scope, scope))
    totals = {row["id"]: dict(row) | {"present": 0, "half_day": 0, "short_leave": 0, "leave": 0,
                                     "absent": 0, "shifts": 0, "worked_minutes": 0} for row in members}
    if records is None:
        records = attendance_records(db, actor, start, end, at, target)
    shifts = {(row["staff"], row["day"]): row for row in records}
    marks = {(row["staff"], row["day"]): row["kind"] for row in db.execute(
        "SELECT * FROM attendance_leave WHERE day BETWEEN ? AND ? AND (? IS NULL OR staff=?)",
        (start, end, scope, scope))}
    history = {row["staff"]: date.fromisoformat(row["first"]) for row in db.execute(
        "SELECT staff,min(day) AS first FROM attendance WHERE ? IS NULL OR staff=? GROUP BY staff", (scope, scope))}
    today_closed = at.time() >= time.fromisoformat(settings["end"])
    for member, result in totals.items():
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            key = (member, day.isoformat())
            shift, mark = shifts.get(key), marks.get(key)
            if shift:
                result["shifts"] += 1
                result["worked_minutes"] += shift["worked_minutes"]
            if mark:
                result[mark.replace(" ", "_")] += 1
            elif shift:
                result["present"] += 1
            elif (member in history and day >= history[member] and not off_day(day, settings)
                  and (day < at.date() or (day == at.date() and today_closed))):
                result["absent"] += 1
        result["average_minutes"] = result["worked_minutes"] // max(1, result["shifts"])
    return list(totals.values())


def optional_text(value, label, limit):
    return required(value, label, limit) if isinstance(value, str) and value.strip() else None


def clean_priority(value):
    if value not in ("low", "normal", "high"):
        raise Problem("Choose a valid priority.")
    return value


def clean_checklist(items):
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > 50:
        raise Problem("A checklist can have up to 50 items.")
    return [required(item, "Each checklist item", 200) for item in items]


def get_project(db, project_id):
    if type(project_id) is not int or not 0 < project_id < 2 ** 63:
        raise Problem("Choose a valid project.")
    row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None:
        raise Problem("Project not found.", 404)
    return row


def open_project(db, project_id, current=None):
    """A project that can take new work. A task already in an archived project may stay there."""
    if project_id is None:
        return None
    project = get_project(db, project_id)
    if project["archived"] and project["id"] != current:
        raise Problem(f"{project['name']} is archived. Choose an active project.")
    return project["id"]


def eligible_reviewer(db, reviewer, assignee):
    if reviewer is None:
        return None
    member = person(db, reviewer)
    manager_role(member)
    if member["id"] == assignee:
        raise Problem(f"{member['name']} is doing this task, so someone else needs to review it.")
    return member["id"]


def record(db, task, actor, status, at, kind=None, note=None):
    """Add to a task's history. Rows without a note mark status, which is what active time is measured from."""
    db.execute("INSERT INTO task_history(task,actor,status,at,kind,note) VALUES (?,?,?,?,?,?)",
               (task, actor["id"], status, stamp(at), kind, note))


def when(value):
    return f"{parse(value):%d %b, %I:%M %p} IST"


def task_options(db, actor, task_id):
    """What this person can do next with a task, by tapping. WhatsApp shows three buttons at once."""
    task = get_task(db, actor, task_id)
    number = task["id"]
    done, items = checklist_progress(db, number)
    checklist = [option(f"Checklist ({done} of {items})", f"task {number} checklist")] if items else []
    if task["review"] == "pending" and task["reviewer"] == actor["id"]:
        return review_options(db, task) + checklist
    visit = visits.find(db, number)
    if visit:
        return visits.options(visit) if task["staff"] == actor["id"] else []
    if task["review"] == "pending" or task["status"] == "completed" or task["staff"] != actor["id"]:
        return []
    move = {"assigned": ("Start", "started"), "started": ("Pause", "paused"), "paused": ("Resume", "started")}[task["status"]]
    third = checklist if done < items else [option("Write an update", f"task {number} update")]
    return [option(move[0], f"task {number} {move[1]}"), finish_option(task), *third]


def finish_option(task):
    return option("Send for review" if task["reviewer"] else "Done", f"task {task['id']} done")


def review_options(db, task):
    seen = submission(db, task["id"])["id"]
    return [option("Approve", f"approve task {task['id']}", seen=seen),
            option("Request changes", f"request changes on task {task['id']}", seen=seen)]


def noun(db, task_id):
    return "visit" if db.execute("SELECT 1 FROM visits WHERE task=?", (task_id,)).fetchone() else "task"


def with_task(db, actor, text, task_id):
    return tappable(text, task_options(db, actor, task_id))


def progress_message(db, task, ask, text):
    """A question about how a task is going, which can be answered without typing."""
    task = db.execute("SELECT * FROM tasks WHERE id=?", (task["id"],)).fetchone()
    number = f"task {task['id']}"
    going = option("Start now", f"{number} started") if task["status"] == "assigned" else option(
        "Still working on it", f"{number} update Still working on it")
    return tappable(ask, [finish_option(task), going, option("I need help", f"{number} update I need help with this")], text)


def open_a_task(db, actor, text, tasks):
    """List tasks to open. A single one offers what can be done with it straight away."""
    if len(tasks) == 1:
        return with_task(db, actor, text, tasks[0]["id"])
    return tappable(text, [option(f"#{task['id']} {task['title']}", f"task {task['id']}") for task in tasks[:10]], short="Open a task")


def assignment_text(db, task_id, at, intro=""):
    if noun(db, task_id) == "visit":
        return visits.assignment_text(db, task_id, at, intro)
    task = db.execute("SELECT t.*,p.name AS project_name FROM tasks t LEFT JOIN projects p ON p.id=t.project WHERE t.id=?",
                      (task_id,)).fetchone()
    items = db.execute("SELECT count(*) FROM task_checklist WHERE task=?", (task_id,)).fetchone()[0]
    text = f"{intro}Task #{task_id}: {task['title']}."
    if task["project_name"]:
        text += f" Project: {task['project_name']}."
    if task["due"]:
        text += f" Due {when(task['due'])}."
    text += f"\n{task['description'][:600]}\n" if task["description"] else " "
    ask = text
    if items:
        text += f"Send “task {task_id} checklist” to see its {items} checklist item{'' if items == 1 else 's'}. "
    return tappable(ask, task_options(db, person(db, task["staff"]), task_id), text + f"Reply “task {task_id} started” with your update.",
                    f"Task #{task_id}: choose an answer")


def make_task(db, actor, data, at, announce=True, repeated=False):
    manager(actor)
    request = data.get("request")
    if request is not None:
        request = f"request:{actor['id']}:{required(request, 'Request', 64)}"
        earlier = db.execute("SELECT ref FROM events WHERE key=?", (request,)).fetchone()
        if earlier:
            return earlier["ref"]
    title = required(data.get("title"), "Task", 150)
    assignee = person(db, data.get("staff"))
    due = stamp(local_datetime(data["due"])) if data.get("due") else None
    priority = clean_priority(data.get("priority", "normal"))
    description = optional_text(data.get("description"), "Instructions", 2000)
    project = open_project(db, data.get("project"))
    reviewer = eligible_reviewer(db, data.get("reviewer"), assignee["id"])
    checklist = clean_checklist(data.get("checklist"))
    visit = data.get("visit") is True
    place = visits.clean_place(data.get("place")) if visit else None
    if visit and not due:
        raise Problem("Choose when they should reach the client.")
    if visit and not repeated and parse(due) <= at - timedelta(minutes=5):
        raise Problem("Choose a time that hasn’t passed yet.")
    repeat = data.get("repeat") or None
    if repeat and (repeat not in ("daily", "weekly", "monthly") or not due or parse(due) <= at):
        raise Problem("Recurring tasks need a future deadline and a daily, weekly, or monthly schedule.")
    row = db.execute("INSERT INTO tasks(title,staff,creator,due,priority,created,description,project,reviewer) VALUES (?,?,?,?,?,?,?,?,?)", (
        title, assignee["id"], actor["id"], due, priority, stamp(at), description, project, reviewer,
    ))
    task_id = row.lastrowid
    record(db, task_id, actor, "assigned", at)
    if visit:
        visits.add(db, task_id, place, due)
    db.executemany("INSERT INTO task_checklist(task,position,title) VALUES (?,?,?)",
                   ((task_id, position, item) for position, item in enumerate(checklist)))
    if repeat:
        due_at = parse(due)
        db.execute("INSERT INTO task_schedules(id,cadence,next_due,anchor_day) VALUES (?,?,?,?)",
                   (task_id, repeat, stamp(next_repeat(due_at, repeat, due_at.day)), due_at.day))
    if request:
        once(db, request, at, task_id)
    if announce:
        notify(db, assignee["id"], "task", assignment_text(db, task_id, at), at)
    return task_id


def next_repeat(due, cadence, anchor_day):
    if cadence in ("daily", "weekly"):
        return due + timedelta(days=1 if cadence == "daily" else 7)
    year, month = (due.year + 1, 1) if due.month == 12 else (due.year, due.month + 1)
    return due.replace(year=year, month=month, day=min(anchor_day, monthrange(year, month)[1]))


def stop_repeating(db, actor, task_id):
    manager(actor)
    task = get_task(db, actor, task_id)
    db.execute("UPDATE task_schedules SET active=0 WHERE id=?", (task["id"],))


def recurring_tasks(db, at, settings):
    rows = db.execute("""
        SELECT t.*,s.cadence,s.next_due,s.anchor_day,v.task AS visit,v.place FROM task_schedules s
        JOIN tasks t ON t.id=s.id LEFT JOIN visits v ON v.task=t.id WHERE s.active=1 AND s.next_due<=?
    """, (stamp(datetime.combine(at.date(), time.max, ZONE)),)).fetchall()
    for row in rows:
        due = parse(row["next_due"])
        while due.date() < at.date():
            due = next_repeat(due, row["cadence"], row["anchor_day"])
        begin = datetime.combine(due.date(), time.fromisoformat(settings["start"]), ZONE)
        if row["visit"]:
            begin = min(begin, due - timedelta(hours=2))  # An early visit can't wait for the office to open.
        if due.date() == at.date() and at >= begin:
            project = db.execute("SELECT id FROM projects WHERE id=? AND archived IS NULL", (row["project"],)).fetchone()
            make_task(db, person(db, row["creator"]), {
                "title": row["title"], "staff": row["staff"], "priority": row["priority"], "due": stamp(due),
                "description": row["description"], "project": project["id"] if project else None, "reviewer": row["reviewer"],
                "checklist": [item["title"] for item in checklist_items(db, row["id"])],
                "visit": bool(row["visit"]), "place": row["place"],
            }, at, repeated=True)
            due = next_repeat(due, row["cadence"], row["anchor_day"])
        db.execute("UPDATE task_schedules SET next_due=? WHERE id=?", (stamp(due), row["id"]))


def get_task(db, actor, task_id):
    if isinstance(task_id, str) and re.fullmatch(r"[1-9]\d{0,17}", task_id):
        task_id = int(task_id)
    if type(task_id) is not int or not 0 < task_id < 2 ** 63:
        raise Problem("Choose a valid task.")
    task = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if task is None or (actor["role"] not in MANAGERS and task["staff"] != actor["id"]):
        raise Problem("Task not found.", 404)
    return task


def change_task(db, actor, task_id, status, at, announce=True):
    """Move a task to another status. Returns "review" when finishing it sends it to a reviewer instead."""
    task = get_task(db, actor, task_id)
    if task["review"] == "pending":
        if status == "completed" and task["reviewer"] != actor["id"]:
            return "review"
        raise Problem(f"Task #{task['id']} is waiting for review. Approve it or request changes first." if task["reviewer"] == actor["id"]
                      else f"Task #{task['id']} is waiting for review.", 409)
    if status == task["status"]:
        return None
    visit = visits.find(db, task["id"])
    if visit and visit["stage"] not in ("leaving", *visits.CLOSED):
        visits.step(db, actor, task["id"], {"started": "working", "paused": "stopped", "completed": "finished"}.get(status), at)
        return "review" if get_task(db, actor, task["id"])["review"] == "pending" else None
    if status not in TRANSITIONS[task["status"]]:
        raise Problem(f"This task cannot move from {task['status']} to {status}.")
    if status == "completed":
        cancel_reminders(db, task["id"])
        if task["reviewer"]:
            submit_review(db, actor, task, at)
            return "review"
    db.execute("UPDATE tasks SET status=? WHERE id=?", (status, task["id"]))
    record(db, task["id"], actor, status, at)
    if announce and task["creator"] != actor["id"]:
        notify(db, task["creator"], "task_update", f"Task #{task['id']}: {task['title']} · {status} by {actor['name']}.", at)
    return None


def submit_review(db, actor, task, at):
    # Work has stopped, so a running timer stops too. The task isn't completed until the reviewer approves it.
    status = "paused" if task["status"] == "started" else task["status"]
    db.execute("UPDATE tasks SET status=?,review='pending' WHERE id=?", (status, task["id"]))
    record(db, task["id"], actor, status, at, "submitted")
    if task["reviewer"] != actor["id"]:
        notify(db, task["reviewer"], "task_review", review_text(db, task, actor["name"]), at, task["id"])


def review_text(db, task, sender):
    done, items = checklist_progress(db, task["id"])
    progress = f" Checklist: {done} of {items} done." if items else ""
    ask = f"Task #{task['id']}: {task['title']} is ready for your review, from {sender}.{progress}"
    return tappable(ask, [*review_options(db, task), option("Details", f"task {task['id']}")],
                    f"{ask} Reply “Approve task {task['id']}”, or “Request changes on task {task['id']}:” followed by what to change.")


def submission(db, task_id):
    """The latest time a task was sent for review. Its history ID identifies exactly what a reviewer is deciding on."""
    return db.execute("SELECT id,at FROM task_history WHERE task=? AND kind='submitted' ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()


def task_to_review(db, actor, task_id, seen=None, sent=None):
    """Check that this person can decide on this task now. `seen` and `sent` say which submission they were looking at."""
    task = get_task(db, actor, task_id)
    number = f"Task #{task['id']}"
    if not task["reviewer"]:
        raise Problem(f"{number} doesn’t need a review.", 409)
    if task["reviewer"] != actor["id"] or actor["role"] not in MANAGERS:
        raise Problem(f"Only {person(db, task['reviewer'])['name']} can review task #{task['id']}.", 403)
    if task["review"] != "pending":
        raise Problem(f"{number} is already approved." if task["review"] == "approved" else f"{number} isn’t waiting for review.", 409)
    latest = submission(db, task["id"])
    if (seen is not None and seen != latest["id"]) or (sent is not None and sent < parse(latest["at"])):
        raise Problem(f"{number} was sent for review again after that. Check the latest version, then decide.", 409)
    return task


def decide_review(db, actor, task_id, decision, at, note=None, seen=None, sent=None):
    task = task_to_review(db, actor, task_id, seen, sent)
    if decision == "approve":
        db.execute("UPDATE tasks SET status='completed',review='approved' WHERE id=?", (task["id"],))
        record(db, task["id"], actor, "completed", at, "approved")
        people = {task["staff"], task["creator"]} - {actor["id"]}
        message = f"Task #{task['id']}: {task['title']} was approved by {actor['name']} and is complete."
    elif decision == "changes":
        note = required(note, "What to change", 500)
        db.execute("UPDATE tasks SET review='changes' WHERE id=?", (task["id"],))
        record(db, task["id"], actor, task["status"], at, "changes", note)
        people = {task["staff"]}
        ask = f"{actor['name']} asked for changes on task #{task['id']}: {task['title']}.\n{note}"
        message = tappable(ask, task_options(db, person(db, task["staff"]), task["id"]),
                           f"{ask}\nReply “task {task['id']} started” when you pick it up and “task {task['id']} done” to send it back.",
                           f"Task #{task['id']}: choose an answer")
    else:
        raise Problem("Choose approve or request changes.")
    for member in sorted(people):
        notify(db, member, "task_update", message, at)


def reassign_task(db, actor, task_id, staff, at, expected=None):
    """Hand an open task to someone else. `expected` is who the manager believed was doing it."""
    manager(actor)
    task = get_task(db, actor, task_id)
    previous, member = person(db, task["staff"]), person(db, staff)
    if task["status"] == "completed":
        raise Problem("This task is already complete.", 409)
    if expected is not None and expected != previous["id"]:
        raise Problem(f"Task #{task['id']} now belongs to {previous['name']}. Check it, then try again.", 409)
    if member["id"] == previous["id"]:
        raise Problem(f"Task #{task['id']} is already assigned to {member['name']}.", 409)
    if task["review"] == "pending":
        raise Problem(f"{previous['name']}’s work on task #{task['id']} is waiting for review. Approve it or request changes first.", 409)
    if task["reviewer"] == member["id"]:
        raise Problem(f"{member['name']} reviews this task. Edit the task to choose another reviewer first.")
    status = task["status"]
    if status == "started":
        # Time already recorded stays with the task and only runs again once the new person starts.
        status = "paused"
        record(db, task["id"], actor, status, at)
    visits.hand_over(db, task["id"], at)
    db.execute("UPDATE tasks SET staff=?,status=? WHERE id=?", (member["id"], status, task["id"]))
    record(db, task["id"], actor, status, at, "reassigned", f"{previous['name']} → {member['name']}")
    cancel_reminders(db, task["id"])
    notify(db, member["id"], "task", assignment_text(db, task["id"], at, f"{actor['name']} gave you this {noun(db, task['id'])}. "), at)
    others = {previous["id"], task["creator"]} - {actor["id"], member["id"]}
    for other in sorted(others):
        notify(db, other, "task_update", f"Task #{task['id']}: {task['title']} moved from {previous['name']} to {member['name']}."
               + (" You don’t need to do anything more on it." if other == previous["id"] else ""), at)
    return member


def edit_task(db, actor, data, at):
    """Change an open task's details. Only the fields present in `data` change."""
    manager(actor)
    task = get_task(db, actor, data.get("id"))
    if task["status"] == "completed":
        raise Problem("This task is already complete.", 409)
    values, changes = {}, []

    def change(column, value, description):
        if value != task[column]:
            values[column] = value
            changes.append(description)

    if "title" in data:
        title = required(data["title"], "Task", 150)
        change("title", title, f"Name: {title}")
    if "description" in data:
        change("description", optional_text(data["description"], "Instructions", 2000), "Instructions updated")
    if "priority" in data:
        priority = clean_priority(data["priority"])
        change("priority", priority, f"Priority: {priority}")
    if "project" in data:
        project = open_project(db, data["project"], task["project"])
        change("project", project, f"Project: {get_project(db, project)['name']}" if project else "Removed from its project")
    visit = visits.find(db, task["id"])
    if "due" in data:
        due = stamp(local_datetime(data["due"])) if data["due"] else None
        if (due or "")[:16] != (task["due"] or "")[:16]:  # A form only sends minutes.
            if visit and not (due and parse(due) > at):
                raise Problem("Choose a time that hasn’t passed yet.")
            change("due", due, f"{'New time' if visit else 'Deadline'}: {when(due)}" if due else "Deadline removed")
    if visit and "place" in data:
        place = visits.clean_place(data["place"])
        if place != visit["place"]:
            visits.change(db, visit, place=place)
            changes.append(f"Address: {place}" if place else "Address removed")
    if "reviewer" in data:
        reviewer = eligible_reviewer(db, data["reviewer"], task["staff"])
        change("reviewer", reviewer, f"Reviewer: {person(db, reviewer)['name']}" if reviewer else "Review no longer needed")
    checklist_changed = "checklist" in data and replace_checklist(db, task["id"], data["checklist"], data.get("known"))
    if checklist_changed:
        changes.append("Checklist updated")
    if not changes:
        return
    if "due" in values:
        # The nudge at the old deadline is settled; a new deadline gets its own, once.
        if db.execute("DELETE FROM task_followups WHERE task=?", (task["id"],)).rowcount:
            once(db, f"due:{task['id']}:{task['due']}", at)
        if values["due"] and parse(values["due"]) <= at:
            db.execute("INSERT INTO task_followups(task) VALUES (?)", (task["id"],))
        cancel_reminders(db, task["id"])
        if visit:
            visits.reschedule(db, task["id"], values["due"], at)
    if "reviewer" in values:
        db.execute("UPDATE outbox SET status='blocked',detail='The task changed before this was sent.' "
                   "WHERE task=? AND kind='task_review' AND status='pending'", (task["id"],))
        if not values["reviewer"]:
            values["review"] = None
    if values:
        db.execute(f"UPDATE tasks SET {','.join(column + '=?' for column in values)} WHERE id=?", (*values.values(), task["id"]))
    summary = ". ".join(changes)
    record(db, task["id"], actor, task["status"], at, "edited", summary)
    if task["staff"] != actor["id"]:
        notify(db, task["staff"], "task_update", with_task(db, person(db, task["staff"]), f"{actor['name']} updated {noun(db, task['id'])} #{task['id']}: "
                                                           f"{values.get('title', task['title'])}. {summary}.", task["id"]), at)
    if values.get("reviewer") not in (None, actor["id"]) and task["review"] == "pending":
        notify(db, values["reviewer"], "task_review", review_text(db, task, person(db, task["staff"])["name"]), at, task["id"])


def checklist_items(db, task_id):
    return [dict(row) for row in db.execute("SELECT c.id,c.title,c.done,c.changed_at,s.name AS changed_by FROM task_checklist c "
                                           "LEFT JOIN staff s ON s.id=c.changed_by WHERE c.task=? ORDER BY c.position,c.id", (task_id,))]


def checklist_progress(db, task_id):
    return tuple(db.execute("SELECT COALESCE(sum(done),0),count(*) FROM task_checklist WHERE task=?", (task_id,)).fetchone())


def replace_checklist(db, task_id, items, known):
    """Save an edited list of {id, title} rows in order. Rows that keep their ID keep their tick."""
    current = {item["id"]: item["title"] for item in checklist_items(db, task_id)}
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise Problem("Send the checklist as a list of items.")
    titles = clean_checklist([item.get("title") for item in items])
    ids = [item.get("id") for item in items]
    kept = [item for item in ids if item is not None]
    if any(type(item) is not int for item in kept) or known != list(current) or len(kept) != len(set(kept)) or not set(kept) <= set(current):
        raise Problem("Someone else changed this checklist. Close this and open the task again.", 409)
    if kept == ids and list(zip(ids, titles)) == list(current.items()):
        return False
    db.executemany("DELETE FROM task_checklist WHERE id=?", ((item,) for item in set(current) - set(kept)))
    for position, (item, title) in enumerate(zip(ids, titles)):
        if item is None:
            db.execute("INSERT INTO task_checklist(task,position,title) VALUES (?,?,?)", (task_id, position, title))
        else:
            db.execute("UPDATE task_checklist SET position=?,title=? WHERE id=?", (position, title, item))
    return True


def check_item(db, actor, task_id, item_id, done, at):
    """Tick or untick one item. Only the person doing the task can, and it never changes the task's status."""
    task = get_task(db, actor, task_id)
    if task["staff"] != actor["id"]:
        raise Problem("Only the person assigned to this task can tick its checklist.", 403)
    if task["status"] == "completed":
        raise Problem("This task is already complete.", 409)
    if type(done) is not bool or type(item_id) is not int:
        raise Problem("Choose a checklist item.")
    item = db.execute("SELECT * FROM task_checklist WHERE id=? AND task=?", (item_id, task["id"])).fetchone()
    if item is None:
        raise Problem("That checklist item was removed. Open the task again.", 404)
    if bool(item["done"]) != done:
        db.execute("UPDATE task_checklist SET done=?,changed_by=?,changed_at=? WHERE id=?", (int(done), actor["id"], stamp(at), item["id"]))
        record(db, task["id"], actor, task["status"], at, "checklist", f"{'Ticked' if done else 'Unticked'}: {item['title']}")
    return item["title"]


def save_project(db, actor, data, at):
    manager(actor)
    name = required(data.get("name"), "Project name", 80)
    client = optional_text(data.get("client"), "Client", 80)
    project = get_project(db, data["id"]) if data.get("id") is not None else None
    for row in db.execute("SELECT id,name,client FROM projects WHERE archived IS NULL"):
        same = row["name"].casefold() == name.casefold() and (row["client"] or "").casefold() == (client or "").casefold()
        if same and (project is None or row["id"] != project["id"]):
            raise Problem("There is already a project with that name" + (" for that client." if client else "."), 409)
    if project:
        db.execute("UPDATE projects SET name=?,client=? WHERE id=?", (name, client, project["id"]))
        return project["id"]
    return db.execute("INSERT INTO projects(name,client,creator,created) VALUES (?,?,?,?)", (name, client, actor["id"], stamp(at))).lastrowid


def archive_project(db, actor, data, at):
    manager(actor)
    project = get_project(db, data.get("id"))
    if data.get("archived") is True:
        db.execute("UPDATE projects SET archived=COALESCE(archived,?) WHERE id=?", (stamp(at), project["id"]))
    else:
        db.execute("UPDATE projects SET archived=NULL WHERE id=?", (project["id"],))
        save_project(db, actor, {"id": project["id"], "name": project["name"], "client": project["client"]}, at)


def project_records(db, actor):
    manager(actor)
    return [dict(row) for row in db.execute("""
        SELECT p.id,p.name,p.client,p.archived,count(t.id) AS tasks,
            COALESCE(sum(t.status!='completed'),0) AS open,COALESCE(sum(r.active),0) AS repeating
        FROM projects p LEFT JOIN tasks t ON t.project=p.id LEFT JOIN task_schedules r ON r.id=t.id
        GROUP BY p.id ORDER BY p.archived IS NOT NULL,COALESCE(p.client,'') COLLATE NOCASE,p.name COLLATE NOCASE
    """)]


def get_template(db, actor, template_id):
    manager(actor)
    row = db.execute("SELECT * FROM task_templates WHERE id=?", (template_id,)).fetchone() if type(template_id) is int else None
    if row is None:
        raise Problem("Template not found.", 404)
    return row


def save_template(db, actor, data, at):
    manager(actor)
    current = get_template(db, actor, data["id"]) if data.get("id") is not None else None
    values = {"name": required(data.get("name"), "Template name", 80), "title": required(data.get("title"), "Task", 150),
              "description": optional_text(data.get("description"), "Instructions", 2000),
              "priority": clean_priority(data.get("priority", "normal")),
              "checklist": json.dumps(clean_checklist(data.get("checklist")), ensure_ascii=False), "updated": stamp(at)}
    for row in db.execute("SELECT id,name FROM task_templates"):
        if row["name"].casefold() == values["name"].casefold() and (current is None or row["id"] != current["id"]):
            raise Problem("There is already a template with that name.", 409)
    if current:
        db.execute(f"UPDATE task_templates SET {','.join(column + '=?' for column in values)} WHERE id=?", (*values.values(), current["id"]))
        return current["id"]
    return db.execute(f"INSERT INTO task_templates(creator,{','.join(values)}) VALUES (?,?,?,?,?,?,?)",
                      (actor["id"], *values.values())).lastrowid


def delete_template(db, actor, template_id):
    db.execute("DELETE FROM task_templates WHERE id=?", (get_template(db, actor, template_id)["id"],))


def template_records(db, actor):
    manager(actor)
    return [dict(row) | {"checklist": json.loads(row["checklist"])} for row in db.execute(
        "SELECT id,name,title,description,priority,checklist FROM task_templates ORDER BY name COLLATE NOCASE")]


def task_note(db, actor, task_id, note, at):
    task = get_task(db, actor, task_id)
    if closed_to_notes(db, task):
        raise Problem("This task is already complete.")
    note = required(note, "Progress update", 500)
    db.execute("INSERT INTO task_history(task,actor,status,at,note) VALUES (?,?,?,?,?)",
               (task["id"], actor["id"], task["status"], stamp(at), note))
    updates.from_task(db, task, actor, note, at)
    if task["staff"] == actor["id"]:
        visits.replied(db, actor["id"], at)
    if task["creator"] != actor["id"]:
        notify(db, task["creator"], "task_update", f"{noun(db, task['id']).capitalize()} #{task['id']} update from {actor['name']}: {note}", at)


def closed_to_notes(db, task):
    """A finished visit still takes updates until the person is back."""
    visit = visits.find(db, task["id"])
    return not visits.going(visit) if visit else task["status"] == "completed"


def task_minutes(history, at):
    seconds = 0
    started = None
    for event in history:
        if event["note"] is not None:
            continue
        instant = parse(event["at"])
        if started is not None:
            seconds += max(0, (instant - started).total_seconds())
        started = instant if event["status"] == "started" else None
    if started is not None:
        seconds += max(0, (at - started).total_seconds())
    return int(seconds / 60)


def task_history(db, actor, task_id):
    task = get_task(db, actor, task_id)
    return [dict(row) for row in db.execute("""
        SELECT h.status,h.at,h.kind,h.note,s.name FROM task_history h JOIN staff s ON h.actor=s.id
        WHERE h.task=? ORDER BY h.id
    """, (task["id"],))]


def deadline_group(task, at):
    """Where an open task stands. Each task is in one group at most, so counts agree on every screen and in agendas."""
    if task["status"] == "completed":
        return None
    if task["review"] == "pending":
        return "review"
    if not task["due"]:
        return None
    due = parse(task["due"])
    if task["stage"] not in (None, *visits.BEFORE, "declined"):  # A visit is only late until they reach the client.
        return "today" if due.date() == at.date() else None
    return "overdue" if due <= at else "today" if due.date() == at.date() else None


def task_records(db, actor, at, task_id=None):
    """Every task this person may see. Lists, counts and exports all start here."""
    query = """
        SELECT t.id,t.title,t.staff,t.creator,t.due,t.priority,t.status,t.created,t.project,t.reviewer,t.review,
            s.name AS assignee,r.cadence AS repeat,r.active AS repeating,r.next_due,p.name AS project_name,p.client,
            v.name AS reviewer_name,w.stage,w.place,(SELECT count(*) FROM task_checklist c WHERE c.task=t.id) AS items,
            (SELECT count(*) FROM task_checklist c WHERE c.task=t.id AND c.done) AS items_done
        FROM tasks t JOIN staff s ON t.staff=s.id LEFT JOIN task_schedules r ON r.id=t.id
        LEFT JOIN projects p ON p.id=t.project LEFT JOIN staff v ON v.id=t.reviewer LEFT JOIN visits w ON w.task=t.id
        WHERE (? OR t.staff=?) AND (? IS NULL OR t.id=?) ORDER BY t.id DESC
    """
    rows = db.execute(query, (actor["role"] in MANAGERS, actor["id"], task_id, task_id))
    return [dict(row) | {"group": deadline_group(row, at), "stage_label": visits.STEPS.get(row["stage"], "Planned") if row["stage"] else None}
            for row in rows]


def task_details(db, actor, task_id, at):
    task = get_task(db, actor, task_id)
    history = task_history(db, actor, task["id"])
    latest = submission(db, task["id"]) if task["review"] == "pending" else None
    visit = visits.find(db, task["id"])
    return task_records(db, actor, at, task["id"])[0] | {
        "description": task["description"], "checklist": checklist_items(db, task["id"]), "history": history,
        "worked_minutes": task_minutes(history, at), "submission": latest["id"] if latest else None,
        "visit": visits.describe(db, visit, at) if visit else None,
    }


def filter_tasks(tasks, actor, at, query):
    """Narrow visible tasks the way the Tasks page does, so an export matches what is on screen."""
    today = at.date()

    def number(name):
        value = query.get(name, "")
        if not re.fullmatch(r"\d{1,18}", value):
            raise Problem("Choose a valid filter.")
        return int(value)

    def day(name):
        try:
            return date.fromisoformat(query[name]).isoformat() if query.get(name) else None
        except ValueError:
            raise Problem("Choose a valid date.") from None

    tests = []
    if query.get("project") == "none":
        tests.append(lambda task: task["project"] is None)
    elif query.get("project"):
        project = number("project")
        tests.append(lambda task: task["project"] == project)
    if query.get("assignee"):
        staff = actor["id"] if query["assignee"] == "me" else number("assignee")
        tests.append(lambda task: task["staff"] == staff)
    status = query.get("status")
    if status == "open":
        tests.append(lambda task: task["status"] != "completed")
    elif status == "review":
        tests.append(lambda task: task["group"] == "review")
    elif status in STATUSES:
        tests.append(lambda task: task["status"] == status)
    elif status:
        raise Problem("Choose a valid status.")
    if query.get("priority"):
        priority = clean_priority(query["priority"])
        tests.append(lambda task: task["priority"] == priority)
    due = query.get("due")
    first, last = day("due_from"), day("due_to")
    if due == "week":
        first, last = today.isoformat(), (today + timedelta(days=6)).isoformat()
    if due in ("today", "overdue"):
        tests.append(lambda task: task["group"] == due)
    elif due == "none":
        tests.append(lambda task: not task["due"])
    elif due in ("week", "dates"):
        tests.append(lambda task: bool(task["due"]) and (not first or task["due"][:10] >= first) and (not last or task["due"][:10] <= last))
    elif due:
        raise Problem("Choose a valid deadline filter.")
    return [task for task in tasks if all(test(task) for test in tests)]


def make_reminder(db, actor, data, at):
    manager(actor)
    title = required(data.get("title"), "Reminder", 150)
    due = local_datetime(data.get("due"))
    if due <= at:
        raise Problem("Choose a reminder time in the future.")
    cursor = db.execute("INSERT INTO reminders(staff,title,due) VALUES (?,?,?)", (actor["id"], title, stamp(due)))
    return cursor.lastrowid


def reminder_text(reminder):
    number = f"reminder {reminder['id']}"
    return tappable(f"Reminder #{reminder['id']}: {reminder['title']}", [
        option("Done", f"{number} done"), option("In 1 hour", f"{number} in 1 hour"), option("Tomorrow", f"{number} tomorrow")])


def postpone_reminder(db, actor, reminder, due):
    if not db.execute("UPDATE reminders SET due=?,notified=0 WHERE id=? AND staff=? AND done=0",
                      (stamp(due), reminder, actor["id"])).rowcount:
        raise Problem("Reminder not found.", 404)


def finish_reminder(db, actor, reminder):
    if type(reminder) is not int or not 0 < reminder < 2 ** 63:
        raise Problem("Choose a valid reminder.")
    cursor = db.execute("UPDATE reminders SET done=1 WHERE id=? AND staff=?", (reminder, actor["id"]))
    if not cursor.rowcount:
        raise Problem("Reminder not found.", 404)


def save_document(db, actor, data, at):
    manager(actor, owner_only=True)
    title = required(data.get("title"), "Document name", 100)
    try:
        content = base64.b64decode(data.get("content") or "", validate=True)
    except (TypeError, ValueError):
        raise Problem("Choose a PDF to upload.") from None
    if not content.startswith(b"%PDF-") or len(content) > 4 * 1024 * 1024:
        raise Problem("Choose a PDF up to 4 MB.")
    try:
        return db.execute("INSERT INTO documents(staff,title,name_key,uploaded,content) VALUES (?,?,?,?,?)",
                          (actor["id"], title, title.casefold(), stamp(at), content)).lastrowid
    except sqlite3.IntegrityError:
        raise Problem("A document with that name is already stored.", 409) from None


def find_document(db, actor, reference):
    manager(actor, owner_only=True)
    if isinstance(reference, str) and re.fullmatch(r"#?[1-9][0-9]{0,17}", reference):
        row = db.execute("SELECT * FROM documents WHERE staff=? AND id=?",
                         (actor["id"], int(reference.lstrip("#")))).fetchone()
    else:
        title = required(reference, "Document name", 100)
        row = db.execute("SELECT * FROM documents WHERE staff=? AND name_key=?",
                         (actor["id"], title.casefold())).fetchone()
    if row is None:
        raise Problem("Document not found. Send 'My documents' to find its name or number.", 404)
    return row


def document_filename(document):
    return (re.sub(r"[^A-Za-z0-9 _-]", "", document["title"]).strip() or f"document-{document['id']}") + ".pdf"


def money(paise):
    return f"INR {paise // 100:,}.{paise % 100:02d}"


def save_ledger_entry(db, actor, entry, at):
    manager(actor, owner_only=True)
    return db.execute("INSERT INTO ledger(staff,direction,paise,description,day) VALUES (?,?,?,?,?)",
                      (actor["id"], entry["direction"], entry["paise"], entry["description"], at.date().isoformat())).lastrowid


def ledger_entries(db, actor, start, end):
    manager(actor, owner_only=True)
    return [dict(row) for row in db.execute("SELECT id,direction,paise,description,day FROM ledger WHERE staff=? "
                                           "AND day BETWEEN ? AND ? ORDER BY day DESC,id DESC",
                                           (actor["id"], start, end))]


def ledger_summary(db, actor, period, at):
    start, end = report_period(period, at)
    rows = ledger_entries(db, actor, start.isoformat(), end.isoformat())
    received = sum(row["paise"] for row in rows if row["direction"] == "received")
    paid = sum(row["paise"] for row in rows if row["direction"] == "paid")
    lines = [f"{row['day']} · {row['direction'].capitalize()} {money(row['paise'])} · {row['description']}" for row in rows[:12]]
    return "\n".join([f"Ledger · {start:%d %b} to {end:%d %b}", f"Received {money(received)} · Paid {money(paid)}", *lines])


MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
HOURS = {word: str(number) for number, word in enumerate(
    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"), 1)}
DAY_PARTS = {"morning": ("am", "10"), "afternoon": ("pm", "3"), "evening": ("pm", "6"), "night": ("pm", "8")}


def plain_deadline(at, text):
    """Rewrite everyday wording such as "Friday evening" or "25th December, 3 p.m." into the forms due_label reads."""
    text = re.sub(r"\s+", " ", re.sub(r"\b([ap])\.?m\b\.?", r"\1m", text.lower().replace(",", " "))).strip(" .")
    text = re.sub(r"\b(\d{1,2})\.([0-5]\d)(?= ?[ap]m\b)", r"\1:\2", text)
    text = re.sub(rf"\b({'|'.join(HOURS)})\b(?! (?:minutes?|hours?|days?))", lambda found: HOURS[found[1]], text)
    text = re.sub(rf"\b(?:in )?({'|'.join(HOURS)}) (?=minutes?$|hours?$|days?$)", lambda found: f"in {HOURS[found[1]]} ", text)
    text = re.sub(r"\bday after tomorrow\b", "overmorrow", text).replace("tonight", "today night")
    text = re.sub(r"\b(?:this|coming) (?=[a-z]+day\b)", "", text)
    text = re.sub(r" ?\bo['’]?clock\b", "", text)
    text = re.sub(r"\b(?:the )?(?:end of (?:the )?day|eod)\b", "", text).strip() or "today"
    text = re.sub(r"\bnoon\b", "12 pm", text)
    part = re.search(r"\b(?:in the |at |this )?(morning|afternoon|evening|night)\b", text)
    if part:
        half, usual = DAY_PARTS[part[1]]
        text = " ".join((text[:part.start()] + text[part.end():]).split())
        hour = re.search(r"(?<![\d-])(\d{1,2}(?::\d{2})?)(?= |$)(?! ?[ap]m)", text)
        if not re.search(r"\d ?[ap]m\b", text):
            text = f"{text[:hour.end()]} {half}{text[hour.end():]}" if hour else f"{text or 'today'} {usual} {half}"
    named = (re.search(rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? (?P<month>{'|'.join(MONTHS)})[a-z]*(?: (?P<year>\d{{4}}))?\b", text)
             or re.search(rf"\b(?P<month>{'|'.join(MONTHS)})[a-z]* (?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?: (?P<year>\d{{4}}))?\b(?!:| ?[ap]m)", text)
             or re.search(r"\b(?P<day>\d{1,2})/(?P<month>\d{1,2})(?:/(?P<year>\d{4}))?\b", text))
    if not named:
        return None, text
    month = named["month"]
    try:
        month = MONTHS.index(month) + 1 if month in MONTHS else int(month)
        found = date(int(named["year"] or at.year), month, int(named["day"]))
        if not named["year"] and found < at.date():
            found = found.replace(year=at.year + 1)
    except ValueError:
        raise Problem("Enter a valid deadline.") from None
    return found, re.sub(r"^(?:on|at) |(?: (?:on|at))$", "", " ".join((text[:named.start()] + text[named.end():]).split()))


def due_label(at, text):
    text = text.strip(" .").lower()
    explicit = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ t](\d{2}:\d{2})", text)
    if explicit:
        return local_datetime("T".join(explicit.groups()))
    named_date, text = plain_deadline(at, text)
    relative = re.fullmatch(r"(?:in )?(\d{1,4}) (minute|hour|day)s?", text)
    if relative:
        amount, unit = relative.groups()
        return at + timedelta(**{unit + "s": int(amount)})
    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    names = "today|tomorrow|overmorrow|" + "|".join(weekdays)
    text = re.sub(r"^(?:on|at) ", "", text)
    text = re.sub(rf"^(.+?) (?:on )?({names})$", r"\2 \1", text)
    match = re.fullmatch(rf"(?:({names})(?: at)?\s*)?(?:(\d{{1,2}})(?::(\d{{2}}))?\s*(am|pm)?)?", text)
    if not match or not (any(match.groups()) or named_date) or (named_date and match[1]):
        raise Problem("Use a deadline such as “tomorrow at 3 pm”, “in 30 minutes”, or “2027-01-05 14:30”.")
    day, hour_text, minute, meridiem = match.groups()
    hour, minute = int(hour_text or "17"), int(minute or "0")
    if meridiem and 1 <= hour <= 12:
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    elif meridiem:
        raise Problem("Enter a valid deadline.")
    elif hour_text and len(hour_text) == 1 and 1 <= hour <= 7:
        hour += 12
    offset = {"tomorrow": 1, "overmorrow": 2}[day] if day in ("tomorrow", "overmorrow") else (weekdays.index(day) - at.weekday()) % 7 if day in weekdays else 0
    try:
        result = datetime.combine(named_date or at.date() + timedelta(days=offset), time(hour, minute), ZONE)
    except ValueError:
        raise Problem("Enter a valid deadline.") from None
    if day is None and not named_date and result <= at:
        result += timedelta(days=1)
    if day in weekdays and result < at:
        result += timedelta(days=7)
    return result


def due_choices(at, text):
    """Every deadline these words could mean: none if they aren't clear, several if they conflict."""
    text = re.sub(r"\s+", " ", text.strip(" .,").lower())
    following = re.fullmatch(r"(.*?)\bnext ([a-z]+day)\b(.*)", text)
    try:
        if following:
            coming = due_label(at, f"{following[2]} {following[1]}{following[3]}".strip())
            # Said on a Tuesday, "next Friday" could be this week's or the one after.
            same_week = coming.isocalendar()[:2] == at.isocalendar()[:2]
            return [coming, coming + timedelta(days=7)] if same_week else [coming]
        return [due_label(at, text)]
    except Problem:
        pass
    parts = re.split(r"\s+(?:or|and)\s+", text)
    if len(parts) < 2:
        return []
    try:
        return sorted({due_label(at, part) for part in parts})
    except Problem:
        return []


def staff_list(db):
    return [dict(row) for row in db.execute("SELECT id,name,phone,job FROM staff ORDER BY name,id")]


def staff_label(member, people):
    twin = sum(other["name"].casefold() == member["name"].casefold() for other in people) > 1
    return f"{member['name']} {member['phone'][-4:]}" if twin else f"{member['name']} · {member['job']}"


def unknown_name(name):
    return Problem(f"I can’t find “{name[:60]}” in the team directory. Use the team member’s full name as it appears there.")


def named_staff(db, name):
    people = staff_list(db)
    found = drafting.match(people, name)
    if len(found) > 1:
        names = ", ".join(staff_label(member, people) for member in found[:6])
        raise Problem(f"“{name[:60]}” could be {names}. Send the team member’s full name, or the name and the last four digits of their number.")
    if not found:
        raise unknown_name(name)
    return found[0]


def duration(minutes):
    return f"{minutes // 60}h {minutes % 60:02d}m"


def attendance_summary(db, actor, start, end, at, staff):
    records = attendance_records(db, actor, start.isoformat(), end.isoformat(), at, staff)
    headline = f"Attendance · {start:%d %b} to {end:%d %b}"
    lines = [f"{row['day']} · {row['name']} · {duration(row['worked_minutes'])} · {row['status']}" for row in records[:20]]
    counts = attendance_totals(db, actor, start.isoformat(), end.isoformat(), at, staff, records)
    total = duration(sum(row["worked_minutes"] for row in counts))
    classifications = ", ".join(f"{sum(row[code] for row in counts)} {label}" for code, label in (
        ("present", "present"), ("half_day", "half day"), ("short_leave", "short leave"),
        ("leave", "on leave"), ("absent", "absent"),
    ))
    return "\n".join([headline, classifications, f"{len(records)} shifts · {total} worked", *lines])


def report_period(period, at):
    today = at.date()
    period = period.casefold().strip()
    if period in ("yesterday", "daily"):
        day = today - timedelta(days=1) if period == "yesterday" else today
        return day, day
    if period in ("this week", "weekly", "last week"):
        monday = today - timedelta(days=today.weekday())
        return (monday - timedelta(days=7), monday - timedelta(days=1)) if period == "last week" else (monday, today)
    if period in ("this month", "monthly", "last month"):
        first = today.replace(day=1)
        previous_end = first - timedelta(days=1)
        return (previous_end.replace(day=1), previous_end) if period == "last month" else (first, today)
    explicit = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2})", period)
    if explicit:
        start, end = date_range(*explicit.groups(), at)
        return date.fromisoformat(start), date.fromisoformat(end)
    return today, today


def daily_summary(db, at):
    today = at.date().isoformat()
    tasks = db.execute("SELECT id,status,title FROM tasks ORDER BY id DESC").fetchall()
    completed = db.execute("SELECT count(DISTINCT h.task) FROM task_history h JOIN tasks t ON t.id=h.task "
                           "WHERE h.status='completed' AND t.status='completed' AND h.at LIKE ?", (today + "%",)).fetchone()[0]
    progress = db.execute("SELECT count(*) FROM task_history WHERE at LIKE ? AND status!='assigned' "
                          "AND (kind IS NULL OR kind IN ('submitted','approved','visit:working','visit:stopped','visit:finished'))",
                          (today + "%",)).fetchone()[0]
    attended = db.execute("SELECT count(*) FROM attendance WHERE day=?", (today,)).fetchone()[0]
    opened = [task for task in tasks if task["status"] != "completed"]
    due = db.execute("SELECT count(*) FROM tasks WHERE status!='completed' AND review IS NOT 'pending' AND due<=? "
                     "AND id NOT IN (SELECT task FROM visits WHERE stage NOT IN ('planned','coming','declined'))", (stamp(at),)).fetchone()[0]
    lines = [f"Daily team summary · {at:%d %b}", f"{completed} tasks completed today · {progress} progress updates",
             f"{len(opened)} open · {due} overdue · {attended} checked in"]
    lines += visits.summary_lines(db, at, get_settings(db)) + updates.summary_lines(db, at)
    going = {row["task"] for row in db.execute("SELECT task FROM visits")}
    others = [task for task in opened if task["id"] not in going]
    lines += ["", "Open tasks", *(f"#{task['id']} {task['title']} · {task['status']}" for task in others[:6])] if others else []
    return tappable("\n".join(lines), [option("Team tasks", "team tasks"), option("Team agenda", "team agenda")], short="See more")


def agenda(db, actor, at, team=False, automatic=False):
    """What needs attention today, for one person or for everyone a manager looks after."""
    if team:
        manager(actor)
    visible = task_records(db, actor, at)
    mine = visible if team else [task for task in visible if task["staff"] == actor["id"]]
    mine = sorted((task for task in mine if task["status"] != "completed"), key=lambda task: (task["due"] or "9", task["id"]))
    sections = [
        ("Overdue", [task for task in mine if task["group"] == "overdue"], lambda task: f"was due {parse(task['due']):%d %b, %I:%M %p}"),
        ("Due today", [task for task in mine if task["group"] == "today"], lambda task: f"{parse(task['due']):%I:%M %p}"),
        ("Awaiting review", [task for task in mine if task["group"] == "review"], lambda task: f"with {task['reviewer_name']}"),
    ]
    if not team:
        waiting = [task for task in visible if task["group"] == "review" and task["reviewer"] == actor["id"]]
        sections.append(("For you to review", waiting, lambda task: f"from {task['assignee']}"))
    lines = [f"{'Team' if team else 'My'} agenda · {at:%a %d %b}"]
    for title, tasks, detail in sections:
        if tasks:
            lines.append(f"{title} ({len(tasks)})")
            lines += [f"#{task['id']} {task['title']} · {task['assignee'] + ' · ' if team else ''}{detail(task)}" for task in tasks[:8]]
            if len(tasks) > 8:
                lines.append(f"and {len(tasks) - 8} more")
    if len(lines) == 1:
        if automatic:
            return None
        rest = f"{len(mine)} other open task{'' if len(mine) == 1 else 's'}" if mine else "no open tasks"
        lines.append(f"Nothing is overdue, due today or awaiting review. {'The team has' if team else 'You have'} {rest}.")
        ask, whose = "\n".join(lines), "Team" if team else "My"
        return tappable(ask, [option(f"{whose} tasks", f"{whose} tasks")], f"{ask} Send “{whose} tasks” to see them.") if mine else ask
    listed = {task["id"]: task for _, tasks, _ in sections for task in tasks[:8]}
    message = open_a_task(db, actor, "\n".join(lines), list(listed.values()))
    if not team and actor["role"] in MANAGERS:  # The menu has a button for it.
        message = tappable(message.ask, message.options, f"{message}\nSend “Team agenda” for everyone’s tasks.", message.short)
    return message


NO_DRAFT = "You have no task or ledger draft to confirm or cancel."
CONFIRM = {"confirm", "yes", "हाँ", "हां", "haan", "कन्फर्म", "ಹೌದು", "ಕನ್ಫರ್ಮ್"}
CANCEL = {"cancel", "no", "नहीं", "रद्द करो", "nahi", "ಬೇಡ", "ರದ್ದು ಮಾಡಿ"}
WHEN_HINT = "Reply with a time such as “tomorrow at 3 pm”"


def command_help(actor):
    options = ("Check in · Start break · Back from break · Check out · My tasks · My agenda · Task 1 started · Task 1 checklist"
               " · My attendance this week")
    if actor["role"] in MANAGERS:
        options += ("\nAssign Rahul to review designs by tomorrow at 3 pm · Reassign task 1 to Rahul · Approve task 1 · Team agenda"
                    " · Team attendance this month · Remind me to call the client in 30 minutes")
    return options


def save_draft(db, actor, draft):
    db.execute("INSERT OR REPLACE INTO drafts VALUES (?,?)", (actor["id"], json.dumps(draft)))


def draft_id(draft):
    """Identifies exactly this draft, so an answer to an older one can't settle it. When it was asked makes no difference."""
    return hashlib.sha256(json.dumps({key: value for key, value in draft.items() if key != "at"}).encode()).hexdigest()[:16]


def draft_question(draft, ask, choices, ending):
    """Ask about a draft. `ending` says how to answer by typing."""
    current = draft_id(draft)
    return tappable(ask, [option(label, command, draft=current) for label, command in choices], f"{ask}{ending}")


def note_question(draft, ask):
    return tappable(f"{ask}.", [option("Cancel", "cancel", draft=draft_id(draft))], f"{ask}, or “cancel”.")


def ask_note(db, actor, what, task_id, at, seen=None, sent=None):
    """Ask for the words an answer needs, and take them from this person's next message."""
    if what == "changes":
        task = task_to_review(db, actor, task_id, seen, sent)
        seen, question = submission(db, task["id"])["id"], "What should change on"
    else:
        task, question = get_task(db, actor, task_id), "What’s your update on"
        if closed_to_notes(db, task):
            raise Problem("This task is already complete.")
    draft = {"type": "note", "what": what, "task": task["id"], "seen": seen, "at": stamp(at)}
    save_draft(db, actor, draft)
    return note_question(draft, f"{question} {noun(db, task['id'])} #{task['id']}? Send it as your next message")


def note_wanted(db, actor, message, at):
    """The question this message answers, unless it was asked too long ago. Sending a command instead drops the question."""
    row = db.execute("SELECT data FROM drafts WHERE staff=?", (actor["id"],)).fetchone()
    note = json.loads(row["data"]) if row else {}
    if note.get("type") != "note" or at - parse(note["at"]) > timedelta(hours=1):
        return None
    key = re.sub(r"\s+", " ", message.strip()).rstrip(".!?").casefold()
    about_task = r"(?:approved? |re-?assign |(?:request |ask for )?changes? (?:on|to|for|in) )?(?:task|visit)\s*#?\d|reminder #?\d"
    if key in CONFIRM | CANCEL:
        return None
    if key in SHORT_COMMANDS or key in ATTENDANCE or re.match(about_task, key):
        db.execute("DELETE FROM drafts WHERE staff=?", (actor["id"],))
        return None
    return note


def save_note(db, actor, note, message, at):
    db.execute("DELETE FROM drafts WHERE staff=?", (actor["id"],))
    if note["what"] == "changes":
        decide_review(db, actor, note["task"], "changes", at, message.strip(), seen=note["seen"])
        return f"Changes requested on task #{note['task']}."
    if note["what"] == "reason":
        return visits.give_reason(db, actor, note["task"], message.strip(), at)
    task_note(db, actor, note["task"], message.strip(), at)
    return note_saved(db, actor, note["task"])


def note_saved(db, actor, task_id):
    text = "Progress saved on task" if noun(db, task_id) == "task" else "Update saved on visit"
    return with_task(db, actor, f"{text} #{task_id}.", task_id)


def trailing_details(text, at, projects):
    """Take the deadline, priority, repeat and project off the end of a request, in whatever order they were said."""
    found = {"due": [], "unclear": False, "priority": None, "repeat": None, "projects": []}
    before = None
    while text != before:
        before = text = text.rstrip(" ,.;")
        repeat = re.search(r"\s+(daily|weekly|monthly|every day|every week|every month)$", text, re.I)
        if repeat and not found["repeat"]:
            found["repeat"] = {"every day": "daily", "every week": "weekly", "every month": "monthly"}.get(repeat[1].lower(), repeat[1].lower())
            text = text[:repeat.start()]
            continue
        priority = re.search(r"[\s,]+(?:(?:with )?(?:priority (low|normal|high)|(low|normal|high) priority)|(urgent(?:ly)?|asap))$", text, re.I)
        if priority and not found["priority"]:
            found["priority"] = (priority[1] or priority[2] or "high").lower()
            text = text[:priority.start()]
            continue
        for phrase in re.finditer(r"\s+(?:in|for|under|on)\s+(?:the\s+)?(?=(?:project\s+(.+)|(.+)\s+project)$)", text, re.I):
            matches = matching_projects(projects, phrase[1] or phrase[2])
            if matches and not found["projects"]:
                found["projects"] = matches
                text = text[:phrase.start()]
                break
        if text != before:
            continue
        text, due, unclear = trailing_deadline(text, at)
        found["due"] += [stamp(value) for value in due if stamp(value) not in found["due"]]
        found["unclear"] |= unclear
    return text.strip(), found


def matching_projects(projects, name):
    name = " ".join(name.split()).casefold()
    for test in (lambda project: project["name"].casefold() == name, lambda project: (project["client"] or "").casefold() == name,
                 lambda project: name in project["name"].casefold().split()):
        found = [project for project in projects if test(project)]
        if found:
            return found
    return []


def join_day(text, phrase, due, at):
    """In "send it today by 5 pm" the day comes before the time, so read the two as one deadline."""
    day = re.search(r"\s+(?:on )?(day after tomorrow|tonight|today|tomorrow|[a-z]+day)$", text, re.I)
    if day and re.fullmatch(r"(?:at )?\d{1,2}(?:[:.]\d{2})?\s*(?:[ap]\.?m\.?)?", phrase.strip(), re.I):
        joined = due_choices(at, f"{day[1]} {phrase}")
        if joined:
            return text[:day.start()], joined, False
    return text, due, False


def trailing_deadline(text, at):
    """Return the text without its deadline, the deadlines it could mean, and whether it named one that isn't clear."""
    marked = list(re.finditer(r"(?:^|\s+)(?:by|due|before|until|till)\s+", text, re.I))
    for marker in marked:
        due = due_choices(at, text[marker.end():])
        if due:
            return join_day(text[:marker.start()], text[marker.end():], due, at)
    for start in re.finditer(r"\s+(?=(?:today|tomorrow|tonight|day after tomorrow|in \d+|(?:on|next|this) )\b|at \d{1,2}(?!\d))", text, re.I):
        due = due_choices(at, text[start.end():])
        if due:
            return join_day(text[:start.start()], text[start.end():], due, at)
    if marked:
        tail = text[marked[-1].end():]
        dated = re.search(r"\d|day\b|week|month|year|morning|evening|night|noon", tail, re.I)
        return (text[:marked[-1].start()] if dated else text), [], True
    return text, [], False


def active_projects(db):
    return [dict(row) for row in db.execute("SELECT id,name,client FROM projects WHERE archived IS NULL ORDER BY name,id")]


def project_label(project):
    return f"{project['name']} · {project['client']}" if project["client"] else project["name"]


def draft_task(db, actor, people, member, text, at, spoken=None):
    """Check what a message asked for against this workspace, then save a draft, asking about anything unclear."""
    manager(actor)
    title, found = trailing_details(" " + text.strip(), at, active_projects(db))
    if spoken:
        found["due"] = [stamp(value) for phrase in spoken["due"] for value in due_choices(at, phrase)] or found["due"]
        found["unclear"] |= bool(spoken.get("unclear")) or (bool(spoken["due"]) and not found["due"])
        found["priority"] = spoken.get("priority") or found["priority"]
        found["projects"] = spoken.get("projects") or found["projects"]
    directory = staff_list(db)
    draft = {"title": title[:150] if len(title) <= 150 else required(title, "Task"), "staff": None, "due": None,
             "priority": found["priority"] or "normal", "repeat": found["repeat"], "project": None, "ask": []}
    destination = visits.named(draft["title"])
    if destination:
        draft |= {"visit": True, "asked_for": draft["title"], "title": destination}
    if len(people) == 1:
        draft["staff"] = people[0]["id"]
    else:
        choices = people or drafting.similar(directory, member)
        if not choices:
            raise unknown_name(member)
        draft["ask"].append({"field": "staff", "text": f"Who do you mean by “{member[:60]}”?",
                             "options": [[person["id"], staff_label(person, directory)] for person in choices[:6]]})
    if not re.search(r"\w{2}", title):
        draft["ask"].append({"field": "title", "text": "What should the task be?"})
    due = sorted(set(found["due"]))
    if len(due) > 1:
        draft["ask"].append({"field": "due", "text": "Which deadline do you mean?", "options": [[value, when(value)] for value in due[:4]]})
    elif found["unclear"] and not due:
        draft["ask"].append({"field": "due", "text": f"I’m not sure about the deadline. {WHEN_HINT}."})
    elif due and parse(due[0]) <= at:
        draft["ask"].append({"field": "due", "text": f"{when(due[0])} has already passed. {WHEN_HINT}."})
    elif due:
        draft["due"] = due[0]
    elif destination:
        draft["ask"].append({"field": "due", "text": f"When should they reach {destination}? {WHEN_HINT}."})
    elif draft["repeat"]:
        draft["ask"].append({"field": "due", "text": f"Include the first deadline for a recurring task. {WHEN_HINT}."})
    if len(found["projects"]) > 1:
        draft["ask"].append({"field": "project", "text": "Which project is this for?",
                             "options": [[project["id"], project_label(project)] for project in found["projects"][:6]]})
    elif found["projects"]:
        draft["project"] = found["projects"][0]["id"]
    save_draft(db, actor, draft)
    return draft_text(db, draft)


def draft_text(db, draft):
    if draft["ask"]:
        question = draft["ask"][0]
        options = [f"{number}. {label}" for number, (_, label) in enumerate(question.get("options", []), 1)]
        about = [f"New {'visit' if draft.get('visit') else 'task'}: {draft['title']}"] if draft["title"] else []
        ask = "\n".join([*about, question["text"]])
        if options:
            choices = [(label, str(number)) for number, (_, label) in enumerate(question["options"], 1)]
            return draft_question(draft, ask, [*choices, ("Cancel", "cancel")], "\n".join(["", *options, "Reply with a number, or “cancel”."]))
        optional = question["field"] == "due" and not draft["repeat"] and not draft.get("visit")
        return draft_question(draft, ask, [*([("No deadline", "no deadline")] if optional else []), ("Cancel", "cancel")],
                              " You can also reply “no deadline” or “cancel”." if optional else " You can also reply “cancel”.")
    visit = draft.get("visit")
    lines = [f"{'Visit' if visit else 'Task'} draft for {person(db, draft['staff'])['name']}", draft["title"]]
    if draft["due"]:
        lines.append(f"{'At' if visit else 'Due'} {when(draft['due'])}")
    if draft["repeat"]:
        lines.append(f"Repeats {draft['repeat']}")
    if draft["priority"] != "normal":
        lines.append(f"Priority {draft['priority']}")
    if draft["project"]:
        lines.append(f"Project: {project_label(get_project(db, draft['project']))}")
    if visit:
        lines.append("I’ll ask them at that time whether they’ve reached.")
        return draft_question(draft, "\n".join(lines), [("Assign visit", "confirm"), ("Just a task", "just a task"), ("Cancel", "cancel")],
                              "\nReply “confirm” to assign, “just a task” if nobody has to go there, or “cancel” to discard.")
    return draft_question(draft, "\n".join(lines), [("Assign", "confirm"), ("Cancel", "cancel")],
                          "\nReply “confirm” to assign or “cancel” to discard.")


def answer_draft(db, actor, message, at):
    """Use a reply to settle the question a draft is waiting on. Returns None if it doesn't answer it."""
    row = db.execute("SELECT data FROM drafts WHERE staff=?", (actor["id"],)).fetchone()
    draft = json.loads(row["data"]) if row else {}
    if not draft.get("ask"):
        return None
    question, answer = draft["ask"][0], message.strip()
    field, options = question["field"], question.get("options", [])
    value = None
    if re.fullmatch(r"#?\d{1,2}", answer) and options:
        number = int(answer.lstrip("#"))
        value = options[number - 1][0] if 0 < number <= len(options) else None
    elif field == "staff":
        chosen = {member["id"] for member in drafting.match(staff_list(db), answer)} & {option[0] for option in options}
        value = chosen.pop() if len(chosen) == 1 else None
    elif field == "project" and re.fullmatch(r"no project", answer, re.I):
        value = "none"
    elif field == "project":
        value = next((option for option, label in options if label.casefold().startswith(answer.casefold())), None)
    elif field == "title":
        value = answer if len(answer) <= 150 else None
    elif re.fullmatch(r"no (?:deadline|due date)|none", answer, re.I) and not draft["repeat"] and not draft.get("visit"):
        value = "none"
    else:
        due = [value for value in due_choices(at, re.sub(r"^by ", "", answer, flags=re.I)) if value > at]
        value = stamp(due[0]) if len(due) == 1 else None
    if value is None:
        return None
    draft[field] = None if value == "none" else value
    draft["ask"].pop(0)
    save_draft(db, actor, draft)
    return draft_text(db, draft)


def loose_draft(db, actor, message, at):
    """Draft a task from informal English, Hindi or Kannada, or return None if the message isn't asking for one."""
    if actor["role"] not in MANAGERS:
        return None
    heard = drafting.read(message, staff_list(db))
    if not heard:
        return None
    return draft_task(db, actor, heard["people"], heard["member"], heard["text"], at, heard if heard["due"] or "unclear" in heard else None)


def parsed_draft(db, actor, parsed, at):
    """Draft a task from fields the configured model returned. They get the same checks as typed words."""
    projects = matching_projects(active_projects(db), parsed["project"]) if parsed.get("project") else []
    return draft_task(db, actor, drafting.match(staff_list(db), parsed["member"]), parsed["member"], parsed["title"], at, {
        "due": [parsed["due"]] if parsed.get("due") else [], "priority": parsed.get("priority"), "projects": projects})


def settle_draft(db, actor, confirmed, at):
    row = db.execute("SELECT data FROM drafts WHERE staff=?", (actor["id"],)).fetchone()
    if not row:
        return NO_DRAFT
    draft = json.loads(row["data"])
    kind = draft.get("type", "task")
    if kind == "note" and confirmed:
        return note_question(draft, f"Send your message about task #{draft['task']}")
    if not confirmed:
        reply = {"ledger": "Ledger draft cancelled.", "reassign": "Nothing changed.", "note": "Nothing was sent."}.get(kind, "Task draft cancelled.")
    elif kind == "ledger":
        reply = f"Ledger entry #{save_ledger_entry(db, actor, draft, at)} recorded."
    elif kind == "reassign":
        member = reassign_task(db, actor, draft["task"], draft["staff"], at, draft["from"])
        reply = f"Task #{draft['task']} reassigned to {member['name']}."
    else:
        if draft.get("due") and parse(draft["due"]) <= at:
            draft["ask"] = [{"field": "due", "text": f"{when(draft['due'])} has already passed. {WHEN_HINT}."}]
            save_draft(db, actor, draft)
        if draft.get("ask"):
            return draft_text(db, draft)
        task_id = make_task(db, actor, draft, at)
        reply = f"Task #{task_id} assigned."
        if draft.get("visit"):
            reply = (f"Visit #{task_id} is set for {person(db, draft['staff'])['name']}. "
                     f"I’ll ask them at {visits.moment(draft['due'], at)} whether they’ve reached.")
    db.execute("DELETE FROM drafts WHERE staff=?", (actor["id"],))
    return reply


def reassign_draft(db, actor, task_id, name):
    manager(actor)
    task, member = get_task(db, actor, task_id), named_staff(db, name)
    previous = person(db, task["staff"])
    if task["status"] == "completed":
        raise Problem("This task is already complete.")
    if member["id"] == previous["id"]:
        raise Problem(f"Task #{task_id} is already assigned to {member['name']}.")
    draft = {"type": "reassign", "task": task_id, "staff": member["id"], "from": previous["id"]}
    save_draft(db, actor, draft)
    return draft_question(draft, f"Move task #{task_id} from {previous['name']} to {member['name']}?\n{task['title']}",
                          [("Reassign", "confirm"), ("Leave it", "cancel")], "\nReply “confirm” to reassign or “cancel” to leave it.")


ATTENDANCE = {
    "in": "check in", "out": "check out",
    "check in": "check in", "check-in": "check in", "clock in": "check in", "punch in": "check in",
    "check out": "check out", "check-out": "check out", "clock out": "check out", "punch out": "check out",
    "break": "start break", "start break": "start break", "lunch break": "start break",
    "end break": "end break", "back from break": "end break", "resume work": "end break",
}
SHORT_COMMANDS = CONFIRM | CANCEL | {
    "my tasks", "tasks", "team tasks", "my agenda", "agenda", "team agenda", "my reminders", "reminders", "daily summary",
    "my attendance", "help", "menu", "done", "complete", "completed", "stop updates", "start updates", "stop",
    "my visits", "visits", "team visits", "no change", "just a task"}


def shift_options(db, actor, at):
    """Attendance answers for right now. They only work on the day they're sent."""
    row, settings, today = current_attendance(db, actor["id"], at), get_settings(db), at.date().isoformat()
    if row is None:
        ended = settings["auto_checkout"] and at.time() >= time.fromisoformat(settings["end"])
        return [] if ended or off_day(at.date(), settings) else [option("Check in", "check in", day=today)]
    if row["clock_out"]:
        return []
    resting = db.execute("SELECT 1 FROM breaks WHERE attendance=? AND end IS NULL", (row["id"],)).fetchone()
    pause = option("Back from break", "end break", day=today) if resting else option("Start break", "start break", day=today)
    return [pause, option("Check out", "check out", day=today)]


def attendance_reply(db, actor, action, at):
    text = attendance_action(db, actor, action, at)
    options = shift_options(db, actor, at)
    if options and action != "start break":
        options.insert(0, option("My tasks", "my tasks"))
    return tappable("Break started." if action == "start break" else text, options, text)


def menu(db, actor, at):
    options = [*shift_options(db, actor, at), option("My tasks", "my tasks"), option("My agenda", "my agenda")]
    ask = "What would you like to do?"
    if actor["role"] in MANAGERS:
        options += [option("Team tasks", "team tasks"), option("Team agenda", "team agenda")]
        ask += " To give someone a task, type for example “Assign Rahul to review designs by tomorrow at 3 pm”."
    return tappable(ask, options, command_help(actor))


def task_card(db, actor, task_id, at):
    task = task_details(db, actor, task_id, at)
    lines = [f"Task #{task['id']}: {task['title']}", f"{task['assignee']} · {review_label(task) or task['status']}"]
    if task["due"]:
        lines.append(f"Due {when(task['due'])}")
    if task["project_name"]:
        lines.append(f"Project: {task['project_name']}")
    if task["description"]:
        lines.append(task["description"][:600])
    if task["items"]:
        lines.append(f"Checklist: {task['items_done']} of {task['items']} done")
    return with_task(db, actor, "\n".join(lines), task["id"])


def checklist_reply(db, actor, task):
    number, items = task["id"], checklist_items(db, task["id"])
    if not items:
        return f"Task #{number} has no checklist."
    lines = [f"Task #{number} checklist · {sum(item['done'] for item in items)} of {len(items)} done",
             *(f"{'✓' if item['done'] else '○'} {place}. {item['title']}" for place, item in enumerate(items, 1))]
    rest = [choice for choice in task_options(db, actor, number) if choice["command"] != f"task {number} checklist"]
    if task["staff"] != actor["id"] or task["status"] == "completed":
        return tappable("\n".join(lines), rest)
    left = [option(f"{place}. {item['title']}", f"task {number} check {place}", task=number, item=item["id"])
            for place, item in enumerate(items, 1) if not item["done"]]
    if left:
        rest = left[:10] + [choice for choice in rest if choice["command"] == f"task {number} done"]
    return tappable("\n".join(lines), rest, "\n".join([*lines, f"Send “Task {number} check 1” to tick an item."]),
                    f"Tap what’s done on task #{number}" if left else "Choose an answer")


def answer_tap(db, actor, tap, at, sent):
    """Run the answer someone tapped, as if they had typed its command."""
    question = db.execute("SELECT choices FROM outbox WHERE id=? AND staff=?", (tap["question"], actor["id"])).fetchone()
    answer = json.loads(question["choices"])["options"][tap["answer"]]
    return handle_chat(db, actor, answer["label"], at, "whatsapp", sent=sent, tapped=answer)


def save_tap(db, key, question, answer, at, source):
    db.execute("INSERT OR IGNORE INTO inbound(id,staff,kind,body,at,provider,connection_id) VALUES (?,?,'tap',?,?,?,?)", (
        key, question["staff"], json.dumps({"question": question["id"], "answer": answer}), stamp(at), source, connection_id()))


def tapped_command(db, actor, answer, at, sent):
    """Check that what an answer was about hasn't changed since it was sent, then run it."""
    row = db.execute("SELECT data FROM drafts WHERE staff=?", (actor["id"],)).fetchone()
    draft = json.loads(row["data"]) if row else None
    if "draft" in answer and (draft is None or draft_id(draft) != answer["draft"]):
        raise Problem("That isn’t waiting for an answer any more.")
    if answer.get("day", at.date().isoformat()) != at.date().isoformat():
        raise Problem(tappable("That was for an earlier day.", [option("See today’s options", "menu")],
                               "That was for an earlier day. Send “menu” to see today’s options."))
    if draft and draft.get("type") == "note" and answer["command"] != "cancel":  # They chose something else instead of writing it.
        db.execute("DELETE FROM drafts WHERE staff=?", (actor["id"],))
    if "item" in answer:
        check_item(db, actor, answer["task"], answer["item"], True, at)
        return checklist_reply(db, actor, get_task(db, actor, answer["task"]))
    if answer["command"] == "check out" and not answer.get("sure"):
        end = time.fromisoformat(get_settings(db)["end"])
        if at.time() < end and shift_options(db, actor, at):  # A mistaken check-out can't be undone.
            return tappable(f"Check out now? Your shift ends at {end:%I:%M %p}.", [
                option("Yes, check out", "check out", day=answer["day"], sure=True), option("Keep working", "keep working")])
    return chat_command(db, actor, answer["command"], at, sent, answer.get("seen"))


def chat_command(db, actor, message, at, sent=None, seen=None):
    normalized = re.sub(r"\s+", " ", message.strip()).rstrip(".!?")
    key = normalized.casefold()
    if key in ATTENDANCE:
        return attendance_reply(db, actor, ATTENDANCE[key], at)
    if key in {"menu", "help"}:
        return menu(db, actor, at)
    if key == "keep working":
        return "OK, your shift is still running."
    if key == "no change":
        return "OK, nothing else was recorded."
    match = re.fullmatch(r"visit\s*#?(\d{1,10})(?:\s+(.+))?", normalized, re.I)
    if match:
        return visits.command(db, actor, int(match[1]), match[2] or "", at, sent)
    if key in {"my visits", "visits", "team visits", "today's visits"}:
        return visits.listed(db, actor, at, team=key != "my visits")
    match = re.fullmatch(r"update (\d{1,15}) (work|chat)", key)
    if match:
        return updates.decide(db, actor, int(match[1]), match[2], at)
    if key == "just a task":
        return plain_task(db, actor)
    if key in {"daily summary", "team summary", "today's summary"}:
        manager(actor)
        return daily_summary(db, at)
    if key in CONFIRM | CANCEL:
        return visits.yes_or_no(db, actor, key in CONFIRM, at, sent) or settle_draft(db, actor, key in CONFIRM, at)
    if key in {"my agenda", "agenda", "today", "my day"}:
        return agenda(db, actor, at)
    if key in {"team agenda", "manager agenda", "team today"}:
        return agenda(db, actor, at, team=True)
    if key in {"stop updates", "stop", "unsubscribe", "start updates"}:
        return set_updates(db, actor, key == "start updates", at)
    match = re.fullmatch(r"approved? task\s*#?(\d{1,10})|task\s*#?(\d{1,10}) approved?", key)
    if match:
        number = int(match[1] or match[2])
        decide_review(db, actor, number, "approve", at, seen=seen, sent=sent)
        return f"Task #{number} approved and completed."
    match = (re.fullmatch(r"(?:request |ask for )?changes? (?:on|to|for|in) task\s*#?(\d{1,10})\s*[:,-]?\s*(.*)", normalized, re.I)
             or re.fullmatch(r"task\s*#?(\d{1,10}) (?:request |needs )?changes\s*[:,-]?\s*(.*)", normalized, re.I))
    if match:
        number = int(match[1])
        if not match[2]:
            return ask_note(db, actor, "changes", number, at, seen, sent)
        decide_review(db, actor, number, "changes", at, match[2], sent=sent)
        return f"Changes requested on task #{number}."
    match = re.fullmatch(r"(?:re-?assign|assign|move|transfer|give|hand over) task\s*#?(\d{1,10}) to (.+)", normalized, re.I)
    if match:
        return reassign_draft(db, actor, int(match[1]), match[2])
    match = re.fullmatch(r"task\s*#?(\d{1,10}) (?:checklist|items|(check|tick|uncheck|untick) (\d{1,2}))", key)
    if match:
        task = get_task(db, actor, int(match[1]))
        items = checklist_items(db, task["id"])
        if match[2]:
            if not 0 < int(match[3]) <= len(items):
                ask = f"Task #{task['id']} has {len(items)} checklist items."
                raise Problem(tappable(ask, [option("See checklist", f"task {task['id']} checklist")],
                                       f"{ask} Send “Task {task['id']} checklist” to see them."))
            check_item(db, actor, task["id"], items[int(match[3]) - 1]["id"], not match[2].startswith("un"), at)
        return checklist_reply(db, actor, task)
    match = re.fullmatch(r"task\s*#?(\d{1,10})(?: details?)?", key)
    if match:
        return task_card(db, actor, int(match[1]), at)
    match = re.fullmatch(r"(?:record )?(paid|received) (?:₹\s*|rs\.?\s*|inr\s*)?([0-9][0-9,]{0,12})(?:\.([0-9]{1,2}))?\s+(.+)", normalized, re.I)
    if match:
        manager(actor, owner_only=True)
        direction, rupees, fraction, description = match.groups()
        paise = int(rupees.replace(",", "")) * 100 + int((fraction or "").ljust(2, "0"))
        if paise <= 0:
            raise Problem("Enter an amount greater than zero.")
        description = required(description, "Ledger description")
        entry = {"type": "ledger", "direction": direction.lower(), "paise": paise, "description": description}
        save_draft(db, actor, entry)
        return draft_question(entry, f"Ledger draft: {direction.capitalize()} {money(paise)} · {description}",
                              [("Record", "confirm"), ("Cancel", "cancel")], "\nReply 'confirm' to record or 'cancel' to discard.")
    match = re.fullmatch(r"(?:my )?ledger(?: (.+))?", normalized, re.I)
    if match:
        return ledger_summary(db, actor, match[1] or "this month", at)
    if key.startswith("book "):
        manager(actor, owner_only=True)
        return "I couldn't draft that transaction. Try 'Record received INR 2500 from Acme' or 'Record paid INR 850 for supplies'."
    if key in {"my documents", "documents"}:
        manager(actor, owner_only=True)
        rows = db.execute("SELECT id,title FROM documents WHERE staff=? ORDER BY id DESC LIMIT 20", (actor["id"],))
        return "\n".join(f"#{doc['id']} {doc['title']}" for doc in rows) or "You have no saved documents."
    match = re.fullmatch(r"(?:(?:get|send)(?: me)? (?:document )?|(?:provide my) )(.+)", normalized, re.I)
    if match and not re.search(r"\battendance\b", match[1], re.I):
        reference = re.sub(r" sent to (?:oowl|owl|teamdesk)$", "", match[1], flags=re.I)
        try:
            doc = find_document(db, actor, reference)
        except Problem:
            draft = loose_draft(db, actor, normalized, at)  # "Get Rahul to review the designs"
            if draft:
                return draft
            raise
        return f"Document #{doc['id']} ready: {doc['title']}"
    match = re.fullmatch(r"(?:assign|ask|tell) (.+?)\s*(?:\s+to\s+|:\s*)(.+)", normalized, re.I)
    if match:
        manager(actor)
        people = drafting.match(staff_list(db), match[1])
        # "Assign the report to Rahul" names the person last, so read it again before saying nobody matches.
        return (not people and loose_draft(db, actor, normalized, at)) or draft_task(db, actor, people, match[1], match[2], at)
    match = re.fullmatch(r"task\s*#?(\d{1,10}) (update|note)\s*:?\s+(.+)", normalized, re.I)
    if match:
        task_note(db, actor, int(match[1]), match[3], at)
        return note_saved(db, actor, int(match[1]))
    match = re.fullmatch(r"task\s*#?(\d{1,10}) (?:update|note)", key)
    if match:
        return ask_note(db, actor, "update", int(match[1]), at)
    match = re.fullmatch(r"task\s*#?(\d{1,10}) time", key)
    if match:
        return f"Task #{match[1]} active time: {duration(task_minutes(task_history(db, actor, int(match[1])), at))}."
    if key in {"complete", "done", "completed"}:
        open_tasks = db.execute("SELECT id,title FROM tasks WHERE staff=? AND status!='completed' AND review IS NOT 'pending' ORDER BY id",
                                (actor["id"],)).fetchall()
        if len(open_tasks) == 1:
            return finish_task(db, actor, open_tasks[0]["id"], at, "Task #{} completed.", sent)
        if open_tasks:
            return tappable("Which task did you finish?", [option(f"#{task['id']} {task['title']}", f"task {task['id']} done") for task in open_tasks],
                            "Which task did you finish? Send 'Task #ID done'. Use 'My tasks' to see your task IDs.")
        return "You have no open tasks."
    match = re.fullmatch(r"task\s*#?(\d{1,10}) (start|started|resume|resumed|pause|paused|done|complete|completed)", key)
    if match:
        task_id, verb = match.groups()
        status = ("paused" if verb.startswith("paus") else "completed" if verb in {"done", "complete", "completed"} else "started")
        if status == "completed":
            return finish_task(db, actor, int(task_id), at, "Task #{} marked completed.", sent)
        if noun(db, int(task_id)) == "visit":
            return visits.answer(db, actor, int(task_id), "stopped" if status == "paused" else "working", at, sent)
        change_task(db, actor, int(task_id), status, at)
        return with_task(db, actor, f"Task #{task_id} marked {status}.", int(task_id))
    if key.startswith("remind me to "):
        details = normalized[len("remind me to "):]
        times = r"\s+(?=(?:in |at |on |today\b|tomorrow\b|(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\d{4}-))"
        for split in re.finditer(times, details, re.I):
            try:
                due = due_label(at, details[split.end():])
            except Problem:
                continue
            reminder = make_reminder(db, actor, {"title": details[:split.start()], "due": stamp(due)}, at)
            return f"Reminder #{reminder} set for {due:%d %b, %I:%M %p} IST."
        raise Problem("Include a time, for example 'Remind me to call the client at 10 tomorrow'.")
    match = re.fullmatch(r"reminder #?(\d{1,10}) done", key)
    if match:
        finish_reminder(db, actor, int(match[1]))
        return f"Reminder #{match[1]} marked done."
    match = re.fullmatch(r"reminder #?(\d{1,10}) (in 1 hour|tomorrow)", key)
    if match:
        due = at + (timedelta(hours=1) if match[2] == "in 1 hour" else timedelta(days=1))
        postpone_reminder(db, actor, int(match[1]), due)
        return f"I’ll remind you again on {due:%d %b at %I:%M %p} IST."
    if key in {"my reminders", "reminders"}:
        manager(actor)
        rows = db.execute("SELECT * FROM reminders WHERE staff=? AND done=0 ORDER BY due LIMIT 12", (actor["id"],))
        return "\n".join(f"#{r['id']} {r['title']} · {parse(r['due']):%d %b %I:%M %p} IST" for r in rows) or "You have no open reminders."
    if key in {"my tasks", "tasks", "task report", "team tasks", "task report this week", "task report this month"}:
        team = key != "my tasks" and actor["role"] in MANAGERS
        tasks = task_records(db, actor, at)
        if not team:
            tasks = [task for task in tasks if task["staff"] == actor["id"]]
        if key.endswith("this week"):
            cutoff = at.date() - timedelta(days=at.weekday())
            tasks = [task for task in tasks if parse(task["created"]).date() >= cutoff]
        if key.endswith("this month"):
            tasks = [task for task in tasks if parse(task["created"]).date() >= at.date().replace(day=1)]
        if not tasks:
            return "No tasks to show."
        counts = " · ".join(f"{sum(task['status'] == status for task in tasks)} {status}" for status in sorted(STATUSES))
        lines = [f"#{task['id']} {task['title']} · {task['assignee']} · {review_label(task) or (task['stage_label'] or task['status']).lower()}"
                 for task in tasks[:12]]
        return open_a_task(db, actor, "\n".join([counts, *lines]), [task for task in tasks if task["status"] != "completed"])
    if "attendance" in key:
        periods = r"today|yesterday|daily|weekly|monthly|this week|last week|this month|last month|\d{4}-\d{2}-\d{2} to \d{4}-\d{2}-\d{2}"
        match = re.fullmatch(rf"(?:show )?(.+?)(?:['’]s)? attendance(?: report)?(?: (?:for )?({periods}))?", normalized, re.I)
        target = actor["id"]
        period = key
        if match:
            name, period = match.groups()
            period = period or "today"
            if name.lower() in {"team", "everyone", "organization", "organisation"}:
                manager(actor)
                target = None
            elif name.lower() not in {"my", "me"}:
                manager(actor)
                target = named_staff(db, name)["id"]
        else:
            match = re.fullmatch(rf"(?:show )?attendance(?: report)?(?: (?:for )?({periods}))?", key)
            if not match:
                return loose_draft(db, actor, normalized, at) or "Try 'My attendance this week' or 'Team attendance this month'."
            period = match[1] or "today"
            target = None if actor["role"] in MANAGERS else actor["id"]
        start, end = report_period(period, at)
        return attendance_summary(db, actor, start, end, at, target)
    return (answer_draft(db, actor, normalized, at) or visits.said(db, actor, message, at, sent) or loose_draft(db, actor, normalized, at)
            or menu(db, actor, at))


def plain_task(db, actor):
    """The draft on screen was read as a visit, but nobody has to go anywhere."""
    row = db.execute("SELECT data FROM drafts WHERE staff=?", (actor["id"],)).fetchone()
    draft = json.loads(row["data"]) if row else {}
    if not draft.get("visit"):
        return NO_DRAFT
    draft |= {"visit": False, "title": draft["asked_for"]}
    save_draft(db, actor, draft)
    return draft_text(db, draft)


def finish_task(db, actor, task_id, at, done, sent=None):
    visit = visits.find(db, task_id)
    if visit and visit["stage"] not in ("leaving", *visits.CLOSED):
        return visits.answer(db, actor, task_id, "finished", at, sent)
    if change_task(db, actor, task_id, "completed", at) == "review":
        return f"Task #{task_id} sent to {person(db, get_task(db, actor, task_id)['reviewer'])['name']} for review."
    return done.format(task_id)


def review_label(task):
    return {"pending": "awaiting review", "changes": "changes requested", "approved": ""}.get(task["review"], "")


def unrecognized(db, actor, message, at):
    """Whether this is in someone's own words, not a command or an answer to a question. Whatever trying it did is undone."""
    db.execute("SAVEPOINT trial")
    try:
        return note_wanted(db, actor, message, at) is None and chat_command(db, actor, message, at) == command_help(actor)
    except Problem:
        return False
    finally:
        db.execute("ROLLBACK TO trial")
        db.execute("RELEASE trial")


def handle_chat(db, actor, message, at, channel="demo", parsed_command=None, parsed_task=None, sent=None, voice=False, tapped=None, verdict=None):
    message = required(message, "Message", 1200)
    chat = log_chat(db, actor["id"], "user", message, at, channel)
    db.execute("SAVEPOINT chat_action")
    try:
        note = None if tapped or parsed_command else note_wanted(db, actor, message, at)
        if tapped:
            reply = tapped_command(db, actor, tapped, at, sent)
        elif note:
            reply = save_note(db, actor, note, message, at)
        elif parsed_task:
            reply = parsed_draft(db, actor, parsed_task, at)
        else:
            reply = chat_command(db, actor, parsed_command or message, at, sent)
            if (reply == command_help(actor) and actor["role"] != "owner" and not parsed_command
                    and message.strip().casefold().rstrip(".!?") not in {"help", "menu"}):
                reply = updates.received(db, actor, chat, message, at, verdict, in_conversation(db, actor["id"], at)) or reply
    except Problem as error:
        db.execute("ROLLBACK TO chat_action")
        reply = error.args[0]  # Unlike str(error), this keeps its answers.
    finally:
        db.execute("RELEASE chat_action")
    if channel != "whatsapp":
        log_chat(db, actor["id"], "bot", reply, at, channel)
        return reply
    # Someone answering a colleague's message ("ok, coming") should not get the command list back.
    if (not tapped and reply in {command_help(actor), NO_DRAFT} and message.casefold().rstrip(".!?") not in {"help", "menu"}
            and in_conversation(db, actor["id"], at)):
        return None
    document = re.match(r"Document #([0-9]+) ready:", reply)
    if voice and not document:
        heard = f"Heard: “{message[:300]}”\n"
        reply = tappable(heard + answers.shown(reply), getattr(reply, "options", ()), heard + reply)
    reply_whatsapp(db, actor["id"], reply, at, document[1] if document else None)
    return reply


def tick(db, at):
    settings = get_settings(db)
    recurring_tasks(db, at, settings)
    if settings["auto_checkout"]:
        for row in db.execute("SELECT * FROM attendance WHERE clock_out IS NULL").fetchall():
            close_at = datetime.combine(date.fromisoformat(row["day"]), time.fromisoformat(settings["end"]), ZONE)
            close_at = max(close_at, parse(row["clock_in"]))
            if close_at <= at:
                finish_attendance(db, row["id"], close_at, automatic=True)
                notify(db, row["staff"], "attendance", f"Your shift was automatically closed at {close_at:%I:%M %p} IST.", at)
    rows = db.execute("SELECT * FROM reminders WHERE done=0 AND notified=0 AND due<=?", (stamp(at),)).fetchall()
    for row in rows:
        notify(db, row["staff"], "reminder", reminder_text(row), at)
        db.execute("UPDATE reminders SET notified=1 WHERE id=?", (row["id"],))
    tasks = db.execute("""
        SELECT t.id,t.staff,t.title,t.due FROM tasks t LEFT JOIN task_followups f ON t.id=f.task
        WHERE t.status!='completed' AND t.review IS NOT 'pending' AND t.due<=? AND f.task IS NULL AND t.id NOT IN (SELECT task FROM visits)
    """, (stamp(at),)).fetchall()
    for task in tasks:
        if once(db, f"due:{task['id']}:{task['due']}", at):
            ask = f"Task #{task['id']} is due: {task['title']}."
            notify(db, task["staff"], "task_due", progress_message(db, task, ask, f"{ask} Reply with your latest status."), at, task["id"])
        db.execute("INSERT INTO task_followups(task) VALUES (?)", (task["id"],))
        db.execute("INSERT OR REPLACE INTO daily_task_prompts VALUES (?,?)", (task["id"], at.date().isoformat()))
    visits.watch(db, at)
    morning_agendas(db, at, settings)
    remind_before_deadlines(db, at, settings)
    escalate_overdue(db, at, settings)
    close_of_day(db, at, settings)


def morning_agendas(db, at, settings):
    begin = datetime.combine(at.date(), time.fromisoformat(settings["agenda_time"]), ZONE)
    # Two hours covers a restart. Any later and it is no longer a morning agenda.
    if not settings["morning_agenda"] or off_day(at.date(), settings) or not begin <= at < begin + timedelta(hours=2):
        return
    today = at.date().isoformat()
    for row in db.execute("SELECT id FROM staff WHERE alerts='on' AND id NOT IN "
                          "(SELECT staff FROM attendance_leave WHERE day=? AND kind='leave')", (today,)).fetchall():
        if once(db, f"agenda:{today}:{row['id']}", at):
            text = agenda(db, person(db, row["id"]), at, automatic=True)
            if text:
                notify(db, row["id"], "agenda", text, at)


def remind_before_deadlines(db, at, settings):
    """Remind people who agreed to it before a deadline. The nudge at the deadline itself is separate."""
    if not settings["remind_before"]:
        return
    lead = timedelta(minutes=settings["remind_before"])
    for task in db.execute("""
        SELECT t.id,t.staff,t.title,t.due,(SELECT max(h.at) FROM task_history h WHERE h.task=t.id
            AND (h.kind IN ('reassigned','edited') OR (h.kind IS NULL AND h.note IS NULL AND h.status='assigned'))) AS told
        FROM tasks t JOIN staff s ON s.id=t.staff
        WHERE s.alerts='on' AND t.status!='completed' AND t.review IS NOT 'pending' AND t.due>? AND t.due<=?
            AND t.id NOT IN (SELECT task FROM visits)
    """, (stamp(at), stamp(at + lead))).fetchall():
        # Someone given the task, or its new deadline, inside this window has only just been told.
        if parse(task["told"]) <= parse(task["due"]) - lead and once(db, f"before:{task['id']}:{task['due']}:{task['staff']}", at):
            ask = f"Task #{task['id']}: {task['title']} is due {when(task['due'])}."
            notify(db, task["staff"], "task_soon", progress_message(
                db, task, ask, f"{ask} Reply “task {task['id']} done” when it’s finished."), at, task["id"])


def escalate_overdue(db, at, settings):
    """Tell a task's reviewer, or the chosen manager, once about each deadline that has been missed for long enough."""
    working = time.fromisoformat(settings["start"]) <= at.time() < time.fromisoformat(settings["end"])
    if not settings["escalate_after"] or not working or off_day(at.date(), settings):
        return
    overdue = {}
    agreed = {row["id"] for row in db.execute("SELECT id FROM staff WHERE alerts='on' AND role IN ('owner','manager')")}
    for task in db.execute("""
        SELECT t.id,t.title,t.due,t.staff,t.reviewer,s.name AS assignee FROM tasks t JOIN staff s ON s.id=t.staff
        WHERE t.status!='completed' AND t.review IS NOT 'pending' AND t.due<=? AND t.id NOT IN (SELECT task FROM visits) ORDER BY t.due,t.id
    """, (stamp(at - timedelta(hours=settings["escalate_after"])),)).fetchall():
        contact = task["reviewer"] or settings["escalate_to"]
        if contact in agreed and contact != task["staff"] and once(db, f"overdue:{task['id']}:{task['due']}:{contact}", at):
            overdue.setdefault(contact, []).append(task)
    for contact, tasks in overdue.items():
        lines = [f"#{task['id']} {task['title']} · {task['assignee']} · was due {parse(task['due']):%d %b, %I:%M %p}" for task in tasks[:10]]
        more = [f"and {len(tasks) - 10} more"] if len(tasks) > 10 else []
        text = "\n".join([f"{len(tasks)} overdue task{'' if len(tasks) == 1 else 's'} to follow up", *lines, *more])
        notify(db, contact, "task_overdue", open_a_task(db, person(db, contact), text, tasks), at)


def close_of_day(db, at, settings):
    if off_day(at.date(), settings) or at.time() < time.fromisoformat(settings["end"]):
        return
    today = at.date().isoformat()
    if settings["daily_followups"]:
        rows = db.execute("""
            SELECT t.id,t.staff,t.title FROM tasks t LEFT JOIN daily_task_prompts p ON p.task=t.id
            WHERE t.status!='completed' AND t.review IS NOT 'pending' AND substr(t.created,1,10)<? AND (p.day IS NULL OR p.day<?)
            AND t.id NOT IN (SELECT task FROM visits) AND NOT EXISTS (
                SELECT 1 FROM task_history h WHERE h.task=t.id AND h.actor=t.staff AND h.at LIKE ?
                AND (h.note IS NOT NULL OR h.status!='assigned')
            )
        """, (today, today, today + "%")).fetchall()
        for task in rows:
            notify(db, task["staff"], "task_followup", progress_message(
                db, task, f"How is task #{task['id']} going? {task['title']}",
                f"How is task #{task['id']} going? Reply 'Task {task['id']} update' followed by your progress on {task['title']}."), at, task["id"])
            db.execute("INSERT OR REPLACE INTO daily_task_prompts VALUES (?,?)", (task["id"], today))
    if settings["daily_summary"]:
        created = db.execute("INSERT OR IGNORE INTO daily_summaries VALUES (?)", (today,))
        if created.rowcount:
            summary = daily_summary(db, at)
            for owner in db.execute("SELECT id FROM staff WHERE role='owner'").fetchall():
                notify(db, owner["id"], "daily_summary", summary, at)


def date_range(start, end, at):
    try:
        first = date.fromisoformat(start) if start else at.date()
        last = date.fromisoformat(end) if end else first
        if first > last or (last - first).days > 366:
            raise ValueError
    except (TypeError, ValueError):
        raise Problem("Choose a valid date range of up to 367 days.") from None
    return first.isoformat(), last.isoformat()


def workspace(db, actor, at, start, end):
    today = at.date().isoformat()
    staff = [dict(row) for row in db.execute("SELECT id,name,job,role,phone,alerts FROM staff ORDER BY id")] if actor["role"] in MANAGERS else [actor]
    records = attendance_records(db, actor, start, end, at)
    current = records if start == end == today else attendance_records(db, actor, today, today, at)
    my_shift = current_attendance(db, actor["id"], at)
    if my_shift:
        shift_records = attendance_records(db, actor, my_shift["day"], my_shift["day"], at, actor["id"])
        my_shift = shift_records[0]
    steps = " ".join(f"WHEN h.kind='visit:{name}' THEN '{label}'" for name, label in visits.STEPS.items())
    activity = [dict(row) for row in db.execute(f"""
        SELECT at,name,detail FROM (
            SELECT h.at AS at,s.name AS name,CASE WHEN h.kind LIKE 'visit:%' THEN 'Visit #' ELSE 'Task #' END || t.id || ' · ' || CASE {steps}
                WHEN h.kind='submitted' THEN 'Sent for review' WHEN h.kind='approved' THEN 'Approved'
                WHEN h.kind='changes' THEN 'Changes requested' WHEN h.kind='reassigned' THEN 'Reassigned'
                WHEN h.kind='edited' THEN 'Details updated' WHEN h.note IS NOT NULL THEN 'Progress update' ELSE h.status END AS detail
            FROM task_history h JOIN staff s ON h.actor=s.id JOIN tasks t ON h.task=t.id
            WHERE h.kind IS NOT 'checklist' AND h.kind IS NOT 'visit:reason' AND (? OR t.staff=?)
            UNION ALL
            SELECT a.clock_out AS at,s.name AS name,CASE a.auto WHEN 1 THEN 'Automatically checked out' ELSE 'Checked out' END
            FROM attendance a JOIN staff s ON a.staff=s.id WHERE a.clock_out IS NOT NULL AND (? OR a.staff=?)
        ) ORDER BY at DESC LIMIT 8
    """, (actor["role"] in MANAGERS, actor["id"], actor["role"] in MANAGERS, actor["id"]))]
    return {
        "unread": sum(row["unread"] for row in conversations(db, actor)) if actor["role"] in MANAGERS else 0,
        "today": today, "now": stamp(at), "demo": DEMO, "actor": actor, "settings": get_settings(db),
        "staff": staff, "today_records": current, "my_shift": my_shift, "attendance": records, "tasks": task_records(db, actor, at),
        "visits": visits.records(db, actor, at), "updates": updates.feed(db, actor, at) if actor["role"] in MANAGERS else None,
        "projects": project_records(db, actor) if actor["role"] in MANAGERS else [],
        "templates": template_records(db, actor) if actor["role"] in MANAGERS else [],
        "attendance_totals": attendance_totals(db, actor, start, end, at, records=records), "activity": activity,
        "today_leave": [dict(row) for row in db.execute("SELECT staff,kind FROM attendance_leave WHERE day=? AND "
                       "(? OR staff=?)", (today, actor["role"] in MANAGERS, actor["id"]))],
        "reminders": [dict(row) for row in db.execute("SELECT * FROM reminders WHERE staff=? ORDER BY done,due", (actor["id"],))],
        "chats": [dict(row) for row in db.execute("SELECT * FROM (SELECT * FROM chats WHERE staff=? ORDER BY id DESC LIMIT 80) ORDER BY id", (actor["id"],))],
    }


def csv_text(rows, columns):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow([label for key, label in columns])
    for row in rows:
        values = [row.get(key, "") for key, label in columns]
        writer.writerow(["'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v for v in values])
    return "\ufeff" + stream.getvalue()

