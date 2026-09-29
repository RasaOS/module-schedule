# CHANGELOG — `rasa.module.schedule`

Reverse-chronological. Each entry is a version bump.

---

## 0.2.0 — 2026-09-28 — the calendar: Booking folded into the iCalendar Event (records-family/1)

**Breaking.** The record changes from a `BKG-NNN` entry in one
`schedule/SCHEDULE.md` ledger to one `EVT-nnnn` file per event under
`schedule/<calendar>/`. **No migration tool ships, because nothing needs
one:** no project has installed 0.1.x (every `rasa.lock.json` and
`rasa.json` on the workspace volume and under the home directory was
searched on 2026-09-28 — none declares or pins this module).

Owner direction, 2026-09-28: *"we need modules for each of the following…
notes, calendar events, messages, contacts — as much structure and
organization as we can get."* Calendar events were **folded into this
module** rather than a new one: the Booking becomes the RFC 5545-aligned
Event, and a booking is simply an event with a `type` and an `account`.
Built together with `rasa.module.notes` 0.2.0, `rasa.module.crm` 0.2.0 and
the new `rasa.module.messages` 0.1.0 as one family, to the
`rasa.module.tasks` v1.0.0 standard.

### Family core 1.0.1

Ships `records.py` **1.0.1**, byte-identical in notes, schedule, crm and
messages. Two defects were found while the family was built, and fixed in
all four at once rather than worked around in one:

