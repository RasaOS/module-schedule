# CLAUDE.md — `rasa.module.schedule`

Per-repo working contract for Claude sessions opened inside this folder.
Extends `~/.claude/CLAUDE.md` and the workspace `CLAUDE.md` at the workspace
root (the folder holding `canon/` and `elements/` — the `rasa.tenant.rasaos`
tenant's contract); does not override them.

> **There is no identity header here, and none is installed.** Up to 0.1.3
> `bin/init` stamped `.claude/rasa-identity.md`, seeded
> `.claude/rasa-deployment.md`, dropped a kit/ source clone into the consumer
> and shipped `/whoami`, `/sync` and `/promote`. A mounted module is a
> capability a project pulled in; it does not speak for the project, and
> `directory-mirror` overwrote the parent's same-named skills. Removed in
> 0.2.0 on the `rasa.module.tasks` v1.0.0 precedent. Do not reintroduce them.

## What you are when you're in this folder

You are working on **`rasa.module.schedule`** 0.2.0 — a `module`-kind
Element: the calendar. Events (iCalendar `VEVENT`-aligned) in calendars,
recurring series, attendees, alarm intents, bookings, `.ics` in and out —
one record per file. It is one of the four **records-family/1** modules,
built together on 2026-09-28:

| module | records | root |
|---|---|---|
| `rasa.module.notes` | NOTE, DEC | `notes/` |
| `rasa.module.schedule` (this) | EVT | `schedule/` |
| `rasa.module.crm` | CARD, acct-, LEAD | `crm/` |
| `rasa.module.messages` | THR, MSG | `messages/` |

## The load-bearing ideas

1. **The family core is shared, byte for byte.**
   `content/bin/rasa_schedule/records.py` and the family block in
   `content/schedule-rules.md` (between `<!-- BEGIN records-family/1 -->` and
   `<!-- END … -->`) are identical in all four modules. `FAMILY` records
   their hashes; `bin/check-manifest` check 10 proves this module matches its
   `FAMILY` and that every sibling found on disk carries the same `FAMILY`.
   **Never edit the core or the family block in one module alone.** Module
   needs go in module files — e.g. the `rrule` and `cal-address` formats are
   registered from `model.py` with `R.register_format`, not added to the core.
   `tests/test_records_core.py` is shared the same way.
2. **The directory tells you which calendar; the tool is the only writer.**
   Every change goes through `.claude/bin/schedule`, which writes the event,
   appends `schedule/history.tsv` and refreshes the content cache as one act.
   Status changes are history tokens (`status=tentative` →
   `status=confirmed`) and the validator holds the file to the last one (S-08).
3. **Time is stored unambiguously and expanded in the wall clock.** Timed
   values are RFC 3339 with the offset of the event's IANA `tz` at that
   instant (S-04); all-day ends are exclusive. `rrule.py` expands in the
   event's local wall clock and localizes each instance (RFC 5545 §3.3.5 for
   gaps). Do not "simplify" expansion to UTC arithmetic — it breaks every
   recurring event at each daylight-saving change, and the DST tests exist
   to catch exactly that.
4. **One refused inference: the home timezone.** Every event-writing verb
   hard-stops until `timezone` is declared in `schedule/schedule.config.yml`.
   Reads work in UTC and say so.
5. **Records, not the engine.** This module stores events and expands the
   recurrence they declare; `conflicts` only reports. Generating events from
   constraints (availability, rosters, assignment) is
   `rasa.module.scheduler`'s — a soft sibling, never `requires.elements[]`.
   If you find yourself writing a solver here, stop.
6. **No network, ever.** `.ics` files are the interchange. Sync with a
   calendar service is Connections (canon task SA-031), not this module.

## Source of truth

- **`canon/` at the workspace root** — authoritative; ELEMENT_CONTRACT §2
  (the `module` kind), §7 (install policies), §8 (the vocabulary lock).
  Fetch it before citing it. Do not cite canon task numbers you have not
  read (0.1.x wrongly cited "SA-032" for the account hub).
- **`content/schedule-rules.md`** — the installed law; every rule is an
  invariant id or "judgement".
- **`content/schemas/*.schema.json`** — the field law, evaluated by the
  validator.
- **`content/BUILD_PLAN.md`** — the design record, the Booking → Event
  mapping and the invariant map.
- **`rasa.json`** — the manifest; must pass `schema/bin/validate`.

## Don'ts

- **Don't open the network, start a process, or touch version control from
  anything under `content/bin/`.** Check 11 fails the gate. Interop is files.
- **Don't let engineering vocabulary into anything that installs.** A firm, a
  clinic and a novelist read these files; check 9 enforces it. Author-time
  docs (`content/BUILD_PLAN.md`, `content/README.md`) are opt-in and exempt.
- **Don't claim paths a parent owns** — no `CLAUDE.md` seed, no identity
  file, no skill outside `event` / `agenda`, no kit/ clone.
- **Don't add a field without adding it to the schema, `x-key-order`, the
  rules table, the `.ics` mapping (both directions) and a test.**
- **Don't edit `rasa.module.scheduler` from here.** Its rules text still
  describes the pre-0.2.0 boundary; aligning it is its own change.
- **Don't `bin/init` this Element into itself.** `content/` is the source.
- **Don't push without the owner's go-ahead.** Local branch + commit only.

## How a version bump works

Pre-1.0 (0.x): a minor may change a record shape, but only with a
CHANGELOG entry that says what a calendar must do (or that no calendar exists
yet). From 1.0.0, strict semver as in `rasa.module.tasks`.

1. Edit `VERSION`, `rasa.json#version`, `content/bin/rasa_schedule/model.py`
   `VERSION`, and README's `**Version:**` line together.
2. Write the CHANGELOG entry — honest, including what was not done.
3. If `rasa.json` changed, update `content/README.md`'s table.
4. If the change touches `records.py` or the family block: make it in all four
   modules, `bin/check-manifest --stamp-family` in each.
5. `bin/check-manifest` — all 14 checks GREEN, check 3 "canonical validator
   PASS" (point `RASA_SCHEMA_DIR` at a `RasaOS/schema` checkout whose `.venv`
   has `jsonschema`).
6. Commit + tag `v<version>` on a branch; update the workspace
   `elements/REGISTRY.md` and `elements/CHANGELOG.md` (track 2).
