"""Teamdesk workspace, attendance, task and chat rules."""
import base64
import csv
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
CREATE INDEX IF NOT EXISTS attendance_day ON attendance(day);
CREATE INDEX IF NOT EXISTS tasks_staff ON tasks(staff, status);
CREATE INDEX IF NOT EXISTS chats_staff ON chats(staff, id);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox(status, next_try);
"""

DEFAULTS = {
    "organization": "My workspace", "start": "09:30", "end": "18:30",
    "weekly_off": [6], "holidays": [], "auto_checkout": True,
    "daily_summary": True, "daily_followups": True,
}


def now():
    return datetime.now(ZONE)


def stamp(at):
    return at.isoformat(timespec="seconds")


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
    db.execute("INSERT INTO chats(staff,side,body,at,channel,sender,delivery) VALUES (?,?,?,?,?,?,?)", (
        staff, side, body, stamp(at), channel, sender, delivery,
    ))


def queue_whatsapp(db, staff, kind, body, at):
    scope = WORKSPACE.get()
    if scope and not scope["credentials"]:
        return None
    return db.execute("INSERT INTO outbox(staff,kind,body,next_try,provider,connection_id) VALUES (?,?,?,?,?,?)", (
        staff, kind, body, stamp(at), provider(), connection_id(),
    )).lastrowid


def reply_whatsapp(db, staff, body, at, document=None):
    delivery = queue_whatsapp(db, staff, "document" if document else "reply", document or body[:4000], at)
    log_chat(db, staff, "bot", body, at, "whatsapp", delivery=delivery)


def notify(db, staff, kind, body, at):
    delivery = None if DEMO else queue_whatsapp(db, staff, kind, body, at)
    log_chat(db, staff, "bot", body, at, "notice", delivery=delivery)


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
        SELECT * FROM (SELECT c.id,c.side,c.body,c.at,c.channel,s.name AS sender,o.status
        FROM chats c LEFT JOIN staff s ON s.id=c.sender LEFT JOIN outbox o ON o.id=c.delivery
        WHERE c.staff=? ORDER BY c.id DESC LIMIT 200) ORDER BY id
    """, (member["id"],))]
    if messages:
        db.execute("INSERT OR REPLACE INTO chat_reads(viewer,staff,last) VALUES (?,?,?)",
                   (actor["id"], member["id"], messages[-1]["id"]))
    return messages


def send_message(db, actor, staff, message, at):
    member = conversation_member(db, actor, staff)
    message = required(message, "Message", 1200)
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
        for table in ("inbound", "outbox"):
            columns = {column["name"] for column in db.execute(f"PRAGMA table_info({table})")}
            if "provider" not in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN provider TEXT NOT NULL DEFAULT 'meta'")
            if "connection_id" not in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN connection_id TEXT")
            if table == "outbox" and "request_key" not in columns:
                db.execute("ALTER TABLE outbox ADD COLUMN request_key TEXT")
        if "note" not in {column["name"] for column in db.execute("PRAGMA table_info(task_history)")}:
            db.execute("ALTER TABLE task_history ADD COLUMN note TEXT")
        columns = {column["name"] for column in db.execute("PRAGMA table_info(chats)")}
        for column, target in (("sender", "staff"), ("delivery", "outbox")):
            if column not in columns:
                db.execute(f"ALTER TABLE chats ADD COLUMN {column} INTEGER REFERENCES {target}(id)")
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


