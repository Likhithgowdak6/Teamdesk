"""Client visits: each step with its time, the question at the visit time, and what happens when nobody answers it."""
import re
from datetime import timedelta

import teamdesk as app
from answers import option, tappable

# Every step someone can record, as it reads in the visit's history.
STEPS = {
    "confirmed": "Said they’ll be there", "coming": "On the way", "late": "Running late", "declined": "Can’t go",
    "reached": "Reached the client", "working": "Started work", "stopped": "Stopped midway", "finished": "Finished work",
    "leaving": "Left the client", "back": "Back from the visit", "home": "Went home", "cancelled": "Visit cancelled",
}
BEFORE = ("planned", "coming")
CLOSED = ("back", "home", "cancelled")
NEXT = {
    "planned": {"confirmed", "coming", "late", "declined", "reached", "working"},
    "coming": {"late", "declined", "reached", "working"},
    "declined": {"confirmed", "coming", "late", "reached"},
    "reached": {"working", "finished", "leaving"},
    "working": {"stopped", "finished"},
    "stopped": {"working", "finished", "leaving"},
    "finished": {"working", "leaving", "back", "home"},
    "leaving": {"back", "home"},
}
STATUS = {"working": "started", "stopped": "paused"}
COMMANDS = {
    "ok": "confirmed", "on the way": "coming", "late": "late", "cannot go": "declined", "reached": "reached",
    "start": "working", "started": "working", "resume": "working", "stop": "stopped", "stopped": "stopped",
    "done": "finished", "finished": "finished", "leaving": "leaving", "back": "back", "home": "home",
}
REASONS = {
    "stopped": ("What happened?", ("Client asked to wait", "Equipment problem")),
    "declined": ("Why can’t you go?", ("Not well", "On another job")),
}
HEADS_UP = timedelta(minutes=30)
ASK_AGAIN = (10, 30, 60)  # Minutes after the first question. After the last one the visit simply stays "Not replied".
REASON_WAIT = timedelta(minutes=3)
# When a step is usually followed by another, ask once if nothing has been tapped for this many minutes.
NUDGES = {
    "reached": (45, "Have you started work?"), "working": (240, "How is the work going?"),
    "stopped": (60, "Has the work started again?"), "finished": (45, "Have you left the client?"),
    "leaving": (120, "Are you back?"),
}
QUERY = """
    SELECT v.*,t.title,t.staff,t.creator,t.due,t.status,t.description,t.reviewer,t.review,t.created,s.name AS assignee,s.alerts
    FROM visits v JOIN tasks t ON t.id=v.task JOIN staff s ON s.id=t.staff
"""

# Words that name a step, most specific first, in English and the everyday Hindi and Kannada people type.
SPOKEN = tuple((step, re.compile(words, re.I)) for step, words in (
    ("back", r"\b(?:reached|back (?:at|to|in)) (?:the )?(?:studio|office|shop)\b"),
    ("home", r"\b(?:reached|going|gone|went) home\b"),
    ("leaving", r"\b(?:on (?:the|my|our) way back|leaving|coming back|returning|left (?:the |from )?(?:client|location|place|site|venue))\b"),
    ("declined", r"\b(?:can(?:['’]?t|not)|unable to|won['’]?t be able to|not able to) (?:go|come|make it)\b"),
    ("late", r"\b(?:running late|(?:be|am|are) late|delayed|stuck in traffic)\b"),
    ("coming", r"\bon (?:the|my|our) way\b|\bstarted from\b|\bnikal (?:gaya|gaye|gayi|raha|rahe)\b|निकल (?:गया|गए|गये|रहा|रहे)|ಹೊರಟಿ"),
    ("stopped", r"\b(?:stopped|on hold)\b"),
    ("finished", r"\b(?:work|shoot|job|event) (?:is |has )?(?:finished|done|completed?|over)\b|\b(?:finished|completed) (?:the )?(?:work|shoot|job)\b"
                 r"|\bwrapped up\b|\bkaam (?:ho gaya|khatam)\b|काम (?:हो गया|खत्म)|ಕೆಲಸ (?:ಮುಗಿ|ಆಯ್ತು)"),
    ("working", r"\bstarted (?:the )?(?:work|working|shoot|shooting|job)\b|\b(?:work|shoot|job) (?:is |has )?started\b"
                r"|\bkaam shuru\b|काम शुरू|ಕೆಲಸ ಶುರು"),
    ("reached", r"\b(?:reached|arrived)\b|\bpahu(?:n)?ch (?:gaya|gaye|gayi)\b|पहु[ंँ]च (?:गया|गए|गये|गई)|ತಲುಪಿದ"),
))
UNSURE = re.compile(r"\b(?:not|haven['’]?t|hasn['’]?t|didn['’]?t|yet to|will|about to|if|when|who|nahi|nahin|illa)\b|नहीं|ಇಲ್ಲ|\?", re.I)
FILLER = set("yes yeah ya haan i we am are is have has ve just now already the a at to in from of client clients client's client’s location "
             "place site spot venue house sir madam maam ji bro ok okay here there work all team".split())


