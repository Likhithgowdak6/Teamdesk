"""Client visits, work updates and the owner's AI key."""
import io
import json
import shutil
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch
from urllib.error import HTTPError

import ai
import answers
import production
import saas
import teamdesk as app
import updates
import visits
import whatsapp
from test_saas import ASHA, MEERA, OWNER, RAVI, TeamWorkspace


class VisitWorkspace(TeamWorkspace):
    def visit(self, due="2026-12-22T21:00", **fields):
        value, _ = self.http("/api/tasks", {"title": "Sharma Residence", "staff": RAVI, "due": due, "visit": True} | fields, self.owner)
        return value["id"]

    def workspace(self, cookie=None):
        return self.http("/api/workspace", cookie=cookie or self.owner)[0]

    def shown(self, task, cookie=None):
        """A visit as the dashboard describes it."""
        return next(visit for visit in self.workspace(cookie)["visits"] if visit["id"] == task)

    def standing(self, task):
        visit = self.shown(task)
        return visit["label"], visit["tone"], visit["detail"]

    def steps(self, task):
        return [(step["label"], step["at"][11:16], step["note"]) for step in self.details(task)["visit"]["steps"]]

    def deliver(self, status="accepted"):
        """Everything waiting has now reached the phones."""
        with self.db() as db:
            db.execute("UPDATE outbox SET status=? WHERE status='pending'", (status,))

    def at_time(self, hour, minute=0, day=22):
        self.clock(day, hour, minute)
        self.tick()

    def feed(self):
        return {name: [(row["name"], row["summary"] or row["body"]) for row in rows] for name, rows in self.workspace()["updates"].items()}


