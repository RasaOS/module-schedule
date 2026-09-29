# -*- coding: utf-8 -*-
"""model.py — what a calendar is: its paths, its one record type, its config,
and the occurrences a set of events expands to.

Everything the CLI and the validator share about rasa.module.schedule lives
here, so neither re-derives it. The family conventions live in records.py;
the recurrence engine lives in rrule.py; iCalendar files live in ics.py.
"""

import datetime as _dt
import os
import re
from collections import OrderedDict

from . import records as R
from . import rrule as RR

MODULE = "schedule"
ELEMENT = "rasa.module.schedule"
VERSION = "0.2.0"
ROOT = "schedule"
CLI = "schedule"
CHECK = "check-schedule"
CONFIG_NAME = "schedule.config.yml"
CONFIG_SCHEMA_VALUE = "rasa.module.schedule/1"

DEFAULT_CALENDAR = "main"
RESERVED_TOP = (R.ARCHIVE_DIR, R.STATE_DIR)
RX_RECORD_STEM = re.compile(r"^EVT-[0-9]{4,}(?:-[a-z0-9]+(?:-[a-z0-9]+)*)?$")
RX_CALENDAR = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RX_CARD = re.compile(r"^CARD-[0-9]{4,}$")

PREFIX_TYPE = {"EVT": "event"}
STATUSES = ("tentative", "confirmed", "cancelled")
ROLES = ("chair", "required", "optional", "non-participant")
RSVPS = ("needs-action", "accepted", "declined", "tentative", "delegated")
WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIMED_KEYS = ("start", "end")
UTC = _dt.timezone.utc
HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------------
# Formats this module adds to the family schema evaluator
# ---------------------------------------------------------------------------

def is_cal_address(v):
    """A contact card id, or mailto:<address> (RFC 5545 CAL-ADDRESS, mailto only)."""
    if RX_CARD.match(v or ""):
        return True
    return isinstance(v, str) and v.startswith("mailto:") and R.FORMATS["email"](v[7:])


R.register_format("rrule", lambda v: RR.problem(v) is None,
                  "an RRULE in the supported RFC 5545 subset (see .claude/schedule-rules.md §5)",
                  "S-05")
R.register_format("cal-address", is_cal_address,
                  "a contact card id (CARD-0001) or mailto:<address>")


def schema_dir():
    """Installed: .claude/schemas/schedule/. Element source: content/schemas/."""
    for cand in (os.path.join(HERE, "..", "..", "schemas", MODULE),
                 os.path.join(HERE, "..", "..", "schemas")):
        if os.path.exists(os.path.join(cand, "event.schema.json")):
            return os.path.normpath(cand)
    raise R.EnvError("cannot find the schedule schemas next to %s (expected "
                     ".claude/schemas/schedule/event.schema.json)" % HERE)


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------

def parse_value(text):
    """A stored date or RFC 3339 datetime -> date | aware datetime | None."""
    if not isinstance(text, str):
        return None
    d = R.parse_date(text)
    if d is not None:
        return d
    return R.parse_datetime(text)


def is_date(v):
    return isinstance(v, _dt.date) and not isinstance(v, _dt.datetime)


def fmt_value(v, zone=None):
    """date -> YYYY-MM-DD; aware datetime -> RFC 3339 in `zone` (or as given)."""
    if is_date(v):
        return v.isoformat()
    if zone is not None:
        v = v.astimezone(UTC).astimezone(zone) if zone is not UTC else v.astimezone(UTC)
    return R.format_datetime(v)


def offset_problem(text, zone):
    """None when a stored datetime's offset is the zone's offset at that instant."""
    v = R.parse_datetime(text) if isinstance(text, str) else None
    if v is None or zone is None:
        return None
    want = v.astimezone(zone).utcoffset()
    if v.utcoffset() != want:
        return "offset %s is not %s's offset at that instant (%s)" % (
            _fmt_off(v.utcoffset()), getattr(zone, "key", "UTC"), _fmt_off(want))
    return None