def find(db, task_id):
    return db.execute(QUERY + "WHERE v.task=?", (task_id,)).fetchone()


def get(db, actor, task_id):
    task = app.get_task(db, actor, task_id)
    visit = find(db, task["id"])
    if visit is None:
        raise app.Problem(f"Task #{task['id']} isn’t a client visit.")
    return visit


def add(db, task_id, place, due):
    db.execute("INSERT INTO visits(task,place,expected) VALUES (?,?,?)", (task_id, place, due))


def clean_place(value):
    return app.optional_text(value, "Address or map link", 500)


def named(text):
    """The place in a request such as "visit client location", or None if the request isn't to go somewhere."""
    match = re.fullmatch(r"(?:please )?(?:visit|go to|go and visit|reach|be at|travel to|head to)\s+"
                         r"(?!(?:(?:the|our|your|their|this|my)\s+)?(?:out\b|web ?(?:site|page)|link\b|url\b|app\b))(?:the )?(.{2,})", text.strip(), re.I)
    if match:
        return match[1][0].upper() + match[1][1:]
    if re.search(r"\b(?:client|customer|site)(?:['’]?s)?\s+(?:location|place|site|house|office|visit)\b|क्लाइंट.*(?:जा|पहु)|ಕ್ಲೈಂಟ್.*ಹೋಗ", text, re.I):
        return text.strip()[0].upper() + text.strip()[1:]
    return None


def clock(value):
    value = app.parse(value) if isinstance(value, str) else value
    return f"{value:%I:%M %p}".lstrip("0")


def moment(value, at):
    """A time on its own for today, with its day otherwise."""
    value = app.parse(value) if isinstance(value, str) else value
    return clock(value) if value.date() == at.date() else f"{value:%a %d %b}, {clock(value)}"


def heading(visit):
    return f"Visit #{visit['task']}: {visit['title']}"


def going(visit):
    """Whether this visit still has steps to come."""
    return visit["stage"] not in CLOSED and not (visit["stage"] in (*BEFORE, "declined") and visit["status"] == "completed")


def expects_arrival(visit):
    return visit["stage"] in BEFORE and visit["status"] != "completed"


def options(visit):
    """What the person on this visit can tap next. WhatsApp shows three buttons at once."""
    if not going(visit):
        return []
    number = f"visit {visit['task']}"
    update = ("Write an update", f"task {visit['task']} update")
    reviewed = visit["review"] in ("pending", "approved")
    first = ("Running late", f"{number} late") if visit["confirmed"] else ("OK, I’ll be there", f"{number} ok")
    choices = {
        "planned": [first, ("On the way", f"{number} on the way"), ("Can’t go", f"{number} cannot go")],
        "coming": [("Reached", f"{number} reached"), ("Running late", f"{number} late"), update],
        "declined": [("I can go now", f"{number} ok")],
        "reached": [("Start work", f"{number} start"), ("Leaving client", f"{number} leaving"), update],
        "working": [("Work finished", f"{number} finished"), ("Stopped midway", f"{number} stopped"), update],
        "stopped": [("Resume work", f"{number} resume"), ("Leaving client", f"{number} leaving"), update],
        "finished": [("Leaving client", f"{number} leaving"), *([] if reviewed else [("Resume work", f"{number} resume")]), update],
        "leaving": [("I’m back", f"{number} back"), ("Going home", f"{number} home"), update],
    }[visit["stage"]]
    return [option(label, command) for label, command in choices]


def with_options(visit, text, typed=""):
    return tappable(text, options(visit), f"{text}{typed}", f"Visit #{visit['task']}: choose an answer")


def assignment_text(db, task_id, at, intro=""):
    visit = find(db, task_id)
    lines = [intro + heading(visit) if intro else "New " + heading(visit).replace("Visit", "visit", 1),
             moment(visit["due"], at), *([visit["place"]] if visit["place"] else [])]
    if visit["description"]:
        lines.append(visit["description"][:600])
    lines.append(f"\nI’ll ask you at {clock(visit['expected'])} whether you’ve reached.")
    return with_options(visit, "\n".join(lines), f" Reply “visit {task_id} ok” if you’ll be there.")


def arrival_question(visit, at):
    """The question at the visit time. A repeat says when it was first asked."""
    asked = f"\nI asked at {clock(visit['asked'])} and haven’t heard from you." if visit["asks"] else ""
    text = f"Have you reached the client location?\n{heading(visit)} · {moment(visit['due'], at)}{asked}"
    return tappable(text, arrival_options(visit), f"{text}\nReply “visit {visit['task']} reached”, “visit {visit['task']} late” "
                    f"or “visit {visit['task']} cannot go”.")


