# -*- coding: utf-8 -*-
"""ics.py — iCalendar files (RFC 5545) in and out of rasa.module.schedule.

Interop is files, never a connection: `schedule export` writes a VCALENDAR,
`schedule import` reads one. What this file does, and deliberately does not:

EXPORT
  * content lines folded at 75 octets (never inside a UTF-8 character), CRLF
    line ends, TEXT values escaped (backslash, ';', ',' and newlines);
  * DTSTART/DTEND as TZID=<IANA>:local, as ...Z for UTC, or VALUE=DATE;
  * one VTIMEZONE per IANA zone used, generated from the system zone data:
    the zone's yearly rule (RRULE observances) when its transitions are
    regular over seven years, else every transition listed (RDATE) across
    the years the calendar spans plus ten;
  * RRULE, EXDATE, RDATE, RECURRENCE-ID, ORGANIZER, ATTENDEE (ROLE,
    PARTSTAT, CN), VALARM, TRANSP, CLASS, CATEGORIES, URL, UID, SUMMARY
    (the H1) and DESCRIPTION (the rest of the body);
  * a contact-card attendee exports its card's name (CN) and preferred email
    when rasa.module.crm is mounted, and always carries X-RASA-REF=CARD-…;
    with no email its address is urn:x-rasa:CARD-….

IMPORT
  * unfolding, unescaping, parameters (quoted or not);
  * TZID must name an IANA zone (a short table maps the common Windows
    names; a '/'-prefixed vendor path is trimmed); VTIMEZONE blocks are read
    past, not interpreted — the zone data on this machine is the truth;
  * a time ending in Z is UTC (the event keeps tz UTC); a FLOATING time
    (no Z, no TZID) is read in the calendar's home timezone — a floating
    event has no zone of its own, and this module stores none;
  * DURATION instead of DTEND (days and weeks in wall-clock time, hours and
    smaller exactly); a VALUE=DATE start with no end lasts one day;
  * what cannot be kept faithfully is SKIPPED with a reason, never guessed:
    RRULE parts outside the subset, RANGE=THISANDFUTURE, a zero-length
    timed event (this calendar keeps end after start), an unknown TZID.
"""

import datetime as _dt
import re
from collections import OrderedDict

from . import records as R
from . import rrule as RR

UTC = _dt.timezone.utc
CRLF = "\r\n"


class IcsError(ValueError):
    """The file (or one component) cannot be read as iCalendar."""


# ---------------------------------------------------------------------------
# Content lines
# ---------------------------------------------------------------------------