def _fmt_off(td):
    mins = int(td.total_seconds() // 60)
    sign = "-" if mins < 0 else "+"
    mins = abs(mins)
    return "%s%02d:%02d" % (sign, mins // 60, mins % 60)


def parse_span(text):
    """'30m', '1h', '1h30m', '2d', '90', or ISO PT1H -> positive timedelta, or None."""
    t = (text or "").strip()
    td = R.parse_duration(t.upper()) if t.upper().startswith(("P", "+P")) else None
    if td is not None:
        return td if td > _dt.timedelta(0) else None
    m = re.match(r"^(?:(\d+)d)?\s*(?:(\d+)h)?\s*(?:(\d+)m(?:in)?)?$", t.lower())
    if t and m and any(m.groups()):
        td = _dt.timedelta(days=int(m.group(1) or 0), hours=int(m.group(2) or 0),
                           minutes=int(m.group(3) or 0))
        return td if td > _dt.timedelta(0) else None
    if re.match(r"^\d+$", t):
        return _dt.timedelta(minutes=int(t)) if int(t) > 0 else None
    return None


def parse_trigger(text):
    """An alarm offset -> ISO 8601 text, or None.

    ISO 8601 is taken exactly as written (-PT15M before the start, PT5M after).
    Shorthand counts BEFORE the start unless it says otherwise: '15m', '1h',
    '1d', '15m before' -> -PT15M...; '+10m' or '10m after' -> PT10M.
    """
    t = (text or "").strip()
    if R.parse_duration(t) is not None:
        return t
    low = t.lower()
    after = low.startswith("+") or low.endswith(" after")
    for word in (" before", " after"):
        if low.endswith(word):
            low = low[:-len(word)].strip()
    span = parse_span(low.lstrip("+-"))
    if span is None:
        return None
    return R.format_duration(span if after else -span)


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------

class Ctx(object):
    """One project's calendar."""

    def __init__(self, project_root=None, bin_dir=None):
        self.project = R.find_project_root(project_root, bin_dir)
        self.root = os.path.join(self.project, ROOT)
        self.history_path = os.path.join(self.root, "history.tsv")
        self.config_path = os.path.join(self.root, CONFIG_NAME)
        sd = schema_dir()
        self.schemas = {
            "event": R.load_json(os.path.join(sd, "event.schema.json")),
            "config": R.load_json(os.path.join(sd, "config.schema.json")),
        }
        self.config, self.config_problems, self.config_exists = R.load_config(
            self.config_path, self.schemas["config"], self.rel_root(CONFIG_NAME))
        if not self.config_problems:
            self.config_problems.extend(config_semantics(self.config))

    # -- paths -------------------------------------------------------------

    def rel_root(self, rel):
        return ROOT + "/" + rel if rel else ROOT

    def rel_of(self, rec):
        return self.rel_root(rec.rel)

    def abs(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def require_root(self):
        if not os.path.isdir(self.root):
            raise R.EnvError("no calendar at %s — install rasa.module.schedule (bin/init) "
                             "or pass --root" % self.root)

    # -- config ------------------------------------------------------------

    def usable_config(self):
        if self.config_problems:
            first = self.config_problems[0]
            raise R.EnvError("%s is not valid (line %s: %s); run %s" % (
                self.rel_root(CONFIG_NAME), first[1], first[2], CHECK))
        return self.config

    def declared(self, key):
        return R.declared(self.config, key)

    @property
    def timezone(self):
        """The declared home timezone, or None (never guessed)."""
        tz = self.config.get("timezone") if not self.config_problems else None
        return tz if isinstance(tz, str) and R.is_iana_tz(tz) else None

    def require_timezone(self):
        """THE HARD-STOP: no event is written until the home timezone is declared."""
        tz = self.timezone
        if tz is None:
            raise R.Refusal("HARD-STOP: this calendar has no home timezone. Declare it in %s "
                            "(timezone: America/New_York — an IANA name). Guessing what a bare "
                            "time means is the one inference this module refuses to make; "
                            "reading still works (in UTC)." % self.rel_root(CONFIG_NAME))
        return tz

    def display_zone(self, override=None):
        """-> (tzinfo, name, declared). Reads show the home timezone, else UTC (and say so)."""
        name = override or self.timezone
        if name:
            zone = R.get_zone(name)
            if zone is None:
                raise R.Refusal("timezone %r does not resolve (IANA names, e.g. Europe/Paris)"
                                % name)
            return zone, name, True
        return UTC, "UTC", False

    @property
    def default_calendar(self):
        return self.config.get("default_calendar") or DEFAULT_CALENDAR

    def calendar_meta(self):
        """Declared calendars as {id: {name, color}} (empty when free)."""
        out = OrderedDict()
        for item in self.config.get("calendars") or []:
            if isinstance(item, dict) and "id" in item:
                out[item["id"]] = item
        return out

    def check_calendar(self, cal):
        cal = (cal or "").strip().strip("/")
        if not RX_CALENDAR.match(cal):
            raise R.Refusal("'%s' is not a calendar id: lower-case words joined by '-', one "
                            "level (e.g. work, family)" % cal)
        if cal in RESERVED_TOP or cal.startswith("_"):
            raise R.Refusal("'%s' is reserved inside schedule/ and cannot be a calendar" % cal)
        allowed = self.declared("calendars")
        if allowed is not None and cal not in allowed:
            raise R.Refusal("calendar '%s' is not declared in %s (declared: %s)" % (
                cal, self.rel_root(CONFIG_NAME), ", ".join(allowed)))
        return cal

    # -- records -----------------------------------------------------------

    @staticmethod
    def is_record_name(stem, rel):
        return bool(RX_RECORD_STEM.match(stem))

    def scan(self):
        found, strays = R.scan_root(self.root, self.is_record_name)
        return [R.read_record(p, rel) for p, rel in found], strays

    def events(self):
        records, _ = self.scan()
        return [r for r in records if r.parsed and r.prefix == "EVT"]

    def schema_for(self, rec):
        t = PREFIX_TYPE.get(rec.prefix or "")
        if t is None:
            t = "event" if RX_RECORD_STEM.match(rec.stem) else None
        return self.schemas.get(t) if t else None

    def find(self, rid):
        """-> the Record for an id, or Refusal."""
        if not R.RX_NUMBERED_ID.match(rid or "") or R.ref_prefix(rid) not in PREFIX_TYPE:
            raise R.Refusal("'%s' is not an event id (EVT-0001)" % rid)
        records, _ = self.scan()
        hits = [r for r in records if r.id == rid]
        if not hits:
            raise R.Refusal("no event %s in %s/" % (rid, ROOT))
        if len(hits) > 1:
            raise R.Refusal("%s is used by %d files; run %s" % (rid, len(hits), CHECK))
        if not hits[0].parsed:
            raise R.Refusal("%s does not parse; run %s" % (rid, CHECK))
        return hits[0]

    @staticmethod
    def calendar_of(rec):
        return rec.dir

    @staticmethod
    def place_of(rec):
        return R.place_token(rec.dir)

    # -- writing -----------------------------------------------------------

    def lock(self):
        return R.Lock(self.root)

    def history(self):
        rows, _, _ = R.load_history(self.history_path)
        return rows

    def write(self, abs_path, fm, body, schema, info=None):
        """Render, self-validate, and atomically write one record. -> text."""
        text = R.verify_roundtrip(R.render_record(fm, body, schema, info), fm)
        problems = R.schema_errors(schema, fm)
        if problems:
            inv, path, msg = problems[0]
            raise R.Refusal("refusing to write an invalid record: %s %s (%s)" % (path, msg, inv))
        R.atomic_write(abs_path, text)
        return text

    def refresh_digest(self, rec_or_path, rel=None):
        """Re-read a record just written and store its digest."""
        if isinstance(rec_or_path, R.Record):
            rec = R.read_record(rec_or_path.path, rec_or_path.rel)
        else:
            rec = R.read_record(rec_or_path, rel)
        table, _ = R.load_digests(self.root)
        schema = self.schema_for(rec) or {}
        table[rec.id] = R.digest_entry(rec, is_frozen(rec, schema), mutable_keys(rec, schema),
                                       table.get(rec.id))
        R.save_digests(self.root, table)
        return rec

    def log(self, entries):
        return R.append_history(self.history_path, entries)


def config_semantics(cfg):
    """What the config schema cannot say. -> [(F-20, None, message)]."""
    out = []
    ids = [c.get("id") for c in cfg.get("calendars") or [] if isinstance(c, dict)]
    dup = sorted(set(i for i in ids if ids.count(i) > 1))
    if dup:
        out.append(("F-20", None, "calendars declares %s more than once" % ", ".join(dup)))
    for cal in ids:
        if isinstance(cal, str) and (cal in RESERVED_TOP or cal.startswith("_")):
            out.append(("F-20", None, "calendar id '%s' is reserved" % cal))
    dc = cfg.get("default_calendar")
    if isinstance(dc, str) and ids and dc not in ids:
        out.append(("F-20", None, "default_calendar '%s' is not one of the declared calendars"
                    % dc))
    if not isinstance(dc, str) and ids and DEFAULT_CALENDAR not in ids:
        out.append(("F-20", None, "calendars are declared without '%s'; set default_calendar"
                    % DEFAULT_CALENDAR))
    wh = cfg.get("working_hours")
    if isinstance(wh, dict):
        for day, rng in wh.items():
            if isinstance(rng, str) and "-" in rng:
                a, b = rng.split("-", 1)
                if a >= b:
                    out.append(("F-20", None, "working_hours %s: %s does not end after it starts"
                                % (day, rng)))
    return out


def is_frozen(rec, schema):
    return False  # an event is never frozen: it is rescheduled, confirmed or cancelled


def mutable_keys(rec, schema):
    return []


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

def all_day(rec):
    return is_date(parse_value(rec.fm.get("start")))


def zone_of(rec):
    tz = rec.fm.get("tz")
    return R.get_zone(tz) if isinstance(tz, str) else None


def is_override(rec):
    return isinstance(rec.fm.get("recurrence_of"), str)


def is_recurring(rec):
    return isinstance(rec.fm.get("rrule"), str) or isinstance(rec.fm.get("rdate"), list)


def span_of(rec):
    """-> (start, end) as values, or ValueError."""
    s, e = parse_value(rec.fm.get("start")), parse_value(rec.fm.get("end"))
    if s is None or e is None:
        raise ValueError("%s has no readable start/end" % rec.id)
    if is_date(s) != is_date(e):
        raise ValueError("%s mixes a date and a datetime" % rec.id)
    return s, e


def series_of(rec):
    """The Series for an event (a single event is a one-instance series). ValueError if unusable."""
    s, e = span_of(rec)
    zone = None
    if not is_date(s):
        zone = zone_of(rec)
        if zone is None:
            raise ValueError("%s is timed but its tz is missing or does not resolve" % rec.id)
        s, e = s.astimezone(zone), e.astimezone(zone)
    rule = None
    if isinstance(rec.fm.get("rrule"), str):
        try:
            rule = RR.parse(rec.fm["rrule"])
        except RR.RuleError as exc:
            raise ValueError("%s: %s" % (rec.id, exc))
    rdates = [v for v in (parse_value(x) for x in rec.fm.get("rdate") or []) if v is not None]
    exdates = [v for v in (parse_value(x) for x in rec.fm.get("exdate") or []) if v is not None]
    if zone is not None:
        rdates = [v.astimezone(zone) for v in rdates if not is_date(v)]
        exdates = [v for v in exdates if not is_date(v)]
    else:
        rdates = [v for v in rdates if is_date(v)]
        exdates = [v for v in exdates if is_date(v)]
    return RR.Series(s, e, zone, rule, rdates, exdates)


def title_of(rec):
    return rec.h1 or "(no title)"


def description_of(rec):
    """The body after the H1 — the event's description."""
    lines = rec.body.split("\n")
    if rec.h1_lineno:
        lines = lines[rec.h1_lineno - rec.body_lineno + 1:]
    return "\n".join(lines).strip("\n")


def midnight(day, zone):
    return RR.localize(_dt.datetime(day.year, day.month, day.day), zone)


class Occ(object):
    """One occurrence on the calendar: an instance of an event."""
    __slots__ = ("rec", "start", "end", "all_day", "ustart", "uend", "recurrence_id", "status",
                 "override_of")

    def __init__(self, rec, start, end, all_day_, ustart, uend, recurrence_id, status,
                 override_of=None):
        self.rec, self.start, self.end, self.all_day = rec, start, end, all_day_
        self.ustart, self.uend = ustart, uend
        self.recurrence_id, self.status, self.override_of = recurrence_id, status, override_of

    @property
    def busy(self):
        return self.status != "cancelled" and self.rec.fm.get("transparency") != "free"


def span_utc(start, end, zone):
    """Occurrence span as UTC instants; an all-day span runs midnight to midnight in `zone`."""
    if is_date(start):
        return midnight(start, zone).astimezone(UTC), midnight(end, zone).astimezone(UTC)
    return start.astimezone(UTC), end.astimezone(UTC)


def occurrences(events, wstart, wend, dzone, include_cancelled=False):
    """Every occurrence overlapping [wstart, wend) (aware UTC), sorted.

    Masters expand through their Series; an override replaces the instance its
    recurrence_id names and appears as itself. -> (occurrences, notes).
    """
    masters, overrides = OrderedDict(), OrderedDict()
    for rec in events:
        if is_override(rec):
            overrides.setdefault(rec.fm["recurrence_of"], []).append(rec)
        else:
            masters[rec.id] = rec
    out, notes = [], []
    for rec in masters.values():
        try:
            series = series_of(rec)
        except ValueError as exc:
            notes.append("%s is not expandable (%s); run %s" % (rec.id, exc, CHECK))
            continue
        replaced = set()
        for o in overrides.get(rec.id, []):
            v = parse_value(o.fm.get("recurrence_id"))
            if v is not None:
                replaced.add(series.key(v))
        stop = wend if not series.all_day else wend.astimezone(dzone).date()
        status = rec.fm.get("status")
        for s, e in series.instances(stop):
            if series.key(s) in replaced:
                continue
            us, ue = span_utc(s, e, dzone)
            if ue <= wstart or us >= wend:
                continue
            out.append(Occ(rec, s, e, series.all_day, us, ue, s if series.recurs else None,
                           status))
        if series.truncated:
            notes.append("%s: expansion stopped at the ceiling (%d instances or %d periods); "
                         "narrow the window" % (rec.id, RR.MAX_INSTANCES, RR.MAX_PERIODS))
    for master_id, recs in overrides.items():
        for o in recs:
            try:
                s, e = span_of(o)
            except ValueError as exc:
                notes.append("%s is not readable (%s); run %s" % (o.id, exc, CHECK))
                continue
            if not is_date(s):
                zone = zone_of(o) or UTC
                s, e = s.astimezone(zone), e.astimezone(zone)
            us, ue = span_utc(s, e, dzone)
            if ue <= wstart or us >= wend:
                continue
            out.append(Occ(o, s, e, is_date(s), us, ue, parse_value(o.fm.get("recurrence_id")),
                           o.fm.get("status"), master_id))
    if not include_cancelled:
        out = [o for o in out if o.status != "cancelled"]
    out.sort(key=lambda o: (o.ustart, o.uend, o.rec.id))
    return out, notes


def state_of(rec, now, dzone=UTC):
    """Derived, never stored: cancelled | done | happening now | upcoming | past."""
    status = rec.fm.get("status")
    if status == "cancelled":
        return "cancelled"
    try:
        s, e = span_of(rec)
    except ValueError:
        return status or "?"
    if is_recurring(rec):
        return "recurring, %s" % status
    us, ue = span_utc(s, e, dzone)
    if ue <= now:
        return "done" if status == "confirmed" else "past, never confirmed"
    if us <= now:
        return "happening now"
    return "upcoming, %s" % status


def summary(rec):
    """A JSON-ready view of a record."""
    return OrderedDict([("id", rec.id), ("type", "event"), ("calendar", rec.dir),
                        ("path", ROOT + "/" + rec.rel), ("title", rec.h1),
                        ("all_day", all_day(rec)), ("recurring", is_recurring(rec)),
                        ("override_of", rec.fm.get("recurrence_of")),
                        ("frontmatter", rec.fm)])


# ---------------------------------------------------------------------------
# Contact cards (crm), read-only — for display names and exported addresses
# ---------------------------------------------------------------------------

def card_info(project, ref, index=None):
    """(name, email) for a CARD id when crm is mounted and the card exists; else (None, None).

    Reads the crm card file read-only; never writes into another module.
    """
    if not RX_CARD.match(ref or ""):
        return None, None
    index = index if index is not None else R.family_index(project)
    hit = index.get(ref)
    if not hit or hit.get("module") != "crm":
        return None, None
    path = os.path.join(project, *hit["path"].split("/"))
    rec = R.read_record(path, hit["path"])
    if not rec.parsed:
        return None, None
    email = None
    for item in rec.fm.get("email") or []:
        if isinstance(item, dict) and isinstance(item.get("value"), str):
            if item.get("pref") == "true":
                email = item["value"]
                break
            email = email or item["value"]
        elif isinstance(item, str):
            email = email or item
    return rec.h1, email