def arrival_options(visit):
    number = f"visit {visit['task']}"
    return [option("Yes, reached", f"{number} reached"), option("Running late", f"{number} late"),
            option("Can’t go", f"{number} cannot go")]


def history(db, task_id):
    """A visit's steps in order. A reason belongs to the step before it."""
    steps = []
    started = False
    for row in db.execute("SELECT h.*,s.name FROM task_history h JOIN staff s ON s.id=h.actor WHERE h.task=? ORDER BY h.id", (task_id,)):
        kind = row["kind"] or ""
        name = kind.removeprefix("visit:")
        if kind == "visit:reason" and steps:
            steps[-1]["note"] = row["note"]
        elif kind.startswith("visit:") and name in STEPS:
            label = "Resumed work" if name == "working" and started else STEPS[name]
            started |= name == "working"
            steps.append({"step": name, "label": label, "at": row["at"], "note": None, "actor": row["actor"], "name": row["name"]})
        elif not kind and row["note"]:
            steps.append({"step": "update", "label": "Update", "at": row["at"], "note": row["note"], "actor": row["actor"], "name": row["name"]})
        elif kind == "reassigned":
            steps.append({"step": "reassigned", "label": "Given to someone else", "at": row["at"], "note": row["note"],
                          "actor": row["actor"], "name": row["name"]})
    return steps


def change(db, visit, **values):
    db.execute(f"UPDATE visits SET {','.join(column + '=?' for column in values)} WHERE task=?", (*values.values(), visit["task"]))


def recorded(visit):
    """Where a visit stands, for someone whose answer doesn't fit any more."""
    done = STEPS.get(visit["stage"])
    if not done:
        return f"{heading(visit)} hasn’t started yet."
    return f"{heading(visit)}\nLast step: {done}" + (f" at {clock(visit['since'])}." if visit["since"] else ".")


def step(db, actor, task_id, name, at, tapped=None):
    """Record one step at the moment it was tapped. Returns the visit as it now stands."""
    visit = get(db, actor, task_id)
    own = visit["staff"] == actor["id"]
    if not own:
        app.manager(actor)
    stage = visit["stage"]
    blocked = name == "working" and stage == "finished" and visit["review"] in ("pending", "approved")
    repeated = name == "confirmed" and stage == "planned" and visit["confirmed"]
    if name not in NEXT.get(stage, ()) or blocked or repeated or not going(visit):
        raise app.Problem(with_options(visit, recorded(visit)) if own else recorded(visit), 409)
    # A tap can arrive late, but never before the step it follows.
    moment_tapped = max(min(tapped or at, at), app.parse(visit["since"] or visit["created"]))
    app.cancel_reminders(db, visit["task"])
    status = STATUS.get(name, visit["status"])
    if name == "finished":
        if visit["reviewer"]:
            app.submit_review(db, actor, app.get_task(db, actor, visit["task"]), moment_tapped)
            status = app.get_task(db, actor, visit["task"])["status"]
        else:
            status = "completed"
    db.execute("UPDATE tasks SET status=? WHERE id=?", (status, visit["task"]))
    app.record(db, visit["task"], actor, status, moment_tapped, f"visit:{name}")
    values = {"since": app.stamp(moment_tapped), "answered": app.stamp(moment_tapped), "asks": 0, "asked": None, "tell": None,
              "stage": name if name not in ("confirmed", "late") else "planned" if stage == "declined" else stage}
    if name == "confirmed":
        values["confirmed"] = app.stamp(moment_tapped)
    if name == "late":
        values |= {"late": app.stamp(moment_tapped), "expected": app.stamp(max(at, app.parse(visit["due"])) + timedelta(minutes=30))}
    elif name in ("confirmed", "coming") and app.parse(visit["expected"]) <= at:
        values["expected"] = app.stamp(at + timedelta(minutes=20))
    elif name == "reached":
        values["late"] = None
    if name in REASONS or name == "late":
        values["tell"] = app.stamp(at)  # Wait briefly for the reason, so managers get one message instead of two.
    change(db, visit, **values)
    visit = find(db, visit["task"])
    if name in ("reached", "finished"):
        tell(db, visit, at, actor)
    return visit