def make_task(db, actor, data, at, announce=True):
    manager(actor)
    title = required(data.get("title"), "Task", 150)
    assignee = person(db, data.get("staff"))
    due = stamp(local_datetime(data["due"])) if data.get("due") else None
    priority = data.get("priority", "normal")
    if priority not in ("low", "normal", "high"):
        raise Problem("Choose a valid priority.")
    repeat = data.get("repeat") or None
    if repeat and (repeat not in ("daily", "weekly", "monthly") or not due or parse(due) <= at):
        raise Problem("Recurring tasks need a future deadline and a daily, weekly, or monthly schedule.")
    row = db.execute("INSERT INTO tasks(title,staff,creator,due,priority,created) VALUES (?,?,?,?,?,?)", (
        title, assignee["id"], actor["id"], due, priority, stamp(at),
    ))
    task_id = row.lastrowid
    db.execute("INSERT INTO task_history(task,actor,status,at) VALUES (?,?,?,?)", (
        task_id, actor["id"], "assigned", stamp(at),
    ))
    if repeat:
        due_at = parse(due)
        db.execute("INSERT INTO task_schedules(id,cadence,next_due,anchor_day) VALUES (?,?,?,?)",
                   (task_id, repeat, stamp(next_repeat(due_at, repeat, due_at.day)), due_at.day))
    if announce:
        deadline = f" Due {parse(due):%d %b, %I:%M %p} IST." if due else ""
        notify(db, assignee["id"], "task", f"Task #{task_id}: {title}.{deadline} Reply “task {task_id} started” with your update.", at)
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
        SELECT t.*,s.cadence,s.next_due,s.anchor_day FROM task_schedules s
        JOIN tasks t ON t.id=s.id WHERE s.active=1 AND s.next_due<=?
    """, (stamp(datetime.combine(at.date(), time.max, ZONE)),)).fetchall()
    for row in rows:
        due = parse(row["next_due"])
        while due.date() < at.date():
            due = next_repeat(due, row["cadence"], row["anchor_day"])
        if due.date() == at.date() and at.time() >= time.fromisoformat(settings["start"]):
            make_task(db, person(db, row["creator"]), {
                "title": row["title"], "staff": row["staff"], "priority": row["priority"], "due": stamp(due),
            }, at)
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
    task = get_task(db, actor, task_id)
    if status == task["status"]:
        return
    if status not in TRANSITIONS[task["status"]]:
        raise Problem(f"This task cannot move from {task['status']} to {status}.")
    db.execute("UPDATE tasks SET status=? WHERE id=?", (status, task_id))
    db.execute("INSERT INTO task_history(task,actor,status,at) VALUES (?,?,?,?)", (
        task_id, actor["id"], status, stamp(at),
    ))
    if announce and task["creator"] != actor["id"]:
        notify(db, task["creator"], "task_update", f"Task #{task_id}: {task['title']} · {status} by {actor['name']}.", at)


def task_note(db, actor, task_id, note, at):
    task = get_task(db, actor, task_id)
    if task["status"] == "completed":
        raise Problem("This task is already complete.")
    note = required(note, "Progress update", 500)
    db.execute("INSERT INTO task_history(task,actor,status,at,note) VALUES (?,?,?,?,?)",
               (task["id"], actor["id"], task["status"], stamp(at), note))
    if task["creator"] != actor["id"]:
        notify(db, task["creator"], "task_update", f"Task #{task['id']} update from {actor['name']}: {note}", at)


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
        SELECT h.status,h.at,h.note,s.name FROM task_history h JOIN staff s ON h.actor=s.id
        WHERE h.task=? ORDER BY h.id
    """, (task["id"],))]


def task_records(db, actor):
    query = """
        SELECT t.*,s.name AS assignee,r.cadence AS repeat,r.active AS repeating,r.next_due FROM tasks t
        JOIN staff s ON t.staff=s.id LEFT JOIN task_schedules r ON r.id=t.id
    """
    if actor["role"] in MANAGERS:
        return [dict(row) for row in db.execute(query + " ORDER BY t.id DESC")]
    return [dict(row) for row in db.execute(query + " WHERE t.staff=? ORDER BY t.id DESC", (actor["id"],))]


def make_reminder(db, actor, data, at):
    manager(actor)
    title = required(data.get("title"), "Reminder", 150)
    due = local_datetime(data.get("due"))
    if due <= at:
        raise Problem("Choose a reminder time in the future.")
    cursor = db.execute("INSERT INTO reminders(staff,title,due) VALUES (?,?,?)", (actor["id"], title, stamp(due)))
    return cursor.lastrowid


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


def due_label(at, text):
    text = text.strip(" .").lower()
    explicit = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ t](\d{2}:\d{2})", text)
    if explicit:
        return local_datetime("T".join(explicit.groups()))
    relative = re.fullmatch(r"(?:in )?(\d{1,4}) (minute|hour|day)s?", text)
    if relative:
        amount, unit = relative.groups()
        return at + timedelta(**{unit + "s": int(amount)})
    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    names = "today|tomorrow|" + "|".join(weekdays)
    text = re.sub(r"^(?:on|at) ", "", text)
    text = re.sub(rf"^(.+?) (?:on )?({names})$", r"\2 \1", text)
    match = re.fullmatch(rf"(?:({names})(?: at)?\s*)?(?:(\d{{1,2}})(?::(\d{{2}}))?\s*(am|pm)?)?", text)
    if not match or not any(match.groups()):
        raise Problem("Use a deadline such as “tomorrow at 3 pm”, “in 30 minutes”, or “2027-01-05 14:30”.")
    day, hour_text, minute, meridiem = match.groups()
    hour, minute = int(hour_text or "17"), int(minute or "0")
    if meridiem and 1 <= hour <= 12:
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    elif meridiem:
        raise Problem("Enter a valid deadline.")
    elif hour_text and len(hour_text) == 1 and 1 <= hour <= 7:
        hour += 12
    offset = 1 if day == "tomorrow" else (weekdays.index(day) - at.weekday()) % 7 if day in weekdays else 0
    try:
        result = datetime.combine(at.date() + timedelta(days=offset), time(hour, minute), ZONE)
    except ValueError:
        raise Problem("Enter a valid deadline.") from None
    if day is None and result <= at:
        result += timedelta(days=1)
    if day in weekdays and result < at:
        result += timedelta(days=7)
    return result