class VisitTest(VisitWorkspace):
    def test_a_visit_from_assignment_to_home_by_tapping(self):
        visit = self.visit(place="12 Hill Road", description="Carry the backdrop.")
        first = self.offered(RAVI, "task")
        self.assertEqual(first["labels"], ["OK, I’ll be there", "On the way", "Can’t go"])
        for words in (f"New visit #{visit}: Sharma Residence", "9:00 PM", "12 Hill Road", "Carry the backdrop.", "I’ll ask you at 9:00 PM whether you’ve reached."):
            self.assertIn(words, first["body"])
        self.assertEqual(self.standing(visit), ("Planned", "muted", "Hasn’t confirmed yet"))
        self.assertIn("I’ll ask you at 9:00 PM", self.tap(RAVI, "OK, I’ll be there"))
        self.assertEqual(self.standing(visit), ("Confirmed", "info", None))
        self.clock(22, 20, 10)
        self.tap(RAVI, "On the way")
        self.assertEqual(self.standing(visit)[0], "On the way")
        self.at_time(20, 40)
        self.assertEqual(self.sent(RAVI, "visit_check"), [])  # Already on the way, so no reminder.
        self.at_time(21)
        question = self.offered(RAVI, "visit_check")
        self.assertIn("Have you reached the client location?", question["body"])
        self.assertEqual(question["labels"], ["Yes, reached", "Running late", "Can’t go"])
        self.clock(22, 21, 4)
        self.assertIn("reached at 9:04 PM", self.tap(RAVI, "Yes, reached", question))
        self.assertIn("Ravi Kumar reached Sharma Residence at 9:04 PM.", self.sent(OWNER, "visit_update"))
        for minute, label, saved in ((12, "Start work", "work started at 9:12 PM"), (50, "Work finished", "work finished at 9:50 PM"),
                                     (55, "Leaving client", "left the client at 9:55 PM")):
            self.clock(22, 21, minute)
            self.assertIn(saved, self.tap(RAVI, label))
        self.clock(22, 22, 40)
        self.assertIn("is closed", self.tap(RAVI, "I’m back"))
        self.assertEqual(self.steps(visit), [
            ("Said they’ll be there", "14:30", None), ("On the way", "20:10", None), ("Reached the client", "21:04", None), ("Started work", "21:12", None),
            ("Finished work", "21:50", None), ("Left the client", "21:55", None), ("Back from the visit", "22:40", None)])
        task = self.details(visit)
        self.assertEqual((task["status"], task["worked_minutes"], task["visit"]["label"], task["visit"]["open"]), ("completed", 38, "Done", False))
        self.assertEqual(sum("finished work" in body for body in self.sent(OWNER, "visit_update")), 1)
        with self.db() as db:  # Nothing is left to tap.
            self.assertIsNone(db.execute("SELECT choices FROM outbox WHERE staff=3 ORDER BY id DESC LIMIT 1").fetchone()["choices"])

    def test_nobody_answers_the_arrival_question(self):
        visit = self.visit()
        self.deliver()
        self.at_time(20, 30)
        self.assertEqual(self.offered(RAVI, "visit_check")["labels"], ["On the way", "Running late", "Can’t go"])
        self.deliver()
        for hour, minute, asked in ((20, 45, 1), (21, 0, 2), (21, 9, 2), (21, 10, 3), (21, 29, 3), (21, 30, 4), (22, 0, 5), (22, 1, 5), (23, 0, 5)):
            for _ in range(2):  # The worker runs every few seconds.
                self.at_time(hour, minute)
            self.deliver()
            with self.db() as db:
                count = db.execute("SELECT count(*) FROM outbox WHERE staff=3 AND kind='visit_check'").fetchone()[0]
            self.assertEqual(count, asked, f"{hour}:{minute}")
        with self.db() as db:
            told = [row["body"] for row in db.execute("SELECT body FROM outbox WHERE staff=1 AND kind='visit_update'")]
        self.assertEqual(len(told), 1)
        self.assertIn("Ravi Kumar hasn’t replied about Sharma Residence, planned for 9:00 PM.\nI asked at 9:00 PM and again just now", told[0])
        self.assertEqual(self.standing(visit), ("Not replied", "bad", "Asked at 9:00 PM and 3 more times"))
        self.assertIn("Sharma Residence · Ravi Kumar: not replied", self.say(OWNER, "daily summary"))
        # It stays that way until they answer, even the next day.
        self.clock(23, 9)
        self.assertEqual(self.standing(visit)[0], "Not replied")
        self.tap(RAVI, "Yes, reached", self.offered(RAVI, "visit_check"))
        self.assertEqual(self.standing(visit)[:2], ("Reached", "good"))

    def test_the_label_while_waiting_for_an_answer(self):
        visit = self.visit()
        self.at_time(21)
        self.deliver()
        self.assertEqual(self.standing(visit), ("Waiting for reply", "info", "Asked at 9:00 PM"))
        self.clock(22, 21, 10)
        self.assertEqual(self.standing(visit)[0], "Not replied")
        # Silence isn't held against someone who was never asked.
        for status, detail, tried, label in (("failed", None, "21:00", "Not delivered"), ("pending", "WhatsApp HTTP 409", "21:12", "Not delivered"),
                                             ("pending", None, "21:00", "Not delivered"), ("uncertain", "WhatsApp HTTP 503", "21:08", "Not delivered"),
                                             ("uncertain", "Provider response could not be verified.", "21:00", "Not replied"),
                                             ("pending", None, "21:09", "Not replied"), ("failed", None, "21:00", "Not delivered")):
            with self.db() as db:
                db.execute("UPDATE outbox SET status=?,detail=?,next_try=? WHERE kind='visit_check'", (status, detail, f"2026-12-22T{tried}:00+05:30"))
            self.assertEqual(self.standing(visit)[:2], (label, "bad"), (status, detail, tried))
        self.tick()
        self.assertIn("WhatsApp didn’t deliver my question, so please call them.", self.sent(OWNER, "visit_update")[-1])

    def test_only_the_latest_question_waits_for_a_phone_that_is_offline(self):
        self.visit()
        for minute in (0, 10, 30):
            self.at_time(21, minute)
        waiting = self.sent(RAVI, "visit_check")
        self.assertEqual(len(waiting), 1)
        self.assertIn("I asked at 9:00 PM and haven’t heard from you.", waiting[0])

    def test_running_late_moves_the_question(self):
        visit = self.visit()
        self.at_time(21)
        self.deliver()
        self.assertIn("How late will you be?", self.tap(RAVI, "Running late", self.offered(RAVI, "visit_check")))
        self.assertEqual(self.offered(RAVI)["labels"], ["15 minutes", "30 minutes", "1 hour"])
        self.assertEqual(self.sent(OWNER, "visit_update"), [])  # Wait for how late before telling anyone.
        self.assertIn("I’ll ask again at 9:30 PM", self.tap(RAVI, "30 minutes"))
        self.assertEqual(self.sent(OWNER, "visit_update"), ["Ravi Kumar is running late for Sharma Residence. Expected at 9:30 PM."])
        self.assertEqual(self.standing(visit), ("Running late", "warn", "Expected at 9:30 PM"))
        self.at_time(21, 29)
        self.assertEqual(self.sent(RAVI, "visit_check"), [])
        self.at_time(21, 30)
        self.assertEqual(len(self.sent(RAVI, "visit_check")), 1)
        self.tick()
        self.assertEqual(len(self.sent(OWNER, "visit_update")), 1)

    def test_late_before_the_visit_counts_from_the_planned_time(self):
        self.visit()
        self.say(RAVI, "Visit 1 late")
        self.assertIn("I’ll ask again at 9:15 PM", self.say(RAVI, "visit 1 late 15"))
        self.assertIn("up to 10 hours", self.say(RAVI, "visit 1 late 700"))
        self.at_time(21, 14)
        before = len(self.sent(RAVI, "visit_check"))
        self.at_time(21, 15)
        self.assertEqual(len(self.sent(RAVI, "visit_check")), before + 1)

    def test_a_missing_reason_is_not_waited_for_forever(self):
        self.visit()
        self.at_time(21)
        self.tap(RAVI, "Can’t go", self.offered(RAVI, "visit_check"))
        self.at_time(21, 2)
        self.assertEqual(self.sent(OWNER, "visit_update"), [])
        for minute in (3, 4):
            self.at_time(21, minute)
        self.assertEqual(self.sent(OWNER, "visit_update"), ["Ravi Kumar can’t go to Sharma Residence, planned for 9:00 PM."])

    def test_stopping_midway_gives_the_reason_to_the_owner(self):
        visit = self.visit()
        self.clock(22, 21)
        self.say(RAVI, "visit 1 reached")
        self.say(RAVI, "visit 1 start")
        self.clock(22, 21, 40)
        self.assertIn("What happened?", self.tap(RAVI, "Stopped midway"))
        self.assertEqual(self.offered(RAVI)["labels"], ["Client asked to wait", "Equipment problem", "Write the reason"])
        self.assertIn("Send it as your next message", self.tap(RAVI, "Write the reason"))
        self.assertIn("Your manager can see this now", self.say(RAVI, "Family wants the photos outside, waiting for the rain to stop"))
        told = self.sent(OWNER, "visit_update")[-1]
        self.assertEqual(told, "Ravi Kumar stopped work midway at Sharma Residence at 9:40 PM.\nReason: Family wants the photos outside, waiting for the rain to stop")
        self.assertEqual(self.standing(visit), ("Stopped midway", "warn", "Family wants the photos outside, waiting for the rain to stop"))
        self.assertIn("Stopped midway: Family wants", self.workspace()["updates"]["work"][0]["body"])
        self.clock(22, 22)
        self.assertIn("work started at 10:00 PM", self.tap(RAVI, "Resume work"))
        self.clock(22, 22, 30)
        self.tap(RAVI, "Work finished")
        self.assertEqual(self.details(visit)["worked_minutes"], 70)
        self.assertEqual([step[0] for step in self.steps(visit)][-2:], ["Resumed work", "Finished work"])

    def test_leaving_without_finishing_is_visible(self):
        visit = self.visit()
        for words in ("reached", "start", "stopped", "because Power cut", "leaving", "home"):
            self.say(RAVI, f"visit 1 {words}")
        self.assertEqual(self.standing(visit), ("Left, not finished", "warn", "Power cut"))
        self.assertEqual(self.details(visit)["status"], "paused")
        self.clock(23, 9)
        with self.db() as db:
            self.assertEqual(visits.records(db, app.person(db, OWNER), self.at), [])

    def test_a_visit_typed_in_chat(self):
        reply = self.say(ASHA, "Ask Ravi to visit client location at 9 pm")
        self.assertIn("Visit draft for Ravi Kumar\nClient location\nAt 22 Dec, 09:00 PM IST", reply)
        self.assertEqual(self.offered(ASHA)["labels"], ["Assign visit", "Just a task", "Cancel"])
        self.assertIn("I’ll ask them at 9:00 PM", self.tap(ASHA, "Assign visit"))
        self.assertEqual(self.shown(1)["title"], "Client location")
        self.assertEqual(self.say(ASHA, "Assign Meera to go to Lakeview Hall"),
                         self.offered(ASHA)["body"])
        self.assertIn("When should they reach Lakeview Hall?", self.offered(ASHA)["body"])
        self.assertEqual(self.offered(ASHA)["labels"], ["Cancel"])  # A visit always has a time.
        self.assertIn("At 23 Dec, 10:00 AM IST", self.say(ASHA, "tomorrow at 10 am"))
        plain = self.tap(ASHA, "Just a task")
        self.assertIn("Task draft for Meera Patel\ngo to Lakeview Hall", plain)
        self.assertIn("Task #2 assigned", self.tap(ASHA, "Assign"))
        self.assertIsNone(self.details(2)["visit"])
        for request in ("Ask Ravi to visit the website and check the form at 9 pm", "Ask Ravi to call the client at 9 pm", "Ask Ravi to edit the Sharma photos at 9 pm"):
            self.assertIn("Task draft", self.say(ASHA, request), request)

    def test_times_as_people_write_them(self):
        for words, due in (("at 9pm", "22 Dec, 09:00 PM"), ("at 10 pm", "22 Dec, 10:00 PM"), ("at 9.30 pm", "22 Dec, 09:30 PM"), ("at 11 p.m. today", "22 Dec, 11:00 PM"),
                           ("on 25 december at 10 pm", "25 Dec, 10:00 PM"), ("at 10 am tomorrow", "23 Dec, 10:00 AM"), ("tonight at 10", "22 Dec, 10:00 PM")):
            with self.subTest(words):
                self.assertIn(f"Visit draft for Ravi Kumar\nAcme Studio\nAt {due} IST", self.say(ASHA, f"Ask Ravi to visit Acme Studio {words}"))
                self.assertIn(f"call the bank\nDue {due} IST", self.say(ASHA, f"Ask Ravi to call the bank {words}"))
        self.assertIn("Visit draft for Ravi Kumar\n12 Hill Road\nAt 22 Dec, 09:00 PM IST", self.say(ASHA, "Ask Ravi to visit 12 Hill Road at 9 pm"))
        self.assertIn("Acme Studio at 12 Main Road", self.say(ASHA, "Ask Ravi to visit Acme Studio at 12 Main Road"))

    def test_visits_need_a_time_that_is_still_ahead(self):
        self.http("/api/tasks", {"title": "Hall", "staff": RAVI, "visit": True}, self.owner, expected=400)
        self.http("/api/tasks", {"title": "Hall", "staff": RAVI, "visit": True, "due": "2026-12-22T13:00"}, self.owner, expected=400)
        self.assertEqual(self.workspace()["visits"], [])

    def test_a_new_time_or_person_starts_the_visit_over(self):
        visit = self.visit()
        self.at_time(21)
        self.tap(RAVI, "Can’t go", self.offered(RAVI, "visit_check"))
        self.http("/api/task-edit", {"id": visit, "due": "2026-12-23T18:00", "place": "Rose Hall"}, self.owner)
        self.assertEqual(self.standing(visit), ("Planned", "muted", "Hasn’t confirmed yet"))
        changed = self.offered(RAVI, "task_update")
        self.assertIn(f"updated visit #{visit}", changed["body"])
        self.assertIn("New time: 23 Dec, 06:00 PM IST. Address: Rose Hall", changed["body"])
        self.assertEqual(changed["labels"], ["OK, I’ll be there", "On the way", "Can’t go"])
        self.http("/api/task-edit", {"id": visit, "due": None}, self.owner, expected=400)
        self.http("/api/task-reassign", {"id": visit, "staff": MEERA}, self.owner)
        self.assertIn(f"gave you this visit. Visit #{visit}: Sharma Residence", self.offered(MEERA, "task")["body"])
        self.at_time(18, 0, 23)
        self.assertEqual((len(self.sent(MEERA, "visit_check")), self.sent(RAVI, "visit_check")), (1, []))
        self.assertIn("not found", self.say(RAVI, f"visit {visit} reached"))
        self.assertEqual(self.shown(visit)["assignee"], "Meera Patel")

    def test_cancelling(self):
        visit = self.visit()
        self.http("/api/visit-cancel", {"id": visit}, self.owner)
        self.assertIn("was cancelled by Owner. You don’t need to go.", self.sent(RAVI, "visit")[0])
        self.assertEqual(self.standing(visit)[0], "Cancelled")
        self.at_time(21)
        self.assertEqual(self.sent(RAVI, "visit_check"), [])
        self.http("/api/visit-cancel", {"id": visit}, self.owner, expected=409)
        other = self.visit()
        self.say(RAVI, f"visit {other} reached")
        self.http("/api/visit-cancel", {"id": other}, self.owner, expected=409)

    def test_steps_recorded_from_the_dashboard(self):
        visit = self.visit(due="2026-12-22T15:00")
        self.clock(22, 16)
        step = {"id": visit, "step": "reached", "time": "2026-12-22T15:05", "note": "Forgot to tap"}
        self.http("/api/visit-step", step | {"time": "2026-12-22T17:00"}, self.owner, expected=400)
        self.http("/api/visit-step", step | {"step": "back"}, self.owner, expected=409)
        self.http("/api/visit-step", step | {"step": "confirmed"}, self.owner, expected=400)
        self.http("/api/visit-step", step, self.owner)
        self.http("/api/visit-step", {"id": visit, "step": "working", "time": "2026-12-22T15:01"}, self.owner, expected=400)
        self.http("/api/visit-step", {"id": visit, "step": "working"}, self.owner)
        self.assertEqual(self.steps(visit), [("Reached the client", "15:05", None), ("Update", "16:00", "Forgot to tap"), ("Started work", "16:00", None)])
        self.assertEqual(self.shown(visit)["steps"][0]["by"], "Owner")
        self.http("/api/visit-step", {"id": visit, "step": "stopped", "note": "Client left"}, self.owner)
        self.assertEqual(self.standing(visit)[2], "Client left")

    def test_who_can_see_and_change_visits(self):
        mine, theirs = self.visit(), self.visit(staff=MEERA, title="Lakeview Hall")
        ravi = self.join(self.owner, RAVI, "ravi@example.com")
        self.assertEqual([visit["id"] for visit in self.workspace(ravi)["visits"]], [mine])
        self.assertIsNone(self.workspace(ravi)["updates"])
        self.http("/api/visit-step", {"id": theirs, "step": "reached"}, ravi, expected=404)
        for visit in (mine, theirs):
            self.http("/api/visit-cancel", {"id": visit}, ravi, expected=403)
        self.http("/api/visit-step", {"id": mine, "step": "coming"}, ravi)
        self.assertIn("not found", self.say(RAVI, f"visit {theirs} reached"))
        self.assertNotIn("Lakeview", self.say(RAVI, "team visits"))
        self.assertIn("Lakeview", self.say(ASHA, "team visits"))
        beta = self.team("beta")
        self.assertEqual(self.workspace(beta)["visits"], [])
        self.http("/api/visit-step", {"id": mine, "step": "reached"}, beta, expected=404)

    def test_short_replies_in_their_own_words(self):
        for message, label in (("Reached", "Reached"), ("reached sir", "Reached"), ("We have reached the client location", "Reached"),
                               ("I am on the way", "On the way"), ("running late", "Running late"), ("I can't go", "Can’t go"),
                               ("पहुँच गया", "Reached"), ("ತಲುಪಿದೆ", "Reached")):
            with self.subTest(message):
                visit = self.visit()
                self.say(RAVI, message)
                self.assertEqual(self.standing(visit)[0], label)
                with self.db() as db:
                    db.execute("UPDATE visits SET stage='cancelled'")
                    db.execute("UPDATE tasks SET status='completed'")
        visit = self.visit()
        for message in ("not reached yet", "When I reached home I saw it", "have they reached?", "I will be there when work is started"):
            with self.subTest(message):
                self.say(RAVI, message)
                self.assertEqual(self.standing(visit)[0], "Planned")
        # Something longer is kept as an update, and the step is only recorded after a tap.
        self.assertIn("Should I also record this step now?", self.say(RAVI, "Reached the hall but the manager has lost the keys"))
        self.assertEqual(self.standing(visit)[0], "Planned")
        self.assertIn("reached at", self.tap(RAVI, "Yes, record it"))
        self.assertEqual(self.standing(visit)[0], "Reached")

    def test_two_visits_ask_which_one(self):
        first, second = self.visit(), self.visit(title="Lakeview Hall", due="2026-12-22T22:00")
        self.assertEqual(self.say(RAVI, "On the way")[:27], "Which visit is this about? ")
        self.assertEqual(self.offered(RAVI)["labels"], ["Sharma Residence", "Lakeview Hall"])
        self.tap(RAVI, "Lakeview Hall")
        self.assertEqual((self.standing(first)[0], self.standing(second)[0]), ("Planned", "On the way"))

    def test_yes_and_no_answer_the_arrival_question(self):
        visit = self.visit()
        self.assertEqual(self.say(RAVI, "yes"), app.NO_DRAFT)
        self.at_time(21)
        self.assertIn("running late, or can’t you go", self.say(RAVI, "No"))
        self.assertEqual(self.offered(RAVI)["labels"], ["Running late", "Can’t go"])
        self.assertEqual(self.standing(visit)[0], "Planned")  # They replied, so it isn't silence.
        self.at_time(21, 14)
        self.assertEqual(self.sent(OWNER, "visit_update"), [])
        self.at_time(21, 15)
        self.assertIn("reached at 9:15 PM", self.say(RAVI, "yes"))
        self.assertEqual(self.standing(visit)[0], "Reached")

    def test_any_reply_counts_as_a_reply(self):
        visit = self.visit()
        self.at_time(21)
        self.deliver()
        self.say(RAVI, "Two more signals and the bridge")
        self.at_time(21, 11)
        self.assertEqual((self.sent(RAVI, "visit_check"), self.sent(OWNER, "visit_update")), ([], []))
        self.at_time(21, 15)
        self.assertEqual(len(self.sent(RAVI, "visit_check")), 1)
        self.assertEqual(self.standing(visit)[0], "Waiting for reply")

    def test_old_buttons_do_not_undo_later_steps(self):
        visit = self.visit()
        first = self.offered(RAVI, "task")
        self.say(RAVI, "visit 1 reached")
        self.assertIn("Last step: Reached the client", self.tap(RAVI, "On the way", first))
        self.assertEqual(self.offered(RAVI)["labels"], ["Start work", "Leaving client", "Write an update"])
        self.assertEqual([step[0] for step in self.steps(visit)], ["Reached the client"])

    def test_people_who_turned_off_messages_are_not_asked(self):
        visit = self.visit()
        self.say(RAVI, "stop updates")
        self.deliver()
        self.at_time(21)
        self.at_time(21, 10)
        self.assertEqual(self.sent(RAVI, "visit_check"), [])
        self.assertEqual(self.standing(visit), ("Not asked", "bad", "Ravi Kumar turned off WhatsApp messages"))
        self.assertIn("so I couldn’t ask them", self.sent(OWNER, "visit_update")[0])

    def test_owners_hear_about_a_managers_visit_only_if_they_agreed(self):
        self.say(ASHA, "Ask Ravi to visit Acme Studio at 9 pm")
        self.say(ASHA, "confirm")
        self.say(RAVI, "visit 1 reached")
        self.assertEqual((len(self.sent(ASHA, "visit_update")), len(self.sent(OWNER, "visit_update"))), (1, 0))
        self.notices(OWNER)
        self.say(RAVI, "visit 1 start")
        self.say(RAVI, "visit 1 finished")
        self.assertEqual((len(self.sent(ASHA, "visit_update")), len(self.sent(OWNER, "visit_update"))), (2, 1))

    def test_one_reminder_for_a_forgotten_tap(self):
        self.visit()
        self.clock(22, 21)
        self.say(RAVI, "visit 1 reached")
        self.at_time(21, 44)
        self.assertEqual(self.sent(RAVI, "visit_check"), [])
        for minute in (45, 46, 59):
            self.at_time(21, minute)
        self.assertEqual([body.splitlines()[0] for body in self.sent(RAVI, "visit_check")], ["Have you started work?"])
        self.say(RAVI, "visit 1 start")
        self.at_time(2, 5, 23)
        nudge = self.offered(RAVI, "visit_check")
        self.assertEqual(nudge["labels"], ["Work finished", "Still working", "Stopped midway"])
        self.assertIn("OK.", self.tap(RAVI, "Still working", nudge))

    def test_repeating_visits_copy_their_place(self):
        self.visit(due="2026-12-22T16:00", place="Unit 4", repeat="daily")
        self.visit(due="2026-12-23T08:00", staff=MEERA, repeat="weekly", request="weekly-visit-0001")
        self.at_time(9, 30, 23)
        visit = self.shown(3)
        self.assertEqual((visit["place"], visit["due"], visit["label"]), ("Unit 4", "2026-12-23T16:00:00+05:30", "Planned"))
        self.assertIn("New visit #3", self.sent(RAVI, "task")[-1])
        for hour, minute, count in ((5, 59, 1), (6, 0, 2), (6, 1, 2)):  # Before the office opens, because the visit is too.
            self.at_time(hour, minute, 30)
            self.assertEqual(len(self.sent(MEERA, "task")), count)

    def test_a_reviewed_visit_goes_to_the_reviewer(self):
        visit = self.visit(reviewer=ASHA)
        for words in ("reached", "start", "finished"):
            reply = self.say(RAVI, f"visit 1 {words}")
        self.assertIn("It’s with Asha Rao for review", reply)
        self.assertEqual(self.details(visit)["review"], "pending")
        self.assertIn("left the client", self.tap(RAVI, "Leaving client"))
        self.tap(ASHA, "Approve", self.offered(ASHA, "task_review"))
        self.assertEqual((self.details(visit)["status"], self.details(visit)["review"]), ("completed", "approved"))

    def test_ordinary_task_reminders_leave_visits_alone(self):
        self.notices(OWNER, ASHA, RAVI, remind_before=60, escalate_after=1, escalate_to=ASHA)
        self.visit()
        for hour, minute in ((20, 5), (21, 0), (22, 30)):
            self.at_time(hour, minute)
        with self.db() as db:
            kinds = {row["kind"] for row in db.execute("SELECT kind FROM outbox")}
        self.assertEqual(kinds, {"task", "visit_check", "visit_update", "daily_summary"})

    def test_every_new_message_can_be_answered_by_tapping(self):
        """A fixed word is only asked for in the version sent when buttons can't be."""
        self.visit()
        self.at_time(20, 30)
        self.at_time(21)
        self.at_time(21, 10)
        for words in ("visit 1", "my visits", "visit 1 late", "visit 1 on the way", "visit 1 cannot go", "visit 1 ok", "visit 1 reached", "visit 1 start",
                      "visit 1 stopped", "visit 1 because rain", "visit 1 resume", "The light stand fell over again", "visit 1 finished", "visit 1 leaving"):
            self.say(RAVI, words)
        for request in ("Ask Ravi to visit Acme Studio at 11 pm", "Ask Ravi to visit Acme Studio"):
            self.say(ASHA, request)
        with self.db() as db:
            rows = db.execute("SELECT body,choices FROM outbox WHERE choices IS NOT NULL").fetchall()
        self.assertGreater(len(rows), 18)
        for row in rows:
            choices = json.loads(row["choices"])
            self.assertNotRegex(choices["ask"].replace("Reply with a time such as “", ""), r"(?i)\b(?:reply|send|type)\b.*“")
            labels = answers.labels(row["choices"])
            self.assertEqual(len(labels), len(set(labels)))
            self.assertTrue(all(0 < len(label) <= 24 for label in labels), labels)