def answer(db, actor, task_id, name, at, tapped=None):
    """Record a step someone sent on WhatsApp and say what comes next."""
    visit = step(db, actor, task_id, name, at, tapped)
    number, time = f"visit {visit['task']}", clock(visit["since"])
    if visit["staff"] != actor["id"]:
        return f"{heading(visit)}\nRecorded for {visit['assignee']}: {STEPS[name]} at {time}."
    if name == "late":
        ask = "Noted. How late will you be?"
        return tappable(ask, [option(label, f"{number} late {minutes}") for label, minutes in (("15 minutes", 15), ("30 minutes", 30), ("1 hour", 60))],
                        f"{ask} Reply “{number} late 30” with the minutes.")
    if name in REASONS:
        question, common = REASONS[name]
        ask = f"Noted at {time}. {question}"
        return tappable(ask, [*(option(reason, f"{number} because {reason}") for reason in common), option("Write the reason", f"{number} reason")],
                        f"{ask} Reply “{number} because” followed by the reason.")
    text = {
        "confirmed": f"Thank you. I’ll ask you at {moment(visit['expected'], at)} whether you’ve reached.",
        "coming": f"Noted: on the way at {time}. Tap when you reach.",
        "reached": f"Noted: reached at {time}. Tap when you start work.",
        "working": f"Noted: work started at {time}.",
        "finished": f"Noted: work finished at {time}."
                    + (f" It’s with {app.person(db, visit['reviewer'])['name']} for review." if visit["review"] == "pending" else ""),
        "leaving": f"Noted: left the client at {time}.",
        "back": f"Noted: back at {time}. {heading(visit)} is closed.",
        "home": f"Noted: going home at {time}. {heading(visit)} is closed.",
    }[name]
    return with_options(visit, text)


def last_step(db, visit):
    row = db.execute("SELECT kind FROM task_history WHERE task=? AND kind LIKE 'visit:%' AND kind!='visit:reason' ORDER BY id DESC LIMIT 1",
                     (visit["task"],)).fetchone()
    return row["kind"].removeprefix("visit:") if row else None


def give_reason(db, actor, task_id, reason, at):
    """Attach a reason to the step that asked for one, and tell managers both together."""
    visit = get(db, actor, task_id)
    reason = app.required(reason, "Reason", 500)
    if visit["staff"] != actor["id"] or last_step(db, visit) not in REASONS:
        app.task_note(db, actor, visit["task"], reason, at)
        return with_options(visit, f"Update saved on visit #{visit['task']}.")
    app.record(db, visit["task"], actor, visit["status"], at, "visit:reason", reason)
    app.updates.save(db, actor["id"], f"{STEPS[last_step(db, visit)]}: {reason}", at, "work", "task", task=visit["task"])
    tell(db, visit, at, actor)
    change(db, visit, tell=None)
    return with_options(visit, "Noted. Your manager can see this now.")


def late_by(db, actor, task_id, minutes, at):
    visit = get(db, actor, task_id)
    if visit["staff"] != actor["id"] or not visit["late"] or not expects_arrival(visit):
        raise app.Problem(with_options(visit, recorded(visit)), 409)
    if not 1 <= minutes <= 600:
        raise app.Problem("Choose how many minutes late you’ll be, up to 10 hours.")
    expected = max(at, app.parse(visit["due"])) + timedelta(minutes=minutes)
    if last_step(db, visit) == "late":
        app.record(db, visit["task"], actor, visit["status"], at, "visit:reason", f"Expected at {clock(expected)}")
    change(db, visit, expected=app.stamp(expected), asks=0, asked=None, answered=app.stamp(at))
    visit = find(db, visit["task"])
    tell(db, visit, at, actor)
    change(db, visit, tell=None)
    return with_options(visit, f"OK. I’ll ask again at {clock(expected)}.")


def ask_reason(db, actor, task_id, at):
    visit = get(db, actor, task_id)
    draft = {"type": "note", "what": "reason", "task": visit["task"], "seen": None, "at": app.stamp(at)}
    app.save_draft(db, actor, draft)
    question = REASONS[visit["stage"]][0] if visit["stage"] in REASONS else "What’s the reason?"
    return app.note_question(draft, f"{question} Send it as your next message")


def command(db, actor, task_id, words, at, sent=None):
    """Run what follows "visit 12"."""
    key = words.casefold()
    if key in ("", "details"):
        return card(db, actor, get(db, actor, task_id)["task"], at)
    if key in COMMANDS:
        return answer(db, actor, task_id, COMMANDS[key], at, sent)
    if key == "reason":
        return ask_reason(db, actor, task_id, at)
    if key == "still working":
        visit = get(db, actor, task_id)
        change(db, visit, answered=app.stamp(at))
        return with_options(visit, "OK. Tap when you finish or if you have to stop.")
    late = re.fullmatch(r"late (?:by )?(\d{1,3})(?: ?min(?:ute)?s?)?", key)
    if late:
        return late_by(db, actor, task_id, int(late[1]), at)
    reason = re.fullmatch(r"because\s*:?\s*(.+)", words, re.I)
    if reason:
        return give_reason(db, actor, task_id, reason[1], at)
    note = re.fullmatch(r"(?:update|note)\s*:?\s*(.*)", words, re.I)
    if note:
        return app.chat_command(db, actor, f"task {task_id} update {note[1]}".strip(), at, sent)
    visit = get(db, actor, task_id)
    raise app.Problem(with_options(visit, recorded(visit)) if visit["staff"] == actor["id"] else recorded(visit))


