"""What team members write in their own words: work updates for the dashboard, kept apart from personal chat."""
import re
from datetime import timedelta

import teamdesk as app
import visits
from answers import option, tappable

SORTS = ("work", "chat", "unsure", "unsorted")
MAX_TRIES = 3
# Nothing here says anything about work, so it's never shown as an update or sent to an AI provider.
SMALL_TALK = re.compile(
    r"(?:(?:hi+|hii+|hey+|hello+|hlo|yo|namaste|namaskar\w*|good (?:morning|afternoon|evening|night|day)|gm|gn|thanks?(?: you)?(?: so much| very much)?|thank u|"
    r"ty|ok(?:ay)?|k|fine|cool|great|nice|bye|welcome|sorry|haan?|ji|yes|no|sure|how are (?:you|u)|how r u|what['’]?s up|"
    r"sir|madam|maa?m|bro|boss|team|all|everyone|there|नमस्ते|धन्यवाद|ನಮಸ್ಕಾರ|ಧನ್ಯವಾದ\w*)[\s,.!?]*)+", re.I)
PROBLEM = re.compile(r"\b(?:need(?:s|ed)? help|help me|problem|issue|stuck|not working|broken?|urgent(?:ly)?|damaged?|missing|cancel(?:led)?|"
                     r"accident|refus(?:ed|ing))\b|समस्या|ಸಮಸ್ಯೆ", re.I)


def small_talk(message):
    return not re.search(r"\w", message) or SMALL_TALK.fullmatch(message.strip()) is not None


def save(db, staff, body, at, sort, source, chat=None, task=None, summary=None, problem=False):
    return db.execute("INSERT INTO updates(staff,chat,task,body,summary,sort,problem,source,at) VALUES (?,?,?,?,?,?,?,?,?)", (
        staff, chat, task, body, summary, sort, int(problem), source, app.stamp(at))).lastrowid


def from_task(db, task, actor, note, at):
    """An update written about a task or visit is always work."""
    if task["staff"] == actor["id"]:
        save(db, actor["id"], note, at, "work", "task", task=task["id"], problem=PROBLEM.search(note) is not None)


def current_visit(db, staff, at):
    """The visit someone is on right now, if there is exactly one."""
    day = timedelta(days=1)
    found = [visit for visit in db.execute(visits.QUERY + "WHERE t.staff=? AND t.due>=? AND t.due<=?",
                                           (staff, app.stamp(at - day), app.stamp(at + timedelta(hours=2)))) if visits.going(visit)]
    return found[0] if len(found) == 1 else None


def received(db, actor, chat, message, at, verdict=None, quiet=False):
    """File a message that isn't a command. Returns what to reply, or None if the usual menu is enough.

    `verdict` is how the AI provider sorted it. Without one the person decides with a tap, so nothing depends on a provider.
    `quiet` is for someone in the middle of a conversation with a manager, who doesn't need an answer to every message."""
    if small_talk(message):
        save(db, actor["id"], message, at, "chat", "rule", chat)
        return None
    step = verdict["step"] if verdict else visits.spoken_step(message)
    sort, source = (verdict["sort"], "ai") if verdict else ("unsorted", None)
    if not verdict and step and visits.candidates(db, actor["id"], step, at):
        sort, source = "work", "rule"
    visit = current_visit(db, actor["id"], at)
    task = (verdict or {}).get("task") or (visit["task"] if visit and sort == "work" else None)
    problem = verdict["problem"] if verdict else PROBLEM.search(message) is not None
    update = save(db, actor["id"], message, at, sort, source, chat, task, verdict["summary"] if verdict and sort == "work" else None,
                  problem and sort != "chat")
    if sort == "chat":
        return None
    waiting = visits.replied(db, actor["id"], at)
    question = visits.confirm_step(db, actor["id"], step, at) if sort == "work" else None
    if question or quiet:
        return question
    if sort == "work":
        return saved(waiting, visit)
    if not verdict and actor["role"] in app.MANAGERS and not waiting and not visit:
        return None  # Without a provider this is as likely to be a request for the team, so show what managers can send.
    ask = "Is this a work update for your manager?"
    return tappable(ask, [option("Yes, work update", f"update {update} work"), option("No, just chat", f"update {update} chat")],
                    f"{ask} Reply “update {update} work” or “update {update} chat”.")


def saved(waiting, visit):
    if waiting:
        return tappable("Saved as a work update. Have you reached the client location?", visits.arrival_options(waiting),
                        f"Saved as a work update. Reply “visit {waiting['task']} reached” when you reach.")
    if visit:
        return visits.with_options(visit, f"Saved as an update on visit #{visit['task']}.")
    return "Saved as a work update."


