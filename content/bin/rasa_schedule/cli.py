# -*- coding: utf-8 -*-
"""cli.py — `schedule`, the one way to change a calendar.

Every write verb is one act under the calendar lock: check preconditions,
write the record(s) atomically, append the history line(s), refresh the
content cache. A refused command writes nothing (exit 1). Every write verb
HARD-STOPS until the home timezone is declared. The law is
.claude/schedule-rules.md; this file executes it and does not redefine it.

Write verbs
  new "Title" --start WHEN     file an event          confirm ID      tentative -> confirmed
  cancel ID [--occurrence W]   cancel an event, or one instance of a series
  reschedule ID --start WHEN [--occurrence W]         re-time; one instance -> an override
  rsvp ID --who REF --status S invite ID REF...       uninvite ID REF...
  move ID --to CAL             touch ID               import FILE.ics
Read verbs
  agenda  show  list  free  conflicts  alarms  calendars  export  history  check
"""

import argparse
import datetime as _dt
import os
import sys
from collections import OrderedDict

from . import ics as I
from . import model as M
from . import records as R
from . import rrule as RR
from . import validate as V

UTC = _dt.timezone.utc
DAY = _dt.timedelta(days=1)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _out(a, human, data):
    if getattr(a, "json", False):
        R.emit_json(data)
    else:
        sys.stdout.write(human if human.endswith("\n") else human + "\n")


def _note(text):
    sys.stderr.write("note: %s\n" % text)


def _title(text):
    t = (text or "").strip()
    if not t:
        raise R.Refusal("a title cannot be empty")
    if "\n" in t:
        raise R.Refusal("a title is one line")
    return t


def _bump(fm):
    fm["updated"] = R.today().isoformat()
    return fm


def _writer(ctx, a):
    """The common preamble of every event-writing verb. -> (config, home tz, actor)."""
    ctx.require_root()
    cfg = ctx.usable_config()
    home = ctx.require_timezone()
    actor = R.resolve_actor(a.by, cfg)
    return cfg, home, actor


def _rewrite(ctx, rec, fm, body=None, dry=False):
    schema = ctx.schema_for(rec)
    if dry:
        return R.render_record(fm, rec.body if body is None else body, schema, rec.info)
    text = ctx.write(rec.path, fm, rec.body if body is None else body, schema, rec.info)
    ctx.refresh_digest(rec)
    return text


def _mounted(ctx):
    return R.mounted_modules(ctx.project)


def _who(ctx, text, index=None):
    """A CARD id, an email address or mailto:<address> -> the stored attendee form."""
    t = (text or "").strip()
    if M.RX_CARD.match(t):
        if "crm" in _mounted(ctx):
            index = index if index is not None else R.family_index(ctx.project)
            if t not in index:
                raise R.Refusal("%s names no contact card in crm/" % t)
        return t
    addr = t[7:] if t.lower().startswith("mailto:") else t
    if not R.FORMATS["email"](addr):
        raise R.Refusal("'%s' is not a contact card id (CARD-0001), an email address, or "
                        "mailto:<address>" % text)
    return "mailto:" + addr


def _check_account(ctx, acct):
    if not R.RX_ACCT_ID.match(acct or ""):
        raise R.Refusal("'%s' is not an account handle (acct-<slug>)" % acct)
    if "crm" in _mounted(ctx) and acct not in R.family_index(ctx.project):
        raise R.Refusal("%s names no account in crm/accounts/" % acct)
    return acct


def _check_slugs(ctx, values, key, what):
    allowed = ctx.declared(key)
    for v in values:
        if not R.RX_SLUG.match(v):
            raise R.Refusal("%s '%s' must be a slug (lower-case words joined by '-')" % (what, v))
        if allowed is not None and v not in allowed:
            raise R.Refusal("%s '%s' is not declared (declared: %s)" % (what, v, ", ".join(allowed)))
    return values


def _zone(tzname):
    zone = R.get_zone(tzname)
    if zone is None or not R.is_iana_tz(tzname):
        raise R.Refusal("timezone %r does not resolve (IANA names, e.g. America/New_York)"
                        % tzname)
    return zone


def _read_day(text, zone):
    """A day expression, or a moment reduced to its local day."""
    try:
        return R.resolve_day(text)
    except R.Refusal:
        v = R.parse_datetime((text or "").strip())
        if v is None:
            raise
        return v.astimezone(zone).date()


def _read_start(text, tzname, all_day):
    """-> (value, all_day). A day with no time of day is an all-day start."""
    zone = _zone(tzname)
    if all_day:
        return _read_day(text, zone), True
    try:
        return R.resolve_when(text, tzname), False
    except R.Refusal as exc:
        try:
            return R.resolve_day(text), True
        except R.Refusal:
            raise exc


def _read_end(a, start, all_day, tzname):
    """--end (all-day: the LAST day, inclusive) / --for / the default length."""
    if getattr(a, "end", None) and getattr(a, "for_", None):
        raise R.Refusal("give --end or --for, not both")
    if all_day:
        if a.end:
            return _read_day(a.end, _zone(tzname)) + DAY, None
        if a.for_:
            span = M.parse_span(a.for_)
            if span is None or span.seconds or span.days < 1:
                raise R.Refusal("an all-day event lasts whole days (--for 2d)")
            return start + _dt.timedelta(days=span.days), None
        return start + DAY, "one day"
    if a.end:
        return R.resolve_when(a.end, tzname), None
    if a.for_:
        span = M.parse_span(a.for_)
        if span is None:
            raise R.Refusal("--for %r is not a length (30m, 1h, 1h30m, 2d, PT45M)" % a.for_)
        return (start.astimezone(UTC) + span).astimezone(start.tzinfo), None
    return (start.astimezone(UTC) + _dt.timedelta(hours=1)).astimezone(start.tzinfo), "one hour"


def _fmt(v, zone=None):
    return M.fmt_value(v, zone)


def _alarms(ctx, cfg, a, tzname):
    if getattr(a, "no_alarm", False):
        if a.alarm:
            raise R.Refusal("give --alarm or --no-alarm, not both")
        return []
    out = []
    for text in a.alarm or []:
        trig = M.parse_trigger(text)
        if trig is None:
            try:
                trig = R.format_datetime(R.resolve_when(text, tzname).astimezone(UTC))
            except R.Refusal:
                raise R.Refusal("--alarm %r is neither an offset (-15m, -PT1H, 1d before) nor a "
                                "moment" % text)
        item = OrderedDict([("trigger", trig), ("action", "display")])
        if item not in out:
            out.append(item)
    if not out and not a.alarm:
        for al in cfg.get("default_alarms") or []:
            out.append(OrderedDict([("trigger", al["trigger"]), ("action", al["action"])]))
    return out


def _rule(text, all_day, zone):
    try:
        rule_text = RR.normalize(text, all_day, zone)
    except RR.RuleError as exc:
        raise R.Refusal("--repeat: %s" % exc)
    why = RR.problem(rule_text)
    if why:
        raise R.Refusal("--repeat %s: %s" % (rule_text, why))
    rule = RR.parse(rule_text)
    if rule.until is not None and rule.until_is_date != all_day:
        raise R.Refusal("--repeat UNTIL=%s: %s" % (
            rule.until_text, "a date (YYYYMMDD) for an all-day series" if all_day
            else "a UTC moment for a timed series (or give a date: UNTIL=2026-12-31)"))
    return rule_text


def _own_uid(rid, records, extra=()):
    """None when <id>@rasa.local is free; else an explicit uid that is (S-10)."""
    taken = set(r.fm.get("uid") for r in records if r.parsed and isinstance(r.fm.get("uid"), str))
    taken |= set(extra)
    uid = "%s@rasa.local" % rid
    if uid not in taken:
        return None
    n = 2
    while "%s.%d@rasa.local" % (rid, n) in taken:
        n += 1
    return "%s.%d@rasa.local" % (rid, n)


def _series(rec):
    try:
        return M.series_of(rec)
    except ValueError as exc:
        raise R.Refusal("%s cannot be expanded (%s); run %s" % (rec.id, exc, M.CHECK))


def _overrides_of(records, rid):
    return [r for r in records if r.prefix == "EVT" and r.parsed and
            r.fm.get("recurrence_of") == rid]