def candidates(db, staff, name, at):
    """This person's visits that this step could be about."""
    day = timedelta(days=1)
    return [visit for visit in db.execute(QUERY + "WHERE t.staff=? AND t.due>=? AND t.due<=? ORDER BY t.due,t.id",
                                          (staff, app.stamp(at - day * 1.5), app.stamp(at + day / 2)))
            if going(visit) and name in NEXT.get(visit["stage"], ())]


def unanswered(db, staff):
    return [visit for visit in db.execute(QUERY + "WHERE t.staff=? AND v.asks>0 ORDER BY v.asked", (staff,)) if expects_arrival(visit)]


def spoken_step(message):
    """The step a message mentions, unless it says that it hasn't happened or asks about it."""
    found = [name for name, words in SPOKEN if words.search(message)]
    for name in ("declined", "late"):  # "I will be late" is already certain.
        if name in found and "?" not in message:
            return name
    return found[0] if found and not UNSURE.search(message) else None


def said(db, actor, message, at, sent=None):
    """Act on a short reply such as "Reached" when it says nothing else. Anything longer gets a question instead."""
    name = spoken_step(message)
    if not name:
        return None
    rest = re.sub(dict(SPOKEN)[name], " ", message, count=1)
    if set(re.findall(r"[^\W\d_]+(?:['’][a-z]+)?", rest.casefold())) - FILLER:
        return None
    visits = candidates(db, actor["id"], name, at)
    if len(visits) == 1:
        return answer(db, actor, visits[0]["task"], name, at, sent)
    if visits:
        words = next(command for command, step_name in COMMANDS.items() if step_name == name)
        return tappable("Which visit is this about?", [option(visit["title"], f"visit {visit['task']} {words}") for visit in visits[:3]],
                        "Which visit is this about? " + " ".join(f"Reply “visit {visit['task']} {words}” for {visit['title']}." for visit in visits[:3]))
    return None


def yes_or_no(db, actor, yes, at, sent=None):
    """A bare "yes" or "no" answers the arrival question, if that is the only thing waiting for one."""
    waiting = unanswered(db, actor["id"])
    if len(waiting) != 1 or db.execute("SELECT 1 FROM drafts WHERE staff=?", (actor["id"],)).fetchone():
        return None
    if yes:
        return answer(db, actor, waiting[0]["task"], "reached", at, sent)
    replied(db, actor["id"], at)
    ask = "OK. Are you running late, or can’t you go?"
    return tappable(ask, arrival_options(waiting[0])[1:], f"{ask} Reply “visit {waiting[0]['task']} late” or “visit {waiting[0]['task']} cannot go”.")


def confirm_step(db, staff, name, at):
    """A one-tap way to record a step someone mentioned in a longer message. Nothing is recorded until they tap."""
    visits = candidates(db, staff, name, at) if name else []
    if len(visits) != 1:
        return None
    visit = visits[0]
    words = next(command for command, step_name in COMMANDS.items() if step_name == name)
    ask = f"Saved as an update. Should I also record this step now?\n{heading(visit)}\n{STEPS[name]}"
    return tappable(ask, [option("Yes, record it", f"visit {visit['task']} {words}"), option("No", "no change")],
                    f"{ask} Reply “visit {visit['task']} {words}” to record it.")


def replied(db, staff, at):
    """Someone wrote back without saying whether they've reached. That is a reply, so ask again later instead of now."""
    waiting = unanswered(db, staff)
    for visit in waiting:
        change(db, visit, asks=0, asked=None, answered=app.stamp(at), expected=app.stamp(at + timedelta(minutes=15)))
    return find(db, waiting[0]["task"]) if waiting else None


def people_to_tell(db, visit, *others):
    """Whoever made the visit, and owners who agreed to optional notices."""
    owners = {row["id"] for row in db.execute("SELECT id FROM staff WHERE role='owner' AND alerts='on'")}
    return sorted(({visit["creator"]} | owners) - {visit["staff"], *others})


def tell(db, visit, at, actor=None):
    """Tell managers about the step just recorded."""
    steps = [row for row in history(db, visit["task"]) if row["step"] in STEPS]
    if not steps:
        return
    latest, who = steps[-1], visit["assignee"]
    time = clock(latest["at"])
    text = {
        "late": f"{who} is running late for {visit['title']}." + ("" if latest["note"] else f" Expected at {clock(visit['expected'])}."),
        "reached": f"{who} reached {visit['title']} at {time}.",
        "stopped": f"{who} stopped work midway at {visit['title']} at {time}.",
        "finished": f"{who} finished work at {visit['title']} at {time}.",
        "declined": f"{who} can’t go to {visit['title']}, planned for {moment(visit['due'], at)}.",
    }.get(latest["step"])
    if not text:
        return
    if latest["note"]:
        text += f" {latest['note']}." if latest["step"] == "late" else f"\nReason: {latest['note']}"
    message = tappable(text, [option("Details", f"visit {visit['task']}")], text)
    for person in people_to_tell(db, visit, *([actor["id"]] if actor else [])):
        app.notify(db, person, "visit_update", message, at)


