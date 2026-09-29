# -*- coding: utf-8 -*-
"""validate.py — check-schedule: every invariant in .claude/schedule-rules.md, mechanically.

Family invariants F-01..F-27 come from records.py; the schedule invariants
S-01..S-10 are here. Exit 0 = no errors (warnings allowed), 1 = errors,
2 = cannot run.
"""

import argparse
import os
from collections import OrderedDict

from . import model as M
from . import records as R
from . import rrule as RR


def run(ctx, fix=False):
    report = R.Report(M.CHECK)
    if not os.path.isdir(ctx.root):
        report.error("F-15", "there is no %s/ directory here (%s)" % (M.ROOT, ctx.project),
                     fix="install rasa.module.schedule with its bin/init, or pass --root")
        return report
    today = R.today()

    # ---- config ---------------------------------------------------------
    for inv, line, msg in ctx.config_problems:
        report.error(inv, msg, where=ctx.rel_root(M.CONFIG_NAME), line=line)
    cfg = ctx.config if not ctx.config_problems else {}
    actors = R.declared(cfg, "actors")

    # ---- the files ------------------------------------------------------
    records, strays = ctx.scan()
    report.records = len(records)
    if strays:
        report.info("F-27", "not records, left alone: %s" % ", ".join(
            ctx.rel_root(s) for s in strays), where=M.ROOT)

    index = R.family_index(ctx.project)
    mounted = R.mounted_modules(ctx.project)
    usable = []
    for rec in records:
        where = ctx.rel_of(rec)
        schema = ctx.schema_for(rec)
        if schema is None:
            report.error("F-03", "%s is not a schedule record type (EVT)" % rec.stem, where=where)
            continue
        before = len(report.findings)
        if not R.check_record_common(rec, schema, report, where, actors=actors, today_=today):
            continue
        explain_rule(rec, report.findings[before:])
        if rec.prefix not in M.PREFIX_TYPE:
            continue
        usable.append(rec)
        check_event(ctx, rec, where, report, cfg)
        for key, ref in R.frontmatter_refs(rec, schema):
            R.check_ref(ref, index, mounted, report, where, rec.line_of(key), key=key)
        for ref, line in R.body_refs(rec):
            R.check_ref(ref, index, mounted, report, where, line, body=True)

    R.check_unique_ids(usable, report, ctx.rel_of)
    check_overrides(ctx, usable, report)
    check_uids(ctx, usable, report)

    # ---- history ----------------------------------------------------------
    rows, problems, exists = R.load_history(ctx.history_path)
    hrel = ctx.rel_root("history.tsv")
    for inv, line, msg in problems:
        report.error(inv, msg, where=hrel, line=line)
    fixes = []
    R.check_history_common(usable, rows, exists, report,
                           module_ids_ok=lambda rid: R.ref_prefix(rid) in M.PREFIX_TYPE,
                           place_of=M.Ctx.place_of, rel_of=ctx.rel_of, history_rel=hrel,
                           cli=M.CLI, fixes=fixes,
                           present_ids=R.ids_on_disk(records))
    for row in rows:
        if R.ref_prefix(row.id) not in M.PREFIX_TYPE:
            report.error("F-13", "%s does not belong to schedule" % row.id, where=hrel,
                         line=row.lineno)
        if actors is not None and row.actor not in actors and row.actor != "unknown":
            report.error("F-22", "actor '%s' is not declared" % row.actor, where=hrel,
                         line=row.lineno)
    status_fixes = check_status_history(ctx, usable, rows, report) if exists else []

    # ---- digests ----------------------------------------------------------
    table, had_table = R.load_digests(ctx.root)
    fresh = R.check_digests(usable, table, report, ctx.rel_of, M.CLI,
                            is_frozen=lambda r: False, mutable_keys_of=lambda r: [],
                            today_=today)

    # ---- --fix: the mechanical subset, then re-check ------------------------
    if fix and (fixes or status_fixes):
        with ctx.lock():
            entries = []
            seen = set()
            for kind, rec in fixes:
                if rec.id in seen:
                    continue
                seen.add(rec.id)
                entries.append((rec.id, "reconcile", "-", M.Ctx.place_of(rec), "unknown",
                                "reconciled"))
            if not exists:
                entries.sort(key=lambda e: e[0])
            for rec, old in status_fixes:
                entries.append((rec.id, "reconcile", "status=" + old,
                                "status=" + rec.fm["status"], "unknown", "reconciled"))
            ctx.log(entries)
        report.notes.append("--fix appended %d reconcile line(s) to %s" % (len(entries), hrel))
        return run(ctx, fix=False)

    if report.ok:
        if fresh != table or not had_table:
            R.save_digests(ctx.root, fresh)
            if not had_table and usable:
                report.notes.append("seeded the content cache (%s/.state/digests.tsv)" % M.ROOT)
    return report


