# -*- coding: utf-8 -*-
"""rrule.py — the recurrence engine of rasa.module.schedule.

Expands the RFC 5545 subset that .claude/schedule-rules.md §5 declares:

    FREQ      DAILY | WEEKLY | MONTHLY | YEARLY
    INTERVAL  1, 2, ...
    COUNT     or UNTIL (never both)
    BYDAY     MO..SU, with a +/- ordinal (1FR, -1FR) for MONTHLY and YEARLY
    BYMONTHDAY  1..31 and -1..-31
    BYMONTH   1..12
    BYSETPOS  +/- positions within one period's set
    WKST      the day a week starts on (default MO)

plus RDATE (extra instances), EXDATE (removed instances) and overrides (a
separate event carrying recurrence_of + recurrence_id), which model.py joins.

Three decisions, each from the RFC and each deliberate:

1. Expansion happens in WALL-CLOCK time in the event's own timezone, and
   each instance is then given that zone's offset for that day. A weekly
   09:00 America/New_York meeting stays at 09:00 local on both sides of a
   daylight-saving change; its UTC instant moves by an hour.
2. A wall-clock time that does not exist (the spring-forward gap) is read
   with the offset in force BEFORE the gap (RFC 5545 §3.3.5), so a 02:30
   instance on a spring-forward day lands at 03:30 local. A time that
   happens twice (fall-back) is the FIRST of the two. Capture is different:
   records.resolve_when refuses to store a start that does not exist — a
   person can pick another time, a rule cannot.
3. DTSTART is always the first instance and counts toward COUNT (RFC 5545
   §3.8.5.3), even when the rule would not produce it; the validator warns
   when the two disagree (S-06).

Expansion is bounded twice: callers pass a stop bound (a window end), and no
series ever scans more than MAX_PERIODS periods or yields more than
MAX_INSTANCES instances in one call. A series that hits either ceiling says
so (`truncated`), and the tools report it rather than pretend completeness.
"""

import calendar as _calendar
import datetime as _dt
import re

from . import records as R

FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
PARTS = ("FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH",
         "BYSETPOS", "WKST")
#: RFC 5545 parts this module knows and deliberately does not expand.
REFUSED = {
    "BYSECOND": "an instance is a whole event; seconds-level rules are out of scope",
    "BYMINUTE": "an event keeps its start time; minute-level rules are out of scope",
    "BYHOUR": "an event keeps its start time; hour-level rules are out of scope",
    "BYWEEKNO": "week-number rules are out of scope; use BYMONTH/BYDAY",
    "BYYEARDAY": "day-of-year rules are out of scope; use BYMONTH/BYMONTHDAY",
    "RSCALE": "non-Gregorian calendars are out of scope",
    "SKIP": "RSCALE skipping is out of scope",
}
MAX_PERIODS = 50000        # ~137 years of DAILY periods
MAX_INSTANCES = 5000       # per expansion call
UTC = _dt.timezone.utc

_RX_BYDAY = re.compile(r"^([+-]?)(\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")
_RX_UNTIL_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_RX_UNTIL_UTC = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$")


class RuleError(ValueError):
    """The text is not a rule this module expands. The message says why."""


class Rule(object):
    __slots__ = ("text", "freq", "interval", "count", "until", "until_text", "byday",
                 "bymonthday", "bymonth", "bysetpos", "wkst")

    def __init__(self, text):
        self.text = text
        self.freq = None
        self.interval = 1
        self.count = None
        self.until = None          # a date (all-day form) or an aware UTC datetime
        self.until_text = None
        self.byday = []            # [(ordinal or 0, weekday 0..6)]
        self.bymonthday = []
        self.bymonth = []
        self.bysetpos = []
        self.wkst = 0

    @property
    def until_is_date(self):
        return self.until is not None and not isinstance(self.until, _dt.datetime)


def _int_list(key, value, lo, hi, allow_negative):
    out = []
    for piece in value.split(","):
        if not re.match(r"^[+-]?\d+$", piece):
            raise RuleError("%s=%s: '%s' is not a whole number" % (key, value, piece))
        n = int(piece)
        if n == 0 or abs(n) < lo or abs(n) > hi or (n < 0 and not allow_negative):
            raise RuleError("%s=%s: %d is out of range (%s%d..%d)" % (
                key, value, n, "+/-" if allow_negative else "", lo, hi))
        if n in out:
            raise RuleError("%s=%s lists %d twice" % (key, value, n))
        out.append(n)
    return out