def watch(db, at):
    """Ask, ask again, and tell managers when nobody answers. Runs every few seconds."""
    for visit in db.execute(QUERY + "WHERE v.stage='planned' AND t.status!='completed' AND t.due>? AND t.due<=?",
                            (app.stamp(at), app.stamp(at + HEADS_UP))).fetchall():
        due = app.parse(visit["due"])
        known = max(app.parse(visit["given"] or visit["created"]), app.parse(visit["since"] or visit["created"]))
        # Someone who has just heard about the visit, or just answered, doesn't need reminding of it.
        if known <= due - 2 * HEADS_UP and app.once(db, f"visit-soon:{visit['task']}:{visit['due']}:{visit['staff']}", at):
            text = "\n".join([f"Your visit is at {clock(due)}.", heading(visit), *([visit["place"]] if visit["place"] else [])])
            number = f"visit {visit['task']}"
            app.notify(db, visit["staff"], "visit_check", tappable(text, [
                option("On the way", f"{number} on the way"), option("Running late", f"{number} late"), option("Can’t go", f"{number} cannot go")],
                f"{text}\nReply “{number} on the way” when you leave."), at, visit["task"])
    for visit in db.execute(QUERY + "WHERE v.stage IN ('planned','coming') AND t.status!='completed' AND v.expected<=?", (app.stamp(at),)).fetchall():
        asks = visit["asks"]
        if asks and (asks > len(ASK_AGAIN) or app.parse(visit["asked"]) + timedelta(minutes=ASK_AGAIN[asks - 1]) > at):
            continue
        missed = bool(asks) and undelivered(db, visit, at)
        app.cancel_reminders(db, visit["task"])  # If WhatsApp was offline, only the latest question is worth sending.
        app.notify(db, visit["staff"], "visit_check", arrival_question(visit, at), at, visit["task"])
        change(db, visit, asks=asks + 1, asked=visit["asked"] or app.stamp(at))
        if asks == 1:
            silent = (f"{visit['assignee']} hasn’t replied about {visit['title']}, planned for {moment(visit['due'], at)}.\n"
                      + ("They turned off WhatsApp messages, so I couldn’t ask them." if visit["alerts"] == "off" else
                         "WhatsApp didn’t deliver my question, so please call them." if missed else
                         f"I asked at {clock(visit['asked'])} and again just now whether they’ve reached."))
            for person in people_to_tell(db, visit):
                app.notify(db, person, "visit_update", tappable(silent, [option("Details", f"visit {visit['task']}")], silent), at)
    for visit in db.execute(QUERY + "WHERE v.tell<=?", (app.stamp(at - REASON_WAIT),)).fetchall():
        tell(db, visit, at)
        change(db, visit, tell=None)
    for visit in db.execute(QUERY + "WHERE v.since>=? AND v.stage IN (%s)" % ",".join("?" * len(NUDGES)),
                            (app.stamp(at - timedelta(hours=8)), *NUDGES)).fetchall():
        minutes, question = NUDGES[visit["stage"]]
        quiet = app.parse(max(visit["since"], visit["answered"] or ""))
        if quiet + timedelta(minutes=minutes) > at or (visit["stage"] == "leaving" and not 7 <= at.hour < 22):
            continue
        if app.once(db, f"visit-nudge:{visit['task']}:{visit['stage']}:{visit['since']}", at):
            text = f"{question}\n{heading(visit)}"
            choices = options(visit)
            if visit["stage"] == "working":
                choices[1:] = [option("Still working", f"visit {visit['task']} still working"), choices[1]]
            app.notify(db, visit["staff"], "visit_check", tappable(text, choices, text), at, visit["task"])


def reschedule(db, task_id, due, at):
    """A new time starts the visit over, unless the person has already reached."""
    visit = find(db, task_id)
    if visit and visit["stage"] in (*BEFORE, "declined"):
        change(db, visit, stage="planned", expected=due, asks=0, asked=None, late=None, confirmed=None, tell=None, given=app.stamp(at))


def hand_over(db, task_id, at):
    """Someone else is doing this visit now, so nothing the last person tapped applies to them."""
    visit = find(db, task_id)
    if not visit:
        return
    if not going(visit):
        raise app.Problem(f"{heading(visit)} is already closed.", 409)
    expected = max(app.parse(visit["due"]), at + timedelta(minutes=30))
    change(db, visit, stage="planned", expected=app.stamp(expected), asks=0, asked=None, answered=None, late=None, confirmed=None,
           tell=None, given=app.stamp(at), since=None)