- a quoted flow-map value holding `,` `[` `]` `{` `}` (a street "Suite 5,
  Floor 2", a name "Doe, Jane") was written but could not be read back —
  found independently by the crm and messages builds;
- a file too broken to parse was also reported as deleted (F-17); it is now
  reported only for what is wrong with it.

Every write path now proves the rendered record reads back exactly as
written (`R.verify_roundtrip`) before it touches the disk. `bin/init` never
copies bytecode, and the release gate fails if any sits under `content/` or
`seed/`. Integration run 2026-09-29: all four family modules plus
`rasa.module.tasks` installed into one project, cross-linked records, every
validator clean, a hand-deleted contact caught by its referrers.

### Booking → Event

| 0.1.x Booking | 0.2.0 Event |
|---|---|
| `BKG-NNN` in `schedule/SCHEDULE.md` | `EVT-nnnn` in `schedule/<calendar>/EVT-nnnn-<slug>.md` |
| `title` | the H1 (SUMMARY); the rest of the body is the description |
| `status` tentative / confirmed / cancelled | kept, and changed only by `schedule confirm` / `cancel`, logged as `status=` tokens |
| `status` done | **derived**: confirmed and ended — never stored |
| `start`, `end` (end optional) | `start`, `end` both required, same form; timed values carry the offset of `tz` at that instant |
| `all_day: true` | **derived** from the value form: dates, with an **exclusive** end (RFC 5545) |
| `reminder` (absolute or `-1h`) | `alarms: [{trigger, action}]` — VALARM-shaped intents, ISO 8601 offsets |
| `attendees` (freeform names) | `[{who, role, rsvp}]` — `who` a contact card or `mailto:` — plus `organizer` |
| `account: @acct-<slug>` | `account: acct-<slug>` (bare id; `@acct-<slug>` in prose still reads as the reference) |
| `type` from the gate's prose list | `type`, declared in `schedule/schedule.config.yml` `types` |
| `notes` | the body |
| working hours / timezone / types in `.claude/schedule-gate.md` | machine half moved to `schedule/schedule.config.yml`; the gate keeps the judgement |

### Added

- **Events** with calendars (directories), timed and all-day forms, an IANA
  `tz` per event, location, type, account, organizer, attendees with
  roles and RSVPs, alarm intents, transparency, class, tags, url, uid.
- **Recurrence, stored and expanded** (`rrule.py`): RRULE subset FREQ
  DAILY/WEEKLY/MONTHLY/YEARLY, INTERVAL, COUNT xor UNTIL, BYDAY with ±
  ordinals, BYMONTHDAY ±, BYMONTH, BYSETPOS, WKST; EXDATE; RDATE; one-instance
  overrides (`recurrence_of` + `recurrence_id`). Expansion runs in the
  event's wall clock, so a weekly 09:00 New York meeting stays at 09:00
  across 2026-11-01; a spring-forward-gap instance is read with the offset
  before the gap (RFC 5545 §3.3.5); expansion is window-bounded with a hard
  ceiling. Checked against the RFC's own worked examples.
- **`.ics` import and export** (`ics.py`): folding at 75 octets, escaping,
  CRLF, TZID/UTC/DATE forms, generated VTIMEZONE (the zone's yearly rule
  when regular, else every transition listed), RRULE/EXDATE/RDATE/
  RECURRENCE-ID, ATTENDEE/ORGANIZER with CN/ROLE/PARTSTAT and the card id in
  `X-RASA-REF`, VALARM, TRANSP, CLASS, CATEGORIES, URL. Import unfolds,
  unescapes, reads floating times in the home timezone, accepts DURATION,
  maps common Windows zone names, and is idempotent by UID (`--update` to
  refresh). What cannot be kept faithfully is skipped with its reason.
- **Two programs** — `.claude/bin/schedule` (10 write verbs: new, confirm,
  cancel, reschedule, rsvp, invite, uninvite, move, touch, import; 10 read
  verbs: agenda, free, conflicts, alarms, show, list, calendars, export,
  history, check) and `.claude/bin/check-schedule` (F-01…F-27 + S-01…S-10;
  `--fix` appends reconcile lines for hand moves and hand status edits, and
  never invents a person or a date).
- **The hard-stop**: every command that writes an event refuses until
  `timezone` is declared; reads work in UTC and say so.
- **JSON Schemas** for the event and the config under
  `.claude/schemas/schedule/`, with the module's `rrule` and `cal-address`
  formats registered on the family evaluator.
- **Skills** `/event` (write) and `/agenda` (read).
- **Release gate** — `bin/check-manifest` runs the 14 family checks; the
  test suite covers every verb, every refusal, every S-invariant, DST,
  RFC examples, the .ics round trip and an install smoke.

### Changed

- **The boundary with `rasa.module.scheduler` moves.** 0.1.x said recurrence
  and conflict detection were the scheduler's. Now this module **stores and
  expands the recurrence an event declares** and **reports** overlaps;
  the scheduler still **generates** events from constraints (availability,
  assignment, resolving clashes) and files them here. The scheduler's own
  rules text still describes the old line — flagged as a follow-up, not
  edited here.
- The gate seam `.claude/schedule-gate.md` is now judgement only (working
  hours intent, booking policy, what "confirmed" requires, reminder
  policy); its machine half moved into `schedule/schedule.config.yml`.
- The account hub is described without a canon task number: 0.1.x cited
  "SA-032 — engagement-hub primitive", which is not that task. The
  account record lives in `rasa.module.crm`.
- Permissions add `shell:exec` (the installed programs are run).

### Removed

- `schedule/SCHEDULE.md` (the single-file ledger).
- The `/sync`, `/promote` and `/whoami` skills, the kit/ source clone in the
  consumer tree, the `.claude/rasa-identity.md` stamp and the
  `.claude/rasa-deployment.md` seed — on the `rasa.module.tasks` v1.0.0
  precedent: a mounted module must not claim skill names or identity files
  a parent owns.
- The deferred `/book`, `/schedule`, `/remind` skill plan — replaced by
  `/event` and `/agenda` (`/schedule` would have shadowed the tool's name).

### Not done

- No calendar-service sync (Connections, canon task SA-031) — by design.
- VTIMEZONE is generated, not read: an imported file's own zone
  definitions are ignored in favour of this machine's zone data.
- No free/busy (`VFREEBUSY`), no tasks (`VTODO`), no `RANGE=THISANDFUTURE`,
  no RDATE periods.

## 0.1.3 — 2026-07-09

### Element identity layer (canon SA-025)

- Added `rasa.identity` ("the RasaOS module for scheduling"); `bin/init` generates `.claude/rasa-identity.md` from it every install + stamps project-owned `.claude/rasa-deployment.md`; ships `/whoami`; CLAUDE.md "Who you are" header.

## 0.1.2 — 2026-07-09

### Added generic `/sync` + `/promote` + `/kit`-aware `bin/init` (canon SA-024)

- `bin/init` now clones the Element source into `<project>/kit/<element>/`; `/sync` smart-pulls upstream, `/promote` smart-pushes local edits back upstream (both directory-mirror → installed into consumers).

## 0.1.1 — 2026-07-09

### `parent_kind` → `[domain, tenant]` (canon SA-023)

- The `orchestrator` kind was folded into `tenant`; this module now mounts into a tenant or a domain (`requires.parent_kind: ["domain", "tenant"]`, was `["domain", "orchestrator"]`).

## 0.1.0 — 2026-07-05

Initial shell — spine + spec + adapter seam + ledger template; skills
deferred per extract-after-proof; account-handle spine threaded.

The **bookings-as-records** module (the calendar face), one of six
business-ops shells. Ships:

- **`content/schedule-rules.md`** — the portable spine: the **Booking**
  record (id, account?, title, type, start, end, all_day, location,
  attendees, status, reminder, notes), the `tentative → confirmed → done |
  cancelled` lifecycle (cancel-over-delete; the human confirms), the
  date-management discipline (absolute ISO-8601 timezone-qualified datetimes;
  relative-resolved-at-capture; duration = end − start), and the boundaries.
- **`content/README.md`** + **`content/BUILD_PLAN.md`** — the author-time
  spec: entity model, lifecycle, the seam, the deferred skills (M-1..M-3),
  the soft cross-references, and the honest-scope deferral.
- **`seed/schedule-gate.md.template`** — the adapter seam (working hours,
  timezone, booking types, reminder policy); placeholder-free, honest
  defaults + examples.
- **`seed/schedule/SCHEDULE.md.template`** — the live, project-owned booking
  ledger with example rows + a legend.

**Account spine.** Every Booking references its customer by the shared
`@acct-<slug>` handle (optional here — internal bookings omit it), the same
handle `leads` / `contracts` / `invoices` / `field-log` use. No accounts
registry seeded — the account hub is canon task SA-032.

**Boundaries.** Owns the records, NOT the generation engine — availability /
recurrence / conflict resolution is `rasa.module.scheduler` (soft ref).
External calendar sync (Google/Outlook/ICS) is a design-only Connections
(SA-031) reference, not implemented. Reminder delivery is out of scope
(records intent only).

**Deferred (extract-after-proof).** The `/book`, `/schedule`, `/remind`
skills are NOT built — gated on a real consumer declaring the module in its
`requires.elements[]` (the `module.tasks` precedent).

Forked from `rasa.module.core`; stripped the domain-core scaffold
(SHAPE.md / agents / rules / skills / output-style-enforcement, the
CLAUDE + output-style seed templates). `bin/check-manifest` GREEN.
