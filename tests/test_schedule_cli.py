# -*- coding: utf-8 -*-
"""End-to-end checks for the schedule tool and check-schedule.

Every scenario runs the real programs in a scratch project, with the clock
and the actor pinned through $RASA_TODAY / $RASA_NOW / $RASA_ACTOR.
Run:  python3 -B -m unittest discover -s tests
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ELEMENT = os.path.dirname(HERE)
BIN = os.path.join(ELEMENT, "content", "bin")
SCHEDULE = os.path.join(BIN, "schedule")
CHECK = os.path.join(BIN, "check-schedule")
TODAY = "2026-09-28"
HEAD = ("---\nid: EVT-%04d\ncreated: 2026-09-28\ncreated_by: chazz\nupdated: 2026-09-28\n"
        "status: confirmed\n")


class Base(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.proj = os.path.join(self.tmp, "proj")
        for d in (".claude", "schedule/main"):
            os.makedirs(os.path.join(self.proj, d))
        with open(os.path.join(self.proj, "schedule", "history.tsv"), "w") as fh:
            fh.write("at\tid\tverb\tfrom\tto\tactor\tnote\n")
        self.config("")
        self.env = dict(os.environ)
        self.env.update({"RASA_PROJECT_ROOT": self.proj, "RASA_ACTOR": "chazz",
                         "RASA_TODAY": TODAY, "RASA_NOW": TODAY + "T12:00:00Z",
                         "PYTHONDONTWRITEBYTECODE": "1"})

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_(self, prog, *args, expect=0, env=None):
        e = dict(self.env)
        e.update(env or {})
        p = subprocess.run([sys.executable, "-B", prog] + list(args), capture_output=True,
                           text=True, env=e)
        if expect is not None:
            self.assertEqual(p.returncode, expect, "%s %s\nstdout:%s\nstderr:%s" % (
                os.path.basename(prog), " ".join(args), p.stdout, p.stderr))
        return p

    def s(self, *args, **kw):
        return self.run_(SCHEDULE, *args, **kw)

    def sj(self, *args, **kw):
        return json.loads(self.s(*(args + ("--json",)), **kw).stdout)

    def check(self, *args, **kw):
        return self.run_(CHECK, *args, **kw)

    def check_json(self, expect=None, env=None):
        return json.loads(self.run_(CHECK, "--json", expect=expect, env=env).stdout)

    def invariants(self, env=None, severity=("ERROR", "WARN")):
        d = self.check_json(env=env)
        return sorted(set(f["invariant"] for f in d["findings"] if f["severity"] in severity))

    def path(self, *parts):
        return os.path.join(self.proj, "schedule", *parts)

    def read(self, rel):
        with open(self.path(*rel.split("/"))) as fh:
            return fh.read()

    def write(self, rel, text):
        p = self.path(*rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)

    def history(self):
        with open(self.path("history.tsv")) as fh:
            return fh.read().strip().split("\n")

    def config(self, text, tz="America/New_York"):
        with open(self.path("schedule.config.yml"), "w") as fh:
            fh.write("schema: rasa.module.schedule/1\n" + ("timezone: %s\n" % tz if tz else "")
                     + text)

    def export(self, *args, env=None):
        """The exported file exactly as written (CRLF kept)."""
        out = os.path.join(self.tmp, "export-%d.ics" % len(os.listdir(self.tmp)))
        self.s("export", "--out", out, *args, env=env)
        with open(out, "rb") as fh:
            return fh.read().decode("utf-8")

    def agenda(self, *args):
        return self.sj("agenda", *args)["occurrences"]

    def file_of(self, rid):
        for d, _, files in os.walk(self.path()):
            for f in files:
                if f.startswith(rid + "-") or f == rid + ".md":
                    return os.path.relpath(os.path.join(d, f), self.path())
        return None


# ---------------------------------------------------------------------------
# a realistic walkthrough
# ---------------------------------------------------------------------------

class WalkthroughTests(Base):

    def test_a_week_of_calendar_work(self):
        self.config("calendars:\n  - {id: main, name: Main, color: \"#3366cc\"}\n"
                    "  - {id: work, name: Work}\ntypes: [call, visit]\n"
                    "working_hours: {mon: \"09:00-17:00\", tue: \"09:00-17:00\", "
                    "wed: \"09:00-17:00\", thu: \"09:00-17:00\", fri: \"09:00-17:00\"}\n"
                    "default_alarms:\n  - {trigger: -PT15M, action: display}\n")
        out = self.s("new", "Kickoff call with Acme", "--start", "2026-10-05 14:00", "--for", "30m",
                     "--type", "call", "--account", "acct-acme", "--with", "jane@acme.example",
                     "--with", "CARD-0042", "--organizer", "CARD-0001", "--at", "Zoom",
                     "--tentative", "--body", "Scope for the two sites.").stdout
        self.assertIn("EVT-0001  schedule/main/EVT-0001-kickoff-call-with-acme.md", out)
        ev = self.read("main/EVT-0001-kickoff-call-with-acme.md")
        for line in ("status: tentative", "start: 2026-10-05T14:00:00-04:00",
                     "end: 2026-10-05T14:30:00-04:00", "tz: America/New_York",
                     "account: acct-acme", "organizer: CARD-0001",
                     "  - {who: mailto:jane@acme.example, role: required, rsvp: needs-action}",
                     "  - {who: CARD-0042, role: required, rsvp: needs-action}",
                     "  - {trigger: -PT15M, action: display}", "# Kickoff call with Acme",
                     "Scope for the two sites."):
            self.assertIn(line, ev)
        self.s("new", "Standup", "--start", "2026-10-19 09:00", "--for", "15m", "--in", "work",
               "--repeat", "FREQ=WEEKLY;BYDAY=MO,WE;COUNT=6", "--no-alarm")
        self.s("new", "Offsite", "--start", "2026-10-07", "--end", "2026-10-08", "--free")
        self.assertIn("end: 2026-10-09", self.read("main/EVT-0003-offsite.md"))
        self.s("confirm", "EVT-0001")
        self.s("rsvp", "EVT-0001", "--who", "jane@acme.example", "--status", "accepted")
        self.s("invite", "EVT-0001", "ops@acme.example", "--role", "optional")
        self.s("uninvite", "EVT-0001", "mailto:ops@acme.example")
        self.s("cancel", "EVT-0002", "--occurrence", "2026-10-21", "--note", "holiday")
        out = self.s("reschedule", "EVT-0002", "--occurrence", "2026-10-26 09:00",
                     "--start", "2026-10-26 11:00").stdout
        self.assertIn("EVT-0004  instance 2026-10-26T09:00:00-04:00 of EVT-0002", out)
        self.s("reschedule", "EVT-0001", "--start", "2026-10-06 15:00")
        self.assertIn("end: 2026-10-06T15:30:00-04:00",
                      self.read("main/EVT-0001-kickoff-call-with-acme.md"))
        self.s("new", "Site visit", "--start", "2026-10-08 10:00", "--for", "2h", "--type", "visit")
        self.s("move", "EVT-0005", "--to", "work")
        self.s("cancel", "EVT-0005", "--note", "customer postponed")
        # the week, expanded
        occ = self.agenda("--from", "2026-10-19", "--to", "2026-10-31")
        self.assertEqual([(o["id"], o["start"]) for o in occ], [
            ("EVT-0002", "2026-10-19T09:00:00-04:00"),
            ("EVT-0004", "2026-10-26T11:00:00-04:00"),
            ("EVT-0002", "2026-10-28T09:00:00-04:00")])
        self.assertEqual(occ[1]["override_of"], "EVT-0002")
        self.assertEqual(occ[1]["calendar"], "work")
        # the history tells the whole story, status changes as tokens
        hist = self.sj("history")
        self.assertEqual([(h["id"], h["verb"]) for h in hist], [
            ("EVT-0001", "new"), ("EVT-0002", "new"), ("EVT-0003", "new"),
            ("EVT-0001", "confirm"), ("EVT-0001", "rsvp"), ("EVT-0001", "invite"),
            ("EVT-0001", "uninvite"), ("EVT-0002", "cancel"), ("EVT-0004", "new"),
            ("EVT-0001", "reschedule"), ("EVT-0005", "new"), ("EVT-0005", "move"),
            ("EVT-0005", "cancel")])
        self.assertEqual((hist[3]["from"], hist[3]["to"]), ("status=tentative", "status=confirmed"))
        self.assertEqual((hist[12]["from"], hist[12]["to"]), ("status=confirmed", "status=cancelled"))
        self.assertEqual(hist[7]["note"], "instance 2026-10-21T09:00:00-04:00 — holiday")
        # reads
        self.assertEqual([e["id"] for e in self.sj("list", "--with", "jane@acme.example")],
                         ["EVT-0001"])
        lst = self.sj("list", "--in", "work")
        self.assertEqual([e["id"] for e in lst], ["EVT-0005", "EVT-0002", "EVT-0004"])
        show = self.sj("show", "EVT-0002")
        self.assertEqual(show["derived"]["overrides"], ["EVT-0004"])
        cals = self.sj("calendars")
        self.assertEqual([(c["id"], c["events"], c["cancelled"]) for c in cals],
                         [("main", 2, 0), ("work", 2, 1)])
        self.assertEqual(self.check_json()["counts"]["error"], 0)

    def test_dst_weekly_series_through_the_cli(self):
        self.s("new", "Standup", "--start", "2026-10-19 09:00", "--for", "30m",
               "--repeat", "FREQ=WEEKLY;COUNT=4")
        occ = self.agenda("--from", "2026-10-19", "--to", "2026-11-30")
        self.assertEqual([o["start"] for o in occ], [
            "2026-10-19T09:00:00-04:00", "2026-10-26T09:00:00-04:00",
            "2026-11-02T09:00:00-05:00", "2026-11-09T09:00:00-05:00"])
        # shown in another zone, the UTC hour moves and Paris sees it
        paris = self.sj("agenda", "--from", "2026-10-26", "--to", "2026-11-02",
                        "--tz", "Europe/Paris")["occurrences"]
        self.assertEqual([o["start"] for o in paris], ["2026-10-26T14:00:00+01:00",
                                                       "2026-11-02T15:00:00+01:00"])

    def test_series_retime_carries_its_exceptions(self):
        self.s("new", "Review", "--start", "2026-10-05 09:00", "--repeat", "FREQ=WEEKLY;COUNT=5")
        self.s("cancel", "EVT-0001", "--occurrence", "2026-10-12")
        self.s("reschedule", "EVT-0001", "--occurrence", "2026-10-19", "--start", "2026-10-20 09:00")
        self.s("reschedule", "EVT-0001", "--start", "2026-10-05 10:30")
        ev = self.read("main/EVT-0001-review.md")
        self.assertIn("exdate: [2026-10-12T10:30:00-04:00]", ev)
        self.assertIn("recurrence_id: 2026-10-19T10:30:00-04:00", self.read("main/EVT-0002-review.md"))
        self.assertEqual([o["start"] for o in self.agenda("--from", "2026-10-01", "--to", "2026-11-30")],
                         ["2026-10-05T10:30:00-04:00", "2026-10-20T09:00:00-04:00",
                          "2026-10-26T10:30:00-04:00", "2026-11-02T10:30:00-05:00"])
        self.assertEqual(self.check_json()["counts"]["error"], 0)

    def test_cancelling_a_series_cancels_its_overrides(self):
        self.s("new", "Class", "--start", "2026-10-05 18:00", "--repeat", "weekly")
        self.s("reschedule", "EVT-0001", "--occurrence", "2026-10-12", "--start", "2026-10-13 18:00")
        self.s("cancel", "EVT-0001")
        self.assertIn("status: cancelled", self.read("main/EVT-0002-class.md"))
        self.assertEqual(self.agenda("--month", "2026-10"), [])
        self.assertEqual(len(self.sj("agenda", "--month", "2026-10", "--all")["occurrences"]), 4)
        self.assertEqual(self.invariants(), [])

    def test_touch_records_a_hand_edit(self):
        self.s("new", "Lunch", "--start", "2026-10-05 12:00")
        self.check()
        later = {"RASA_TODAY": "2026-10-02", "RASA_NOW": "2026-10-02T12:00:00Z"}
        with open(self.path("main", "EVT-0001-lunch.md"), "a") as fh:
            fh.write("\nBring the contract.\n")
        self.assertEqual(self.invariants(env=later), ["F-18"])
        self.s("touch", "EVT-0001", env=later)
        self.assertEqual(self.invariants(env=later), [])
        self.assertIn("updated: 2026-10-02", self.read("main/EVT-0001-lunch.md"))

    def test_dry_run_writes_nothing(self):
        self.s("new", "Real", "--start", "2026-10-05 09:00", "--repeat", "weekly")
        before = (sorted(os.listdir(self.path("main"))), self.read("main/EVT-0001-real.md"),
                  self.history())
        self.s("new", "Ghost", "--start", "2026-10-05 10:00", "--dry-run")
        self.s("confirm", "EVT-0001", "--dry-run", expect=1)     # already confirmed: refused
        self.s("cancel", "EVT-0001", "--dry-run")
        self.s("cancel", "EVT-0001", "--occurrence", "2026-10-12", "--dry-run")
        self.s("reschedule", "EVT-0001", "--start", "2026-10-05 11:00", "--dry-run")
        self.s("reschedule", "EVT-0001", "--occurrence", "2026-10-12", "--start",
               "2026-10-12 11:00", "--dry-run")
        self.s("invite", "EVT-0001", "a@b.example", "--dry-run")
        self.s("move", "EVT-0001", "--to", "work", "--dry-run")
        self.s("touch", "EVT-0001", "--dry-run")
        after = (sorted(os.listdir(self.path("main"))), self.read("main/EVT-0001-real.md"),
                 self.history())
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(self.path("work")))

    def test_ids_are_never_reissued(self):
        self.s("new", "One", "--start", "2026-10-05 09:00")
        os.remove(self.path("main", "EVT-0001-one.md"))
        self.assertIn("EVT-0002", self.s("new", "Two", "--start", "2026-10-05 09:00").stdout)
        d = self.check_json()
        self.assertEqual(d["counts"]["error"], 0)
        self.assertEqual([f["invariant"] for f in d["findings"] if f["severity"] == "WARN"],
                         ["F-17"])


# ---------------------------------------------------------------------------
# the hard-stop
# ---------------------------------------------------------------------------

class HardStopTests(Base):

    def test_every_write_verb_refuses_without_a_timezone_and_reads_still_work(self):
        self.s("new", "Series", "--start", "2026-10-05 09:00", "--repeat", "weekly",
               "--with", "jane@acme.example")
        self.s("new", "Hold", "--start", "2026-10-06 09:00", "--tentative")
        ics = os.path.join(self.tmp, "in.ics")
        with open(ics, "w") as fh:
            fh.write(self.export())
        self.config("", tz=None)
        before = self.history()
        writes = [
            ("new", "X", "--start", "2026-10-07 09:00"),
            ("new", "X", "--start", "2026-10-07", "--all-day"),
            ("confirm", "EVT-0002"),
            ("cancel", "EVT-0002"),
            ("cancel", "EVT-0001", "--occurrence", "2026-10-12"),
            ("reschedule", "EVT-0002", "--start", "2026-10-08 09:00"),
            ("reschedule", "EVT-0001", "--occurrence", "2026-10-12", "--start", "2026-10-13 09:00"),
            ("rsvp", "EVT-0001", "--who", "jane@acme.example", "--status", "accepted"),
            ("invite", "EVT-0001", "bob@acme.example"),
            ("uninvite", "EVT-0001", "jane@acme.example"),
            ("move", "EVT-0001", "--to", "work"),
            ("touch", "EVT-0001"),
            ("import", ics),
        ]
        for argv in writes:
            p = self.s(*argv, expect=1)
            self.assertIn("HARD-STOP", p.stderr, argv)
        self.assertEqual(self.history(), before)
        # reads work, in UTC, and say so
        p = self.s("agenda", "--day", "2026-10-05")
        self.assertIn("times are shown in UTC", p.stderr)
        self.assertIn("13:00-14:00", p.stdout)
        d = self.sj("agenda", "--day", "2026-10-05")
        self.assertEqual((d["timezone"], d["timezone_declared"]), ("UTC", False))
        self.assertEqual(d["occurrences"][0]["start"], "2026-10-05T13:00:00Z")
        for argv in (("list",), ("show", "EVT-0001"), ("free", "--day", "2026-10-05"),
                     ("conflicts",), ("alarms",), ("calendars",), ("export",), ("history",),
                     ("check",)):
            self.s(*argv)
        self.check()


# ---------------------------------------------------------------------------
# refusals
# ---------------------------------------------------------------------------

class RefusalTests(Base):

    def test_actor_is_never_invented(self):
        p = self.s("new", "x", "--start", "2026-10-05 09:00", expect=1, env={"RASA_ACTOR": ""})
        self.assertIn("who is doing this", p.stderr)
        self.config("default_actor: claude\nactors: [chazz, claude]\n")
        self.s("new", "x", "--start", "2026-10-05 09:00", env={"RASA_ACTOR": ""})
        self.s("new", "y", "--start", "2026-10-05 09:00", "--by", "zed", expect=1)

    def test_declared_vocabularies_are_closed(self):
        self.config("calendars:\n  - {id: main}\n  - {id: family}\ntypes: [call]\ntags: [billable]\n")
        self.s("new", "x", "--start", "2026-10-05 09:00", "--in", "work", expect=1)
        self.s("new", "x", "--start", "2026-10-05 09:00", "--type", "visit", expect=1)
        self.s("new", "x", "--start", "2026-10-05 09:00", "--tag", "travel", expect=1)
        self.s("new", "x", "--start", "2026-10-05 09:00", "--in", "family", "--type", "call",
               "--tag", "billable")
        self.s("move", "EVT-0001", "--to", "work", expect=1)
        # an undeclared default calendar makes the config itself invalid (exit 2)
        self.config("calendars:\n  - {id: family}\n")
        p = self.s("new", "x", "--start", "2026-10-05 09:00", expect=2)
        self.assertIn("main", p.stderr)
        self.config("calendars:\n  - {id: family}\ndefault_calendar: family\n")
        self.s("new", "x", "--start", "2026-10-05 09:00")

    def test_free_vocabularies_check_only_the_grammar(self):
        self.s("new", "x", "--start", "2026-10-05 09:00", "--in", "anything-goes", "--type",
               "whatever", "--tag", "free-form")
        for bad in (("--in", "Work"), ("--in", "_archive"), ("--in", "a/b"), ("--type", "Call"),
                    ("--tag", "two words")):
            self.s("new", "x", "--start", "2026-10-05 09:00", *bad, expect=1)

    def test_bad_times_and_rules(self):
        self.s("new", "x", "--start", "2026-10-05 09:00", "--end", "2026-10-05 08:00", expect=1)
        self.s("new", "x", "--start", "2026-10-05 09:00", "--for", "soon", expect=1)
        p = self.s("new", "x", "--start", "2027-03-14 02:30", expect=1)
        self.assertIn("does not exist", p.stderr)
        self.s("new", "x", "--start", "2026-10-05 09:00", "--tz", "Mars/Olympus", expect=1)
        for rule in ("FREQ=DAILY;BYHOUR=9", "FREQ=DAILY;COUNT=2;UNTIL=20261231",
                     "FREQ=WEEKLY;BYDAY=1MO", "FREQ=SECONDLY", "every tuesday"):
            p = self.s("new", "x", "--start", "2026-10-05 09:00", "--repeat", rule, expect=1)
            self.assertIn("--repeat", p.stderr)
        self.s("new", "x", "--start", "2026-10-05", "--all-day", "--repeat",
               "FREQ=DAILY;UNTIL=20261231T000000Z", expect=1)
        self.s("new", "x", "--start", "2026-10-05 09:00", "--alarm", "whenever", expect=1)
        self.s("new", "x", "--start", "2026-10-05 09:00", "--with", "not an address", expect=1)
        self.s("new", "x", "--start", "2026-10-05 09:00", "--account", "acme", expect=1)
        self.s("new", "", "--start", "2026-10-05 09:00", expect=1)

    def test_lifecycle_refusals(self):
        self.s("new", "Single", "--start", "2026-10-05 09:00", "--with", "jane@acme.example")
        self.s("new", "Series", "--start", "2026-10-05 10:00", "--repeat", "FREQ=WEEKLY;COUNT=4")
        self.s("confirm", "EVT-0001", expect=1)                              # already confirmed
        self.s("cancel", "EVT-0001", "--occurrence", "2026-10-05", expect=1)  # not recurring
        self.s("cancel", "EVT-0002", "--occurrence", "2026-10-06", expect=1)  # not an instance
        self.s("cancel", "EVT-0002", "--occurrence", "2026-10-05 11:00", expect=1)
        self.s("cancel", "EVT-0002", "--occurrence", "2026-10-12")
        p = self.s("cancel", "EVT-0002", "--occurrence", "2026-10-12", expect=1)
        self.assertIn("already cancelled", p.stderr)
        self.s("reschedule", "EVT-0002", "--occurrence", "2026-10-19", "--start", "2026-10-19 12:00")
        p = self.s("reschedule", "EVT-0002", "--occurrence", "2026-10-19", "--start",
                   "2026-10-19 13:00", expect=1)
        self.assertIn("already EVT-0003", p.stderr)
        p = self.s("cancel", "EVT-0002", "--occurrence", "2026-10-19", expect=1)
        self.assertIn("cancel EVT-0003", p.stderr)
        self.s("move", "EVT-0003", "--to", "work", expect=1)                  # an override
        self.s("move", "EVT-0001", "--to", "main", expect=1)                  # already there
        self.s("reschedule", "EVT-0003", "--occurrence", "2026-10-19", "--start", "2026-10-19 13:00",
               expect=1)
        self.s("rsvp", "EVT-0001", "--who", "bob@acme.example", "--status", "accepted", expect=1)
        self.s("rsvp", "EVT-0001", "--who", "jane@acme.example", "--status", "needs-action",
               expect=1)
        self.s("invite", "EVT-0001", "jane@acme.example", expect=1)
        self.s("uninvite", "EVT-0001", "bob@acme.example", expect=1)
        # a weekly series follows its start's weekday, so moving it a day carries its exceptions
        self.s("reschedule", "EVT-0002", "--start", "2026-10-06 10:00", "--dry-run")
        # a Monday-only rule does not: the shifted exception would land on no instance
        self.s("new", "Mondays", "--start", "2026-10-05 08:00", "--repeat", "FREQ=WEEKLY;BYDAY=MO")
        self.s("cancel", "EVT-0004", "--occurrence", "2026-10-12")
        p = self.s("reschedule", "EVT-0004", "--start", "2026-10-06 08:00", expect=1)
        self.assertIn("2026-10-13T08:00:00-04:00", p.stderr)
        self.s("reschedule", "EVT-0002", "--start", "2026-10-05", "--all-day", expect=1)
        self.s("reschedule", "EVT-0002", "--start", "2026-10-05 10:00", "--tz", "Europe/Paris",
               expect=1)
        self.s("cancel", "EVT-0001")
        self.s("cancel", "EVT-0001", expect=1)
        self.s("confirm", "EVT-0001", expect=1)
        self.s("reschedule", "EVT-0001", "--start", "2026-10-06 09:00", expect=1)
        self.assertEqual(self.invariants(), [])


    def test_references_resolve_when_crm_is_mounted(self):
        self.s("new", "x", "--start", "2026-10-05 09:00", "--with", "CARD-0042",
               "--account", "acct-acme")                      # crm not mounted: allowed
        os.makedirs(os.path.join(self.proj, "crm", "contacts"))
        self.s("new", "y", "--start", "2026-10-05 09:00", "--with", "CARD-0042", expect=1)
        self.s("new", "y", "--start", "2026-10-05 09:00", "--account", "acct-acme", expect=1)
        self.assertIn("F-10", self.invariants())

    def test_unknown_id_and_wrong_kind(self):
        self.s("show", "EVT-0404", expect=1)
        self.s("show", "NOTE-0001", expect=1)
        self.s("confirm", "CARD-0001", expect=1)


# ---------------------------------------------------------------------------
# every invariant, caught under its id
# ---------------------------------------------------------------------------

class InvariantTests(Base):

    def seed(self):
        self.s("new", "Series", "--start", "2026-10-05 09:00", "--repeat", "FREQ=WEEKLY;COUNT=6")
        self.s("new", "Single", "--start", "2026-10-06 09:00", "--tentative")
        self.check()

    def hand(self, rel, n, fields, title="Hand"):
        self.write(rel, HEAD % n + fields + "---\n\n# %s\n" % title)

    def expect(self, rel, n, fields, inv, severity=("ERROR", "WARN")):
        self.hand(rel, n, fields)
        found = self.invariants(severity=severity)
        self.assertIn(inv, found, "%s should raise %s, got %s" % (fields, inv, found))
        os.remove(self.path(*rel.split("/")))

    T = "start: 2026-10-07T09:00:00-04:00\nend: 2026-10-07T10:00:00-04:00\ntz: America/New_York\n"

    def test_s01_calendar_placement(self):
        self.seed()
        self.expect("EVT-0020-top.md", 20, self.T, "S-01")
        self.expect("work/deeper/EVT-0021-x.md", 21, self.T, "S-01")
        self.expect("_archive/main/EVT-0022-x.md", 22, self.T, "S-01")
        self.expect("my_cal/EVT-0023-x.md", 23, self.T, "S-01")

    def test_s02_declared_calendars(self):
        self.seed()
        self.config("calendars:\n  - {id: main}\n")
        self.expect("family/EVT-0020-x.md", 20, self.T, "S-02")

    def test_s03_time_shape(self):
        self.seed()
        self.expect("main/EVT-0020-x.md", 20, "start: 2026-10-07T09:00:00-04:00\n"
                    "end: 2026-10-07T08:00:00-04:00\ntz: America/New_York\n", "S-03")
        self.expect("main/EVT-0021-x.md", 21, "start: 2026-10-07\nend: 2026-10-07\n", "S-03")
        self.expect("main/EVT-0022-x.md", 22, "start: 2026-10-07\n"
                    "end: 2026-10-07T10:00:00-04:00\ntz: America/New_York\n", "S-03")

    def test_s04_offset_must_be_the_zones(self):
        self.seed()
        # New York is on daylight time on 2026-10-07: -05:00 is wrong
        self.expect("main/EVT-0020-x.md", 20, "start: 2026-10-07T09:00:00-05:00\n"
                    "end: 2026-10-07T10:00:00-05:00\ntz: America/New_York\n", "S-04")
        self.expect("main/EVT-0021-x.md", 21, self.T + "rrule: FREQ=DAILY;COUNT=3\n"
                    "exdate: [2026-10-08T09:00:00-05:00]\n", "S-04")

    def test_s05_rule_subset(self):
        self.seed()
        self.hand("main/EVT-0020-x.md", 20, self.T + "rrule: FREQ=DAILY;BYHOUR=9\n")
        d = self.check_json()
        f = [x for x in d["findings"] if x["invariant"] == "S-05"]
        self.assertEqual(len(f), 1)
        self.assertIn("BYHOUR is not supported", f[0]["message"])

    def test_s06_recurrence_values(self):
        self.seed()
        self.expect("main/EVT-0020-x.md", 20, self.T + "rrule: FREQ=DAILY;UNTIL=20261231\n", "S-06")
        self.expect("main/EVT-0021-x.md", 21, self.T + "exdate: [2026-10-08T09:00:00-04:00]\n",
                    "S-06")
        self.expect("main/EVT-0022-x.md", 22, self.T + "rrule: FREQ=DAILY;COUNT=3\n"
                    "exdate: [2026-10-08]\n", "S-06")
        self.expect("main/EVT-0023-x.md", 23, self.T + "rrule: FREQ=WEEKLY;BYDAY=MO;COUNT=3\n",
                    "S-06", severity=("WARN",))      # Wednesday start, Monday rule
        self.expect("main/EVT-0024-x.md", 24, self.T + "rrule: FREQ=DAILY;COUNT=3\n"
                    "exdate: [2026-10-20T09:00:00-04:00]\n", "S-06", severity=("WARN",))

    def test_s07_override_law(self):
        self.seed()
        o = ("start: 2026-10-12T11:00:00-04:00\nend: 2026-10-12T12:00:00-04:00\n"
             "tz: America/New_York\nrecurrence_of: %s\nrecurrence_id: %s\n")
        self.expect("main/EVT-0020-x.md", 20, o % ("EVT-0002", "2026-10-06T09:00:00-04:00"), "S-07")
        self.expect("main/EVT-0021-x.md", 21, o % ("EVT-0001", "2026-10-13T09:00:00-04:00"), "S-07")
        self.expect("work/EVT-0022-x.md", 22, o % ("EVT-0001", "2026-10-12T09:00:00-04:00"), "S-07")
        self.expect("main/EVT-0023-x.md", 23, o % ("EVT-0001", "2026-10-12T09:00:00-04:00")
                    + "rrule: FREQ=DAILY;COUNT=2\n", "S-07")
        self.expect("main/EVT-0024-x.md", 24, o % ("EVT-0001", "2026-10-12") , "S-07")
        self.expect("main/EVT-0025-x.md", 25, o % ("EVT-0001", "2026-10-12T08:00:00-05:00"), "S-07")
        # two overrides of one instance
        self.hand("main/EVT-0026-x.md", 26, o % ("EVT-0001", "2026-10-12T09:00:00-04:00"))
        self.expect("main/EVT-0027-x.md", 27, o % ("EVT-0001", "2026-10-12T09:00:00-04:00"), "S-07")
        # an override of an override
        self.expect("main/EVT-0028-x.md", 28, o % ("EVT-0026", "2026-10-12T11:00:00-04:00"), "S-07")
        os.remove(self.path("main", "EVT-0026-x.md"))
        # an excluded instance cannot be overridden
        self.s("cancel", "EVT-0001", "--occurrence", "2026-10-19")
        self.expect("main/EVT-0029-x.md", 29, o % ("EVT-0001", "2026-10-19T09:00:00-04:00"), "S-07")
        # a live override under a cancelled series is a warning
        self.s("reschedule", "EVT-0001", "--occurrence", "2026-10-26", "--start", "2026-10-27 09:00")
        self.s("cancel", "EVT-0001")
        ov = self.file_of("EVT-0003")
        self.write(ov, self.read(ov).replace("status: cancelled", "status: confirmed"))
        d = self.check_json()
        warns = [f for f in d["findings"] if f["invariant"] == "S-07" and f["severity"] == "WARN"]
        self.assertEqual(len(warns), 1)

    def test_s08_status_matches_the_history_and_fix(self):
        self.seed()
        self.s("confirm", "EVT-0002")
        f = "main/EVT-0002-single.md"
        self.write(f, self.read(f).replace("status: confirmed", "status: cancelled"))
        self.assertIn("S-08", self.invariants())
        p = self.s("touch", "EVT-0002", expect=1)
        self.assertIn("history says confirmed", p.stderr)
        self.check("--fix")
        self.assertEqual(self.invariants(), [])
        self.assertIn("EVT-0002\treconcile\tstatus=confirmed\tstatus=cancelled\tunknown\treconciled",
                      "\n".join(self.history()))

    def test_s09_attendee_once(self):
        self.seed()
        self.expect("main/EVT-0020-x.md", 20, self.T + "attendees:\n"
                    "  - {who: mailto:a@b.example, role: required, rsvp: accepted}\n"
                    "  - {who: mailto:a@b.example, role: optional, rsvp: declined}\n", "S-09")

    def test_s10_one_uid_per_series(self):
        self.seed()
        self.hand("main/EVT-0020-x.md", 20, self.T + "uid: abc@example.org\n")
        self.expect("main/EVT-0021-x.md", 21, self.T + "uid: abc@example.org\n", "S-10")
        self.expect("main/EVT-0022-x.md", 22, self.T + "uid: EVT-0001@rasa.local\n", "S-10")

    def test_schema_law(self):
        self.seed()
        self.expect("main/EVT-0020-x.md", 20, "start: 2026-10-07T09:00:00-04:00\n"
                    "end: 2026-10-07T10:00:00-04:00\n", "F-26")                 # timed, no tz
        self.expect("main/EVT-0021-x.md", 21, self.T + "recurrence_of: EVT-0001\n", "F-26")
        self.expect("main/EVT-0022-x.md", 22, self.T + "attendees:\n"
                    "  - {who: CARD-0001, name: Jane, role: required, rsvp: accepted}\n", "F-26")
        self.expect("main/EVT-0023-x.md", 23, self.T + "status2: x\n", "F-06")
        self.expect("main/EVT-0024-x.md", 24, "start: 2026-10-07T09:00:00\n"
                    "end: 2026-10-07T10:00:00\ntz: America/New_York\n", "F-24")
        self.expect("main/EVT-0025-x.md", 25, self.T.replace("America/New_York", "Mars/Base"),
                    "F-25")
        self.expect("main/EVT-0026-x.md", 26, self.T + "alarms:\n  - {trigger: soon, action: display}\n",
                    "F-26")
        self.expect("main/EVT-0027-x.md", 27, self.T + "recurrence_of: EVT-0999\n"
                    "recurrence_id: 2026-10-07T09:00:00-04:00\n", "F-10")

    def test_declared_types_and_tags(self):
        self.seed()
        self.config("types: [call]\ntags: [billable]\n")
        self.expect("main/EVT-0020-x.md", 20, self.T + "type: visit\n", "F-21")
        self.expect("main/EVT-0021-x.md", 21, self.T + "tags: [travel]\n", "F-21")

    def test_hand_move_and_unfiled_record_and_fix(self):
        self.seed()
        os.makedirs(self.path("work"))
        os.rename(self.path("main", "EVT-0002-single.md"), self.path("work", "EVT-0002-single.md"))
        self.hand("main/EVT-0010-stray.md", 10, self.T)
        self.assertEqual(self.invariants(), ["F-15", "F-16"])
        self.check("--fix")
        self.assertEqual(self.invariants(), [])
        self.assertIn("EVT-0011", self.s("new", "Next", "--start", "2026-10-09 09:00").stdout)

    def test_bad_config_is_reported(self):
        self.config("bogus: 1\n")
        self.assertIn("F-20", self.invariants())
        self.config("working_hours: {mon: \"17:00-09:00\"}\n")
        self.assertIn("F-20", self.invariants())
        self.config("calendars:\n  - {id: main}\n  - {id: main}\n")
        self.assertIn("F-20", self.invariants())
        self.config("", tz="Mars/Olympus")
        self.assertIn("F-20", self.invariants())


# ---------------------------------------------------------------------------
# reading: free, conflicts, alarms on a known fixture
# ---------------------------------------------------------------------------

class ReadingTests(Base):

    def setUp(self):
        super().setUp()
        self.config("working_hours: {mon: \"09:00-17:00\", tue: \"09:00-17:00\", "
                    "wed: \"09:00-12:00\"}\n")
        self.s("new", "A", "--start", "2026-10-05 09:00", "--for", "1h",
               "--alarm", "15m", "--alarm=-P1D")
        self.s("new", "B", "--start", "2026-10-05 09:30", "--for", "1h", "--tentative")
        self.s("new", "C", "--start", "2026-10-05 13:00", "--for", "30m", "--free")
        self.s("new", "D", "--start", "2026-10-05 15:00", "--for", "1h")
        self.s("new", "Gone", "--start", "2026-10-05 16:00", "--for", "30m")
        self.s("cancel", "EVT-0005")
        self.s("new", "Holiday", "--start", "2026-10-06", "--all-day")
        self.s("new", "Weekly", "--start", "2026-10-07 10:00", "--for", "30m",
               "--repeat", "FREQ=WEEKLY;COUNT=2", "--alarm=-PT10M")

    def test_free_inside_working_hours(self):
        d = self.sj("free", "--from", "2026-10-05", "--to", "2026-10-08", "--min", "30m")
        self.assertEqual([(g["start"], g["end"]) for g in d["gaps"]], [
            ("2026-10-05T10:30:00-04:00", "2026-10-05T15:00:00-04:00"),
            ("2026-10-05T16:00:00-04:00", "2026-10-05T17:00:00-04:00"),
            ("2026-10-07T09:00:00-04:00", "2026-10-07T10:00:00-04:00"),
            ("2026-10-07T10:30:00-04:00", "2026-10-07T12:00:00-04:00")])
        d = self.sj("free", "--day", "2026-10-05", "--min", "2h")
        self.assertEqual([g["minutes"] for g in d["gaps"]], [270])

    def test_free_without_working_hours_searches_whole_days(self):
        self.config("")
        d = self.sj("free", "--day", "2026-10-07")
        self.assertEqual([(g["start"], g["end"]) for g in d["gaps"]], [
            ("2026-10-07T00:00:00-04:00", "2026-10-07T10:00:00-04:00"),
            ("2026-10-07T10:30:00-04:00", "2026-10-08T00:00:00-04:00")])

    def test_conflicts_are_detected_not_solved(self):
        d = self.sj("conflicts", "--from", "2026-10-01", "--to", "2026-10-31")
        self.assertEqual([(c["a"]["id"], c["b"]["id"], c["overlap_minutes"]) for c in d["conflicts"]],
                         [("EVT-0001", "EVT-0002", 30)])
        self.s("new", "Clash", "--start", "2026-10-06 11:00")    # the all-day Holiday is busy
        d = self.sj("conflicts", "--from", "2026-10-06", "--to", "2026-10-06")
        self.assertEqual([(c["a"]["id"], c["b"]["id"]) for c in d["conflicts"]],
                         [("EVT-0006", "EVT-0008")])

    def test_alarms_due_in_a_window(self):
        self.s("new", "Far", "--start", "2026-10-20 09:00", "--alarm", "2026-10-05 07:00")
        self.assertIn("{trigger: 2026-10-05T11:00:00Z, action: display}",
                      self.read("main/EVT-0008-far.md"))
        d = self.sj("alarms", "--from", "2026-10-04 00:00", "--to", "2026-10-08 00:00")
        self.assertEqual([(a["at"], a["occurrence"]["id"]) for a in d["alarms"]], [
            ("2026-10-04T09:00:00-04:00", "EVT-0001"),
            ("2026-10-05T07:00:00-04:00", "EVT-0008"),
            ("2026-10-05T08:45:00-04:00", "EVT-0001"),
            ("2026-10-07T09:50:00-04:00", "EVT-0007")])
        d = self.sj("alarms", "--from", "2026-10-14", "--to", "2026-10-14")
        self.assertEqual([a["at"] for a in d["alarms"]], ["2026-10-14T09:50:00-04:00"])

    def test_agenda_windows(self):
        self.assertEqual([o["id"] for o in self.agenda("--day", "2026-10-05")],
                         ["EVT-0001", "EVT-0002", "EVT-0003", "EVT-0004"])
        self.assertEqual([o["id"] for o in self.agenda("--week", "2026-10-07")],
                         ["EVT-0001", "EVT-0002", "EVT-0003", "EVT-0004", "EVT-0006", "EVT-0007"])
        self.assertEqual(len(self.agenda("--month", "2026-10")), 7)
        hol = [o for o in self.agenda("--day", "2026-10-06")][0]
        self.assertEqual((hol["all_day"], hol["start"], hol["end"]), (True, "2026-10-06", "2026-10-07"))


# ---------------------------------------------------------------------------
# .ics round trips
# ---------------------------------------------------------------------------

def _normal(fm):
    return {k: v for k, v in fm.items() if k not in ("id", "created", "created_by", "updated",
                                                     "uid", "recurrence_of")}


class IcsTests(Base):

    def make_calendar(self):
        self.s("new", "Standup", "--start", "2026-10-19 09:00", "--for", "15m",
               "--repeat", "FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=2026-12-31", "--with", "CARD-0042",
               "--with", "mailto:ops@acme.example", "--organizer", "CARD-0001",
               "--alarm=-PT10M", "--type", "call", "--account", "acct-acme",
               "--body", "Daily sync; bring blockers, notes; and questions.")
        self.s("cancel", "EVT-0001", "--occurrence", "2026-10-21")
        self.s("reschedule", "EVT-0001", "--occurrence", "2026-11-02", "--start", "2026-11-02 11:00")
        self.s("rsvp", "EVT-0001", "--who", "CARD-0042", "--status", "accepted")
        self.s("new", "Conference", "--start", "2026-11-10", "--end", "2026-11-12", "--free",
               "--class", "private", "--tag", "travel", "--url", "https://conf.example/2026")
        self.s("new", "Called off", "--start", "2026-10-30 16:00", "--tentative")
        self.s("cancel", "EVT-0004")

    def test_export_import_round_trip_preserves_everything(self):
        self.make_calendar()
        text = self.export()
        self.assertIn("\r\n", text)
        for needle in ("RRULE:FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20270101T045959Z",
                       "EXDATE;TZID=America/New_York:20261021T090000",
                       "RECURRENCE-ID;TZID=America/New_York:20261102T090000",
                       "DTSTART;VALUE=DATE:20261110", "DTEND;VALUE=DATE:20261113",
                       "ATTENDEE;X-RASA-REF=CARD-0042;ROLE=REQ-PARTICIPANT;PARTSTAT=ACCEPTED:"
                       "urn:x-rasa:CARD-0042", "BEGIN:VTIMEZONE", "TZID:America/New_York",
                       "BEGIN:VALARM", "TRIGGER:-PT10M", "TRANSP:TRANSPARENT", "CLASS:PRIVATE",
                       "STATUS:CANCELLED", "UID:EVT-0001@rasa.local", "X-RASA-ACCOUNT:acct-acme",
                       "DESCRIPTION:Daily sync\\; bring blockers\\, notes\\; and questions."):
            self.assertIn(needle, text.replace("\r\n ", ""))
        for physical in text.split("\r\n"):
            self.assertLessEqual(len(physical.encode("utf-8")), 75)
        before = {e["frontmatter"]["id"]: e for e in self.sj("list")}
        agenda_before = [(o["title"], o["start"], o["end"], o["status"])
                         for o in self.sj("agenda", "--from", "2026-10-01", "--to", "2027-01-31",
                                          "--all")["occurrences"]]
        # into a second, fresh project
        other = os.path.join(self.tmp, "other")
        os.makedirs(os.path.join(other, ".claude"))
        os.makedirs(os.path.join(other, "schedule"))
        with open(os.path.join(other, "schedule", "schedule.config.yml"), "w") as fh:
            fh.write("schema: rasa.module.schedule/1\ntimezone: Europe/London\n")
        ics = os.path.join(self.tmp, "out.ics")
        with open(ics, "w", newline="") as fh:
            fh.write(text)
        env = {"RASA_PROJECT_ROOT": other}
        out = self.s("import", ics, "--into", "home", env=env).stdout
        self.assertIn("4 imported, 0 updated, 0 unchanged, 0 skipped", out)
        after = {e["frontmatter"]["id"]: e for e in self.sj("list", env=env)}
        self.assertEqual([_normal(e["frontmatter"]) for e in before.values()],
                         [_normal(e["frontmatter"]) for e in after.values()])
        agenda_after = [(o["title"], o["start"], o["end"], o["status"])
                        for o in self.sj("agenda", "--from", "2026-10-01", "--to", "2027-01-31",
                                         "--all", "--tz", "America/New_York",
                                         env=env)["occurrences"]]
        self.assertEqual(agenda_before, agenda_after)
        self.assertEqual(self.check_json(env=env)["counts"]["error"], 0)
        # a second import changes nothing; the export of the copy carries the same UIDs
        out = self.s("import", ics, "--into", "home", env=env).stdout
        self.assertIn("0 imported, 0 updated, 4 unchanged", out)
        again = self.export(env=env)
        self.assertEqual(sorted(l for l in again.split("\r\n") if l.startswith("UID:")),
                         sorted(l for l in text.split("\r\n") if l.startswith("UID:")))

    def test_reimport_into_the_same_calendar_and_update(self):
        self.make_calendar()
        text = self.export()
        ics = os.path.join(self.tmp, "out.ics")
        with open(ics, "w", newline="") as fh:
            fh.write(text.replace("SUMMARY:Called off", "SUMMARY:Called off")
                     .replace("STATUS:CANCELLED", "STATUS:CONFIRMED"))
        self.assertIn("0 imported, 0 updated, 4 unchanged", self.s("import", ics).stdout)
        out = self.s("import", ics, "--update").stdout
        self.assertIn("1 updated", out)
        hist = self.sj("history", "EVT-0004")
        self.assertEqual((hist[-1]["verb"], hist[-1]["from"], hist[-1]["to"]),
                         ("update", "status=cancelled", "status=confirmed"))
        self.assertEqual(self.invariants(), [])

    def test_crm_cards_export_their_name_and_address(self):
        os.makedirs(os.path.join(self.proj, "crm", "contacts"))
        with open(os.path.join(self.proj, "crm", "contacts", "CARD-0042-jane-doe.md"), "w") as fh:
            fh.write("---\nid: CARD-0042\ncreated: 2026-09-28\ncreated_by: chazz\n"
                     "updated: 2026-09-28\nemail:\n  - {label: home, value: jane@home.example}\n"
                     "  - {label: work, value: jane@acme.example, pref: true}\n---\n\n"
                     "# Jane Doe, Acme\n")
        self.s("new", "Call", "--start", "2026-10-05 09:00", "--with", "CARD-0042")
        text = self.export().replace("\r\n ", "")
        self.assertIn('ATTENDEE;CN="Jane Doe, Acme";X-RASA-REF=CARD-0042;ROLE=REQ-PARTICIPANT;'
                      'PARTSTAT=NEEDS-ACTION:mailto:jane@acme.example', text)

    def test_foreign_file_import(self):
        self.config("types: [call]\n")
        foreign = "\r\n".join([
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Other//EN",
            "BEGIN:VTIMEZONE", "TZID:Eastern Standard Time", "END:VTIMEZONE",
            "BEGIN:VEVENT", "UID:abc-1@other", "DTSTAMP:20260901T000000Z",
            "DTSTART;TZID=Eastern Standard Time:20261006T140000", "DURATION:PT45M",
            "SUMMARY:Planning\\, round two", "DESCRIPTION:Line one\\nLine two\\; with a ",
            " folded tail", "LOCATION:Room 4", "X-RASA-TYPE:visit", "CATEGORIES:Work Stuff,Q4",
            "ATTENDEE;CN=Pat Lee;ROLE=OPT-PARTICIPANT;PARTSTAT=TENTATIVE:MAILTO:pat@x.example",
            "BEGIN:VALARM", "ACTION:EMAIL", "TRIGGER;RELATED=END:-PT5M", "END:VALARM",
            "END:VEVENT",
            "BEGIN:VEVENT", "UID:abc-2@other", "DTSTART:20261007T090000",
            "DTEND:20261007T093000", "SUMMARY:Floating", "END:VEVENT",
            "BEGIN:VEVENT", "UID:abc-3@other", "DTSTART;VALUE=DATE:20261008",
            "SUMMARY:Day off", "TRANSP:TRANSPARENT", "END:VEVENT",
            "BEGIN:VEVENT", "UID:abc-4@other", "DTSTART:20261009T090000Z",
            "RRULE:FREQ=DAILY;BYHOUR=9,17", "SUMMARY:Twice daily", "DTEND:20261009T100000Z",
            "END:VEVENT",
            "BEGIN:VEVENT", "UID:abc-5@other", "DTSTART:20261009T090000Z", "SUMMARY:Instant",
            "END:VEVENT",
            "BEGIN:VEVENT", "UID:abc-6@other", "DTSTART;TZID=Nowhere/Land:20261009T090000",
            "DTEND;TZID=Nowhere/Land:20261009T100000", "SUMMARY:Lost", "END:VEVENT",
            "BEGIN:VEVENT", "UID:abc-7@other", "RECURRENCE-ID:20261010T090000Z",
            "DTSTART:20261010T100000Z", "DTEND:20261010T110000Z", "SUMMARY:Orphan", "END:VEVENT",
            "END:VCALENDAR", ""])
        ics = os.path.join(self.tmp, "foreign.ics")
        with open(ics, "w", newline="") as fh:
            fh.write(foreign)
        d = self.sj("import", ics)
        self.assertEqual(len(d["imported"]), 3)
        self.assertEqual(len(d["skipped"]), 4)
        skipped = " ".join(d["skipped"])
        for why in ("BYHOUR", "ends when it starts", "Nowhere/Land", "series is not in the file"):
            self.assertIn(why, skipped)
        notes = " ".join(d["notes"])
        self.assertIn("type visit is not declared", notes)
        self.assertIn("alarm ACTION:EMAIL kept as display", notes)
        ev = self.read(self.file_of("EVT-0001"))
        for line in ("start: 2026-10-06T14:00:00-04:00", "end: 2026-10-06T14:45:00-04:00",
                     "tz: America/New_York", "location: Room 4", "tags: [work-stuff, q4]",
                     "uid: abc-1@other", "# Planning, round two", "Line two; with a folded tail",
                     "  - {who: mailto:pat@x.example, name: Pat Lee, role: optional, "
                     "rsvp: tentative}", "  - {trigger: PT40M, action: display}"):
            self.assertIn(line, ev)
        self.assertIn("start: 2026-10-07T09:00:00-04:00", self.read(self.file_of("EVT-0002")))
        day = self.read(self.file_of("EVT-0003"))
        self.assertIn("start: 2026-10-08\nend: 2026-10-09\n", day)
        self.assertIn("transparency: free", day)
        self.assertEqual(self.invariants(), [])
        p = self.s("import", os.path.join(self.tmp, "missing.ics"), expect=1)
        self.assertIn("cannot read", p.stderr)
        with open(ics, "w") as fh:
            fh.write("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nEND:VCALENDAR\r\n")
        self.s("import", ics, expect=1)


# ---------------------------------------------------------------------------
# install smoke
# ---------------------------------------------------------------------------

class InstallSmokeTests(unittest.TestCase):
    """bin/init into a scratch project, then drive the INSTALLED tools with no env help."""

    def test_install_and_use(self):
        tmp = tempfile.mkdtemp()
        try:
            proj = os.path.join(tmp, "clinic")
            os.makedirs(proj)
            env = {k: v for k, v in os.environ.items() if not k.startswith("RASA_")}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            p = subprocess.run([os.path.join(ELEMENT, "bin", "init"), proj], capture_output=True,
                               text=True, env=env)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            for rel in (".claude/schedule-rules.md", ".claude/schedule-gate.md",
                        ".claude/schemas/schedule/event.schema.json",
                        ".claude/schemas/schedule/config.schema.json",
                        ".claude/skills/event/SKILL.md", ".claude/skills/agenda/SKILL.md",
                        ".claude/bin/schedule", ".claude/bin/check-schedule",
                        ".claude/bin/rasa_schedule/records.py", ".claude/bin/rasa_schedule/rrule.py",
                        ".claude/bin/rasa_schedule/ics.py", ".claude/bin/rasa_schedule/FAMILY",
                        "schedule/schedule.config.yml", "schedule/history.tsv",
                        "schedule/main/.keep", ".claude/rasa.lock.json"):
                self.assertTrue(os.path.exists(os.path.join(proj, rel)), rel)
            for gone in (".claude/skills/sync", ".claude/skills/promote", ".claude/skills/whoami",
                         ".claude/rasa-identity.md", ".claude/rasa-deployment.md", "kit",
                         "schedule/SCHEDULE.md"):
                self.assertFalse(os.path.exists(os.path.join(proj, gone)), gone)
            with open(os.path.join(proj, ".claude", "rasa.lock.json")) as fh:
                json.load(fh)
            tool = os.path.join(proj, ".claude", "bin", "schedule")
            chk = os.path.join(proj, ".claude", "bin", "check-schedule")
            # the seeded config has no timezone: the hard-stop, from somewhere else entirely
            r = subprocess.run([tool, "new", "Intake", "--start", "2026-10-05 09:00", "--by",
                                "nurse1"], capture_output=True, text=True, cwd=tmp, env=env)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("HARD-STOP", r.stderr)
            cfg = os.path.join(proj, "schedule", "schedule.config.yml")
            with open(cfg, "a") as fh:
                fh.write("timezone: America/Chicago\ndefault_actor: nurse1\n")
            r = subprocess.run([tool, "new", "Intake review", "--start", "2026-10-05 09:00",
                                "--repeat", "weekly"], capture_output=True, text=True, cwd=tmp,
                               env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("schedule/main/EVT-0001-intake-review.md", r.stdout)
            r = subprocess.run([tool, "agenda", "--day", "2026-10-12"], capture_output=True,
                               text=True, cwd=tmp, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("09:00-10:00      EVT-0001  Intake review", r.stdout)
            r = subprocess.run([chk], capture_output=True, text=True, cwd=tmp, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse(any("__pycache__" in d for d, _, _ in
                                 os.walk(os.path.join(proj, ".claude"))))
            # re-init is non-destructive for everything the project owns
            p = subprocess.run([os.path.join(ELEMENT, "bin", "init"), proj], capture_output=True,
                               text=True, env=env)
            self.assertEqual(p.returncode, 0)
            with open(cfg) as fh:
                self.assertIn("timezone: America/Chicago", fh.read())
            with open(os.path.join(proj, "schedule", "history.tsv")) as fh:
                self.assertEqual(len(fh.read().strip().split("\n")), 2)
            self.assertTrue(os.path.exists(os.path.join(proj, "schedule", "main",
                                                         "EVT-0001-intake-review.md")))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