def cancel(db, actor, task_id, at):
    app.manager(actor)
    visit = get(db, actor, task_id)
    if not going(visit) or visit["stage"] not in (*BEFORE, "declined"):
        raise app.Problem(f"{recorded(visit)} It can’t be cancelled now.", 409)
    app.cancel_reminders(db, visit["task"])
    app.record(db, visit["task"], actor, visit["status"], at, "visit:cancelled")
    db.execute("UPDATE tasks SET status='completed' WHERE id=?", (visit["task"],))
    change(db, visit, stage="cancelled", since=app.stamp(at), asks=0, asked=None, tell=None)
    if visit["staff"] != actor["id"]:
        app.notify(db, visit["staff"], "visit", f"{heading(visit)}, {moment(visit['due'], at)}, was cancelled by {actor['name']}. "
                   "You don’t need to go.", at)


def record_for(db, actor, data, at):
    """Record a step from the dashboard, at an earlier time today if the person forgot to tap."""
    name = data.get("step")
    if name not in STEPS or name in ("confirmed", "cancelled"):
        raise app.Problem("Choose what happened on this visit.")
    tapped = None
    if data.get("time"):
        tapped = app.local_datetime(data["time"])
        if tapped > at:
            raise app.Problem("Choose a time that has already passed.")
        since = get(db, actor, data.get("id"))["since"]
        if since and app.stamp(tapped)[:16] < since[:16]:
            raise app.Problem(f"The last step was at {moment(since, at)}. Choose a later time.")
    visit = step(db, actor, data.get("id"), name, at, tapped)
    note = data.get("note")
    if isinstance(note, str) and note.strip():
        if name in REASONS:
            app.record(db, visit["task"], actor, visit["status"], at, "visit:reason", app.required(note, "Reason", 500))
        else:
            app.task_note(db, actor, visit["task"], note, at)


def undelivered(db, visit, at):
    """Whether the last question is known not to have been sent, so silence isn't held against them."""
    if app.DEMO:
        return False
    row = db.execute("SELECT status,detail,next_try FROM outbox WHERE task=? AND kind='visit_check' ORDER BY id DESC LIMIT 1", (visit["task"],)).fetchone()
    if not row or row["status"] in ("failed", "blocked"):
        return True
    if row["status"] == "pending":  # A retry is set for later, and a first try is only this old if nothing is being sent.
        return row["next_try"] > app.stamp(at) or row["next_try"] < app.stamp(at - timedelta(minutes=2))
    return row["status"] == "uncertain" and row["detail"] in ("WhatsApp HTTP 409", "WhatsApp HTTP 503")  # WhatsApp was offline for every try.


def standing(db, visit, at, steps):
    """How a visit is described on the dashboard: a short label, its colour, and one line of detail."""
    stage = visit["stage"]
    latest = next((row for row in reversed(steps) if row["step"] in STEPS), None)
    reason = latest["note"] if latest else None
    if stage == "cancelled":
        return "Cancelled", "muted", None
    if stage == "declined":
        return "Can’t go", "bad", reason or "No reason given yet"
    if stage in BEFORE and visit["status"] == "completed":
        return "Closed", "muted", None
    if stage in BEFORE and visit["asks"]:
        asked = f"Asked at {clock(visit['asked'])}" + (f" and {visit['asks'] - 1} more time{'' if visit['asks'] == 2 else 's'}" if visit["asks"] > 1 else "")
        if visit["alerts"] == "off":
            return "Not asked", "bad", f"{visit['assignee']} turned off WhatsApp messages"
        if undelivered(db, visit, at):
            return "Not delivered", "bad", "WhatsApp didn’t deliver the question"
        if visit["asks"] > 1 or app.parse(visit["asked"]) + timedelta(minutes=ASK_AGAIN[0]) <= at:
            return "Not replied", "bad", asked
        return "Waiting for reply", "info", asked
    if stage in BEFORE and visit["late"]:
        return "Running late", "warn", f"Expected at {clock(visit['expected'])}"
    if stage == "coming":
        return "On the way", "info", None
    if stage == "planned":
        return ("Confirmed", "info", None) if visit["confirmed"] else ("Planned", "muted", "Hasn’t confirmed yet")
    if stage == "stopped":
        return "Stopped midway", "warn", reason or "No reason given yet"
    if stage in ("leaving", "back", "home") and visit["status"] != "completed" and visit["review"] is None:
        return "Left, not finished", "warn", next((row["note"] for row in reversed(steps) if row["step"] == "stopped"), None)
    return {"reached": ("Reached", "good", None), "working": ("Working", "good", None), "finished": ("Work finished", "good", None),
            "leaving": ("Coming back", "good", None), "back": ("Done", "good", None), "home": ("Done", "good", None)}[stage]