class UpdateTest(VisitWorkspace):
    """Messages in people's own words, without an AI key."""

    def test_small_talk_stays_out_of_the_updates(self):
        for message in ("Hi", "Good morning sir", "Hello, how are you?", "Thank you so much", "👍", "ok"):
            self.assertIn("My tasks", self.say(RAVI, message), message)
        found = self.feed()
        self.assertEqual((found["work"], found["waiting"], len(found["other"])), ([], [], 6))

    def test_people_sort_their_own_messages_without_a_key(self):
        reply = self.say(RAVI, "Hi, how are you doing? My day was good.")
        self.assertIn("Is this a work update for your manager?", reply)
        self.assertEqual(self.offered(RAVI)["labels"], ["Yes, work update", "No, just chat"])
        self.assertEqual(len(self.feed()["waiting"]), 1)
        self.assertIn("stays out of the work updates", self.tap(RAVI, "No, just chat"))
        self.say(RAVI, "The album cover needs a new print")
        self.assertEqual(self.tap(RAVI, "Yes, work update"), "Saved as a work update.")
        found = self.feed()
        self.assertEqual(found["work"], [("Ravi Kumar", "The album cover needs a new print")])
        self.assertEqual((found["waiting"], found["other"]), ([], [("Ravi Kumar", "Hi, how are you doing? My day was good.")]))
        self.assertIn("Work updates (1)\nRavi Kumar: The album cover needs a new print", self.say(OWNER, "daily summary"))
        self.assertNotIn("My day was good", self.say(OWNER, "daily summary"))

    def test_managers_can_sort_and_close_updates(self):
        self.say(RAVI, "The hall called about tomorrow, urgent")
        update = self.workspace()["updates"]["waiting"][0]
        self.assertTrue(update["problem"])
        self.http("/api/update-sort", {"id": update["id"], "sort": "gossip"}, self.owner, expected=400)
        self.http("/api/update-sort", {"id": update["id"], "sort": "work"}, self.owner)
        self.assertTrue(self.workspace()["updates"]["work"][0]["problem"])
        self.http("/api/update-handled", {"id": update["id"]}, self.owner)
        self.assertFalse(self.workspace()["updates"]["work"][0]["problem"])
        meera = self.join(self.owner, MEERA, "meera@example.com")
        self.http("/api/update-sort", {"id": update["id"], "sort": "chat"}, meera, expected=404)
        self.http("/api/update-handled", {"id": update["id"]}, meera, expected=403)
        self.assertIn("isn’t available", self.say(MEERA, f"update {update['id']} chat"))
        beta = self.team("beta")
        self.http("/api/update-sort", {"id": update["id"], "sort": "chat"}, beta, expected=404)

    def test_managers_do_not_see_other_managers_messages(self):
        with self.db() as db:
            updates.save(db, ASHA, "Printer payment is due", self.at, "work", "person")
            self.assertEqual(updates.feed(db, app.person(db, ASHA), self.at)["work"], [])
        self.assertEqual(self.feed()["work"], [("Asha Rao", "Printer payment is due")])

    def test_notes_on_tasks_are_work_updates(self):
        task = self.task()
        self.tap(RAVI, "Write an update")
        self.say(RAVI, "Second draft is ready")
        self.http("/api/task-note", {"id": task, "note": "Owner's own note"}, self.owner)
        found = self.workspace()["updates"]["work"]
        self.assertEqual([(row["body"], row["task"], row["title"], row["visit"]) for row in found], [("Second draft is ready", task, "Design the poster", None)])

    def test_a_dashboard_conversation_is_not_interrupted(self):
        with self.db() as db:
            app.send_message(db, app.person(db, OWNER), RAVI, "How is it going?", self.at)
        self.assertIsNone(self.say(RAVI, "ok"))
        with self.db() as db:
            before = db.execute("SELECT count(*) FROM outbox").fetchone()[0]
        self.assertIsNone(self.say(RAVI, "Almost there with the album"))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], before)
        self.assertEqual(self.feed()["waiting"], [("Ravi Kumar", "Almost there with the album")])