def parse_until(text):
    """UNTIL=YYYYMMDD (all-day series) or YYYYMMDDTHHMMSSZ (timed series, UTC)."""
    m = _RX_UNTIL_UTC.match(text or "")
    if m:
        try:
            return _dt.datetime(*[int(g) for g in m.groups()], tzinfo=UTC)
        except ValueError:
            return None
    m = _RX_UNTIL_DATE.match(text or "")
    if m:
        try:
            return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def parse(text):
    """RRULE text (without the 'RRULE:' prefix) -> Rule, or RuleError."""
    if not isinstance(text, str) or not text.strip():
        raise RuleError("an empty rule")
    if text != text.strip() or " " in text:
        raise RuleError("a rule has no spaces (FREQ=WEEKLY;BYDAY=MO)")
    if text.upper().startswith("RRULE:"):
        raise RuleError("store the rule without the 'RRULE:' prefix")
    rule = Rule(text)
    seen = set()
    for part in text.split(";"):
        if "=" not in part:
            raise RuleError("'%s' is not KEY=VALUE" % part)
        key, value = part.split("=", 1)
        if key != key.upper() or value != value.upper():
            raise RuleError("'%s': the stored form is upper-case" % part)
        if key in seen:
            raise RuleError("%s appears twice" % key)
        seen.add(key)
        if key in REFUSED:
            raise RuleError("%s is not supported: %s" % (key, REFUSED[key]))
        if key not in PARTS:
            raise RuleError("%s is not an RFC 5545 rule part this module knows" % key)
        if value == "":
            raise RuleError("%s has no value" % key)
        if key == "FREQ":
            if value not in FREQS:
                raise RuleError("FREQ=%s: this module expands %s (not HOURLY/MINUTELY/"
                                "SECONDLY — an event is not a clock)" % (value, "/".join(FREQS)))
            rule.freq = value
        elif key == "INTERVAL":
            if not re.match(r"^[1-9]\d{0,3}$", value):
                raise RuleError("INTERVAL=%s: a whole number from 1" % value)
            rule.interval = int(value)
        elif key == "COUNT":
            if not re.match(r"^[1-9]\d{0,4}$", value):
                raise RuleError("COUNT=%s: a whole number from 1" % value)
            rule.count = int(value)
        elif key == "UNTIL":
            u = parse_until(value)
            if u is None:
                raise RuleError("UNTIL=%s: YYYYMMDD for an all-day series, YYYYMMDDTHHMMSSZ "
                                "(UTC) for a timed one" % value)
            rule.until, rule.until_text = u, value
        elif key == "BYDAY":
            for piece in value.split(","):
                m = _RX_BYDAY.match(piece)
                if not m:
                    raise RuleError("BYDAY=%s: '%s' is not MO..SU with an optional +/-n"
                                    % (value, piece))
                sign, num, day = m.groups()
                n = int(num) if num else 0
                if num is not None and n == 0:
                    raise RuleError("BYDAY=%s: an ordinal is never 0" % value)
                if sign == "-":
                    n = -n
                entry = (n, DAYS.index(day))
                if entry in rule.byday:
                    raise RuleError("BYDAY=%s lists %s twice" % (value, piece))
                rule.byday.append(entry)
        elif key == "BYMONTHDAY":
            rule.bymonthday = _int_list(key, value, 1, 31, True)
        elif key == "BYMONTH":
            rule.bymonth = sorted(_int_list(key, value, 1, 12, False))
        elif key == "BYSETPOS":
            rule.bysetpos = _int_list(key, value, 1, 366, True)
        elif key == "WKST":
            if value not in DAYS:
                raise RuleError("WKST=%s: one of %s" % (value, ",".join(DAYS)))
            rule.wkst = DAYS.index(value)
    if rule.freq is None:
        raise RuleError("FREQ is required (FREQ=DAILY|WEEKLY|MONTHLY|YEARLY)")
    if rule.count is not None and rule.until is not None:
        raise RuleError("COUNT and UNTIL together; RFC 5545 allows one or the other")
    if any(n for n, _ in rule.byday):
        if rule.freq not in ("MONTHLY", "YEARLY"):
            raise RuleError("a BYDAY ordinal (like -1FR) needs FREQ=MONTHLY or FREQ=YEARLY")
        limit = 53 if rule.freq == "YEARLY" and not rule.bymonth else 5
        for n, _ in rule.byday:
            if abs(n) > limit:
                raise RuleError("BYDAY ordinal %d is out of range (+/-1..%d here)" % (n, limit))
    if rule.bymonthday and rule.freq == "WEEKLY":
        raise RuleError("BYMONTHDAY with FREQ=WEEKLY is not defined by RFC 5545")
    if rule.bysetpos and not (rule.byday or rule.bymonthday or rule.bymonth):
        raise RuleError("BYSETPOS needs another BYxxx part to pick from")
    return rule


