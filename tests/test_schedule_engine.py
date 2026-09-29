# -*- coding: utf-8 -*-
"""Unit checks for the two schedule engines: rrule.py (recurrence) and ics.py (files).

The expected sets for the RFC cases are RFC 5545 §3.8.5.3's own worked
examples. Run:  python3 -B -m unittest discover -s tests
"""

import datetime as dt
import os
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "content", "bin"))

from rasa_schedule import ics as I      # noqa: E402
from rasa_schedule import model as M    # noqa: E402
from rasa_schedule import records as R  # noqa: E402
from rasa_schedule import rrule as RR   # noqa: E402

NY = R.get_zone("America/New_York")
UTC = dt.timezone.utc


def timed(y, mo, d, h, mi=0, zone=NY, minutes=60):
    s = RR.localize(dt.datetime(y, mo, d, h, mi), zone)
    return s, (s.astimezone(UTC) + dt.timedelta(minutes=minutes)).astimezone(zone)


def days(series, stop=None):
    return [(x.date() if isinstance(x, dt.datetime) else x).isoformat()
            for x in series.starts(stop)]


class RuleGrammarTests(unittest.TestCase):

    def test_the_supported_subset_parses(self):
        for text in ("FREQ=DAILY", "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;WKST=SU",
                     "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6", "FREQ=MONTHLY;BYMONTHDAY=-1",
                     "FREQ=YEARLY;BYMONTH=11;BYDAY=4TH", "FREQ=DAILY;UNTIL=20261231",
                     "FREQ=WEEKLY;UNTIL=20261231T235959Z",
                     "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1"):
            self.assertIsNone(RR.problem(text), text)

    def test_everything_else_is_refused_with_a_reason(self):
        cases = {
            "FREQ=HOURLY": "an event is not a clock",
            "FREQ=DAILY;BYHOUR=9": "BYHOUR is not supported",
            "FREQ=YEARLY;BYWEEKNO=20": "BYWEEKNO is not supported",
            "FREQ=DAILY;COUNT=3;UNTIL=20261231": "COUNT and UNTIL together",
            "FREQ=WEEKLY;BYDAY=-1FR": "needs FREQ=MONTHLY",
            "FREQ=WEEKLY;BYMONTHDAY=1": "not defined",
            "FREQ=MONTHLY;BYSETPOS=1": "needs another BYxxx",
            "FREQ=MONTHLY;BYDAY=6MO": "out of range",
            "FREQ=MONTHLY;BYMONTHDAY=0": "out of range",
            "FREQ=DAILY;UNTIL=2026-12-31": "UNTIL=2026-12-31",
            "FREQ=DAILY;UNTIL=20261231T120000": "UNTIL=",
            "freq=daily": "upper-case",
            "RRULE:FREQ=DAILY": "prefix",
            "INTERVAL=2": "FREQ is required",
            "FREQ=DAILY;FREQ=WEEKLY": "twice",
            "FREQ=DAILY;FOO=1": "not an RFC 5545 rule part",
        }
        for text, why in cases.items():
            self.assertIn(why, RR.problem(text) or "", text)

    def test_normalize_what_people_type(self):
        self.assertEqual(RR.normalize("weekly", False, NY), "FREQ=WEEKLY")
        self.assertEqual(RR.normalize("RRULE:freq=monthly;byday=-1fr", False, NY),
                         "FREQ=MONTHLY;BYDAY=-1FR")
        # a date UNTIL on a timed series = the end of that day in its zone, in UTC
        self.assertEqual(RR.normalize("FREQ=DAILY;UNTIL=2026-12-31", False, NY),
                         "FREQ=DAILY;UNTIL=20270101T045959Z")
        self.assertEqual(RR.normalize("FREQ=DAILY;UNTIL=2026-12-31", True), "FREQ=DAILY;UNTIL=20261231")