def get(db, actor, update_id):
    row = db.execute("SELECT u.*,s.role FROM updates u JOIN staff s ON s.id=u.staff WHERE u.id=?",
                     (update_id if type(update_id) is int and 0 < update_id < 2 ** 63 else 0,)).fetchone()
    allowed = row and (row["staff"] == actor["id"] or (actor["role"] in app.MANAGERS and row["role"] in app.conversation_roles(actor)))
    if not allowed:
        raise app.Problem("That message isn’t available.", 404)
    return row


def decide(db, actor, update_id, sort, at):
    """The person who wrote it, or their manager, says whether a message is a work update."""
    row = get(db, actor, update_id)
    if sort not in ("work", "chat"):
        raise app.Problem("Choose work update or personal chat.")
    visit = current_visit(db, row["staff"], app.parse(row["at"])) if sort == "work" and not row["task"] else None
    db.execute("UPDATE updates SET sort=?,source='person',task=COALESCE(task,?),problem=CASE WHEN ?='chat' THEN 0 ELSE problem END WHERE id=?",
               (sort, visit["task"] if visit else None, sort, row["id"]))
    return "Saved as a work update." if sort == "work" else "OK. That stays out of the work updates."


def handled(db, actor, update_id):
    app.manager(actor)
    db.execute("UPDATE updates SET problem=0 WHERE id=?", (get(db, actor, update_id)["id"],))


def feed(db, actor, at, limit=60):
    """Recent messages for a manager, by how they were sorted."""
    app.manager(actor)
    roles = app.conversation_roles(actor)
    lists = {}
    for name, sorts in (("work", ("work",)), ("waiting", ("unsure", "unsorted")), ("other", ("chat",))):
        rows = db.execute(f"""
            SELECT u.id,u.staff,u.task,u.body,u.summary,u.problem,u.at,u.source,s.name,t.title,v.task AS visit
            FROM updates u JOIN staff s ON s.id=u.staff LEFT JOIN tasks t ON t.id=u.task LEFT JOIN visits v ON v.task=u.task
            WHERE u.sort IN ({",".join("?" * len(sorts))}) AND s.role IN ({",".join("?" * len(roles))}) AND u.at>=?
            ORDER BY u.at DESC,u.id DESC LIMIT ?
        """, (*sorts, *roles, app.stamp(at - timedelta(days=30)), limit))
        lists[name] = [dict(row) for row in rows]
    return lists


def summary_lines(db, at):
    """Today's work updates for the end-of-day summary."""
    today = at.date().isoformat()
    rows = db.execute("SELECT u.body,u.summary,s.name FROM updates u JOIN staff s ON s.id=u.staff WHERE u.sort='work' AND substr(u.at,1,10)=? "
                      "AND s.role!='owner' ORDER BY u.id DESC", (today,)).fetchall()
    if not rows:
        return []
    lines = [f"{row['name']}: {' '.join((row['summary'] or row['body']).split())[:110]}" for row in reversed(rows[:5])]
    return ["", f"Work updates ({len(rows)})", *lines, *([f"and {len(rows) - 5} more on the dashboard"] if len(rows) > 5 else [])]


def open_items(db, staff):
    """The titles a message might be about. No names or numbers of people."""
    return [{"id": row["id"], "title": row["title"], "visit": bool(row["visit"])} for row in db.execute(
        "SELECT t.id,t.title,v.task AS visit FROM tasks t LEFT JOIN visits v ON v.task=t.id WHERE t.staff=? AND "
        "(t.status!='completed' OR v.stage IN ('finished','leaving')) ORDER BY t.id DESC LIMIT 12", (staff,))]


def unsorted(db, at, limit=5):
    """Messages still waiting for the AI provider, because it was unavailable or no key was saved yet."""
    rows = [dict(row) for row in db.execute(
        "SELECT id,staff,body FROM updates WHERE sort='unsorted' AND tries<? AND at>=? AND COALESCE(tried,at)<=? ORDER BY id LIMIT ?",
        (MAX_TRIES, app.stamp(at - timedelta(days=7)), app.stamp(at - timedelta(minutes=10)), limit))]
    db.executemany("UPDATE updates SET tries=tries+1,tried=? WHERE id=?", ((app.stamp(at), row["id"]) for row in rows))
    return [row | {"items": open_items(db, row["staff"])} for row in rows]


def sorted_later(db, update_id, verdict):
    """Use a late answer from the provider, unless someone has already decided."""
    db.execute("UPDATE updates SET sort=?,source='ai',summary=?,problem=?,task=COALESCE(task,?) WHERE id=? AND sort='unsorted'", (
        verdict["sort"], verdict["summary"] if verdict["sort"] == "work" else None,
        int(verdict["problem"] and verdict["sort"] != "chat"), verdict["task"], update_id))