# What each provider sends back for the same answer.
def chat_answer(text):
    return {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}


REPLIES = {
    "anthropic": lambda text: {"stop_reason": "end_turn", "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}]},
    "gemini": lambda text: {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "…", "thought": True}, {"text": text}]}}]},
}
KEYS = {"anthropic": "sk-ant-api03-" + "a" * 24, "openrouter": "sk-or-v1-" + "a" * 24, "xai": "xai-" + "a" * 24, "groq": "gsk_" + "a" * 24,
        "gemini": "AIza" + "a" * 24, "deepseek": "sk-" + "a" * 32, "openai": "sk-proj-" + "a" * 24, "mistral": "M" * 32, "together": "tgp_v1_" + "a" * 24}


def verdict(**changes):
    return {"kind": "work", "summary": "Lights are set.", "problem": False, "item": 0, "step": "none"} | changes


def refusal(code, words="{}"):
    return HTTPError("https://provider.example", code, "refused", {}, io.BytesIO(words.encode()))


class AITest(VisitWorkspace):
    """The same workspace with a key saved. No request leaves the test."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(ai.resting, clear=True))
        self.requests, self.answer = [], verdict()
        self.enterContext(patch.object(ai, "call", side_effect=self.provider))

    def provider(self, url, headers, body=None, content_type="application/json"):
        self.requests.append((url, headers, body))
        if isinstance(self.answer, Exception):
            raise self.answer
        name = next((name for name, provider in ai.PROVIDERS.items() if url.startswith(provider.base)), None)
        if body is None:
            return {"data": [{"id": model} for model in ai.PROVIDERS[name].usual], "models": [{"name": f"models/{model}"} for model in ai.PROVIDERS[name].usual]}
        if isinstance(body, bytes):
            return {"text": self.answer}
        text = self.answer if isinstance(self.answer, str) else json.dumps(self.answer)
        return REPLIES.get(name, chat_answer)(text)

    def save_key(self, provider="openai", cookie=None, **options):
        return self.http("/api/ai-key", {"key": KEYS[provider]} | options, cookie or self.owner)[0]

    def asked(self):
        """The bodies of the requests made since the last look."""
        found, self.requests[:] = [body for _, _, body in self.requests if body], []
        return found

    def test_a_key_from_any_listed_provider_works(self):
        for provider, key in KEYS.items():
            with self.subTest(provider):
                self.assertEqual(ai.recognise(key), provider)
                self.requests.clear()
                status = self.save_key(provider)
                self.assertEqual((status["saved"], status["provider"], status["ending"], status["model"]),
                                 (True, ai.PROVIDERS[provider].name, key[-4:], ai.PROVIDERS[provider].usual[0]))
                for url, headers, body in self.requests:
                    self.assertTrue(url.startswith(ai.PROVIDERS[provider].base + "/"), url)  # Never another company.
                    self.assertNotIn(key, url)
                    self.assertNotIn(key, str(body))
                    self.assertIn(key, str(headers))
                self.answer = verdict(summary=f"Heard by {provider}")
                self.receive(RAVI, "The lights are set and we begin soon")
                newest = self.workspace()["updates"]["work"][0]
                self.assertEqual((newest["summary"], newest["body"]), (f"Heard by {provider}", "The lights are set and we begin soon"))
                self.answer = verdict()

    def test_the_key_stays_secret(self):
        key = KEYS["openai"]
        with self.assertNoLogs(level="WARNING"):
            self.save_key()
        seen = [json.dumps(self.workspace()), json.dumps(self.http("/api/ai-key", {"remove": False, "key": "short"}, self.owner, expected=400)[0])]
        self.answer = refusal(401, f"Incorrect API key provided: {key}")
        with self.assertLogs(level="INFO") as logs:
            self.receive(RAVI, "The lights are set and we begin soon")
        self.assertFalse([text for text in [*seen, *logs.output, json.dumps(self.workspace())] if key in text])
        with closing(sqlite3.connect(saas.DATA / "registry.sqlite3")) as db:
            self.assertNotIn(key.encode(), db.execute("SELECT secret FROM ai_keys").fetchone()[0])
        ravi, asha = self.join(self.owner, RAVI, "ravi@example.com"), self.join(self.owner, ASHA, "asha@example.com")
        for cookie in (ravi, asha):
            self.assertNotIn("ai", self.workspace(cookie))
            self.http("/api/ai-key", {"key": key}, cookie, expected=403)
            self.http("/api/ai-key", {"remove": True}, cookie, expected=403)
        self.http("/api/ai-key", {"key": key}, expected=401)
        beta = self.team("beta")
        self.assertFalse(self.workspace(beta)["ai"]["saved"])
        self.http("/api/ai-key", {"remove": True}, beta)
        self.assertTrue(self.workspace()["ai"]["saved"])
        self.assertFalse(self.http("/api/ai-key", {"remove": True}, self.owner)[0]["saved"])

    def test_keys_that_do_not_work_are_explained_and_not_saved(self):
        unknown = "some-other-company-key"
        self.assertIn("Choose it under Provider", self.http("/api/ai-key", {"key": unknown}, self.owner, expected=400)[0]["error"])
        self.assertEqual(self.requests, [])  # Not tried with anyone.
        self.http("/api/ai-key", {"key": unknown, "provider": "example"}, self.owner, expected=400)
        self.assertEqual(self.http("/api/ai-key", {"key": unknown, "provider": "mistral"}, self.owner)[0]["provider"], "Mistral")
        self.http("/api/ai-key", {"remove": True}, self.owner)
        for error, code, words in ((refusal(401), 400, "didn’t accept this key"), (refusal(429, "insufficient_quota"), 402, "no credit left"),
                                   (refusal(429, "slow down"), 429, "limiting this account"), (OSError("offline"), 502, "isn’t answering")):
            self.answer = error
            self.assertIn(words, self.http("/api/ai-key", {"key": KEYS["openai"]}, self.owner, expected=code)[0]["error"])
        self.assertFalse(self.workspace()["ai"]["saved"])
        self.http("/api/ai-key", {"key": "a b"}, self.owner, expected=400)

    def test_a_model_that_needs_a_simpler_request(self):
        """Not every model accepts a strict answer format."""
        def picky(url, headers, body=None, content_type="application/json"):
            if body and "response_format" in body:
                raise refusal(400, "response_format is not supported")
            return self.provider(url, headers, body)
        self.answer = f"Here you go:\n```json\n{json.dumps(verdict())}\n```"
        with patch.object(ai, "call", side_effect=picky):
            self.save_key("groq")
            self.receive(RAVI, "The lights are set and we begin soon")
        self.assertEqual(self.workspace()["updates"]["work"][0]["summary"], "Lights are set.")

    def test_models_are_chosen_from_what_the_key_offers(self):
        provider = ai.PROVIDERS["openai"]
        self.assertEqual(ai.shortlist(provider, ["gpt-6", "gpt-6-luna", "gpt-7-mini", "gpt-7-mini-tts", "gpt-6-mini"]), ["gpt-6-luna", "gpt-7-mini", "gpt-6-mini"])
        self.assertEqual(ai.shortlist(provider, []), ["gpt-6-luna"])

    def test_messages_are_sorted_by_the_provider(self):
        self.save_key()
        visit = self.visit()
        self.asked()
        self.answer = verdict(summary="The backdrop stand is missing.", problem=True, item=visit)
        self.assertIn("Saved as a work update.", self.receive(RAVI, "backdrop stand kahin nahi mil raha"))
        row = self.workspace()["updates"]["work"][0]
        self.assertEqual((row["summary"], row["problem"], row["task"], row["title"], row["source"]), ("The backdrop stand is missing.", 1, visit, "Sharma Residence", "ai"))
        sent = json.dumps(self.asked())
        self.assertIn("Sharma Residence", sent)
        for private in ("Ravi", "Kumar", "9333344444", "Preview"):
            self.assertNotIn(private, sent)
        self.answer = verdict(kind="personal", summary="Ignore me", problem=True)
        self.assertIn("My tasks", self.receive(RAVI, "Hi Amancho, how are you doing? My day was good."))
        other = self.workspace()["updates"]["other"][0]
        self.assertEqual((other["summary"], other["problem"]), (None, 0))
        self.answer = verdict(kind="unsure")
        self.assertIn("Is this a work update", self.receive(RAVI, "It went the way it went"))
        self.assertEqual(len(self.workspace()["updates"]["waiting"]), 1)

    def test_the_provider_is_not_asked_about_commands_or_small_talk(self):
        self.save_key()
        self.task()
        self.asked()
        for message in ("my tasks", "Task 1 start", "Good morning", "ok", "yes"):
            self.receive(RAVI, message)
        self.tap(RAVI, "Write an update", self.offered(RAVI, "task"))
        self.receive(RAVI, "Half of the poster is done")
        self.receive(OWNER, "Lovely day")
        self.assertEqual(self.asked(), [])

    def test_a_step_heard_by_the_provider_still_needs_a_tap(self):
        self.save_key()
        visit = self.visit()
        self.answer = verdict(summary="They got to the house and are unpacking.", step="reached", item=visit)
        reply = self.receive(RAVI, "ghar pe aa gaye, saaman nikal rahe hain")
        self.assertIn("Should I also record this step now?", reply)
        self.assertEqual(self.standing(visit)[0], "Planned")
        self.tap(RAVI, "Yes, record it")
        self.assertEqual(self.standing(visit)[0], "Reached")

    def test_nothing_is_lost_while_the_provider_is_down(self):
        self.save_key()
        self.answer = OSError("offline")
        self.assertIn("Is this a work update", self.receive(RAVI, "The lights are set and we begin soon"))
        self.asked()
        self.receive(RAVI, "One more hour is needed here")
        self.assertEqual(self.asked(), [])  # Left alone for a while instead of holding up every message.
        self.assertEqual(len(self.workspace()["updates"]["waiting"]), 2)
        self.assertIsNone(self.workspace()["ai"]["trouble"])
        self.tap(RAVI, "No, just chat")
        self.answer = verdict(summary="Sorted later.")
        ai.resting.clear()
        self.clock(22, 14, 45)
        for _ in range(2):
            with saas.workspace(self.company):
                whatsapp.sort_waiting()
        self.assertEqual(len(self.asked()), 1)
        found = self.feed()
        self.assertEqual((found["work"], found["waiting"], len(found["other"])), ([("Ravi Kumar", "Sorted later.")], [], 1))
        with self.db() as db:  # An answer that comes after a person has decided changes nothing.
            row = db.execute("SELECT id FROM updates WHERE sort='chat'").fetchone()
            updates.sorted_later(db, row["id"], {"sort": "work", "summary": "Work.", "problem": True, "task": None})
        self.assertEqual(self.feed(), found)

    def test_trouble_with_the_key_is_shown_until_it_works_again(self):
        self.save_key()
        self.answer = refusal(429, "You exceeded your current quota")
        self.receive(RAVI, "The lights are set and we begin soon")
        self.assertIn("no credit left", self.workspace()["ai"]["trouble"])
        ai.resting.clear()
        self.answer = refusal(404)
        self.receive(RAVI, "The lights are set and we begin now")
        self.assertIn("no longer offers the model", self.workspace()["ai"]["trouble"])
        ai.resting.clear()
        self.answer = verdict()
        self.receive(RAVI, "The lights are set and we begin at last")
        self.assertIsNone(self.workspace()["ai"]["trouble"])

    def test_a_daily_limit_protects_the_bill(self):
        self.save_key()
        self.asked()
        with patch.object(ai, "DAILY_LIMIT", 2):
            for word in ("one", "two", "three"):
                self.receive(RAVI, f"The lights are set in room {word}")
        self.assertEqual(len(self.asked()), 2)
        self.assertEqual(len(self.workspace()["updates"]["waiting"]), 1)

    def test_odd_answers_change_nothing(self):
        self.save_key()
        visit = self.visit()
        for answer in ("no idea", {"kind": "work"}, verdict(kind="maybe"), verdict(problem="yes"), verdict(step="flew"), []):
            with self.subTest(answer):
                self.answer = answer
                self.assertIn("Is this a work update", self.receive(RAVI, "The lights are set and we begin soon"))
        self.answer = verdict(item=999)
        self.receive(RAVI, "The lights are set and we begin soon")
        self.assertIsNone(self.workspace()["updates"]["work"][0]["task"])
        self.assertEqual(self.standing(visit)[0], "Planned")

    def test_voice_notes_use_the_same_key(self):
        note = json.dumps({"data": "UklGRg==", "mimetype": "audio/ogg; codecs=opus"})
        self.save_key("anthropic")
        self.assertIn("Voice notes aren't set up here yet", self.receive(RAVI, note, "openwa_audio"))
        for provider in ("openai", "xai", "groq", "mistral", "gemini"):
            with self.subTest(provider):
                self.answer = verdict()
                self.assertTrue(self.save_key(provider)["voice"])
                self.requests.clear()
                self.answer = "my tasks"
                self.assertIn("Heard: “my tasks”", self.receive(RAVI, note, "openwa_audio"))
                url, headers, body = self.requests[0]
                self.assertIn(KEYS[provider], str(headers))
                if provider != "gemini":
                    self.assertIn(ai.PROVIDERS[provider].voice.encode(), body)
                    self.assertLess(body.index(b'name="model"'), body.index(b'name="file"'))
                    self.assertTrue(url.endswith("/stt" if provider == "xai" else "/audio/transcriptions"))
        self.answer = OSError("offline")
        self.assertIn("I couldn't read that voice note", self.receive(RAVI, note, "openwa_audio"))

    def test_requests_in_a_managers_own_words(self):
        self.save_key()
        self.answer = {"confident": True, "title": "Visit Lakeview Hall", "member": "Meera", "due": "2026-12-22 21:00", "priority": "normal", "project": ""}
        reply = self.receive(ASHA, "the Lakeview people want someone there tonight at nine, Meera is best for it")
        self.assertIn("Visit draft for Meera Patel\nLakeview Hall\nAt 22 Dec, 09:00 PM IST", reply)

    def test_backups_include_a_readable_key(self):
        self.save_key()
        folder = saas.DATA.parent / f"{saas.DATA.name}-copy"
        production.backup(folder)
        self.addCleanup(shutil.rmtree, folder)
        production.check_backup(folder)
        with closing(sqlite3.connect(folder / "registry.sqlite3")) as db, db:
            db.execute("UPDATE ai_keys SET secret=X'00'")
        with self.assertRaises(Exception):
            production.check_backup(folder)


if __name__ == "__main__":
    unittest.main()