def named_staff(db, name):
    found = [row for row in db.execute("SELECT id,name FROM staff") if (
        row["name"].casefold() == name.casefold() or row["name"].split()[0].casefold() == name.casefold()
    )]
    exact = [row for row in found if row["name"].casefold() == name.casefold()]
    found = exact or found
    if len(found) != 1:
        raise Problem("Use the team member’s full name as it appears in the directory.")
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
    completed = db.execute("SELECT count(*) FROM task_history WHERE status='completed' AND at LIKE ?",
                           (today + "%",)).fetchone()[0]
    updates = db.execute("SELECT count(*) FROM task_history WHERE at LIKE ? AND status!='assigned'",
                         (today + "%",)).fetchone()[0]
    attended = db.execute("SELECT count(*) FROM attendance WHERE day=?", (today,)).fetchone()[0]
    opened = [task for task in tasks if task["status"] != "completed"]
    due = db.execute("SELECT count(*) FROM tasks WHERE status!='completed' AND due<=?", (stamp(at),)).fetchone()[0]
    lines = [f"Daily team summary · {at:%d %b}", f"{completed} tasks completed today · {updates} progress updates",
             f"{len(opened)} open · {due} overdue · {attended} checked in"]
    lines.extend(f"#{task['id']} {task['title']} · {task['status']}" for task in opened[:8])
    return "\n".join(lines)


NO_DRAFT = "You have no task or ledger draft to confirm or cancel."


def command_help(actor):
    options = "Check in · Start break · Back from break · Check out · My tasks · Task 1 started · My attendance this week"
    if actor["role"] in MANAGERS:
        options += "\nAssign Rahul to review designs by tomorrow at 3 pm · Team attendance this month · Remind me to call the client in 30 minutes"
    return options


