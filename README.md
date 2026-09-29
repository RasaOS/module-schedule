# Rasa · Module · Schedule

**Canonical name:** `rasa.module.schedule`
**Repo / folder:** `module-schedule`
**Kind:** `module` (mounts into a `domain` or a `tenant`)
**Contract:** Element Contract v1.3.0 · records-family/1
**Version:** 0.2.0
**Status:** 0.2.0 built on branch `claude/records-family`; 0.1.3 is the published tag on [RasaOS/module-schedule](https://github.com/RasaOS/module-schedule).

## What this is

The calendar, one event per file:

- **Events** in **calendars** (directories), timed or all-day, each in its
  own IANA timezone — aligned with the iCalendar `VEVENT` (RFC 5545), so
  `.ics` files go in and out without losing meaning.
- **Recurring series** (an RRULE subset: daily, weekly, monthly, yearly;
  "the last Friday", "the last working day"), with cancelled and moved
  instances. Expanded in the event's own wall clock: a 09:00 meeting stays
  at 09:00 through a daylight-saving change.
- **People** (contact cards from `rasa.module.crm`, or email addresses),
  roles and RSVPs; **alarm intents**; **bookings** (a `type` and a customer
  `account`).
- **Reading**: the agenda, free time inside working hours, clashes, due
  alarms.

It refuses one guess: **no event is written until the calendar's home
timezone is declared**.

## The records family

One of four modules built to one standard — **records-family/1** — with
`rasa.module.notes` (notes and decisions), `rasa.module.crm` (the address
book, accounts and sales funnel) and `rasa.module.messages` (email, texts,
chat, calls, voicemail, letters). Same file grammar, same history log, same
validator conventions, and references that resolve across all four when they
are mounted together. The shared core (`records.py`) is byte-identical in
each, and each module's release gate proves it.

## Install

```bash
bin/init /path/to/project
```

Installs `.claude/schedule-rules.md`, `.claude/schemas/schedule/`, the
`/event` and `/agenda` skills, and two programs — `.claude/bin/schedule` and
`.claude/bin/check-schedule` — plus the project-owned `schedule/` calendar and
the `.claude/schedule-gate.md` seam. Pure Python 3 standard library: nothing
else to install, no network, no version control needed.

```bash
# declare the home timezone first: timezone: America/New_York in schedule/schedule.config.yml
.claude/bin/schedule new "Kickoff call" --start "tue 14:00" --for 30m --with jane@acme.example
.claude/bin/schedule new "Standup" --start "mon 09:00" --for 15m --repeat "FREQ=WEEKLY;BYDAY=MO,WE,FR"
.claude/bin/schedule agenda --week
.claude/bin/schedule export --out calendar.ics
.claude/bin/check-schedule
```

## Boundary

Records, not the generation engine. This module stores events and expands
the recurrence they declare; **`rasa.module.scheduler`** computes schedules
from constraints (availability, rosters, assignment) and files the results
here. Calendar-service sync is a Connections concern (canon task SA-031);
`.ics` files are the interchange today.

## Layout

- `content/schedule-rules.md` — the installed law (family conventions + calendar law)
- `content/schemas/` — event and config JSON Schemas
- `content/bin/` — the `schedule` tool, the `check-schedule` validator, the `rasa_schedule` package (with `rrule.py` and `ics.py`)
- `content/skills/` — `/event`, `/agenda`
- `seed/` — the project-owned seam, config, history header and the default calendar placeholder
- `content/BUILD_PLAN.md` — the design record
- `bin/check-manifest` — the release gate (14 checks); `bin/init` — the installer
- `tests/` — the family-core suite (identical in all four modules), the schedule suite and the engine suite