def describe(db, visit, at):
    steps = history(db, visit["task"])
    label, tone, detail = standing(db, visit, at, steps)
    possible = [name for name in STEPS if name in NEXT.get(visit["stage"], ()) and name != "confirmed"] if going(visit) else []
    if visit["review"] in ("pending", "approved"):
        possible = [name for name in possible if name != "working"]
    return {"id": visit["task"], "title": visit["title"], "place": visit["place"], "staff": visit["staff"], "assignee": visit["assignee"],
            "due": visit["due"], "expected": visit["expected"], "stage": visit["stage"], "label": label, "tone": tone, "detail": detail,
            "open": going(visit), "cancellable": going(visit) and visit["stage"] in (*BEFORE, "declined"),
            "next": [{"step": name, "label": "Resumed work" if name == "working" and visit["stage"] != "reached" and any(
                row["step"] == "working" for row in steps) else STEPS[name]} for name in possible],
            "steps": [{key: row[key] for key in ("step", "label", "at", "note")} | {
                "by": None if row["actor"] == visit["staff"] else row["name"]} for row in steps]}


def records(db, actor, at):
    """Today's visits, anything still open from before, and what's coming up."""
    today = at.date().isoformat()
    rows = db.execute(QUERY + "WHERE (? OR t.staff=?) AND (substr(t.due,1,10)>=? OR v.stage NOT IN ('back','home','cancelled')) "
                      "ORDER BY t.due,t.id LIMIT 200", (actor["role"] in app.MANAGERS, actor["id"], today)).fetchall()
    stale = app.stamp(at - timedelta(hours=12))
    # Someone who forgot the last tap is home by now, so yesterday's finished visits don't stay on today's list.
    return [describe(db, visit, at) for visit in rows if visit["due"][:10] >= today or (
        going(visit) and not (visit["stage"] in ("finished", "leaving") and (visit["since"] or "") < stale))]


def card(db, actor, task_id, at):
    visit = find(db, task_id)
    steps = history(db, task_id)
    label, _, detail = standing(db, visit, at, steps)
    lines = [heading(visit), f"{visit['assignee']} · {moment(visit['due'], at)}", label + (f" · {detail}" if detail else "")]
    lines += [visit["place"]] if visit["place"] else []
    lines += [visit["description"][:600]] if visit["description"] else []
    lines += [f"{clock(row['at'])} {row['label']}" + (f" · {row['note'][:80]}" if row["note"] else "") for row in steps[-8:]]
    text = "\n".join(lines)
    return tappable(text, app.task_options(db, actor, task_id))


def summary_lines(db, at, settings):
    """Visits for the end-of-day summary: today's so far, and any from yesterday that came after its summary."""
    yesterday = (at - timedelta(days=1)).date().isoformat()
    rows = db.execute(QUERY + "WHERE t.due>? AND t.due<=? AND v.stage!='cancelled' ORDER BY t.due,t.id",
                      (f"{yesterday}T{settings['end']}:00", app.stamp(at))).fetchall()
    later = db.execute("SELECT count(*) FROM visits v JOIN tasks t ON t.id=v.task WHERE t.due>? AND substr(t.due,1,10)=? AND v.stage!='cancelled'",
                       (app.stamp(at), at.date().isoformat())).fetchone()[0]
    lines = []
    for visit in rows[:5]:
        steps = history(db, visit["task"])
        label, _, detail = standing(db, visit, at, steps)
        times = [f"{word} {clock(row['at'])}" for name, word in (("reached", "reached"), ("working", "started"), ("finished", "finished"), ("leaving", "left"))
                 for row in [next((row for row in steps if row["step"] == name), None)] if row]
        lines.append(f"{visit['title']} · {visit['assignee']}: " + (", ".join(times) if times else label.lower())
                     + (f" ({detail})" if detail and not times else ""))
    if len(rows) > 5:
        lines.append(f"and {len(rows) - 5} more")
    if later:
        lines.append(f"{later} more visit{'' if later == 1 else 's'} later today")
    return ["", f"Client visits ({len(rows) + later})", *lines] if lines else []


def listed(db, actor, at, team=False):
    """Today's and coming visits, as a message."""
    team = team and actor["role"] in app.MANAGERS
    rows = [row for row in records(db, actor, at) if row["open"] and (team or row["staff"] == actor["id"])]
    if not rows:
        return "No client visits are planned."
    lines = [f"{moment(row['due'], at)} · {row['title']}{' · ' + row['assignee'] if team else ''} · {row['label']}" for row in rows[:10]]
    lines += [f"and {len(rows) - 10} more"] if len(rows) > 10 else []
    text = "\n".join([f"{'Team' if team else 'My'} visits", *lines])
    return tappable(text, [option(row["title"], f"visit {row['id']}") for row in rows[:3]],
                    f"{text}\nSend “visit {rows[0]['id']}” to open one.", "Open a visit")