def chat_command(db, actor, message, at):
    normalized = re.sub(r"\s+", " ", message.strip()).rstrip(".!?")
    key = normalized.casefold()
    aliases = {
        "in": "check in", "out": "check out",
        "check in": "check in", "check-in": "check in", "clock in": "check in", "punch in": "check in",
        "check out": "check out", "check-out": "check out", "clock out": "check out", "punch out": "check out",
        "break": "start break", "start break": "start break", "lunch break": "start break",
        "end break": "end break", "back from break": "end break", "resume work": "end break",
    }
    if key in aliases:
        return attendance_action(db, actor, aliases[key], at)
    if key in {"daily summary", "team summary", "today's summary"}:
        manager(actor)
        return daily_summary(db, at)
    if key in {"confirm", "yes", "cancel", "no"}:
        draft = db.execute("SELECT data FROM drafts WHERE staff=?", (actor["id"],)).fetchone()
        if not draft:
            return NO_DRAFT
        data = json.loads(draft["data"])
        is_ledger = data.get("type") == "ledger"
        if key in {"confirm", "yes"}:
            if is_ledger:
                entry = save_ledger_entry(db, actor, data, at)
                reply = f"Ledger entry #{entry} recorded."
            else:
                task = make_task(db, actor, data, at)
                reply = f"Task #{task} assigned."
        else:
            reply = "Ledger draft cancelled." if is_ledger else "Task draft cancelled."
        db.execute("DELETE FROM drafts WHERE staff=?", (actor["id"],))
        return reply
    match = re.fullmatch(r"(?:record )?(paid|received) (?:₹\s*|rs\.?\s*|inr\s*)?([0-9][0-9,]{0,12})(?:\.([0-9]{1,2}))?\s+(.+)", normalized, re.I)
    if match:
        manager(actor, owner_only=True)
        direction, rupees, fraction, description = match.groups()
        paise = int(rupees.replace(",", "")) * 100 + int((fraction or "").ljust(2, "0"))
        if paise <= 0:
            raise Problem("Enter an amount greater than zero.")
        description = required(description, "Ledger description")
        entry = {"type": "ledger", "direction": direction.lower(), "paise": paise, "description": description}
        db.execute("INSERT OR REPLACE INTO drafts VALUES (?,?)", (actor["id"], json.dumps(entry)))
        return f"Ledger draft: {direction.capitalize()} {money(paise)} · {description}\nReply 'confirm' to record or 'cancel' to discard."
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
        doc = find_document(db, actor, reference)
        return f"Document #{doc['id']} ready: {doc['title']}"
    match = re.fullmatch(r"(?:assign|ask|tell) (.+?)\s*(?:\s+to\s+|:\s*)(.+)", normalized, re.I)
    if match:
        manager(actor)
        name, title = match.groups()
        assignee = named_staff(db, name)
        recurrence = re.search(r"\s+(daily|weekly|monthly|every day|every week|every month)$", title, re.I)
        repeat = None
        if recurrence:
            repeat = {"every day": "daily", "every week": "weekly", "every month": "monthly"}.get(
                recurrence[1].lower(), recurrence[1].lower())
            title = title[:recurrence.start()]
        priority_match = re.search(r"\s+priority (low|normal|high)$", title, re.I)
        priority = priority_match[1].lower() if priority_match else "normal"
        if priority_match:
            title = title[:priority_match.start()]
        deadline = re.search(r"\s+(?:by|due|before)\s+(.+)$", title, re.I)
        if deadline is None:
            deadline = re.search(r"\s+((?:today|tomorrow|in \d+ (?:minutes?|hours?|days?))(?: at .+)?)$", title, re.I)
        due = stamp(due_label(at, deadline[1])) if deadline else None
        if repeat and not due:
            raise Problem("Include the first deadline for a recurring task.")
        task = {"staff": assignee["id"], "title": required(title[:deadline.start()] if deadline else title, "Task"),
                "priority": priority, "due": due, "repeat": repeat}
        db.execute("INSERT OR REPLACE INTO drafts VALUES (?,?)", (actor["id"], json.dumps(task)))
        deadline_text = f"\nDue {parse(due):%d %b, %I:%M %p} IST" if due else ""
        if repeat:
            deadline_text += f"\nRepeats {repeat}"
        return f"Task draft for {assignee['name']}\n{task['title']}{deadline_text}\nReply “confirm” to assign or “cancel” to discard."
    match = re.fullmatch(r"task\s*#?(\d{1,10}) (update|note)\s*:?\s+(.+)", normalized, re.I)
    if match:
        task_note(db, actor, int(match[1]), match[3], at)
        return f"Progress saved on task #{match[1]}."
    match = re.fullmatch(r"task\s*#?(\d{1,10}) time", key)
    if match:
        return f"Task #{match[1]} active time: {duration(task_minutes(task_history(db, actor, int(match[1])), at))}."
    if key in {"complete", "done", "completed"}:
        open_tasks = db.execute("SELECT id FROM tasks WHERE staff=? AND status!='completed' ORDER BY id", (actor["id"],)).fetchall()
        if len(open_tasks) == 1:
            task_id = open_tasks[0]["id"]
            change_task(db, actor, task_id, "completed", at)
            return f"Task #{task_id} completed."
        if open_tasks:
            return "Which task did you finish? Send 'Task #ID done'. Use 'My tasks' to see your task IDs."
        return "You have no open tasks."
    match = re.fullmatch(r"task\s*#?(\d{1,10}) (start|started|resume|resumed|pause|paused|done|complete|completed)", key)
    if match:
        task_id, verb = match.groups()
        status = ("paused" if verb.startswith("paus") else "completed" if verb in {"done", "complete", "completed"} else "started")
        change_task(db, actor, int(task_id), status, at)
        return f"Task #{task_id} marked {status}."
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
    if key in {"my reminders", "reminders"}:
        manager(actor)
        rows = db.execute("SELECT * FROM reminders WHERE staff=? AND done=0 ORDER BY due LIMIT 12", (actor["id"],))
        return "\n".join(f"#{r['id']} {r['title']} · {parse(r['due']):%d %b %I:%M %p} IST" for r in rows) or "You have no open reminders."
    if key in {"my tasks", "tasks", "task report", "team tasks", "task report this week", "task report this month"}:
        team = key != "my tasks" and actor["role"] in MANAGERS
        tasks = task_records(db, actor)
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
        lines = [f"#{task['id']} {task['title']} · {task['assignee']} · {task['status']}" for task in tasks[:12]]
        return "\n".join([counts, *lines])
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
                return "Try 'My attendance this week' or 'Team attendance this month'."
            period = match[1] or "today"
            target = None if actor["role"] in MANAGERS else actor["id"]
        start, end = report_period(period, at)
        return attendance_summary(db, actor, start, end, at, target)
    return command_help(actor)