class ExpansionTests(unittest.TestCase):

    def test_weekly_stays_at_nine_across_the_2026_11_01_change(self):
        s, e = timed(2026, 10, 19, 9)
        got = list(RR.Series(s, e, NY, "FREQ=WEEKLY;COUNT=4").instances())
        self.assertEqual([a.isoformat() for a, _ in got], [
            "2026-10-19T09:00:00-04:00", "2026-10-26T09:00:00-04:00",
            "2026-11-02T09:00:00-05:00", "2026-11-09T09:00:00-05:00"])
        self.assertEqual([b.strftime("%H:%M") for _, b in got], ["10:00"] * 4)
        self.assertEqual([a.astimezone(UTC).hour for a, _ in got], [13, 13, 14, 14])

    def test_spring_forward_gap_takes_the_offset_before_the_gap(self):
        s, e = timed(2027, 3, 7, 2, 30)
        got = [x.isoformat() for x in RR.Series(s, e, NY, "FREQ=WEEKLY;COUNT=3").starts()]
        self.assertEqual(got, ["2027-03-07T02:30:00-05:00", "2027-03-14T03:30:00-04:00",
                               "2027-03-21T02:30:00-04:00"])

    def test_fall_back_repeated_hour_is_the_first_one(self):
        self.assertEqual(RR.localize(dt.datetime(2026, 11, 1, 1, 30), NY).isoformat(),
                         "2026-11-01T01:30:00-04:00")

    def test_monthly_last_friday(self):
        s, e = timed(2026, 10, 30, 15)
        self.assertEqual(days(RR.Series(s, e, NY, "FREQ=MONTHLY;BYDAY=-1FR;COUNT=6")),
                         ["2026-10-30", "2026-11-27", "2026-12-25", "2027-01-29", "2027-02-26",
                          "2027-03-26"])

    def test_bysetpos_last_working_day(self):
        s, e = timed(2026, 9, 30, 17)
        self.assertEqual(days(RR.Series(s, e, NY, "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;"
                                                  "BYSETPOS=-1;COUNT=6")),
                         ["2026-09-30", "2026-10-30", "2026-11-30", "2026-12-31", "2027-01-29",
                          "2027-02-26"])

    def test_bysetpos_rfc_third_of_tue_wed_thu(self):
        s, e = timed(1997, 9, 4, 9)
        self.assertEqual(days(RR.Series(s, e, NY, "FREQ=MONTHLY;COUNT=3;BYDAY=TU,WE,TH;"
                                                  "BYSETPOS=3")),
                         ["1997-09-04", "1997-10-07", "1997-11-06"])

    def test_count_and_until_select_the_same_instances(self):
        s, e = timed(2026, 10, 1, 9)
        by_count = days(RR.Series(s, e, NY, "FREQ=DAILY;INTERVAL=2;COUNT=5"))
        by_until = days(RR.Series(s, e, NY, RR.normalize("FREQ=DAILY;INTERVAL=2;UNTIL=2026-10-09",
                                                         False, NY)))
        self.assertEqual(by_count, ["2026-10-01", "2026-10-03", "2026-10-05", "2026-10-07",
                                    "2026-10-09"])
        self.assertEqual(by_until, by_count)
        # UNTIL is inclusive, and stops before the next instance
        self.assertEqual(days(RR.Series(s, e, NY, RR.normalize("FREQ=DAILY;INTERVAL=2;"
                                                               "UNTIL=2026-10-08", False, NY))),
                         by_count[:4])

    def test_wkst_changes_the_answer_rfc_example(self):
        s, e = timed(1997, 8, 5, 9)
        mo = "FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=MO"
        su = "FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=SU"
        self.assertEqual(days(RR.Series(s, e, NY, mo)), ["1997-08-05", "1997-08-10", "1997-08-19",
                                                         "1997-08-24"])
        self.assertEqual(days(RR.Series(s, e, NY, su)), ["1997-08-05", "1997-08-17", "1997-08-19",
                                                         "1997-08-31"])

    def test_rfc_yearly_and_monthly_examples(self):
        s, e = timed(1997, 5, 19, 9)
        self.assertEqual(days(RR.Series(s, e, NY, "FREQ=YEARLY;BYDAY=20MO;COUNT=3")),
                         ["1997-05-19", "1998-05-18", "1999-05-17"])
        s, e = timed(1996, 11, 5, 9)
        self.assertEqual(days(RR.Series(s, e, NY, "FREQ=YEARLY;INTERVAL=4;BYMONTH=11;BYDAY=TU;"
                                                  "BYMONTHDAY=2,3,4,5,6,7,8;COUNT=3")),
                         ["1996-11-05", "2000-11-07", "2004-11-02"])
        s, e = timed(1997, 9, 2, 9)
        self.assertEqual(days(RR.Series(s, e, NY, "FREQ=MONTHLY;COUNT=4;BYMONTHDAY=2,15")),
                         ["1997-09-02", "1997-09-15", "1997-10-02", "1997-10-15"])

    def test_invalid_days_are_skipped_not_moved(self):
        s, e = timed(2026, 1, 31, 9)
        self.assertEqual(days(RR.Series(s, e, NY, "FREQ=MONTHLY;COUNT=4")),
                         ["2026-01-31", "2026-03-31", "2026-05-31", "2026-07-31"])
        leap = dt.date(2028, 2, 29)
        self.assertEqual(days(RR.Series(leap, leap + dt.timedelta(days=1), None,
                                        "FREQ=YEARLY;COUNT=3")),
                         ["2028-02-29", "2032-02-29", "2036-02-29"])

    def test_exdate_and_rdate(self):
        s, e = timed(2026, 10, 5, 9)
        ex = RR.localize(dt.datetime(2026, 10, 12, 9), NY)
        extra = RR.localize(dt.datetime(2026, 10, 14, 9), NY)
        series = RR.Series(s, e, NY, "FREQ=WEEKLY;COUNT=3", rdates=[extra], exdates=[ex])
        self.assertEqual(days(series), ["2026-10-05", "2026-10-14", "2026-10-19"])
        self.assertTrue(series.has_start(ex, include_excluded=True))
        self.assertFalse(series.has_start(ex))
        self.assertTrue(series.has_start(extra))

    def test_dtstart_counts_even_when_the_rule_would_skip_it(self):
        s, e = timed(2026, 10, 6, 9)         # a Tuesday
        series = RR.Series(s, e, NY, "FREQ=WEEKLY;BYDAY=MO;COUNT=3")
        self.assertEqual(days(series), ["2026-10-06", "2026-10-12", "2026-10-19"])
        self.assertFalse(series.synchronized())
        self.assertTrue(RR.Series(*timed(2026, 10, 5, 9), zone=NY,
                                  rule="FREQ=WEEKLY;BYDAY=MO").synchronized())

    def test_all_day_end_is_exclusive_and_length_is_kept(self):
        d = dt.date(2026, 10, 7)
        series = RR.Series(d, d + dt.timedelta(days=2), None, "FREQ=WEEKLY;COUNT=2")
        self.assertEqual([(a.isoformat(), b.isoformat()) for a, b in series.instances()],
                         [("2026-10-07", "2026-10-09"), ("2026-10-14", "2026-10-16")])

    def test_expansion_is_bounded(self):
        s, e = timed(2026, 1, 1, 9)
        series = RR.Series(s, e, NY, "FREQ=DAILY")
        got = list(series.starts())
        self.assertEqual(len(got), RR.MAX_INSTANCES)
        self.assertTrue(series.truncated)
        stop = RR.localize(dt.datetime(2026, 1, 10, 23), NY)
        self.assertEqual(len(list(RR.Series(s, e, NY, "FREQ=DAILY").starts(stop))), 10)
        # a rule that never matches cannot spin forever
        never = RR.Series(*timed(2026, 1, 1, 9), zone=NY, rule="FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30")
        self.assertEqual(len(list(never.starts())), 1)
        self.assertTrue(never.truncated)