def escape_text(s):
    s = (s or "").replace("\r\n", "\n").replace("\r", "\n")
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def unescape_text(s):
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            out.append("\n" if n in "nN" else n)
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def split_text_list(s):
    """A comma-separated TEXT list (CATEGORIES), honouring '\\,' escapes."""
    parts, buf, i = [], [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            buf.append(s[i:i + 2])
            i += 2
            continue
        if c == ",":
            parts.append(unescape_text("".join(buf)))
            buf = []
        else:
            buf.append(c)
        i += 1
    parts.append(unescape_text("".join(buf)))
    return [p for p in parts if p.strip()]


def param_value(v):
    v = (v or "").replace('"', "'").replace("\r", " ").replace("\n", " ")
    return '"%s"' % v if any(c in v for c in ':;,') else v


def fold(line):
    """RFC 5545 §3.1: at most 75 octets per physical line; never split a character."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    chunks, start, limit = [], 0, 75
    while start < len(raw):
        end = min(start + limit, len(raw))
        while end < len(raw) and (raw[end] & 0xC0) == 0x80:   # inside a UTF-8 sequence
            end -= 1
        chunks.append(raw[start:end].decode("utf-8"))
        start, limit = end, 74                                # continuation: 1 space + 74
    return (CRLF + " ").join(chunks)


def line(name, value, params=None):
    head = name
    for k, v in (params or []):
        head += ";%s=%s" % (k, v)
    return fold("%s:%s" % (head, value))


def unfold(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for raw in text.split("\n"):
        if raw[:1] in (" ", "\t") and out:
            out[-1] += raw[1:]
        elif raw.strip():
            out.append(raw)
    return out


def parse_line(text):
    """'NAME;P=V;Q="a:b":value' -> (NAME, {P: V}, value)."""
    i, n = 0, len(text)
    while i < n and text[i] not in ";:":
        i += 1
    name = text[:i].upper()
    if not name or i >= n:
        raise IcsError("not a content line: %r" % text[:60])
    params = OrderedDict()
    while i < n and text[i] == ";":
        i += 1
        j = i
        while j < n and text[j] not in "=;:":
            j += 1
        key = text[i:j].upper()
        values, i = [], j
        if i < n and text[i] == "=":
            i += 1
            while True:
                if i < n and text[i] == '"':
                    k = text.find('"', i + 1)
                    if k < 0:
                        raise IcsError("an unterminated quoted parameter: %r" % text[:60])
                    values.append(text[i + 1:k])
                    i = k + 1
                else:
                    k = i
                    while k < n and text[k] not in ",;:":
                        k += 1
                    values.append(text[i:k])
                    i = k
                if i < n and text[i] == ",":
                    i += 1
                    continue
                break
        params[key] = ",".join(values)
    if i >= n or text[i] != ":":
        raise IcsError("a content line without ':' before its value: %r" % text[:60])
    return name, params, text[i + 1:]


class Component(object):
    def __init__(self, name):
        self.name = name
        self.props = []        # [(NAME, params, value)]
        self.children = []

    def get(self, name):
        for n, p, v in self.props:
            if n == name:
                return p, v
        return None, None

    def all(self, name):
        return [(p, v) for n, p, v in self.props if n == name]


def parse(text):
    """Text of a .ics file -> [top-level Component]."""
    stack, top = [], []
    for raw in unfold(text):
        name, params, value = parse_line(raw)
        if name == "BEGIN":
            comp = Component(value.strip().upper())
            (stack[-1].children if stack else top).append(comp)
            stack.append(comp)
        elif name == "END":
            if not stack or stack[-1].name != value.strip().upper():
                raise IcsError("END:%s does not close %s" % (
                    value.strip(), stack[-1].name if stack else "anything"))
            stack.pop()
        else:
            if not stack:
                raise IcsError("a property outside any component: %s" % name)
            stack[-1].props.append((name, params, value))
    if stack:
        raise IcsError("BEGIN:%s is never closed" % stack[-1].name)
    if not any(c.name == "VCALENDAR" for c in top):
        raise IcsError("no VCALENDAR in the file")
    return top


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------

#: The Windows zone names common in exported calendars -> IANA.
WINDOWS_ZONES = {
    "Eastern Standard Time": "America/New_York", "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver", "US Mountain Standard Time": "America/Phoenix",
    "Pacific Standard Time": "America/Los_Angeles", "Alaskan Standard Time": "America/Anchorage",
    "Hawaiian Standard Time": "Pacific/Honolulu", "Atlantic Standard Time": "America/Halifax",
    "GMT Standard Time": "Europe/London", "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin", "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw", "GTB Standard Time": "Europe/Bucharest",
    "FLE Standard Time": "Europe/Kiev", "Russian Standard Time": "Europe/Moscow",
    "Israel Standard Time": "Asia/Jerusalem", "Arabian Standard Time": "Asia/Dubai",
    "India Standard Time": "Asia/Kolkata", "China Standard Time": "Asia/Shanghai",
    "Singapore Standard Time": "Asia/Singapore", "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul", "AUS Eastern Standard Time": "Australia/Sydney",
    "New Zealand Standard Time": "Pacific/Auckland",
    "E. South America Standard Time": "America/Sao_Paulo",
    "South Africa Standard Time": "Africa/Johannesburg", "UTC": "UTC",
    "Coordinated Universal Time": "UTC",
}


def resolve_tzid(tzid):
    """A TZID parameter -> an IANA name that resolves here, or None."""
    t = (tzid or "").strip().strip('"')
    if R.is_iana_tz(t):
        return t
    if t in WINDOWS_ZONES:
        return WINDOWS_ZONES[t]
    if "/" in t:
        parts = [p for p in t.split("/") if p]
        for k in (3, 2, 1):
            cand = "/".join(parts[-k:])
            if len(parts) >= k and R.is_iana_tz(cand):
                return cand
    return None


def read_moment(value, params, home_tz):
    """A DATE / DATE-TIME property value -> (date | aware datetime, tz name or None)."""
    v = (value or "").strip()
    if params.get("VALUE", "").upper() == "DATE" or re.match(r"^\d{8}$", v):
        m = re.match(r"^(\d{4})(\d{2})(\d{2})$", v)
        if not m:
            raise IcsError("%r is not a DATE" % v)
        try:
            return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))), None
        except ValueError:
            raise IcsError("%r is not a real date" % v)
    m = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)$", v)
    if not m:
        raise IcsError("%r is not a DATE-TIME" % v)
    try:
        naive = _dt.datetime(*[int(g) for g in m.groups()[:6]])
    except ValueError:
        raise IcsError("%r is not a real date and time" % v)
    if m.group(7) == "Z":
        return naive.replace(tzinfo=UTC), "UTC"
    tzid = params.get("TZID")
    if tzid:
        name = resolve_tzid(tzid)
        if name is None:
            raise IcsError("TZID %r is not an IANA timezone this machine knows" % tzid)
    else:
        name = home_tz
        if not name:
            raise IcsError("a floating time needs the calendar's home timezone")
    zone = R.get_zone(name)
    return RR.localize(naive, zone), name


def ics_date(d):
    return d.strftime("%Y%m%d")


def ics_utc(dt):
    return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def ics_local(dt):
    return dt.strftime("%Y%m%dT%H%M%S")


def _moment_prop(name, v, tzname, extra=None):
    """-> one content line for a DATE / DATE-TIME property."""
    params = list(extra or [])
    if not isinstance(v, _dt.datetime):
        return line(name, ics_date(v), params + [("VALUE", "DATE")])
    if tzname in (None, "UTC", "Etc/UTC"):
        return line(name, ics_utc(v), params)
    zone = R.get_zone(tzname)
    return line(name, ics_local(v.astimezone(UTC).astimezone(zone)), params + [("TZID", tzname)])


def _moment_list(name, values, tzname):
    if not values:
        return []
    if not isinstance(values[0], _dt.datetime):
        return [line(name, ",".join(ics_date(v) for v in values), [("VALUE", "DATE")])]
    if tzname in (None, "UTC", "Etc/UTC"):
        return [line(name, ",".join(ics_utc(v) for v in values))]
    zone = R.get_zone(tzname)
    return [line(name, ",".join(ics_local(v.astimezone(UTC).astimezone(zone)) for v in values),
                 [("TZID", tzname)])]


# ---------------------------------------------------------------------------
# VTIMEZONE from the system zone data
# ---------------------------------------------------------------------------

def _offset_text(td):
    secs = int(td.total_seconds())
    sign = "-" if secs < 0 else "+"
    secs = abs(secs)
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return "%s%02d%02d%s" % (sign, h, m, "%02d" % s if s else "")


def transitions(zone, year):
    """[(utc instant, offset before, offset after, is_dst after, name after)] inside a year."""
    out = []
    t = _dt.datetime(year, 1, 1, tzinfo=UTC)
    end = _dt.datetime(year + 1, 1, 1, tzinfo=UTC)
    prev = t.astimezone(zone).utcoffset()
    day = _dt.timedelta(days=1)
    while t < end:
        n = t + day
        off = n.astimezone(zone).utcoffset()
        if off != prev:
            lo, hi = t, n
            while (hi - lo) > _dt.timedelta(seconds=1):
                mid = lo + _dt.timedelta(seconds=int((hi - lo).total_seconds() // 2))
                if mid.astimezone(zone).utcoffset() == prev:
                    lo = mid
                else:
                    hi = mid
            after = hi.astimezone(zone)
            out.append((hi, prev, off, bool(after.dst()), after.tzname()))
            prev = off
        t = n
    return out


def _onset(tr):
    """The local wall time a transition happens at, in the offset before it (RFC 5545)."""
    return (tr[0] + tr[1]).replace(tzinfo=None)


def vtimezone(tzname, first_year, last_year):
    """VTIMEZONE lines for an IANA zone covering first_year..last_year."""
    zone = R.get_zone(tzname)
    if zone is None or zone is UTC:
        return []
    y0 = first_year - 1
    sample = [transitions(zone, y) for y in range(y0, y0 + 7)]
    out = ["BEGIN:VTIMEZONE", line("TZID", tzname)]
    if not any(sample):
        probe = _dt.datetime(y0, 7, 1, tzinfo=UTC).astimezone(zone)
        off = probe.utcoffset()
        out += ["BEGIN:STANDARD", "DTSTART:19700101T000000",
                "TZOFFSETFROM:" + _offset_text(off), "TZOFFSETTO:" + _offset_text(off),
                line("TZNAME", probe.tzname() or tzname), "END:STANDARD", "END:VTIMEZONE"]
        return out
    regular = len(set(len(s) for s in sample)) == 1
    rules = []
    if regular:
        for k in range(len(sample[0])):
            rows = [s[k] for s in sample]
            onsets = [_onset(r) for r in rows]
            shape = set((o.month, o.weekday(), o.time(), r[1], r[2], r[3], r[4])
                        for o, r in zip(onsets, rows))
            if len(shape) != 1:
                regular = False
                break
            nth = set((o.day - 1) // 7 + 1 for o in onsets)
            last = all(o.day + 7 > RR._dim(o.year, o.month) for o in onsets)
            if len(nth) == 1 and nth != {5}:
                ordinal = nth.pop()
            elif last:
                ordinal = -1
            else:
                regular = False
                break
            rules.append((rows[0], onsets[0], ordinal))
    if regular:
        for tr, onset, ordinal in rules:
            kind = "DAYLIGHT" if tr[3] else "STANDARD"
            out += ["BEGIN:" + kind, "TZOFFSETFROM:" + _offset_text(tr[1]),
                    "TZOFFSETTO:" + _offset_text(tr[2])]
            if tr[4]:
                out.append(line("TZNAME", tr[4]))
            out += ["DTSTART:" + ics_local(onset),
                    "RRULE:FREQ=YEARLY;BYMONTH=%d;BYDAY=%d%s" % (onset.month, ordinal,
                                                                RR.DAYS[onset.weekday()]),
                    "END:" + kind]
        out.append("END:VTIMEZONE")
        return out
    # Irregular: list every transition across the span (plus a starting observance).
    y1 = max(last_year, R.today().year) + 10
    groups = OrderedDict()
    for y in range(y0, y1 + 1):
        for tr in transitions(zone, y):
            groups.setdefault((tr[1], tr[2], tr[3], tr[4]), []).append(_onset(tr))
    start = _dt.datetime(y0, 1, 1, tzinfo=UTC).astimezone(zone)
    out += ["BEGIN:STANDARD", "DTSTART:%04d0101T000000" % y0,
            "TZOFFSETFROM:" + _offset_text(start.utcoffset()),
            "TZOFFSETTO:" + _offset_text(start.utcoffset()),
            line("TZNAME", start.tzname() or tzname), "END:STANDARD"]
    for (before, after, dst, name), onsets in groups.items():
        kind = "DAYLIGHT" if dst else "STANDARD"
        out += ["BEGIN:" + kind, "TZOFFSETFROM:" + _offset_text(before),
                "TZOFFSETTO:" + _offset_text(after)]
        if name:
            out.append(line("TZNAME", name))
        out.append("DTSTART:" + ics_local(onsets[0]))
        if onsets[1:]:
            out.append(line("RDATE", ",".join(ics_local(o) for o in onsets[1:])))
        out.append("END:" + kind)
    out.append("END:VTIMEZONE")
    return out


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

ROLE_OUT = {"chair": "CHAIR", "required": "REQ-PARTICIPANT", "optional": "OPT-PARTICIPANT",
            "non-participant": "NON-PARTICIPANT"}
ROLE_IN = dict((v, k) for k, v in ROLE_OUT.items())
PARTSTAT_IN = {"NEEDS-ACTION": "needs-action", "ACCEPTED": "accepted", "DECLINED": "declined",
               "TENTATIVE": "tentative", "DELEGATED": "delegated"}


def _address(who, name, card_lookup):
    """-> (params, value) for an ORGANIZER/ATTENDEE."""
    params = []
    if who.startswith("mailto:"):
        if name:
            params.append(("CN", param_value(name)))
        return params, who
    card_name, email = card_lookup(who)
    if card_name:
        params.append(("CN", param_value(card_name)))
    params.append(("X-RASA-REF", who))
    return params, ("mailto:" + email) if email else "urn:x-rasa:" + who


def _parse(v):
    d = R.parse_date(v) if isinstance(v, str) else None
    return d if d is not None else (R.parse_datetime(v) if isinstance(v, str) else None)


def export_event(ev, card_lookup, master=None):
    """One VEVENT. `ev` is a dict: fm, title, description, id, calendar. `master` the
    master's dict for an override."""
    fm = ev["fm"]
    tz = fm.get("tz")
    start, end = _parse(fm["start"]), _parse(fm["end"])
    if master is not None:
        uid = master["fm"].get("uid") or "%s@rasa.local" % master["id"]
    else:
        uid = fm.get("uid") or "%s@rasa.local" % ev["id"]
    stamp = fm.get("updated", fm.get("created", "1970-01-01")).replace("-", "") + "T000000Z"
    out = ["BEGIN:VEVENT", line("UID", escape_text(uid)), "DTSTAMP:" + stamp,
           "CREATED:" + fm.get("created", "1970-01-01").replace("-", "") + "T000000Z",
           "LAST-MODIFIED:" + stamp,
           _moment_prop("DTSTART", start, tz), _moment_prop("DTEND", end, tz)]
    if master is not None:
        mtz = master["fm"].get("tz")
        out.append(_moment_prop("RECURRENCE-ID", _parse(fm["recurrence_id"]), mtz))
    out.append(line("SUMMARY", escape_text(ev["title"])))
    if ev.get("description"):
        desc = "\n".join(l[1:] if l.startswith("\\# ") else l
                         for l in ev["description"].split("\n"))
        out.append(line("DESCRIPTION", escape_text(desc)))
    if fm.get("location"):
        out.append(line("LOCATION", escape_text(fm["location"])))
    out.append("STATUS:" + fm.get("status", "confirmed").upper())
    if fm.get("transparency"):
        out.append("TRANSP:" + ("TRANSPARENT" if fm["transparency"] == "free" else "OPAQUE"))
    if fm.get("class"):
        out.append("CLASS:" + fm["class"].upper())
    if fm.get("tags"):
        out.append(line("CATEGORIES", ",".join(escape_text(t) for t in fm["tags"])))
    if fm.get("url"):
        out.append(line("URL", fm["url"], [("VALUE", "URI")]))
    if fm.get("organizer"):
        params, value = _address(fm["organizer"], None, card_lookup)
        out.append(line("ORGANIZER", value, params))
    for a in fm.get("attendees") or []:
        params, value = _address(a["who"], a.get("name"), card_lookup)
        params += [("ROLE", ROLE_OUT.get(a.get("role"), "REQ-PARTICIPANT")),
                   ("PARTSTAT", (a.get("rsvp") or "needs-action").upper())]
        out.append(line("ATTENDEE", value, params))
    if fm.get("rrule"):
        out.append(line("RRULE", fm["rrule"]))
    out += _moment_list("EXDATE", [_parse(x) for x in fm.get("exdate") or []], tz)
    out += _moment_list("RDATE", [_parse(x) for x in fm.get("rdate") or []], tz)
    out.append(line("X-RASA-ID", ev["id"]))
    out.append(line("X-RASA-CALENDAR", ev["calendar"]))
    if fm.get("type"):
        out.append(line("X-RASA-TYPE", fm["type"]))
    if fm.get("account"):
        out.append(line("X-RASA-ACCOUNT", fm["account"]))
    for al in fm.get("alarms") or []:
        out += ["BEGIN:VALARM", "ACTION:" + al.get("action", "display").upper()]
        trig = al.get("trigger", "")
        if R.parse_duration(trig) is not None:
            out.append("TRIGGER:" + trig)
        else:
            out.append("TRIGGER;VALUE=DATE-TIME:" + ics_utc(R.parse_datetime(trig)))
        if al.get("action", "display") == "display":
            out.append(line("DESCRIPTION", escape_text(ev["title"])))
        out.append("END:VALARM")
    out.append("END:VEVENT")
    return out


def export_calendar(events, card_lookup, prodid, calname=None):
    """A whole VCALENDAR. `events` are dicts as in export_event, masters and overrides
    together; overrides are written after their master under the master's UID."""
    by_id = dict((e["id"], e) for e in events)
    zones = OrderedDict()
    for e in events:
        fm = e["fm"]
        tz = fm.get("tz")
        if not tz or tz in ("UTC", "Etc/UTC"):
            continue
        years = [v.year for v in (_parse(fm.get(k)) for k in ("start", "end", "recurrence_id"))
                 if v is not None]
        years += [v.year for v in (_parse(x) for x in (fm.get("exdate") or []) +
                                   (fm.get("rdate") or [])) if v is not None]
        rule = fm.get("rrule")
        if isinstance(rule, str) and "UNTIL=" in rule:
            u = RR.parse_until(rule.split("UNTIL=", 1)[1].split(";", 1)[0])
            if u is not None:
                years.append(u.year)
        lo, hi = zones.get(tz, (min(years), max(years)))
        zones[tz] = (min([lo] + years), max([hi] + years))
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", line("PRODID", prodid), "CALSCALE:GREGORIAN"]
    if calname:
        out.append(line("X-WR-CALNAME", escape_text(calname)))
    for tz, (lo, hi) in zones.items():
        out += vtimezone(tz, lo, hi)
    for e in events:
        master = by_id.get(e["fm"].get("recurrence_of")) if e["fm"].get("recurrence_of") else None
        if e["fm"].get("recurrence_of") and master is None:
            master = {"id": e["fm"]["recurrence_of"], "fm": {"tz": e["fm"].get("tz")}}
        out += export_event(e, card_lookup, master)
    out.append("END:VCALENDAR")
    return CRLF.join(out) + CRLF


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------

class Incoming(object):
    """One VEVENT read into the shape of an event record (not yet an id, not yet checked
    against the project). `skip` is set, with a reason, when it cannot be kept faithfully."""

    def __init__(self):
        self.uid = None
        self.rid = None            # RECURRENCE-ID value (date | aware datetime) or None
        self.rid_tz = None
        self.title = "Untitled event"
        self.description = ""
        self.fm = OrderedDict()
        self.notes = []
        self.skip = None
        self.x_rasa_id = None


def _address_in(params, value):
    """-> (who, name) or (None, None)."""
    ref = (params.get("X-RASA-REF") or "").strip()
    v = value.strip()
    name = (params.get("CN") or "").strip() or None
    if re.match(r"^CARD-[0-9]{4,}$", ref):
        mail = v if v.lower().startswith("mailto:") else None
        return ref, name, mail
    if v.lower().startswith("urn:x-rasa:"):
        ref = v[len("urn:x-rasa:"):]
        if re.match(r"^CARD-[0-9]{4,}$", ref):
            return ref, name, None
    if v.lower().startswith("mailto:"):
        addr = v[7:].strip()
        if R.FORMATS["email"](addr):
            return "mailto:" + addr, name, None
    return None, None, None


def read_vevent(comp, home_tz):
    inc = Incoming()
    _, uid = comp.get("UID")
    inc.uid = unescape_text(uid).strip() if uid else None
    _, rid_ref = comp.get("X-RASA-ID")
    inc.x_rasa_id = rid_ref.strip() if rid_ref else None
    try:
        p, v = comp.get("DTSTART")
        if v is None:
            raise IcsError("no DTSTART")
        start, tzname = read_moment(v, p, home_tz)
        timed = isinstance(start, _dt.datetime)
        zone = R.get_zone(tzname) if timed else None
        if timed and tzname != "UTC":
            start = start.astimezone(zone)
        p_end, v_end = comp.get("DTEND")
        p_dur, v_dur = comp.get("DURATION")
        if v_end is not None:
            end, _ = read_moment(v_end, p_end, home_tz)
            if isinstance(end, _dt.datetime) != timed:
                raise IcsError("DTSTART and DTEND are not the same kind of value")
            if timed:
                end = end.astimezone(zone if zone is not None else UTC)
        elif v_dur is not None:
            td = R.parse_duration(v_dur.strip())
            if td is None or td < _dt.timedelta(0):
                raise IcsError("DURATION %r is not a forward ISO 8601 duration" % v_dur)
            if timed:
                local = start.replace(tzinfo=None) + _dt.timedelta(days=td.days)
                end = RR.localize(local, zone or UTC) + _dt.timedelta(seconds=td.seconds)
                end = end.astimezone(UTC).astimezone(zone or UTC)
            else:
                end = start + _dt.timedelta(days=max(td.days, 1))
        else:
            end = start + _dt.timedelta(days=1) if not timed else start
        if end <= start:
            raise IcsError("it ends when it starts (a zero-length or backwards event); this "
                           "calendar keeps end after start")
        inc.fm["status"] = "confirmed"
        _, st = comp.get("STATUS")
        if st and st.strip().upper() in ("TENTATIVE", "CONFIRMED", "CANCELLED"):
            inc.fm["status"] = st.strip().lower()
        elif st:
            inc.notes.append("STATUS:%s read as confirmed" % st.strip())
        inc.fm["start"] = R.format_datetime(start) if timed else start.isoformat()
        inc.fm["end"] = R.format_datetime(end) if timed else end.isoformat()
        if timed:
            inc.fm["tz"] = tzname
        _, loc = comp.get("LOCATION")
        if loc and unescape_text(loc).strip():
            inc.fm["location"] = " ".join(unescape_text(loc).split())
        _, typ = comp.get("X-RASA-TYPE")
        if typ and R.RX_SLUG.match(typ.strip()):
            inc.fm["type"] = typ.strip()
        _, acct = comp.get("X-RASA-ACCOUNT")
        if acct and R.RX_ACCT_ID.match(acct.strip()):
            inc.fm["account"] = acct.strip()
        p_org, org = comp.get("ORGANIZER")
        if org:
            who, _name, _mail = _address_in(p_org, org)
            if who:
                inc.fm["organizer"] = who
                if _name and who.startswith("mailto:"):
                    inc.notes.append("organizer name %r not kept (only an attendee keeps a "
                                     "name)" % _name)
        attendees, seen = [], set()
        for p_att, att in comp.all("ATTENDEE"):
            who, name, mail = _address_in(p_att, att)
            if not who or who in seen:
                continue
            seen.add(who)
            a = OrderedDict([("who", who)])
            if name and who.startswith("mailto:"):
                a["name"] = name
            a["role"] = ROLE_IN.get((p_att.get("ROLE") or "REQ-PARTICIPANT").upper(), "required")
            a["rsvp"] = PARTSTAT_IN.get((p_att.get("PARTSTAT") or "NEEDS-ACTION").upper(),
                                        "needs-action")
            if mail:
                a["x_mail"] = mail
            attendees.append(a)
        if attendees:
            inc.fm["attendees"] = attendees
        _, rule = comp.get("RRULE")
        if rule:
            text = rule.strip()
            why = RR.problem(text)
            if why:
                raise IcsError("RRULE %s: %s" % (text, why))
            parsed = RR.parse(text)
            if parsed.until is not None and parsed.until_is_date == timed:
                raise IcsError("RRULE UNTIL=%s does not match the start's form" % parsed.until_text)
            inc.fm["rrule"] = text
        for key, prop in (("exdate", "EXDATE"), ("rdate", "RDATE")):
            values = []
            for p_x, v_x in comp.all(prop):
                if p_x.get("VALUE", "").upper() == "PERIOD":
                    raise IcsError("%s;VALUE=PERIOD is not supported" % prop)
                for piece in v_x.split(","):
                    x, _tz = read_moment(piece, p_x, home_tz)
                    if isinstance(x, _dt.datetime) != timed:
                        raise IcsError("%s %s is not the same kind of value as DTSTART"
                                       % (prop, piece))
                    x = x.astimezone(zone if zone is not None else UTC) if timed else x
                    s = R.format_datetime(x) if timed else x.isoformat()
                    if s not in values:
                        values.append(s)
            if values:
                inc.fm[key] = values
        p_rid, v_rid = comp.get("RECURRENCE-ID")
        if v_rid is not None:
            if (p_rid.get("RANGE") or "").upper() == "THISANDFUTURE":
                raise IcsError("RECURRENCE-ID;RANGE=THISANDFUTURE is not supported")
            inc.rid, inc.rid_tz = read_moment(v_rid, p_rid, home_tz)
            if isinstance(inc.rid, _dt.datetime) != timed:
                raise IcsError("RECURRENCE-ID is not the same kind of value as DTSTART")
        alarms = []
        for al in comp.children:
            if al.name != "VALARM":
                continue
            _, action = al.get("ACTION")
            act = (action or "DISPLAY").strip().upper()
            if act not in ("DISPLAY", "AUDIO"):
                inc.notes.append("alarm ACTION:%s kept as display" % act)
                act = "DISPLAY"
            p_tr, trig = al.get("TRIGGER")
            if trig is None:
                continue
            if (p_tr.get("VALUE") or "").upper() == "DATE-TIME":
                t, _tz = read_moment(trig, {}, home_tz)
                value = R.format_datetime(t.astimezone(UTC))
            else:
                td = R.parse_duration(trig.strip())
                if td is None:
                    inc.notes.append("alarm TRIGGER %r not understood; dropped" % trig)
                    continue
                if (p_tr.get("RELATED") or "").upper() == "END":
                    td = td + (end - start if timed else _dt.timedelta(days=(end - start).days))
                value = R.format_duration(td)
            item = OrderedDict([("trigger", value), ("action", act.lower())])
            if item not in alarms:
                alarms.append(item)
        if alarms:
            inc.fm["alarms"] = alarms
        _, transp = comp.get("TRANSP")
        if transp and transp.strip().upper() == "TRANSPARENT":
            inc.fm["transparency"] = "free"
        _, cls = comp.get("CLASS")
        if cls and cls.strip().upper() in ("PUBLIC", "PRIVATE", "CONFIDENTIAL"):
            inc.fm["class"] = cls.strip().lower()
        tags = []
        for _, cats in comp.all("CATEGORIES"):
            for c in split_text_list(cats):
                t = R.slugify(c)
                if t != "untitled" and t not in tags:
                    tags.append(t)
        if tags:
            inc.fm["tags"] = tags
        _, url = comp.get("URL")
        if url and R.FORMATS["uri"](url.strip()):
            inc.fm["url"] = url.strip()
        _, summ = comp.get("SUMMARY")
        if summ and " ".join(unescape_text(summ).split()):
            inc.title = " ".join(unescape_text(summ).split())
        _, desc = comp.get("DESCRIPTION")
        if desc:
            text = unescape_text(desc).replace("\r\n", "\n").strip("\n")
            inc.description = "\n".join(("\\" + l) if l.startswith("# ") else l
                                        for l in text.split("\n"))
    except IcsError as exc:
        inc.skip = str(exc)
    return inc


def read_calendar(text, home_tz):
    """-> [Incoming] for every VEVENT, masters first (RECURRENCE-ID ones after)."""
    top = parse(text)
    out = []
    for cal in top:
        if cal.name != "VCALENDAR":
            continue
        for comp in cal.children:
            if comp.name == "VEVENT":
                out.append(read_vevent(comp, home_tz))
    return [i for i in out if i.rid is None] + [i for i in out if i.rid is not None]