def explain_rule(rec, findings):
    """S-05 from the schema says 'not a supported rule'; add the reason."""
    why = RR.problem(rec.fm.get("rrule")) if isinstance(rec.fm.get("rrule"), str) else None
    for f in findings:
        if f.inv == "S-05" and why:
            f.msg = "rrule %s — %s" % (rec.fm.get("rrule"), why)
            f.fix = "correct the rule by hand, then %s touch %s" % (M.CLI, rec.id)


def check_event(ctx, rec, where, report, cfg):
    cal = rec.dir
    # S-01 an event lives in a calendar: one slug directory under schedule/
    if cal == "":
        report.error("S-01", "an event lives in a calendar directory, not at the top of "
                             "schedule/", where=where,
                     fix="%s move %s --to %s" % (M.CLI, rec.id, ctx.default_calendar))
    elif cal.split("/")[0] in M.RESERVED_TOP or cal.startswith("_"):
        report.error("S-01", "'%s' is reserved; this calendar keeps no archive — an event "
                             "ends as cancelled, never moved aside" % cal.split("/")[0],
                     where=where)
    elif "/" in cal or not M.RX_CALENDAR.match(cal):
        report.error("S-01", "'%s' is not a calendar: one directory, lower-case words joined "
                             "by '-'" % cal, where=where)
    else:
        allowed = R.declared(cfg, "calendars")
        if allowed is not None and cal not in allowed:
            report.error("S-02", "calendar '%s' is not declared in %s" % (
                cal, ctx.rel_root(M.CONFIG_NAME)), where=where)
    # F-21 declared vocabularies
    if isinstance(rec.fm.get("type"), str):
        R.check_declared(rec.fm["type"], R.declared(cfg, "types"), report, "type", where,
                         rec.line_of("type"))
    if isinstance(rec.fm.get("tags"), list):
        allowed_tags = R.declared(cfg, "tags")
        for t in rec.fm["tags"]:
            R.check_declared(t, allowed_tags, report, "tag", where, rec.line_of("tags"))
    # S-03 start and end: one form, end after start
    s, e = M.parse_value(rec.fm.get("start")), M.parse_value(rec.fm.get("end"))
    if s is None or e is None:
        return                                   # the schema already said why
    if M.is_date(s) != M.is_date(e):
        report.error("S-03", "start and end must both be dates (all-day) or both datetimes",
                     where=where, line=rec.line_of("end"))
        return
    if e <= s:
        report.error("S-03", "end %s is not after start %s%s" % (
            rec.fm["end"], rec.fm["start"],
            " (an all-day end is exclusive: a one-day event ends the next day)"
            if M.is_date(s) else ""), where=where, line=rec.line_of("end"),
            fix="%s reschedule %s --start ... --end ..." % (M.CLI, rec.id))
    timed = not M.is_date(s)
    zone = M.zone_of(rec) if timed else None
    # S-04 every stored offset is the event tz's offset at that instant
    if zone is not None:
        for key in ("start", "end"):
            why = M.offset_problem(rec.fm.get(key), zone)
            if why:
                report.error("S-04", "%s %s: %s" % (key, rec.fm.get(key), why), where=where,
                             line=rec.line_of(key))
        for key in ("exdate", "rdate"):
            for v in rec.fm.get(key) or []:
                why = M.offset_problem(v, zone)
                if why:
                    report.error("S-04", "%s %s: %s" % (key, v, why), where=where,
                                 line=rec.line_of(key))
    # S-06 recurrence values agree with the start
    rule = None
    if isinstance(rec.fm.get("rrule"), str) and RR.problem(rec.fm["rrule"]) is None:
        rule = RR.parse(rec.fm["rrule"])
        if rule.until is not None and rule.until_is_date == timed:
            report.error("S-06", "UNTIL=%s must be %s for %s event" % (
                rule.until_text, "YYYYMMDDTHHMMSSZ (UTC)" if timed else "YYYYMMDD",
                "a timed" if timed else "an all-day"), where=where, line=rec.line_of("rrule"))
    for key in ("exdate", "rdate"):
        for v in rec.fm.get(key) or []:
            pv = M.parse_value(v)
            if pv is not None and M.is_date(pv) == timed:
                report.error("S-06", "%s %s is not the same form as start (%s)" % (
                    key, v, "a datetime" if timed else "a date"), where=where,
                    line=rec.line_of(key))
    if rec.fm.get("exdate") and not M.is_recurring(rec):
        report.error("S-06", "exdate on an event that does not recur (no rrule, no rdate)",
                     where=where, line=rec.line_of("exdate"))
    if M.is_override(rec):
        # S-07 (local part): an override is one instance, not a series of its own
        extra = [k for k in ("rrule", "rdate", "exdate", "uid") if k in rec.fm]
        if extra:
            report.error("S-07", "an override carries no %s — it is one instance of %s and "
                                 "exports under its UID" % (", ".join(extra),
                                                            rec.fm.get("recurrence_of")),
                         where=where)
    elif M.is_recurring(rec) and not report_has(report, where, ("S-03", "S-04", "S-06", "S-05",
                                                                   "F-24", "F-25", "F-26")):
        try:
            series = M.series_of(rec)
        except ValueError:
            series = None
        if series is not None:
            if not series.synchronized():
                report.warn("S-06", "start %s is not produced by its own rule; RFC 5545 counts it "
                                    "as the first instance anyway" % rec.fm["start"],
                            where=where, line=rec.line_of("rrule"))
            for v in rec.fm.get("exdate") or []:
                pv = M.parse_value(v)
                if pv is not None and not series.has_start(pv, include_excluded=True):
                    report.warn("S-06", "exdate %s removes nothing: it is not an instance of "
                                        "this series" % v, where=where, line=rec.line_of("exdate"))
    # S-09 an attendee appears once
    whos = [a.get("who") for a in rec.fm.get("attendees") or [] if isinstance(a, dict)]
    for w in sorted(set(x for x in whos if whos.count(x) > 1)):
        report.error("S-09", "attendee %s is listed %d times" % (w, whos.count(w)), where=where,
                     line=rec.line_of("attendees"),
                     fix="%s uninvite %s %s, then invite once" % (M.CLI, rec.id, w))