def _occurrence(ctx, rec, series, text):
    """--occurrence WHEN -> the instance's original start (a date or an aware datetime)."""
    if series.all_day:
        d = _read_day(text, UTC)
        if not series.has_start(d):
            raise R.Refusal("%s has no instance on %s%s" % (
                rec.id, d, " (it was already cancelled)"
                if series.has_start(d, include_excluded=True) else ""))
        return d
    tzname = rec.fm.get("tz")
    try:
        when = R.resolve_when(text, tzname)
    except R.Refusal:
        when = None
    if when is not None:
        if series.has_start(when):
            return when.astimezone(series.zone)
        excluded = series.has_start(when, include_excluded=True)
        raise R.Refusal("%s has no instance at %s%s" % (
            rec.id, _fmt(when, series.zone), " (it was already cancelled)" if excluded else ""))
    day = _read_day(text, series.zone)
    stop = M.midnight(day + DAY, series.zone)
    hits = [s for s in series.starts(stop) if s.astimezone(series.zone).date() == day]
    if not hits:
        gone = [s for s in series.starts(stop, include_excluded=True)
                if s.astimezone(series.zone).date() == day]
        raise R.Refusal("%s has no instance on %s%s" % (
            rec.id, day, " (it was already cancelled)" if gone else ""))
    if len(hits) > 1:
        raise R.Refusal("%s has %d instances on %s; give the time too" % (rec.id, len(hits), day))
    return hits[0]


def _first_overlaps(ctx, rid, start, end, dzone):
    """Busy occurrences that overlap [start, end) — a note, never a refusal."""
    us, ue = M.span_utc(start, end, dzone)
    others = [e for e in ctx.events() if e.id != rid and e.fm.get("recurrence_of") != rid]
    occs, _ = M.occurrences(others, us, ue, dzone)
    return [o for o in occs if o.busy]


def _outside_hours(cfg, start, end, zone):
    wh = cfg.get("working_hours")
    if not isinstance(wh, dict) or M.is_date(start):
        return False
    local = start.astimezone(zone)
    rng = wh.get(M.WEEKDAY_KEYS[local.weekday()])
    if not rng:
        return True
    a, b = rng.split("-")
    le = end.astimezone(zone)
    return local.strftime("%H:%M") < a or (le.date() > local.date() and b != "24:00") or \
        (le.date() == local.date() and le.strftime("%H:%M") > b)


# ---------------------------------------------------------------------------
# write verbs
# ---------------------------------------------------------------------------

def cmd_new(ctx, a):
    cfg, home, actor = _writer(ctx, a)
    title = _title(a.title)
    cal = ctx.check_calendar(a.into or ctx.default_calendar)
    tzname = a.tz or home
    zone = _zone(tzname)
    start, all_day = _read_start(a.start, tzname, a.all_day)
    end, default_len = _read_end(a, start, all_day, tzname)
    if end <= start:
        raise R.Refusal("the event must end after it starts (%s -> %s)" % (
            _fmt(start), _fmt(end if not all_day else end - DAY)))
    index = R.family_index(ctx.project)
    attendees, seen = [], set()
    for w in a.with_ or []:
        who = _who(ctx, w, index)
        if who in seen:
            continue
        seen.add(who)
        attendees.append(OrderedDict([("who", who), ("role", "required"),
                                      ("rsvp", "needs-action")]))
    organizer = _who(ctx, a.organizer, index) if a.organizer else None
    rule_text = _rule(a.repeat, all_day, zone) if a.repeat else None
    alarms = _alarms(ctx, cfg, a, tzname)
    if a.type:
        _check_slugs(ctx, [a.type], "types", "type")
    tags = _check_slugs(ctx, list(OrderedDict.fromkeys(a.tag or [])), "tags", "tag")
    account = _check_account(ctx, a.account) if a.account else None
    if a.url and not R.FORMATS["uri"](a.url):
        raise R.Refusal("--url must be a URI (https://...)")
    text = R.read_text_arg(a.body, a.body_file, a.stdin)
    with ctx.lock():
        rows = ctx.history()
        records, _ = ctx.scan()
        rid = R.format_id("EVT", R.next_number("EVT", [r.id for r in records if r.id], rows))
        today = R.today().isoformat()
        fm = OrderedDict([("id", rid), ("created", today), ("created_by", actor),
                          ("updated", today),
                          ("status", "tentative" if a.tentative else "confirmed"),
                          ("start", _fmt(start)), ("end", _fmt(end))])
        if not all_day:
            fm["tz"] = tzname
        if a.at:
            fm["location"] = " ".join(a.at.split())
        if a.type:
            fm["type"] = a.type
        if account:
            fm["account"] = account
        if organizer:
            fm["organizer"] = organizer
        if attendees:
            fm["attendees"] = attendees
        if rule_text:
            fm["rrule"] = rule_text
        if alarms:
            fm["alarms"] = alarms
        if a.free:
            fm["transparency"] = "free"
        if a.klass:
            fm["class"] = a.klass
        if tags:
            fm["tags"] = tags
        if a.url:
            fm["url"] = a.url
        own = _own_uid(rid, records)
        if own:
            fm["uid"] = own
        path = ctx.abs("%s/%s-%s.md" % (cal, rid, R.slugify(title)))
        body = R.new_body(title, text)
        dzone = zone
        overlaps = [] if a.free else _first_overlaps(ctx, rid, start, end, dzone)
        outside = _outside_hours(cfg, start, end, _zone(home))
        extra = []
        if default_len:
            extra.append("no --end/--for given: %s" % default_len)
        for o in overlaps:
            extra.append("overlaps %s %s (%s)" % (o.rec.id, M.title_of(o.rec), _span_text(o, dzone)))
        if outside:
            extra.append("outside the declared working hours")
        rel = R.rel_posix(path, ctx.project)
        data = {"id": rid, "path": rel, "overlaps": [o.rec.id for o in overlaps],
                "outside_working_hours": outside}
        if a.dry_run:
            data["dry_run"] = True
            _out(a, "would create %s\n%s%s" % (rel, R.render_record(fm, body, ctx.schemas["event"]),
                                               "".join("note: %s\n" % x for x in extra)), data)
            return 0
        ctx.write(path, fm, body, ctx.schemas["event"])
        ctx.log([(rid, "new", "-", cal, actor, "")])
        ctx.refresh_digest(path, R.rel_posix(path, ctx.root))
    _out(a, "%s  %s%s" % (rid, rel, "".join("\n  note: %s" % x for x in extra)), data)
    return 0


def cmd_confirm(ctx, a):
    cfg, home, actor = _writer(ctx, a)
    with ctx.lock():
        rec = ctx.find(a.id)
        st = rec.fm.get("status")
        if st == "cancelled":
            raise R.Refusal("%s is cancelled, and cancelled is final; file a new event" % rec.id)
        if st == "confirmed":
            raise R.Refusal("%s is already confirmed" % rec.id)
        fm = _bump(OrderedDict(rec.fm))
        fm["status"] = "confirmed"
        if a.dry_run:
            _out(a, _rewrite(ctx, rec, fm, dry=True), {"dry_run": True, "id": rec.id})
            return 0
        _rewrite(ctx, rec, fm)
        ctx.log([(rec.id, "confirm", "status=" + st, "status=confirmed", actor, a.note or "")])
    _out(a, "%s  confirmed" % rec.id, {"id": rec.id, "status": "confirmed"})
    return 0


def cmd_cancel(ctx, a):
    cfg, home, actor = _writer(ctx, a)
    with ctx.lock():
        rec = ctx.find(a.id)
        records, _ = ctx.scan()
        if rec.fm.get("status") == "cancelled":
            raise R.Refusal("%s is already cancelled" % rec.id)
        if a.occurrence:
            if M.is_override(rec):
                raise R.Refusal("%s is itself one instance; cancel it without --occurrence"
                                % rec.id)
            if not M.is_recurring(rec):
                raise R.Refusal("%s does not recur; cancel it without --occurrence" % rec.id)
            series = _series(rec)
            when = _occurrence(ctx, rec, series, a.occurrence)
            for o in _overrides_of(records, rec.id):
                v = M.parse_value(o.fm.get("recurrence_id"))
                if v is not None and series.key(v) == series.key(when):
                    raise R.Refusal("that instance was rescheduled as %s; cancel %s" % (o.id, o.id))
            value = _fmt(when, series.zone)
            fm = _bump(OrderedDict(rec.fm))
            fm["exdate"] = sorted(list(rec.fm.get("exdate") or []) + [value],
                                  key=lambda x: series.key(M.parse_value(x)))
            if a.dry_run:
                _out(a, _rewrite(ctx, rec, fm, dry=True), {"dry_run": True, "id": rec.id})
                return 0
            _rewrite(ctx, rec, fm)
            ctx.log([(rec.id, "cancel", "-", "-", actor,
                      ("instance " + value + (" — " + a.note if a.note else "")))])
            _out(a, "%s  instance %s cancelled (exdate)" % (rec.id, value),
                 {"id": rec.id, "exdate": value})
            return 0
        targets = [rec] + [o for o in _overrides_of(records, rec.id)
                           if o.fm.get("status") != "cancelled"]
        if a.dry_run:
            _out(a, "would cancel %s" % ", ".join(t.id for t in targets),
                 {"dry_run": True, "ids": [t.id for t in targets]})
            return 0
        entries = []
        for t in targets:
            fm = _bump(OrderedDict(t.fm))
            old = fm["status"]
            fm["status"] = "cancelled"
            _rewrite(ctx, t, fm)
            entries.append((t.id, "cancel", "status=" + old, "status=cancelled", actor,
                            a.note or ("with its series %s" % rec.id if t is not rec else "")))
        ctx.log(entries)
    _out(a, "%s  cancelled%s" % (rec.id, (" (and " + ", ".join(t.id for t in targets[1:]) + ")")
                                 if targets[1:] else ""),
         {"id": rec.id, "status": "cancelled", "also": [t.id for t in targets[1:]]})
    return 0


