---
name: event
description: Put something on the calendar or change it — file an event or a booking, a recurring series, an all-day day off; confirm a hold; move it (one instance or the whole series); cancel it (one instance or all); record an RSVP; invite or uninvite people; move it to another calendar; read or write an .ics calendar file. Writes go through .claude/bin/schedule so the event file, the history line and the content cache change as one act. Use for "/event", "book a call with Acme Tuesday at 2", "put the dentist on the family calendar", "every other Monday at 9", "move tomorrow's standup to 10", "cancel next week's session", "Dana accepted", "invite ops@acme.example", "import this .ics". For reading the calendar — today, the week, free time, clashes — use /agenda.
---

# /event — the calendar, written

You decide **what** goes on the calendar and when; `.claude/bin/schedule`
makes the change. Never write, move or delete an event file by hand — the
tool keeps the history log and the content cache honest, and a hand change
is exactly what `check-schedule` reports as an error.

The law is `.claude/schedule-rules.md`. This skill executes it; if they ever
disagree, the rules win.

## Before the first write in a session

1. Read `schedule/schedule.config.yml`. **If `timezone` is not declared,
   stop**: every writing command will refuse, and so do you. Ask the user
   which IANA timezone the calendar lives in (`America/New_York`,
   `Europe/London`…) and have them declare it — or declare it with their
   explicit say-so. Never pick one because the machine, the user's email or
   a previous event suggests it.
2. Note the declared `calendars`, `types` and `tags` (a non-empty list is a
   closed vocabulary), the `working_hours`, and `default_actor`.
3. Read `.claude/schedule-gate.md`: the booking policy, what "confirmed"
   requires here, and the reminder policy.
4. Know who is writing: `--by <handle>`, or `$RASA_ACTOR` / `default_actor`.
   Never invent a person; if nobody is declared, ask.

## Filing an event

```
.claude/bin/schedule new "Kickoff call with Acme" --start "tue 14:00" --for 30m \
    --type call --account acct-acme --with CARD-0042 --at Zoom --tentative
.claude/bin/schedule new "Dentist" --start "2026-10-14 08:30" --for 45m --in family
.claude/bin/schedule new "Offsite" --start 2026-10-07 --end 2026-10-08     # all-day, the 7th and 8th
.claude/bin/schedule new "Standup" --start "mon 09:00" --for 15m \
    --repeat "FREQ=WEEKLY;BYDAY=MO,WE,FR"
.claude/bin/schedule new "Month-end close" --start "2026-10-30 16:00" --for 1h \
    --repeat "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1"      # last working day
```

- **Say the time back before filing** when the user was vague ("Tuesday" —
  this one or next?). Relative times are resolved once, now, and stored
  absolute.
- **A hold or a real booking?** Use `--tentative` unless the gate's
  standard for "confirmed" is already met. When in doubt, tentative.
- **People:** prefer the contact card (`CARD-…`; look it up with
  `.claude/bin/crm contact find dana` when crm is mounted) over an email.
  Never guess an id.
- **Bookings** carry the gate's required fields — usually a `--type` and,
  for a customer, `--account acct-<slug>`.
- **Another city:** `--tz Europe/Paris` keeps the event in its own zone.
- The tool prints a note when the event overlaps something busy or falls
  outside working hours. Tell the user; don't silently move things.

## Changing an event

```
.claude/bin/schedule confirm EVT-0007                       # the hold is agreed
.claude/bin/schedule reschedule EVT-0007 --start "wed 15:00"
.claude/bin/schedule reschedule EVT-0003 --occurrence 2026-10-19 --start "2026-10-19 10:00"
.claude/bin/schedule cancel EVT-0003 --occurrence 2026-10-26 --note "holiday"
.claude/bin/schedule cancel EVT-0007 --note "customer postponed"
.claude/bin/schedule rsvp EVT-0007 --who CARD-0042 --status accepted
.claude/bin/schedule invite EVT-0007 ops@acme.example --role optional
.claude/bin/schedule uninvite EVT-0007 ops@acme.example
.claude/bin/schedule move EVT-0003 --to work
```

- **One instance or the whole series?** Ask when it is not obvious.
  `--occurrence` touches only that instance: cancelling adds it to the
  series' exceptions; moving files an override event you can change further.
  Without it, the whole series moves or is cancelled.
- **Confirm only by the gate's standard**, and only when the person it binds
  agrees. Cancelled is final — to revive, file a new event.
- **RSVPs record answers people gave.** Never mark someone accepted because
  they probably will.
- Editing a description: edit the file's body, then
  `.claude/bin/schedule touch EVT-0007`. Everything else is a verb.

## Calendar files

```
.claude/bin/schedule import ~/Downloads/invite.ics --into work
.claude/bin/schedule export --in work --from 2026-10-01 --to 2026-12-31 --out work.ics
```

Import is safe to repeat: events already here (same UID) are left alone
unless `--update`. Report what was **skipped** and why — a skipped event is
one the user may still need to enter by hand.

Nothing here sends an invitation or syncs a calendar service. If the user
wants people told, that is a message; say so.

## Finish

Run `.claude/bin/check-schedule` after a batch of changes. Report in one or
two lines what you filed or changed (ids, when, which calendar) and any
overlap or out-of-hours note the tool printed.