def report_has(report, where, invs):
    return any(f.where == where and f.inv in invs and f.severity == R.ERROR
               for f in report.findings)


def check_overrides(ctx, events, report):
    """S-07: an override names a live instance of a recurring master in this calendar."""
    by_id = OrderedDict((e.id, e) for e in events)
    seen = {}
    for o in events:
        if not M.is_override(o):
            continue
        where = ctx.rel_of(o)
        mid = o.fm["recurrence_of"]
        master = by_id.get(mid)
        if master is None:
            continue                                      # F-10 already said so
        if M.is_override(master):
            report.error("S-07", "%s is itself an override; name the recurring event" % mid,
                         where=where, line=o.line_of("recurrence_of"))
            continue
        if not M.is_recurring(master):
            report.error("S-07", "%s does not recur, so it has no instance to override" % mid,
                         where=where, line=o.line_of("recurrence_of"))
            continue
        if o.dir != master.dir:
            report.error("S-07", "an override lives in its master's calendar (%s), not %s"
                         % (master.dir, o.dir), where=where,
                         fix="%s move %s --to %s  (moves the series)" % (M.CLI, mid, o.dir))
        rid = M.parse_value(o.fm.get("recurrence_id"))
        ms = M.parse_value(master.fm.get("start"))
        if rid is None or ms is None:
            continue
        if M.is_date(rid) != M.is_date(ms):
            report.error("S-07", "recurrence_id %s is not the same form as %s's start" % (
                o.fm["recurrence_id"], mid), where=where, line=o.line_of("recurrence_id"))
            continue
        if not M.is_date(rid):
            why = M.offset_problem(o.fm["recurrence_id"], M.zone_of(master))
            if why:
                report.error("S-07", "recurrence_id %s: %s (the master's tz)" % (
                    o.fm["recurrence_id"], why), where=where, line=o.line_of("recurrence_id"))
        try:
            series = M.series_of(master)
        except ValueError:
            continue
        key = series.key(rid)
        if not series.has_start(rid):
            excluded = series.has_start(rid, include_excluded=True)
            report.error("S-07", "recurrence_id %s is %s of %s" % (
                o.fm["recurrence_id"], "an EXCLUDED instance" if excluded else "not an instance",
                mid), where=where, line=o.line_of("recurrence_id"))
        if (mid, key) in seen:
            report.error("S-07", "%s and %s both override the same instance of %s" % (
                seen[(mid, key)], o.id, mid), where=where)
        else:
            seen[(mid, key)] = o.id
        if master.fm.get("status") == "cancelled" and o.fm.get("status") != "cancelled":
            report.warn("S-07", "%s is cancelled but this override of it is %s" % (
                mid, o.fm.get("status")), where=where, fix="%s cancel %s" % (M.CLI, o.id))