def _shift(value, delta, zone):
    if M.is_date(value):
        return value + delta
    local = value.astimezone(zone).replace(tzinfo=None) + delta
    return RR.localize(local, zone)


def cmd_reschedule(ctx, a):
    cfg, home, actor = _writer(ctx, a)
    with ctx.lock():
        rec = ctx.find(a.id)
        records, _ = ctx.scan()
        if rec.fm.get("status") == "cancelled":
            raise R.Refusal("%s is cancelled; file a new event" % rec.id)
        old_s, old_e = M.span_of(rec)
        was_all_day = M.is_date(old_s)
        tzname = a.tz or rec.fm.get("tz") or home
        if a.occurrence:
            return _reschedule_instance(ctx, a, rec, records, actor, tzname)
        if a.tz and M.is_recurring(rec):
            raise R.Refusal("a series keeps its timezone; cancel it and file a new one in %s"
                            % a.tz)
        start, all_day = _read_start(a.start, tzname, a.all_day or (was_all_day and not
                                                                    _has_clock(a.start)))
        if a.end or a.for_:
            end, _ = _read_end(a, start, all_day, tzname)
        elif all_day == was_all_day:
            end = start + (old_e - old_s) if all_day else \
                (start.astimezone(UTC) + (old_e - old_s)).astimezone(start.tzinfo)
        else:
            end, _ = _read_end(a, start, all_day, tzname)
        if end <= start:
            raise R.Refusal("the event must end after it starts")
        fm = _bump(OrderedDict(rec.fm))
        fm["start"], fm["end"] = _fmt(start), _fmt(end)
        if all_day:
            fm.pop("tz", None)
        else:
            fm["tz"] = tzname
        changed = []                      # overrides re-pointed with the series
        if M.is_recurring(rec) and not M.is_override(rec):
            if all_day != was_all_day:
                raise R.Refusal("a series keeps its form (all-day or timed); cancel it and file a "
                                "new one")
            zone = M.zone_of(rec)
            if all_day:
                delta = start - old_s
            else:
                delta = start.astimezone(zone).replace(tzinfo=None) - \
                    old_s.astimezone(zone).replace(tzinfo=None)
            for key in ("exdate", "rdate"):
                if rec.fm.get(key):
                    fm[key] = [_fmt(_shift(M.parse_value(x), delta, zone), zone)
                               for x in rec.fm[key]]
            probe = RR.Series(start, end, zone, rec.fm.get("rrule"),
                              [M.parse_value(x) for x in fm.get("rdate") or []],
                              [M.parse_value(x) for x in fm.get("exdate") or []])
            lost = [x for x in fm.get("exdate") or []
                    if not probe.has_start(M.parse_value(x), include_excluded=True)]
            for o in _overrides_of(records, rec.id):
                new_rid = _shift(M.parse_value(o.fm["recurrence_id"]), delta, zone)
                if not probe.has_start(new_rid):
                    lost.append("%s (override %s)" % (o.fm["recurrence_id"], o.id))
                changed.append((o, _fmt(new_rid, zone)))
            if lost:
                raise R.Refusal("moving the series by %s leaves these off its new instances: %s. "
                                "Cancel or reschedule them first" % (delta, ", ".join(lost)))
        if a.dry_run:
            _out(a, _rewrite(ctx, rec, fm, dry=True), {"dry_run": True, "id": rec.id})
            return 0
        _rewrite(ctx, rec, fm)
        entries = [(rec.id, "reschedule", "-", "-", actor,
                    "%s -> %s" % (rec.fm["start"], fm["start"]))]
        for o, rid_text in changed:
            ofm = _bump(OrderedDict(o.fm))
            entries.append((o.id, "reschedule", "-", "-", actor, "recurrence_id %s -> %s" % (
                ofm["recurrence_id"], rid_text)))
            ofm["recurrence_id"] = rid_text
            _rewrite(ctx, o, ofm)
        ctx.log(entries)
    _out(a, "%s  %s -> %s" % (rec.id, rec.fm["start"], fm["start"]),
         {"id": rec.id, "start": fm["start"], "end": fm["end"]})
    return 0


def _has_clock(text):
    t = (text or "").strip()
    return bool(R.parse_datetime(t)) or " " in t or "T" in t[10:11] or t.lower() == "now"


def _reschedule_instance(ctx, a, rec, records, actor, tzname):
    """One instance of a series moves: a new override event, the master untouched."""
    if M.is_override(rec):
        raise R.Refusal("%s is already one instance; reschedule it without --occurrence" % rec.id)
    if not M.is_recurring(rec):
        raise R.Refusal("%s does not recur; reschedule it without --occurrence" % rec.id)
    if a.tz and a.tz != rec.fm.get("tz"):
        raise R.Refusal("an instance keeps its series' timezone")
    series = _series(rec)
    when = _occurrence(ctx, rec, series, a.occurrence)
    for o in _overrides_of(records, rec.id):
        v = M.parse_value(o.fm.get("recurrence_id"))
        if v is not None and series.key(v) == series.key(when):
            raise R.Refusal("that instance is already %s; reschedule %s" % (o.id, o.id))
    start, all_day = _read_start(a.start, tzname, series.all_day)
    if all_day != series.all_day:
        raise R.Refusal("an instance keeps its series' form (all-day or timed)")
    if a.end or a.for_:
        end, _ = _read_end(a, start, all_day, tzname)
    else:
        end = start + series.length if all_day else \
            (start.astimezone(UTC) + series.length).astimezone(start.tzinfo)
    if end <= start:
        raise R.Refusal("the event must end after it starts")
    rows = ctx.history()
    oid = R.format_id("EVT", R.next_number("EVT", [r.id for r in records if r.id], rows))
    today = R.today().isoformat()
    fm = OrderedDict([("id", oid), ("created", today), ("created_by", actor), ("updated", today)])
    for k in ctx.schemas["event"]["x-key-order"]:
        if k in ("id", "created", "created_by", "updated", "rrule", "exdate", "rdate", "uid"):
            continue
        if k in rec.fm:
            fm[k] = rec.fm[k]
    fm["start"], fm["end"] = _fmt(start), _fmt(end)
    fm["recurrence_of"] = rec.id
    fm["recurrence_id"] = _fmt(when, series.zone)
    path = ctx.abs("%s/%s-%s.md" % (rec.dir, oid, R.slugify(M.title_of(rec))))
    body = R.new_body(M.title_of(rec))
    rel = R.rel_posix(path, ctx.project)
    if a.dry_run:
        _out(a, "would create %s\n%s" % (rel, R.render_record(fm, body, ctx.schemas["event"])),
             {"dry_run": True, "id": oid})
        return 0
    ctx.write(path, fm, body, ctx.schemas["event"])
    ctx.log([(oid, "new", "-", rec.dir, actor, "reschedules %s instance %s" % (
        rec.id, fm["recurrence_id"]))])
    ctx.refresh_digest(path, R.rel_posix(path, ctx.root))
    _out(a, "%s  instance %s of %s -> %s  (%s)" % (oid, fm["recurrence_id"], rec.id, fm["start"],
                                                 rel),
         {"id": oid, "recurrence_of": rec.id, "recurrence_id": fm["recurrence_id"],
          "start": fm["start"], "path": rel})
    return 0