def handle_chat(db, actor, message, at, channel="demo", parsed_command=None):
    message = required(message, "Message", 1200)
    log_chat(db, actor["id"], "user", message, at, channel)
    db.execute("SAVEPOINT chat_action")
    try:
        reply = chat_command(db, actor, parsed_command or message, at)
    except Problem as error:
        db.execute("ROLLBACK TO chat_action")
        reply = str(error)
    finally:
        db.execute("RELEASE chat_action")
    if channel != "whatsapp":
        log_chat(db, actor["id"], "bot", reply, at, channel)
        return reply
    # Someone answering a colleague's message ("ok, coming") should not get the command list back.
    if (reply in {command_help(actor), NO_DRAFT} and message.casefold().rstrip(".!?") != "help"
            and in_conversation(db, actor["id"], at)):
        return None
    document = re.match(r"Document #([0-9]+) ready:", reply)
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
        notify(db, row["staff"], "reminder", f"Reminder #{row['id']}: {row['title']}", at)
        db.execute("UPDATE reminders SET notified=1 WHERE id=?", (row["id"],))
    tasks = db.execute("""
        SELECT t.id,t.staff,t.title FROM tasks t LEFT JOIN task_followups f ON t.id=f.task
        WHERE t.status!='completed' AND t.due<=? AND f.task IS NULL
    """, (stamp(at),)).fetchall()
    for task in tasks:
        notify(db, task["staff"], "task_due",
               f"Task #{task['id']} is due: {task['title']}. Reply with your latest status.", at)
        db.execute("INSERT INTO task_followups(task) VALUES (?)", (task["id"],))
        db.execute("INSERT OR REPLACE INTO daily_task_prompts VALUES (?,?)", (task["id"], at.date().isoformat()))
    close_of_day(db, at, settings)


def close_of_day(db, at, settings):
    if off_day(at.date(), settings) or at.time() < time.fromisoformat(settings["end"]):
        return
    today = at.date().isoformat()
    if settings["daily_followups"]:
        rows = db.execute("""
            SELECT t.id,t.staff,t.title FROM tasks t LEFT JOIN daily_task_prompts p ON p.task=t.id
            WHERE t.status!='completed' AND substr(t.created,1,10)<? AND (p.day IS NULL OR p.day<?)
            AND NOT EXISTS (
                SELECT 1 FROM task_history h WHERE h.task=t.id AND h.actor=t.staff AND h.at LIKE ?
                AND (h.note IS NOT NULL OR h.status!='assigned')
            )
        """, (today, today, today + "%")).fetchall()
        for task in rows:
            notify(db, task["staff"], "task_followup",
                   f"How is task #{task['id']} going? Reply 'Task {task['id']} update' followed by your progress on {task['title']}.", at)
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
    staff = [dict(row) for row in db.execute("SELECT id,name,job,role,phone FROM staff ORDER BY id")] if actor["role"] in MANAGERS else [actor]
    records = attendance_records(db, actor, start, end, at)
    current = records if start == end == today else attendance_records(db, actor, today, today, at)
    my_shift = current_attendance(db, actor["id"], at)
    if my_shift:
        shift_records = attendance_records(db, actor, my_shift["day"], my_shift["day"], at, actor["id"])
        my_shift = shift_records[0]
    activity = [dict(row) for row in db.execute("""
        SELECT at,name,detail FROM (
            SELECT h.at AS at,s.name AS name,'Task #' || t.id || ' · ' || CASE
                WHEN h.note IS NOT NULL THEN 'Progress update' ELSE h.status END AS detail
            FROM task_history h JOIN staff s ON h.actor=s.id JOIN tasks t ON h.task=t.id
            WHERE ? OR t.staff=?
            UNION ALL
            SELECT a.clock_out AS at,s.name AS name,CASE a.auto WHEN 1 THEN 'Automatically checked out' ELSE 'Checked out' END
            FROM attendance a JOIN staff s ON a.staff=s.id WHERE a.clock_out IS NOT NULL AND (? OR a.staff=?)
        ) ORDER BY at DESC LIMIT 8
    """, (actor["role"] in MANAGERS, actor["id"], actor["role"] in MANAGERS, actor["id"]))]
    return {
        "unread": sum(row["unread"] for row in conversations(db, actor)) if actor["role"] in MANAGERS else 0,
        "today": today, "now": stamp(at), "demo": DEMO, "actor": actor, "settings": get_settings(db),
        "staff": staff, "today_records": current, "my_shift": my_shift, "attendance": records, "tasks": task_records(db, actor),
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