def check_uids(ctx, events, report):
    """S-10: a series has one UID — its uid, or <id>@rasa.local when it has none."""
    seen = {}
    for e in events:
        if M.is_override(e):
            continue                                      # exports under its master's UID
        uid = e.fm.get("uid") if isinstance(e.fm.get("uid"), str) else "%s@rasa.local" % e.id
        if uid in seen:
            report.error("S-10", "uid %s names both %s and %s; an .ics round trip would fold them "
                                 "into one event" % (uid, seen[uid], e.id), where=ctx.rel_of(e),
                         line=e.line_of("uid"))
        else:
            seen[uid] = e.id


def check_status_history(ctx, events, rows, report):
    """S-08: the status on disk is the last status=<value> the history recorded (if any)."""
    by_id = R.history_by_id(rows)
    fixes = []
    for e in events:
        last = R.last_status(by_id.get(e.id, []), "status")
        cur = e.fm.get("status")
        if last is not None and isinstance(cur, str) and cur != last:
            report.error("S-08", "status is %s but the history last recorded status=%s (changed "
                                 "by hand?)" % (cur, last), where=ctx.rel_of(e),
                         line=e.line_of("status"),
                         fix="restore status: %s, or record the change: %s check --fix  "
                             "(appends a 'reconcile' line)" % (last, M.CLI), fixable=True)
            fixes.append((e, last))
    return fixes


def main(argv=None, bin_dir=None):
    def _main(argv):
        ap = argparse.ArgumentParser(prog=M.CHECK, description="Validate the calendar "
                                     "against .claude/schedule-rules.md (records-family/1).")
        ap.add_argument("--root", help="project root (default: the project that owns this tool)")
        ap.add_argument("--fix", action="store_true",
                        help="repair the mechanical subset (history reconcile lines); never "
                             "invents a person or a date")
        ap.add_argument("--json", action="store_true", help="machine-readable report")
        ap.add_argument("--quiet", action="store_true", help="errors only")
        a = ap.parse_args(argv)
        ctx = M.Ctx(a.root, bin_dir)
        report = run(ctx, fix=a.fix)
        report.render(as_json=a.json, quiet=a.quiet)
        return report.exit_code()
    return R.run_main(_main, argv)