def problem(text):
    """None when the text is a supported rule, else the reason it is not."""
    try:
        parse(text)
        return None
    except RuleError as exc:
        return str(exc)


def normalize(text, all_day, zone=None):
    """What a person typed -> the stored rule text (upper-case, no prefix).

    Accepts 'daily'/'weekly'/'monthly'/'yearly' as FREQ shorthands, an
    optional 'RRULE:' prefix, and an UNTIL given as a date
    (YYYY-MM-DD or YYYYMMDD): for a timed series that means the end of that
    day in the event's timezone, stored in UTC as RFC 5545 requires.
    """
    t = (text or "").strip()
    if t.upper().startswith("RRULE:"):
        t = t[6:]
    t = t.replace(" ", "").upper()
    if t in FREQS:
        t = "FREQ=" + t
    parts = []
    for part in t.split(";"):
        if part.startswith("UNTIL="):
            value = part[6:]
            d = R.parse_date(value) if "-" in value else None
            if d is None and _RX_UNTIL_DATE.match(value):
                d = parse_until(value)
            if d is not None:
                if all_day:
                    value = d.strftime("%Y%m%d")
                else:
                    if zone is None:
                        raise RuleError("a timed series needs its timezone to read UNTIL=%s"
                                        % value)
                    end = localize(_dt.datetime(d.year, d.month, d.day, 23, 59, 59), zone)
                    value = end.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
            part = "UNTIL=" + value
        parts.append(part)
    return ";".join(p for p in parts if p)


# ---------------------------------------------------------------------------
# Wall clock -> instant
# ---------------------------------------------------------------------------

def localize(naive, zone):
    """RFC 5545 §3.3.5: a wall-clock time in `zone`. A time in a gap takes the
    offset before the gap (so it lands later, e.g. 02:30 -> 03:30); a time that
    happens twice is the first. Never refuses — capture refuses, rules do not."""
    if zone is UTC:
        return naive.replace(tzinfo=UTC)
    return naive.replace(tzinfo=zone, fold=0).astimezone(UTC).astimezone(zone)


# ---------------------------------------------------------------------------
# One period's candidate days
# ---------------------------------------------------------------------------

def _dim(y, m):
    return _calendar.monthrange(y, m)[1]


def _nth(days, n):
    if n > 0:
        return [days[n - 1]] if n <= len(days) else []
    return [days[n]] if -n <= len(days) else []


def _weekdays_in_month(y, m, wd):
    first = _dt.date(y, m, 1)
    start = 1 + (wd - first.weekday()) % 7
    return [_dt.date(y, m, d) for d in range(start, _dim(y, m) + 1, 7)]


def _weekdays_in_year(y, wd):
    first = _dt.date(y, 1, 1)
    d = first + _dt.timedelta(days=(wd - first.weekday()) % 7)
    out = []
    while d.year == y:
        out.append(d)
        d += _dt.timedelta(days=7)
    return out


def _monthdays(y, m, bymonthday):
    dim = _dim(y, m)
    out = []
    for md in bymonthday:
        day = md if md > 0 else dim + 1 + md
        if 1 <= day <= dim:
            out.append(_dt.date(y, m, day))
    return out