def cmd_rsvp(ctx, a):
    cfg, home, actor = _writer(ctx, a)
    who = _who(ctx, a.who)
    if a.status not in M.RSVPS:
        raise R.Refusal("--status must be one of %s" % ", ".join(M.RSVPS))
    with ctx.lock():
        rec = ctx.find(a.id)
        atts = [OrderedDict(x) for x in rec.fm.get("attendees") or []]
        hit = [x for x in atts if x.get("who") == who]
        if not hit:
            raise R.Refusal("%s is not an attendee of %s (invite them first)" % (who, rec.id))
        old = hit[0].get("rsvp")
        if old == a.status:
            raise R.Refusal("%s already answered %s" % (who, old))
        hit[0]["rsvp"] = a.status
        fm = _bump(OrderedDict(rec.fm))
        fm["attendees"] = atts
        if a.dry_run:
            _out(a, _rewrite(ctx, rec, fm, dry=True), {"dry_run": True})
            return 0
        _rewrite(ctx, rec, fm)
        ctx.log([(rec.id, "rsvp", "-", "-", actor, "%s %s -> %s" % (who, old, a.status))])
    _out(a, "%s  %s: %s" % (rec.id, who, a.status), {"id": rec.id, "who": who, "rsvp": a.status})
    return 0


def cmd_invite(ctx, a, remove=False):
    cfg, home, actor = _writer(ctx, a)
    index = R.family_index(ctx.project)
    whos = list(OrderedDict.fromkeys(_who(ctx, w, index) if not remove else
                                     (w if M.RX_CARD.match(w) else _who(ctx, w, index))
                                     for w in a.who))
    if not remove and a.role not in M.ROLES:
        raise R.Refusal("--role must be one of %s" % ", ".join(M.ROLES))
    with ctx.lock():
        rec = ctx.find(a.id)
        atts = [OrderedDict(x) for x in rec.fm.get("attendees") or []]
        present = [x.get("who") for x in atts]
        if remove:
            missing = [w for w in whos if w not in present]
            if missing:
                raise R.Refusal("%s: not attendees of %s" % (", ".join(missing), rec.id))
            atts = [x for x in atts if x.get("who") not in whos]
        else:
            new = [w for w in whos if w not in present]
            if not new:
                raise R.Refusal("everyone named is already invited to %s" % rec.id)
            for w in new:
                atts.append(OrderedDict([("who", w), ("role", a.role), ("rsvp", "needs-action")]))
        fm = _bump(OrderedDict(rec.fm))
        if atts:
            fm["attendees"] = atts
        else:
            fm.pop("attendees", None)
        if a.dry_run:
            _out(a, _rewrite(ctx, rec, fm, dry=True), {"dry_run": True})
            return 0
        _rewrite(ctx, rec, fm)
        ctx.log([(rec.id, "uninvite" if remove else "invite", "-", "-", actor, " ".join(whos))])
    _out(a, "%s  attendees: %s" % (rec.id, ", ".join(x["who"] for x in atts) or "(none)"),
         {"id": rec.id, "attendees": [x["who"] for x in atts]})
    return 0


def cmd_move(ctx, a):
    cfg, home, actor = _writer(ctx, a)
    cal = ctx.check_calendar(a.to)
    with ctx.lock():
        rec = ctx.find(a.id)
        if M.is_override(rec):
            raise R.Refusal("%s is one instance of %s and lives with it; move %s" % (
                rec.id, rec.fm["recurrence_of"], rec.fm["recurrence_of"]))
        if rec.dir == cal:
            raise R.Refusal("%s is already in %s" % (rec.id, cal))
        records, _ = ctx.scan()
        group = [rec] + _overrides_of(records, rec.id)
        for r in group:
            if os.path.exists(ctx.abs("%s/%s" % (cal, r.name))):
                raise R.Refusal("refusing to overwrite %s/%s" % (cal, r.name))
        if a.dry_run:
            _out(a, "would move %s: %s -> %s" % (", ".join(r.id for r in group), rec.dir, cal),
                 {"dry_run": True})
            return 0
        entries = []
        for r in group:
            R.move_path(r.path, ctx.abs("%s/%s" % (cal, r.name)))
            entries.append((r.id, "move", R.place_token(r.dir), cal, actor, ""))
        ctx.log(entries)
        R.prune_empty_dirs(os.path.dirname(rec.path), ctx.root)
    _out(a, "%s  %s -> %s" % (", ".join(r.id for r in group), rec.dir, cal),
         {"ids": [r.id for r in group], "from": rec.dir, "to": cal})
    return 0


def cmd_touch(ctx, a):
    cfg, home, actor = _writer(ctx, a)
    with ctx.lock():
        rec = ctx.find(a.id)
        schema = ctx.schema_for(rec)
        errs = R.schema_errors(schema, rec.fm)
        if errs:
            raise R.Refusal("%s does not validate (%s %s); fix it first, then touch" % (
                rec.id, errs[0][1], errs[0][2]))
        last = R.last_status(R.history_by_id(ctx.history()).get(rec.id, []), "status")
        if last is not None and rec.fm.get("status") != last:
            raise R.Refusal("%s says status: %s but the history says %s; status changes go through "
                            "`%s confirm` / `%s cancel` (or `%s check --fix` records the hand "
                            "change)" % (rec.id, rec.fm.get("status"), last, M.CLI, M.CLI, M.CHECK))
        fm = _bump(OrderedDict(rec.fm))
        if a.dry_run:
            _out(a, "would stamp %s updated=%s" % (rec.id, fm["updated"]), {"dry_run": True})
            return 0
        # Touch keeps the hand edit byte-for-byte: only the updated line changes.
        lines = rec.text.split("\n")
        ln = rec.line_of("updated")
        lines[ln - 1] = "updated: %s" % fm["updated"]
        R.atomic_write(rec.path, "\n".join(lines))
        ctx.refresh_digest(rec)
        ctx.log([(rec.id, "touch", "-", "-", actor, a.note or "")])
    _out(a, "%s  updated %s" % (rec.id, fm["updated"]), {"id": rec.id, "updated": fm["updated"]})
    return 0


# ---------------------------------------------------------------------------
# import
# ---------------------------------------------------------------------------

def _finish_incoming(ctx, cfg, inc, index, notes):
    """Fit one incoming VEVENT to this project's declarations. Drops what does not fit,
    with a note; never invents."""
    fm = inc.fm
    mounted = _mounted(ctx)
    types = ctx.declared("types")
    if "type" in fm and types is not None and fm["type"] not in types:
        notes.append("type %s is not declared; dropped" % fm.pop("type"))
    tags = ctx.declared("tags")
    if "tags" in fm and tags is not None:
        keep = [t for t in fm["tags"] if t in tags]
        for t in fm["tags"]:
            if t not in tags:
                notes.append("tag %s is not declared; dropped" % t)
        if keep:
            fm["tags"] = keep
        else:
            fm.pop("tags")
    if "account" in fm and "crm" in mounted and fm["account"] not in index:
        notes.append("account %s is not in crm/; dropped" % fm.pop("account"))
    if "organizer" in fm and M.RX_CARD.match(fm["organizer"]) and "crm" in mounted and \
            fm["organizer"] not in index:
        notes.append("organizer %s is not in crm/; dropped" % fm.pop("organizer"))
    if "attendees" in fm:
        keep = []
        for att in fm["attendees"]:
            mail = att.pop("x_mail", None)
            who = att["who"]
            if M.RX_CARD.match(who) and "crm" in mounted and who not in index:
                if mail and R.FORMATS["email"](mail[7:]):
                    att["who"] = "mailto:" + mail[7:]
                    notes.append("%s is not in crm/; kept as %s" % (who, att["who"]))
                else:
                    notes.append("attendee %s is not in crm/; dropped" % who)
                    continue
            if any(k["who"] == att["who"] for k in keep):
                continue
            keep.append(att)
        if keep:
            fm["attendees"] = keep
        else:
            fm.pop("attendees")