class IcsTests(unittest.TestCase):

    def test_folding_is_75_octets_and_never_splits_a_character(self):
        text = "SUMMARY:" + "Réunion ☕ " * 20
        folded = I.fold(text)
        for physical in folded.split("\r\n"):
            self.assertLessEqual(len(physical.encode("utf-8")), 75)
        self.assertEqual(I.unfold(folded)[0], text)

    def test_text_escaping_round_trips(self):
        raw = 'a, b; c\\d\nline two'
        self.assertEqual(I.escape_text(raw), 'a\\, b\\; c\\\\d\\nline two')
        self.assertEqual(I.unescape_text(I.escape_text(raw)), raw)
        self.assertEqual(I.split_text_list("a\\,b,c"), ["a,b", "c"])

    def test_parameters_quoted_and_plain(self):
        name, params, value = I.parse_line(
            'ATTENDEE;CN="Doe, Jane";ROLE=CHAIR;X-RASA-REF=CARD-0042:mailto:jane@acme.example')
        self.assertEqual(name, "ATTENDEE")
        self.assertEqual(params["CN"], "Doe, Jane")
        self.assertEqual(params["ROLE"], "CHAIR")
        self.assertEqual(value, "mailto:jane@acme.example")

    def test_moments(self):
        v, tz = I.read_moment("20261005T090000", {"TZID": "Eastern Standard Time"}, None)
        self.assertEqual((v.isoformat(), tz), ("2026-10-05T09:00:00-04:00", "America/New_York"))
        v, tz = I.read_moment("20261005T130000Z", {}, None)
        self.assertEqual((v.isoformat(), tz), ("2026-10-05T13:00:00+00:00", "UTC"))
        v, tz = I.read_moment("20261005T090000", {}, "Europe/Paris")     # floating -> home
        self.assertEqual((v.isoformat(), tz), ("2026-10-05T09:00:00+02:00", "Europe/Paris"))
        v, tz = I.read_moment("20261005", {"VALUE": "DATE"}, None)
        self.assertEqual((v, tz), (dt.date(2026, 10, 5), None))
        with self.assertRaises(I.IcsError):
            I.read_moment("20261005T090000", {"TZID": "Mars/Olympus"}, None)

    def test_vtimezone_rules_reproduce_the_zone(self):
        lines = I.vtimezone("America/New_York", 2026, 2026)
        text = "\n".join(lines)
        self.assertIn("RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU", text)
        self.assertIn("RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU", text)
        # expand our own VTIMEZONE rules and compare with the zone data, 2025-2032
        for block in ("DAYLIGHT", "STANDARD"):
            part = text.split("BEGIN:%s" % block)[1].split("END:%s" % block)[0]
            start = [l for l in part.split("\n") if l.startswith("DTSTART:")][0][8:]
            rule = [l for l in part.split("\n") if l.startswith("RRULE:")][0][6:]
            d0 = dt.date(int(start[:4]), int(start[4:6]), int(start[6:8]))
            got = [x for x in RR.Series(d0, d0 + dt.timedelta(days=1), None, rule).starts(
                dt.date(2032, 12, 31))]
            want = []
            for y in range(d0.year, 2033):
                for tr in I.transitions(NY, y):
                    if bool(tr[3]) == (block == "DAYLIGHT"):
                        want.append(I._onset(tr).date())
            self.assertEqual(got, want, block)

    def test_vtimezone_for_a_zone_without_changes(self):
        text = "\n".join(I.vtimezone("Asia/Kolkata", 2026, 2026))
        self.assertIn("TZOFFSETFROM:+0530", text)
        self.assertIn("TZOFFSETTO:+0530", text)
        self.assertNotIn("DAYLIGHT", text)
        self.assertEqual(I.vtimezone("UTC", 2026, 2026), [])

    def test_calendar_address_format(self):
        self.assertTrue(M.is_cal_address("CARD-0042"))
        self.assertTrue(M.is_cal_address("mailto:jane@acme.example"))
        self.assertFalse(M.is_cal_address("jane@acme.example"))
        self.assertFalse(M.is_cal_address("NOTE-0001"))


if __name__ == "__main__":
    unittest.main()