def _byday_in(rule, y, m=None):
    out = set()
    for n, wd in rule.byday:
        days = _weekdays_in_month(y, m, wd) if m else _weekdays_in_year(y, wd)
        out.update(_nth(days, n) if n else days)
    return out


def _byday_allows(rule, d, in_month):
    for n, wd in rule.byday:
        if d.weekday() != wd:
            continue
        if not n:
            return True
        days = _weekdays_in_month(d.year, d.month, wd) if in_month else \
            _weekdays_in_year(d.year, wd)
        if d in _nth(days, n):
            return True
    return False


def _period(rule, first_day, i):
    """The i-th period's anchor: a date (DAILY, WEEKLY week start), (y, m), or y."""
    step = i * rule.interval
    if rule.freq == "DAILY":
        return first_day + _dt.timedelta(days=step)
    if rule.freq == "WEEKLY":
        ws = first_day - _dt.timedelta(days=(first_day.weekday() - rule.wkst) % 7)
        return ws + _dt.timedelta(weeks=step)
    if rule.freq == "MONTHLY":
        y, m = divmod(first_day.year * 12 + first_day.month - 1 + step, 12)
        return (y, m + 1)
    return first_day.year + step


def _period_start(rule, p):
    if rule.freq in ("DAILY", "WEEKLY"):
        return p
    if rule.freq == "MONTHLY":
        return _dt.date(p[0], p[1], 1)
    return _dt.date(p, 1, 1)


def candidates(rule, p, first_day):
    """Every day the rule selects inside period p, ascending (BYSETPOS applied)."""
    f = rule.freq
    if f == "DAILY":
        d = p
        if rule.bymonth and d.month not in rule.bymonth:
            return []
        if rule.bymonthday and d not in _monthdays(d.year, d.month, rule.bymonthday):
            return []
        if rule.byday and not _byday_allows(rule, d, True):
            return []
        days = [d]
    elif f == "WEEKLY":
        offsets = sorted(set((wd - rule.wkst) % 7 for _, wd in rule.byday)) if rule.byday \
            else [(first_day.weekday() - rule.wkst) % 7]
        days = [p + _dt.timedelta(days=k) for k in offsets]
        if rule.bymonth:
            days = [d for d in days if d.month in rule.bymonth]
    elif f == "MONTHLY":
        y, m = p
        if rule.bymonth and m not in rule.bymonth:
            return []
        if rule.bymonthday:
            days = _monthdays(y, m, rule.bymonthday)
            if rule.byday:
                days = [d for d in days if _byday_allows(rule, d, True)]
        elif rule.byday:
            days = list(_byday_in(rule, y, m))
        else:
            days = [_dt.date(y, m, first_day.day)] if first_day.day <= _dim(y, m) else []
    else:
        y = p
        months = rule.bymonth or None
        if rule.bymonthday:
            days = []
            for m in (months or range(1, 13)):
                days += _monthdays(y, m, rule.bymonthday)
            if rule.byday:
                days = [d for d in days if _byday_allows(rule, d, bool(months))]
        elif rule.byday:
            days = []
            if months:
                for m in months:
                    days += list(_byday_in(rule, y, m))
            else:
                days = list(_byday_in(rule, y))
        elif months:
            days = [_dt.date(y, m, first_day.day) for m in months
                    if first_day.day <= _dim(y, m)]
        else:
            ok = first_day.day <= _dim(y, first_day.month)
            days = [_dt.date(y, first_day.month, first_day.day)] if ok else []
    days = sorted(set(days))
    if rule.bysetpos:
        days = sorted(set(x for n in rule.bysetpos for x in _nth(days, n)))
    return days


# ---------------------------------------------------------------------------
# A series: DTSTART + RRULE + RDATE - EXDATE
# ---------------------------------------------------------------------------