def cmd_import(ctx, a):
    cfg, home, actor = _writer(ctx, a)
    cal = ctx.check_calendar(a.into or ctx.default_calendar)
    try:
        with open(a.file, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise R.Refusal("cannot read %s: %s" % (a.file, exc))
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise R.Refusal("%s is not UTF-8; iCalendar files are UTF-8 (RFC 5545 §3.1.4)" % a.file)
    try:
        incoming = I.read_calendar(text, home)
    except I.IcsError as exc:
        raise R.Refusal("%s is not an iCalendar file this tool can read: %s" % (a.file, exc))
    source = os.path.basename(a.file)
    schema = ctx.schemas["event"]
    report = OrderedDict([("imported", []), ("updated", []), ("unchanged", []), ("skipped", []),
                          ("notes", [])])
    with ctx.lock():
        rows = ctx.history()
        records, _ = ctx.scan()
        events = [r for r in records if r.parsed and r.prefix == "EVT"]
        index = R.family_index(ctx.project)
        by_uid = {}
        for e in events:
            if not M.is_override(e):
                by_uid[e.fm.get("uid") or "%s@rasa.local" % e.id] = e
        minted = [r.id for r in records if r.id]
        plan = []            # (kind, fm, title, description, rec or None, cal)
        planned_masters = {}  # uid -> (id, fm) for masters created in this act
        planned_keys = set()
        for inc in incoming:
            label = inc.uid or "(no UID)"
            if inc.skip:
                report["skipped"].append("%s: %s" % (label, inc.skip))
                continue
            notes = list(inc.notes)
            _finish_incoming(ctx, cfg, inc, index, notes)
            fm = inc.fm
            if inc.rid is not None:
                master = by_uid.get(inc.uid)
                mid, mfm = (master.id, master.fm) if master is not None else \
                    planned_masters.get(inc.uid, (None, None, None))[:2]
                if mid is None:
                    report["skipped"].append("%s: an instance override whose series is not in the "
                                             "file or the calendar" % label)
                    continue
                probe = _probe_series(mfm)
                if probe is None or not probe.has_start(inc.rid):
                    report["skipped"].append("%s: RECURRENCE-ID %s is not an instance of %s" % (
                        label, inc.rid, mid))
                    continue
                fm["recurrence_of"] = mid
                fm["recurrence_id"] = _fmt(inc.rid, probe.zone)
                for k in ("rrule", "exdate", "rdate"):
                    fm.pop(k, None)
                key = (mid, probe.key(inc.rid))
                existing = [o for o in events if o.fm.get("recurrence_of") == mid and
                            M.parse_value(o.fm.get("recurrence_id")) is not None and
                            probe.key(M.parse_value(o.fm["recurrence_id"])) == key[1]]
                target = existing[0] if existing else None
                if key in planned_keys:
                    report["skipped"].append("%s: a second override of the same instance" % label)
                    continue
                planned_keys.add(key)
            else:
                if inc.uid in planned_masters:
                    report["skipped"].append("%s: the same UID twice in one file" % label)
                    continue
                target = by_uid.get(inc.uid) if inc.uid else None
                if inc.uid and target is None:
                    fm["uid"] = inc.uid
            if target is not None and not a.update:
                report["unchanged"].append("%s: already %s (use --update to refresh it)" % (
                    label, target.id))
                continue
            if target is not None:
                keep = OrderedDict((k, target.fm[k]) for k in ("id", "created", "created_by")
                                   if k in target.fm)
                keep["updated"] = R.today().isoformat()
                for k, v in fm.items():
                    keep[k] = v
                if target.fm.get("uid") and "uid" not in keep and not M.is_override(target):
                    keep["uid"] = target.fm["uid"]
                new_fm = OrderedDict((k, keep[k]) for k in schema["x-key-order"] if k in keep)
                body = R.new_body(inc.title, inc.description or None)
                same_fm = OrderedDict((k, v) for k, v in target.fm.items() if k != "updated") == \
                    OrderedDict((k, v) for k, v in new_fm.items() if k != "updated")
                if same_fm and M.title_of(target) == inc.title and \
                        M.description_of(target) == (inc.description or "").strip("\n"):
                    report["unchanged"].append("%s: %s is identical" % (label, target.id))
                    continue
                errs = R.schema_errors(schema, new_fm)
                if errs:
                    report["skipped"].append("%s: %s %s" % (label, errs[0][1], errs[0][2]))
                    continue
                plan.append(("update", new_fm, body, target, target.dir, notes, label, inc.title))
                continue
            rid = R.format_id("EVT", R.next_number("EVT", minted, rows))
            minted.append(rid)
            today = R.today().isoformat()
            new_fm = OrderedDict([("id", rid), ("created", today), ("created_by", actor),
                                  ("updated", today)])
            for k in schema["x-key-order"]:
                if k in fm:
                    new_fm[k] = fm[k]
            if inc.rid is None and "uid" not in new_fm:
                own = _own_uid(rid, records, [p[1].get("uid") for p in plan])
                if own:
                    new_fm["uid"] = own
            errs = R.schema_errors(schema, new_fm)
            if errs:
                minted.pop()
                report["skipped"].append("%s: %s %s" % (label, errs[0][1], errs[0][2]))
                continue
            body = R.new_body(inc.title, inc.description or None)
            here = cal
            if inc.rid is not None:
                owner = next((e for e in events if e.id == new_fm["recurrence_of"]), None)
                here = owner.dir if owner is not None else planned_masters[inc.uid][2]
            else:
                planned_masters[inc.uid or rid] = (rid, new_fm, here)
            plan.append(("import", new_fm, body, None, here, notes, label, inc.title))
        if a.dry_run:
            for kind, fm, body, target, here, notes, label, title in plan:
                report["imported" if kind == "import" else "updated"].append(
                    "%s -> %s (%s)" % (label, fm["id"], here))
            _import_report(a, report, source, dry=True)
            return 0
        entries = []
        for kind, fm, body, target, here, notes, label, title in plan:
            if kind == "import":
                path = ctx.abs("%s/%s-%s.md" % (here, fm["id"], R.slugify(title)))
                ctx.write(path, fm, body, schema)
                ctx.refresh_digest(path, R.rel_posix(path, ctx.root))
                entries.append((fm["id"], "import", "-", here, actor, "from %s" % source))
                report["imported"].append("%s -> %s" % (label, fm["id"]))
            else:
                ctx.write(target.path, fm, body, schema)
                ctx.refresh_digest(target)
                old, new = target.fm.get("status"), fm.get("status")
                entries.append((fm["id"], "update", "status=" + old if old != new else "-",
                                "status=" + new if old != new else "-", actor, "from %s" % source))
                report["updated"].append("%s -> %s" % (label, fm["id"]))
            for n in notes:
                report["notes"].append("%s: %s" % (fm["id"], n))
        if entries:
            ctx.log(entries)
    _import_report(a, report, source)
    return 0


def _probe_series(fm):
    class _Shim(object):
        pass
    shim = _Shim()
    shim.fm, shim.id = fm, fm.get("id")
    try:
        return M.series_of(shim)
    except ValueError:
        return None


def _import_report(a, report, source, dry=False):
    if a.json:
        data = OrderedDict(report)
        data["dry_run"] = dry
        R.emit_json(data)
        return
    head = "%s%s: %d imported, %d updated, %d unchanged, %d skipped" % (
        "would import " if dry else "", source, len(report["imported"]), len(report["updated"]),
        len(report["unchanged"]), len(report["skipped"]))
    print(head)
    for k in ("imported", "updated", "unchanged", "skipped", "notes"):
        for line in report[k]:
            print("  %-9s %s" % (k if k != "notes" else "note", line))


# ---------------------------------------------------------------------------
# read verbs
# ---------------------------------------------------------------------------

def _display(ctx, a):
    zone, name, declared = ctx.display_zone(getattr(a, "tz", None))
    if not declared and not getattr(a, "json", False):
        _note("no home timezone is declared in %s; times are shown in UTC" %
              ctx.rel_root(M.CONFIG_NAME))
    return zone, name, declared


def _events(ctx, a):
    evs = ctx.events()
    if getattr(a, "into", None):
        evs = [e for e in evs if e.dir == a.into]
    return evs


def _window_days(a, default_days=1):
    """--day D | --week [D] | --month [D] | --from D --to D -> (first day, day after last)."""
    if getattr(a, "from_", None) or getattr(a, "to", None):
        d0 = R.resolve_day(a.from_ or "today")
        d1 = R.resolve_day(a.to) if a.to else d0 + _dt.timedelta(days=default_days - 1)
        if d1 < d0:
            raise R.Refusal("--to is before --from")
        return d0, d1 + DAY
    if getattr(a, "week", None) is not None:
        d = R.resolve_day(a.week or "today")
        d0 = d - _dt.timedelta(days=d.weekday())
        return d0, d0 + _dt.timedelta(days=7)
    if getattr(a, "month", None) is not None:
        m = a.month.strip()
        d = R.parse_date(m + "-01") if len(m) == 7 else R.resolve_day(m or "today")
        if d is None:
            raise R.Refusal("--month %r: YYYY-MM or a day inside the month" % a.month)
        d0 = d.replace(day=1)
        d1 = (d0 + _dt.timedelta(days=32)).replace(day=1)
        return d0, d1
    d0 = R.resolve_day(getattr(a, "day", None) or "today")
    return d0, d0 + _dt.timedelta(days=default_days)


def _utc_window(d0, d1, zone):
    return M.midnight(d0, zone).astimezone(UTC), M.midnight(d1, zone).astimezone(UTC)


def _span_text(o, zone):
    if o.all_day:
        last = o.end - DAY
        return "all day" + ("" if last == o.start else " to %s" % last.isoformat())
    s, e = o.start.astimezone(zone), o.end.astimezone(zone)
    if e.date() == s.date():
        return "%s-%s" % (s.strftime("%H:%M"), e.strftime("%H:%M"))
    return "%s-%s" % (s.strftime("%H:%M"), e.strftime("%m-%d %H:%M"))


def _occ_json(o, zone):
    fm = o.rec.fm
    return OrderedDict([
        ("id", o.rec.id), ("calendar", o.rec.dir), ("title", M.title_of(o.rec)),
        ("status", o.status), ("all_day", o.all_day),
        ("start", _fmt(o.start, None if o.all_day else zone)),
        ("end", _fmt(o.end, None if o.all_day else zone)),
        ("recurrence_id", _fmt(o.recurrence_id, M.zone_of(o.rec) if o.override_of is None
                               else None) if o.recurrence_id is not None else None),
        ("override_of", o.override_of), ("location", fm.get("location")),
        ("busy", o.busy)])


def cmd_agenda(ctx, a):
    ctx.require_root()
    zone, name, declared = _display(ctx, a)
    d0, d1 = _window_days(a)
    ws, we = _utc_window(d0, d1, zone)
    occs, notes = M.occurrences(_events(ctx, a), ws, we, zone, include_cancelled=a.all)
    for n in notes:
        _note(n)
    if a.json:
        R.emit_json(OrderedDict([("timezone", name), ("timezone_declared", declared),
                                 ("from", d0.isoformat()), ("to", (d1 - DAY).isoformat()),
                                 ("occurrences", [_occ_json(o, zone) for o in occs]),
                                 ("notes", notes)]))
        return 0
    if not occs:
        print("(nothing on the calendar %s)" % (d0.isoformat() if d1 - d0 == DAY else
                                                "%s to %s" % (d0, d1 - DAY)))
        return 0
    day = d0
    while day < d1:
        ds, de = _utc_window(day, day + DAY, zone)
        todays = [o for o in occs if o.ustart < de and o.uend > ds]
        if todays:
            print("%s %s" % (day.strftime("%a"), day.isoformat()))
            for o in todays:
                flags = []
                if o.status != "confirmed":
                    flags.append(o.status)
                if o.rec.fm.get("transparency") == "free":
                    flags.append("free")
                if o.override_of:
                    flags.append("moved")
                loc = o.rec.fm.get("location")
                print("  %-16s %s  %s  [%s]%s%s" % (
                    _span_text(o, zone), o.rec.id, M.title_of(o.rec), o.rec.dir,
                    (" (" + ", ".join(flags) + ")") if flags else "",
                    (" @ " + loc) if loc else ""))
        day += DAY
    return 0


def cmd_show(ctx, a):
    ctx.require_root()
    rec = ctx.find(a.id)
    zone, name, declared = ctx.display_zone(getattr(a, "tz", None))
    now = R.now_utc()
    records, _ = ctx.scan()
    overrides = _overrides_of(records, rec.id)
    upcoming = []
    if M.is_recurring(rec) and not M.is_override(rec):
        try:
            occs, _ = M.occurrences([rec] + overrides, now, now + _dt.timedelta(days=400), zone)
            upcoming = occs[:5]
        except ValueError:
            upcoming = []
    derived = OrderedDict([
        ("state", M.state_of(rec, now, zone)), ("all_day", M.all_day(rec)),
        ("recurring", M.is_recurring(rec)),
        ("overrides", [o.id for o in overrides]),
        ("next", [_fmt(o.start, None if o.all_day else zone) for o in upcoming])])
    if a.json:
        d = M.summary(rec)
        d["derived"] = derived
        d["body"] = rec.body
        R.emit_json(d)
        return 0
    sys.stdout.write("%s\n\n%s" % (ctx.rel_of(rec), rec.text))
    print("\n-- derived (never stored) --")
    print("state:     %s" % derived["state"])
    if derived["overrides"]:
        print("overrides: %s" % ", ".join(derived["overrides"]))
    if upcoming:
        print("next:      %s" % "; ".join("%s %s" % (o.start.isoformat() if o.all_day else
                                                     o.start.astimezone(zone).strftime(
                                                         "%Y-%m-%d %H:%M"), o.rec.id)
                                          for o in upcoming))
    return 0


def cmd_list(ctx, a):
    ctx.require_root()
    evs = _events(ctx, a)
    if a.status:
        evs = [e for e in evs if e.fm.get("status") == a.status]
    if a.type:
        evs = [e for e in evs if e.fm.get("type") == a.type]
    if a.account:
        evs = [e for e in evs if e.fm.get("account") == a.account]
    if a.tag:
        evs = [e for e in evs if all(t in (e.fm.get("tags") or []) for t in a.tag)]
    if a.with_:
        want = set(w if M.RX_CARD.match(w) or w.startswith("mailto:") else "mailto:" + w
                   for w in a.with_)
        evs = [e for e in evs if any(x.get("who") in want for x in e.fm.get("attendees") or [])
               or e.fm.get("organizer") in want]
    if a.recurring:
        evs = [e for e in evs if M.is_recurring(e)]

    def sort_key(e):
        v = M.parse_value(e.fm.get("start"))
        if v is None:
            return (1, "")
        return (0, M.span_utc(v, v, UTC)[0].isoformat() if M.is_date(v) else
                v.astimezone(UTC).isoformat())
    evs.sort(key=sort_key)
    if a.json:
        R.emit_json([M.summary(e) for e in evs])
        return 0
    if not evs:
        print("(no events)")
        return 0
    R.table([[e.id, e.dir, e.fm.get("start", ""), M.title_of(e), e.fm.get("status", ""),
              e.fm.get("rrule") or ("override of " + e.fm["recurrence_of"]
                                    if M.is_override(e) else "")] for e in evs],
            ["id", "calendar", "start", "title", "status", "repeats"])
    return 0


def cmd_free(ctx, a):
    ctx.require_root()
    zone, name, declared = _display(ctx, a)
    d0, d1 = _window_days(a)
    minimum = M.parse_span(a.min) if a.min else _dt.timedelta(minutes=30)
    if minimum is None:
        raise R.Refusal("--min %r is not a length (30m, 1h)" % a.min)
    ws, we = _utc_window(d0, d1, zone)
    occs, notes = M.occurrences(_events(ctx, a), ws, we, zone)
    for n in notes:
        _note(n)
    busy = sorted([(o.ustart, o.uend) for o in occs if o.busy])
    wh = ctx.config.get("working_hours") if isinstance(ctx.config.get("working_hours"), dict) \
        else None
    gaps = []
    day = d0
    while day < d1:
        if wh is not None:
            rng = wh.get(M.WEEKDAY_KEYS[day.weekday()])
            if not rng:
                day += DAY
                continue
            h0, h1 = rng.split("-")
            s = RR.localize(_dt.datetime.combine(day, _dt.time(int(h0[:2]), int(h0[3:]))), zone)
            e = M.midnight(day + DAY, zone) if h1 == "24:00" else \
                RR.localize(_dt.datetime.combine(day, _dt.time(int(h1[:2]), int(h1[3:]))), zone)
        else:
            s, e = M.midnight(day, zone), M.midnight(day + DAY, zone)
        cur = s.astimezone(UTC)
        end = e.astimezone(UTC)
        for bs, be in busy:
            if be <= cur or bs >= end:
                continue
            if bs > cur and bs - cur >= minimum:
                gaps.append((cur, bs))
            cur = max(cur, be)
        if end > cur and end - cur >= minimum:
            gaps.append((cur, end))
        day += DAY
    if a.json:
        R.emit_json(OrderedDict([
            ("timezone", name), ("timezone_declared", declared),
            ("working_hours", bool(wh)), ("min_minutes", int(minimum.total_seconds() // 60)),
            ("gaps", [OrderedDict([("start", _fmt(s, zone)), ("end", _fmt(e, zone)),
                                   ("minutes", int((e - s).total_seconds() // 60))])
                      for s, e in gaps])]))
        return 0
    if not gaps:
        print("(no free time of %s or more)" % R.format_duration(minimum))
        return 0
    if wh is None:
        _note("no working_hours declared; whole days are searched")
    R.table([[s.astimezone(zone).strftime("%a %Y-%m-%d"), s.astimezone(zone).strftime("%H:%M"),
              e.astimezone(zone).strftime("%H:%M") if e.astimezone(zone).date() ==
              s.astimezone(zone).date() else "24:00",
              "%dm" % ((e - s).total_seconds() // 60)] for s, e in gaps],
            ["day", "from", "to", "length"])
    return 0


def cmd_conflicts(ctx, a):
    ctx.require_root()
    zone, name, declared = _display(ctx, a)
    if not (a.from_ or a.to):
        a.from_, a.to = "today", (R.today() + _dt.timedelta(days=30)).isoformat()
    d0, d1 = _window_days(a)
    ws, we = _utc_window(d0, d1, zone)
    occs, notes = M.occurrences(_events(ctx, a), ws, we, zone)
    for n in notes:
        _note(n)
    busy = [o for o in occs if o.busy]
    pairs = []
    for i, x in enumerate(busy):
        for y in busy[i + 1:]:
            if y.ustart >= x.uend:
                break
            if y.uend > x.ustart:
                pairs.append((x, y, min(x.uend, y.uend) - max(x.ustart, y.ustart)))
    if a.json:
        R.emit_json(OrderedDict([
            ("timezone", name), ("from", d0.isoformat()), ("to", (d1 - DAY).isoformat()),
            ("conflicts", [OrderedDict([("a", _occ_json(x, zone)), ("b", _occ_json(y, zone)),
                                        ("overlap_minutes", int(ov.total_seconds() // 60))])
                           for x, y, ov in pairs])]))
        return 0
    if not pairs:
        print("(no conflicts %s to %s)" % (d0, d1 - DAY))
        return 0
    for x, y, ov in pairs:
        print("%s  %s %s (%s)  <->  %s %s (%s)  overlap %dm" % (
            x.ustart.astimezone(zone).strftime("%Y-%m-%d"), x.rec.id, M.title_of(x.rec),
            _span_text(x, zone), y.rec.id, M.title_of(y.rec), _span_text(y, zone),
            ov.total_seconds() // 60))
    return 0


def _moment_or_day(text, zone, name, end=False):
    t = (text or "").strip()
    v = R.parse_datetime(t)
    if v is not None:
        return v.astimezone(UTC)
    try:
        return R.resolve_when(t, name).astimezone(UTC)
    except R.Refusal:
        d = R.resolve_day(t)
        return M.midnight(d + DAY if end else d, zone).astimezone(UTC)


def cmd_alarms(ctx, a):
    ctx.require_root()
    zone, name, declared = _display(ctx, a)
    now = R.now_utc()
    ws = _moment_or_day(a.from_, zone, name) if a.from_ else now
    we = _moment_or_day(a.to, zone, name, end=True) if a.to else ws + DAY
    if we <= ws:
        raise R.Refusal("--to is not after --from")
    evs = _events(ctx, a)
    lead, lag = _dt.timedelta(0), _dt.timedelta(0)
    for e in evs:
        for al in e.fm.get("alarms") or []:
            td = R.parse_duration(al.get("trigger", "")) if isinstance(al, dict) else None
            if td is not None:
                lead = max(lead, -td)
                lag = max(lag, td)
    occs, notes = M.occurrences(evs, ws - lag, we + lead, zone)
    for n in notes:
        _note(n)
    due, seen = [], set()
    for o in occs:
        for al in o.rec.fm.get("alarms") or []:
            td = R.parse_duration(al.get("trigger", ""))
            if td is None:
                continue                      # absolute triggers: below, once per event
            fire = o.ustart + td
            if ws <= fire < we and (o.rec.id, fire, o.ustart) not in seen:
                seen.add((o.rec.id, fire, o.ustart))
                due.append((fire, o, al))
    for e in evs:
        if e.fm.get("status") == "cancelled":
            continue
        for al in e.fm.get("alarms") or []:
            fire = R.parse_datetime(al.get("trigger", ""))
            if fire is None or not (ws <= fire < we) or (e.id, fire) in seen:
                continue
            seen.add((e.id, fire))
            try:
                s, en = M.span_of(e)
            except ValueError:
                continue
            if not M.is_date(s):
                zone_e = M.zone_of(e) or UTC
                s, en = s.astimezone(zone_e), en.astimezone(zone_e)
            us, ue = M.span_utc(s, en, zone)
            due.append((fire, M.Occ(e, s, en, M.is_date(s), us, ue, None, e.fm.get("status")),
                        al))
    due.sort(key=lambda x: (x[0], x[1].rec.id))
    if a.json:
        R.emit_json(OrderedDict([
            ("timezone", name), ("from", _fmt(ws, zone)), ("to", _fmt(we, zone)),
            ("alarms", [OrderedDict([("at", _fmt(f, zone)), ("action", al.get("action")),
                                     ("trigger", al.get("trigger")),
                                     ("occurrence", _occ_json(o, zone))]) for f, o, al in due])]))
        return 0
    if not due:
        print("(no alarms due between %s and %s)" % (
            ws.astimezone(zone).strftime("%Y-%m-%d %H:%M"), we.astimezone(zone).strftime(
                "%Y-%m-%d %H:%M")))
        return 0
    for f, o, al in due:
        print("%s  %s  %s %s (%s)" % (f.astimezone(zone).strftime("%Y-%m-%d %H:%M"),
                                      al.get("action"), o.rec.id, M.title_of(o.rec),
                                      _span_text(o, zone)))
    _note("alarms are intents; nothing here delivers them")
    return 0


def cmd_calendars(ctx, a):
    ctx.require_root()
    meta = ctx.calendar_meta()
    counts = OrderedDict((k, [0, 0]) for k in meta)
    for name in sorted(os.listdir(ctx.root)):
        full = os.path.join(ctx.root, name)
        if os.path.isdir(full) and not name.startswith((".", "_")):
            counts.setdefault(name, [0, 0])
    for e in ctx.events():
        c = counts.setdefault(e.dir, [0, 0])
        c[0 if e.fm.get("status") != "cancelled" else 1] += 1
    rows = []
    for cal, (live, gone) in counts.items():
        m = meta.get(cal, {})
        rows.append(OrderedDict([("id", cal), ("name", m.get("name")), ("color", m.get("color")),
                                 ("declared", cal in meta), ("default", cal == ctx.default_calendar),
                                 ("events", live), ("cancelled", gone)]))
    if a.json:
        R.emit_json(rows)
        return 0
    R.table([[("* " if r["default"] else "") + r["id"], r["name"] or "", r["color"] or "",
              r["events"], r["cancelled"] or ""] for r in rows],
            ["calendar", "name", "color", "events", "cancelled"])
    return 0


def cmd_export(ctx, a):
    ctx.require_root()
    evs = _events(ctx, a)     # cancelled events export too (STATUS:CANCELLED): a round trip keeps them
    if a.from_ or a.to:
        zone, name, declared = ctx.display_zone(None)
        d0, d1 = _window_days(a)
        ws, we = _utc_window(d0, d1, zone)
        occs, _ = M.occurrences(evs, ws, we, zone, include_cancelled=True)
        keep = set()
        for o in occs:
            keep.add(o.rec.id)
            if o.override_of:
                keep.add(o.override_of)
        keep |= set(e.id for e in evs if e.fm.get("recurrence_of") in keep)
        evs = [e for e in evs if e.id in keep]
    masters = [e for e in evs if not M.is_override(e)]
    ordered = []

    def key(e):
        v = M.parse_value(e.fm.get("start"))
        return (e.dir, M.span_utc(v, v, UTC)[0] if v is not None else
                _dt.datetime.min.replace(tzinfo=UTC), e.id)
    for m in sorted(masters, key=key):
        ordered.append(m)
        ordered += sorted([o for o in evs if o.fm.get("recurrence_of") == m.id], key=key)
    ordered += [o for o in evs if M.is_override(o) and o not in ordered]
    index = R.family_index(ctx.project)
    cards = {}

    def lookup(ref):
        if ref not in cards:
            cards[ref] = M.card_info(ctx.project, ref, index)
        return cards[ref]
    payload = [{"id": e.id, "fm": e.fm, "title": M.title_of(e), "description": M.description_of(e),
                "calendar": e.dir} for e in ordered]
    calname = None
    if a.into:
        calname = (ctx.calendar_meta().get(a.into) or {}).get("name") or a.into
    text = I.export_calendar(payload, lookup, "-//RasaOS//%s %s//EN" % (M.ELEMENT, M.VERSION),
                             calname)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        sys.stderr.write("wrote %d event(s) to %s\n" % (len(ordered), a.out))
        return 0
    sys.stdout.write(text)
    return 0


def cmd_history(ctx, a):
    ctx.require_root()
    rows, problems, exists = R.load_history(ctx.history_path)
    if a.id:
        rows = [r for r in rows if r.id == a.id]
    if a.json:
        R.emit_json([OrderedDict([("at", r.at), ("id", r.id), ("verb", r.verb), ("from", r.frm),
                                  ("to", r.to), ("actor", r.actor), ("note", r.note)])
                     for r in rows])
        return 0
    R.table([[r.at, r.id, r.verb, r.frm, r.to, r.actor, r.note] for r in rows],
            ["at", "id", "verb", "from", "to", "actor", "note"])
    return 0


def cmd_check(ctx, a):
    report = V.run(ctx, fix=a.fix)
    report.render(as_json=a.json, quiet=a.quiet)
    return report.exit_code()


# ---------------------------------------------------------------------------
# the parser
# ---------------------------------------------------------------------------

def make_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", help="project root (default: the project that owns this tool)")
    common.add_argument("--json", action="store_true", help="machine-readable output")
    writer = argparse.ArgumentParser(add_help=False)
    writer.add_argument("--by", help="who is doing this (else $RASA_ACTOR, else default_actor)")
    writer.add_argument("--dry-run", action="store_true", help="show what would happen; write nothing")

    ap = argparse.ArgumentParser(prog=M.CLI, description="rasa.module.schedule %s — the calendar: "
                                 "events, calendars, recurrence, attendees, alarms "
                                 "(records-family/1). The law: .claude/schedule-rules.md" % M.VERSION)
    ap.add_argument("--version", action="version", version="%s %s (%s, core %s)" % (
        M.ELEMENT, M.VERSION, R.FAMILY, R.CORE_VERSION))
    sub = ap.add_subparsers(dest="verb", metavar="<verb>")

    def timing(p, required=True):
        p.add_argument("--start", required=required, metavar="WHEN",
                       help="'2026-10-05 09:00', 'tomorrow 2pm', 'fri 9am', RFC 3339, or a day "
                            "for an all-day event")
        g = p.add_mutually_exclusive_group()
        g.add_argument("--end", metavar="WHEN", help="when it ends (all-day: the LAST day)")
        g.add_argument("--for", dest="for_", metavar="LENGTH", help="how long: 30m, 1h30m, 2d")
        p.add_argument("--all-day", action="store_true", help="an all-day event (dates, no times)")
        p.add_argument("--tz", help="the event's IANA timezone (default: the home timezone)")

    p = sub.add_parser("new", parents=[common, writer], help="file a new event")
    p.add_argument("title")
    timing(p)
    p.add_argument("--in", dest="into", metavar="CALENDAR", help="calendar (default: main)")
    p.add_argument("--tentative", action="store_true", help="a hold, not yet agreed")
    p.add_argument("--with", dest="with_", action="append", metavar="WHO",
                   help="an attendee: CARD-0001, an email, or mailto:… (repeatable)")
    p.add_argument("--organizer", metavar="WHO")
    p.add_argument("--repeat", metavar="RRULE",
                   help="FREQ=WEEKLY;BYDAY=MO,WE… (or daily/weekly/monthly/yearly)")
    p.add_argument("--at", metavar="LOCATION")
    p.add_argument("--type", help="the booking type")
    p.add_argument("--account", metavar="ACCT", help="acct-<slug>: the customer")
    p.add_argument("--alarm", action="append", metavar="TRIGGER",
                   help="-15m, -PT1H, '1d before', or a moment (repeatable)")
    p.add_argument("--no-alarm", action="store_true", help="skip the default alarms")
    p.add_argument("--tag", action="append")
    p.add_argument("--free", action="store_true", help="does not block time")
    p.add_argument("--class", dest="klass", choices=("public", "private", "confidential"))
    p.add_argument("--url")
    p.add_argument("--body", help="the description")
    p.add_argument("--body-file")
    p.add_argument("--stdin", action="store_true")
    p.set_defaults(fn=cmd_new)

    p = sub.add_parser("confirm", parents=[common, writer], help="tentative -> confirmed")
    p.add_argument("id")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_confirm)

    p = sub.add_parser("cancel", parents=[common, writer],
                       help="cancel an event (and its series), or one instance")
    p.add_argument("id")
    p.add_argument("--occurrence", metavar="WHEN", help="cancel only this instance of a series")
    p.add_argument("--note", help="why (goes in the history line)")
    p.set_defaults(fn=cmd_cancel)

    p = sub.add_parser("reschedule", parents=[common, writer],
                       help="move an event, a whole series, or one instance")
    p.add_argument("id")
    timing(p)
    p.add_argument("--occurrence", metavar="WHEN", help="move only this instance (an override)")
    p.set_defaults(fn=cmd_reschedule)

    p = sub.add_parser("rsvp", parents=[common, writer], help="record an attendee's answer")
    p.add_argument("id")
    p.add_argument("--who", required=True)
    p.add_argument("--status", required=True, choices=M.RSVPS)
    p.set_defaults(fn=cmd_rsvp)

    p = sub.add_parser("invite", parents=[common, writer], help="add attendees")
    p.add_argument("id")
    p.add_argument("who", nargs="+")
    p.add_argument("--role", default="required", choices=M.ROLES)
    p.set_defaults(fn=cmd_invite)

    p = sub.add_parser("uninvite", parents=[common, writer], help="remove attendees")
    p.add_argument("id")
    p.add_argument("who", nargs="+")
    p.set_defaults(fn=lambda c, a: cmd_invite(c, a, remove=True))

    p = sub.add_parser("move", parents=[common, writer], help="move an event (and its series) to "
                       "another calendar")
    p.add_argument("id")
    p.add_argument("--to", required=True, metavar="CALENDAR")
    p.set_defaults(fn=cmd_move)

    p = sub.add_parser("touch", parents=[common, writer], help="record a hand edit (stamps updated)")
    p.add_argument("id")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_touch)

    p = sub.add_parser("import", parents=[common, writer], help="read events from an .ics file")
    p.add_argument("file")
    p.add_argument("--into", "--in", dest="into", metavar="CALENDAR")
    p.add_argument("--update", action="store_true", help="refresh events already imported "
                   "(matched by UID)")
    p.set_defaults(fn=cmd_import)

    def window(p, week=True):
        p.add_argument("--day", metavar="D")
        if week:
            p.add_argument("--week", nargs="?", const="", metavar="D")
            p.add_argument("--month", nargs="?", const="", metavar="D")
        p.add_argument("--from", dest="from_", metavar="D")
        p.add_argument("--to", metavar="D")
        p.add_argument("--in", dest="into", metavar="CALENDAR")
        p.add_argument("--tz", help="show times in another IANA timezone")

    p = sub.add_parser("agenda", parents=[common], help="occurrences in a window (default: today)")
    window(p)
    p.add_argument("--all", action="store_true", help="include cancelled")
    p.set_defaults(fn=cmd_agenda)

    p = sub.add_parser("show", parents=[common], help="print an event and what derives from it")
    p.add_argument("id")
    p.add_argument("--tz")
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("list", parents=[common], help="list event records")
    p.add_argument("--in", dest="into", metavar="CALENDAR")
    p.add_argument("--status", choices=M.STATUSES)
    p.add_argument("--type")
    p.add_argument("--account")
    p.add_argument("--tag", action="append")
    p.add_argument("--with", dest="with_", action="append", metavar="WHO")
    p.add_argument("--recurring", action="store_true")
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("free", parents=[common], help="free time within working hours")
    window(p)
    p.add_argument("--min", metavar="LENGTH", help="shortest gap worth listing (default 30m)")
    p.set_defaults(fn=cmd_free)

    p = sub.add_parser("conflicts", parents=[common], help="overlapping busy occurrences "
                       "(default: the next 30 days)")
    window(p, week=False)
    p.set_defaults(fn=cmd_conflicts)

    p = sub.add_parser("alarms", parents=[common], help="alarm intents due in a window "
                       "(default: the next 24 hours)")
    p.add_argument("--from", dest="from_", metavar="WHEN")
    p.add_argument("--to", metavar="WHEN")
    p.add_argument("--in", dest="into", metavar="CALENDAR")
    p.add_argument("--tz")
    p.set_defaults(fn=cmd_alarms)

    p = sub.add_parser("calendars", parents=[common], help="calendars with counts")
    p.set_defaults(fn=cmd_calendars)

    p = sub.add_parser("export", parents=[common], help="write an .ics file (stdout by default)")
    p.add_argument("--in", dest="into", metavar="CALENDAR")
    p.add_argument("--from", dest="from_", metavar="D")
    p.add_argument("--to", metavar="D")
    p.add_argument("--out", metavar="FILE")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("history", parents=[common], help="the history log")
    p.add_argument("id", nargs="?")
    p.set_defaults(fn=cmd_history)

    p = sub.add_parser("check", parents=[common], help="run the validator (same as check-schedule)")
    p.add_argument("--fix", action="store_true")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(fn=cmd_check)
    return ap


def main(argv=None, bin_dir=None):
    def _main(argv):
        ap = make_parser()
        a = ap.parse_args(argv)
        if not getattr(a, "fn", None):
            ap.print_help()
            return R.EXIT_REFUSED
        ctx = M.Ctx(getattr(a, "root", None), bin_dir)
        return a.fn(ctx, a)
    return R.run_main(_main, argv)
