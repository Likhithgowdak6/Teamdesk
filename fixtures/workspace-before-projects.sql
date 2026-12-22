-- A workspace written by the release before projects, reviews and checklists. test_saas.py upgrades it.
BEGIN TRANSACTION;
CREATE TABLE attendance (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id),
    day TEXT NOT NULL, clock_in TEXT NOT NULL, clock_out TEXT, auto INTEGER DEFAULT 0,
    UNIQUE(staff, day)
);
INSERT INTO "attendance" VALUES(1,3,'2026-12-14','2026-12-14T09:35:00+05:30','2026-12-14T18:00:00+05:30',0);
CREATE TABLE attendance_leave (
    staff INTEGER NOT NULL REFERENCES staff(id), day TEXT NOT NULL, kind TEXT NOT NULL,
    PRIMARY KEY (staff, day)
);
CREATE TABLE breaks (
    id INTEGER PRIMARY KEY, attendance INTEGER NOT NULL REFERENCES attendance(id),
    start TEXT NOT NULL, end TEXT
);
CREATE TABLE chat_reads (
    viewer INTEGER NOT NULL REFERENCES staff(id), staff INTEGER NOT NULL REFERENCES staff(id),
    last INTEGER NOT NULL, PRIMARY KEY (viewer, staff)
);
CREATE TABLE chats (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), side TEXT NOT NULL,
    body TEXT NOT NULL, at TEXT NOT NULL, channel TEXT NOT NULL,
    sender INTEGER REFERENCES staff(id), delivery INTEGER REFERENCES outbox(id)
);
INSERT INTO "chats" VALUES(1,3,'bot','Task #1: Design the lobby poster. Due 15 Dec, 05:00 PM IST. Reply “task 1 started” with your update.','2026-12-14T10:00:00+05:30','notice',NULL,1);
INSERT INTO "chats" VALUES(2,1,'bot','Task #1: Design the lobby poster · started by Ravi.','2026-12-14T10:30:00+05:30','notice',NULL,2);
INSERT INTO "chats" VALUES(3,1,'bot','Task #1: Design the lobby poster · paused by Ravi.','2026-12-14T12:00:00+05:30','notice',NULL,3);
INSERT INTO "chats" VALUES(4,1,'bot','Task #1 update from Ravi: First draft is ready','2026-12-14T12:05:00+05:30','notice',NULL,4);
INSERT INTO "chats" VALUES(5,1,'bot','Task #1: Design the lobby poster · started by Ravi.','2026-12-14T13:00:00+05:30','notice',NULL,5);
INSERT INTO "chats" VALUES(6,1,'bot','Task #1: Design the lobby poster · completed by Ravi.','2026-12-14T13:45:00+05:30','notice',NULL,6);
INSERT INTO "chats" VALUES(7,3,'bot','Task #2: Post the daily offer. Due 15 Dec, 11:00 AM IST. Reply “task 2 started” with your update.','2026-12-14T11:00:00+05:30','notice',NULL,7);
INSERT INTO "chats" VALUES(8,2,'bot','Task #3: =Order printer ink. Reply “task 3 started” with your update.','2026-12-14T11:30:00+05:30','notice',NULL,8);
INSERT INTO "chats" VALUES(9,3,'bot','Task #4: Call the paper supplier. Due 14 Dec, 04:00 PM IST. Reply “task 4 started” with your update.','2026-12-14T11:40:00+05:30','notice',NULL,9);
INSERT INTO "chats" VALUES(10,1,'bot','Task #4: Call the paper supplier · started by Ravi.','2026-12-14T15:00:00+05:30','notice',NULL,10);
INSERT INTO "chats" VALUES(11,3,'bot','Task #4 is due: Call the paper supplier. Reply with your latest status.','2026-12-14T16:05:00+05:30','notice',NULL,11);
CREATE TABLE daily_summaries (day TEXT PRIMARY KEY);
CREATE TABLE daily_task_prompts (
    task INTEGER PRIMARY KEY REFERENCES tasks(id), day TEXT NOT NULL
);
INSERT INTO "daily_task_prompts" VALUES(4,'2026-12-14');
CREATE TABLE documents (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id),
    title TEXT NOT NULL, name_key TEXT NOT NULL, uploaded TEXT NOT NULL, content BLOB NOT NULL,
    UNIQUE(staff, name_key)
);
CREATE TABLE drafts (staff INTEGER PRIMARY KEY REFERENCES staff(id), data TEXT NOT NULL);
INSERT INTO "drafts" VALUES(1,'{"title": "Book the hall", "staff": 3, "due": null, "priority": "normal", "repeat": null}');
CREATE TABLE inbound (
    id TEXT PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id),
    kind TEXT NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL, done INTEGER DEFAULT 0,
    provider TEXT NOT NULL DEFAULT 'meta', connection_id TEXT
);
CREATE TABLE ledger (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), direction TEXT NOT NULL,
    paise INTEGER NOT NULL, description TEXT NOT NULL, day TEXT NOT NULL
);
CREATE TABLE outbox (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), kind TEXT NOT NULL,
    body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER DEFAULT 0,
    next_try TEXT NOT NULL, detail TEXT, provider TEXT NOT NULL DEFAULT 'meta', request_key TEXT, connection_id TEXT
);
INSERT INTO "outbox" VALUES(1,3,'task','Task #1: Design the lobby poster. Due 15 Dec, 05:00 PM IST. Reply “task 1 started” with your update.','pending',0,'2026-12-14T10:00:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(2,1,'task_update','Task #1: Design the lobby poster · started by Ravi.','pending',0,'2026-12-14T10:30:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(3,1,'task_update','Task #1: Design the lobby poster · paused by Ravi.','pending',0,'2026-12-14T12:00:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(4,1,'task_update','Task #1 update from Ravi: First draft is ready','pending',0,'2026-12-14T12:05:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(5,1,'task_update','Task #1: Design the lobby poster · started by Ravi.','pending',0,'2026-12-14T13:00:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(6,1,'task_update','Task #1: Design the lobby poster · completed by Ravi.','pending',0,'2026-12-14T13:45:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(7,3,'task','Task #2: Post the daily offer. Due 15 Dec, 11:00 AM IST. Reply “task 2 started” with your update.','pending',0,'2026-12-14T11:00:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(8,2,'task','Task #3: =Order printer ink. Reply “task 3 started” with your update.','pending',0,'2026-12-14T11:30:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(9,3,'task','Task #4: Call the paper supplier. Due 14 Dec, 04:00 PM IST. Reply “task 4 started” with your update.','pending',0,'2026-12-14T11:40:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(10,1,'task_update','Task #4: Call the paper supplier · started by Ravi.','pending',0,'2026-12-14T15:00:00+05:30',NULL,'meta',NULL,NULL);
INSERT INTO "outbox" VALUES(11,3,'task_due','Task #4 is due: Call the paper supplier. Reply with your latest status.','pending',0,'2026-12-14T16:05:00+05:30',NULL,'meta',NULL,NULL);
CREATE TABLE reminders (
    id INTEGER PRIMARY KEY, staff INTEGER NOT NULL REFERENCES staff(id), title TEXT NOT NULL,
    due TEXT NOT NULL, done INTEGER DEFAULT 0, notified INTEGER DEFAULT 0
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO "settings" VALUES('organization','"Sample"');
CREATE TABLE staff (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT UNIQUE NOT NULL,
    role TEXT NOT NULL, job TEXT NOT NULL, last_message TEXT
);
INSERT INTO "staff" VALUES(1,'Owner','919111222333','owner','Workspace owner',NULL);
INSERT INTO "staff" VALUES(2,'Asha','919222233333','manager','Studio manager',NULL);
INSERT INTO "staff" VALUES(3,'Ravi','919333344444','employee','Designer',NULL);
CREATE TABLE task_followups (task INTEGER PRIMARY KEY REFERENCES tasks(id));
INSERT INTO "task_followups" VALUES(4);
CREATE TABLE task_history (
    id INTEGER PRIMARY KEY, task INTEGER NOT NULL REFERENCES tasks(id),
    actor INTEGER NOT NULL REFERENCES staff(id), status TEXT NOT NULL, at TEXT NOT NULL
, note TEXT);
INSERT INTO "task_history" VALUES(1,1,1,'assigned','2026-12-14T10:00:00+05:30',NULL);
INSERT INTO "task_history" VALUES(2,1,3,'started','2026-12-14T10:30:00+05:30',NULL);
INSERT INTO "task_history" VALUES(3,1,3,'paused','2026-12-14T12:00:00+05:30',NULL);
INSERT INTO "task_history" VALUES(4,1,3,'paused','2026-12-14T12:05:00+05:30','First draft is ready');
INSERT INTO "task_history" VALUES(5,1,3,'started','2026-12-14T13:00:00+05:30',NULL);
INSERT INTO "task_history" VALUES(6,1,3,'completed','2026-12-14T13:45:00+05:30',NULL);
INSERT INTO "task_history" VALUES(7,2,2,'assigned','2026-12-14T11:00:00+05:30',NULL);
INSERT INTO "task_history" VALUES(8,3,1,'assigned','2026-12-14T11:30:00+05:30',NULL);
INSERT INTO "task_history" VALUES(9,4,1,'assigned','2026-12-14T11:40:00+05:30',NULL);
INSERT INTO "task_history" VALUES(10,4,3,'started','2026-12-14T15:00:00+05:30',NULL);
CREATE TABLE task_schedules (
    id INTEGER PRIMARY KEY REFERENCES tasks(id), cadence TEXT NOT NULL, next_due TEXT NOT NULL,
    anchor_day INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
INSERT INTO "task_schedules" VALUES(2,'daily','2026-12-16T11:00:00+05:30',15,1);
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, staff INTEGER NOT NULL REFERENCES staff(id),
    creator INTEGER NOT NULL REFERENCES staff(id), due TEXT, priority TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'assigned', created TEXT NOT NULL
);
INSERT INTO "tasks" VALUES(1,'Design the lobby poster',3,1,'2026-12-15T17:00:00+05:30','high','completed','2026-12-14T10:00:00+05:30');
INSERT INTO "tasks" VALUES(2,'Post the daily offer',3,2,'2026-12-15T11:00:00+05:30','normal','assigned','2026-12-14T11:00:00+05:30');
INSERT INTO "tasks" VALUES(3,'=Order printer ink',2,1,NULL,'normal','assigned','2026-12-14T11:30:00+05:30');
INSERT INTO "tasks" VALUES(4,'Call the paper supplier',3,1,'2026-12-14T16:00:00+05:30','low','started','2026-12-14T11:40:00+05:30');
CREATE INDEX attendance_day ON attendance(day);
CREATE INDEX tasks_staff ON tasks(staff, status);
CREATE INDEX chats_staff ON chats(staff, id);
CREATE INDEX outbox_pending ON outbox(status, next_try);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('tasks',4);
COMMIT;