class Series(object):
    """The instances of one event. `start`/`end` are both dates (all-day) or both
    aware datetimes (timed, in `zone`). Instance keys are dates (all-day) or
    UTC instants (timed) — the identity an EXDATE or a recurrence_id names."""

    def __init__(self, start, end, zone=None, rule=None, rdates=(), exdates=()):
        self.all_day = not isinstance(start, _dt.datetime)
        self.start, self.end, self.zone = start, end, zone
        if isinstance(rule, str):
            rule = parse(rule)
        self.rule = rule
        if self.all_day:
            self.first_day = start
            self.clock = None
        else:
            if zone is None:
                raise ValueError("a timed series needs its zone")
            local = start.astimezone(zone)
            self.first_day = local.date()
            self.clock = local.time().replace(tzinfo=None)
        self.length = end - start
        self.rdates = sorted(set(rdates), key=self.key)
        self.exkeys = set(self.key(x) for x in exdates)
        self.truncated = False

    @property
    def recurs(self):
        return self.rule is not None or bool(self.rdates)

    def key(self, value):
        if isinstance(value, _dt.datetime):
            return value.astimezone(UTC)
        return value

    def at(self, day):
        """The instance start on a given local day."""
        if self.all_day:
            return day
        return localize(_dt.datetime.combine(day, self.clock), self.zone)

    def _stop_day(self, stop):
        if stop is None:
            return None
        if isinstance(stop, _dt.datetime):
            return stop.astimezone(self.zone or UTC).date() + _dt.timedelta(days=1)
        return stop

    def rule_starts(self, stop=None):
        """DTSTART, then every later instance the rule produces, ascending, with
        COUNT and UNTIL applied. Stops past `stop` (a date or an aware instant)."""
        yield self.start
        rule = self.rule
        if rule is None:
            return
        produced = 1
        stop_day = self._stop_day(stop)
        stop_key = self.key(stop) if stop is not None else None
        for i in range(1, MAX_PERIODS + 1):
            try:
                p = _period(rule, self.first_day, i - 1)
                first = _period_start(rule, p)
            except (OverflowError, ValueError):
                self.truncated = True          # ran off the end of the calendar (year 9999)
                return
            if stop_day is not None and first > stop_day:
                return
            for d in candidates(rule, p, self.first_day):
                if d <= self.first_day:
                    continue
                if rule.until is not None:
                    if rule.until_is_date:
                        if d > rule.until:
                            return
                    elif self.all_day:
                        if d > rule.until.date():
                            return
                v = self.at(d)
                if rule.until is not None and not rule.until_is_date and not self.all_day:
                    if v.astimezone(UTC) > rule.until:
                        return
                if stop_key is not None and self.key(v) > stop_key:
                    return
                produced += 1
                if rule.count is not None and produced > rule.count:
                    return
                yield v
        self.truncated = True

    def starts(self, stop=None, include_excluded=False):
        """Rule instances and RDATEs in one ascending stream, EXDATEs removed."""
        pending = [r for r in self.rdates
                   if stop is None or self.key(r) <= self.key(stop)]
        seen = set()
        emitted = 0

        def take(v):
            k = self.key(v)
            if k in seen:
                return False
            seen.add(k)
            return include_excluded or k not in self.exkeys

        for v in self.rule_starts(stop):
            while pending and self.key(pending[0]) < self.key(v):
                r = pending.pop(0)
                if take(r):
                    emitted += 1
                    yield r
            if take(v):
                emitted += 1
                yield v
            if emitted >= MAX_INSTANCES:
                self.truncated = True
                return
        for r in pending:
            if take(r):
                emitted += 1
                yield r
            if emitted >= MAX_INSTANCES:
                self.truncated = True
                return

    def instances(self, stop=None, include_excluded=False):
        """(start, end) pairs; end keeps the event's exact length."""
        for s in self.starts(stop, include_excluded):
            if self.all_day:
                yield s, s + self.length
            else:
                yield s, (s.astimezone(UTC) + self.length).astimezone(self.zone)

    def has_start(self, value, include_excluded=False):
        """Is `value` (date or aware datetime) one of this series' instance starts?"""
        k = self.key(value)
        for s in self.starts(stop=value, include_excluded=include_excluded):
            if self.key(s) == k:
                return True
        return False

    def synchronized(self, horizon=2000):
        """Does the rule itself produce DTSTART? (RFC 5545 leaves it undefined when not.)"""
        if self.rule is None:
            return True
        for i in range(horizon):
            try:
                p = _period(self.rule, self.first_day, i)
            except (OverflowError, ValueError):
                return False
            for d in candidates(self.rule, p, self.first_day):
                if d >= self.first_day:
                    return d == self.first_day
        return False
