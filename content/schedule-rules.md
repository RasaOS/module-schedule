# Schedule rules — `rasa.module.schedule` 0.2.0

The law for everything under `schedule/`: the calendar — events in
calendars, recurring series, attendees, alarms, and the bookings a business
makes with its customers. **Read this file before putting anything on the
calendar, moving or cancelling it, answering "what's on this week?", or
reading a calendar file in or out.**

This file is **Element-owned** — it is replaced on upgrade. It deliberately
does not decide the things that vary from project to project:

| seam | owner | holds |
|---|---|---|
| `.claude/schedule-gate.md` | the project | working-hours intent, booking policy, reminder policy, what "confirmed" requires (judgement) |
| `schedule/schedule.config.yml` | the project | the home timezone, the calendars, booking types, tags, working hours, default alarms, actors (checked) |

**Every command that writes an event hard-stops until `timezone` is
declared** in the config. "Tomorrow at 9" means nothing until the calendar
knows whose 9 o'clock it is, and guessing it is the one inference this
module refuses to make. Reading works without it — in UTC, and it says so.

Two programs, installed at `.claude/bin/`:

- **`schedule <verb>`** — the only sanctioned way to change the calendar.
- **`check-schedule [--fix]`** — the enforcement. Run it before you call
  anything finished.

<!-- BEGIN records-family/1 -->
## The family conventions — records-family/1

This module is one of four that share one way of keeping records:
`rasa.module.notes` (notes + decisions), `rasa.module.schedule` (the
calendar), `rasa.module.crm` (the address book, accounts, the sales funnel) and
`rasa.module.messages` (every kind of message). This section is **identical
in all four rules files**; each module's own law follows it. The shared code
that enforces it (`records.py`) is identical in all four as well, and each
module's own gate (`bin/check-manifest`) proves both.

Rules marked **F-nn** are checked by the validator under that id. Rules
marked **judgement** are for a person; no machine can settle them.

### One module, one root

Each module owns one directory at the project root — `notes/`, `schedule/`,
`crm/`, `messages/` — and writes nothing outside it except its installed
surface under `.claude/`. Inside a root, `history.tsv`,
`<module>.config.yml`, `.state/` and `_archive/` are reserved.

### One record, one file

- A record is one UTF-8, LF, newline-terminated `.md` file (**F-01**):
  frontmatter between two `---` lines, then a markdown body.
- The filename is `<ID>-<slug>.md` (or exactly `<ID>.md` for a record type
  without a title) (**F-02**). The slug is lower-case words joined by `-`,
  at most 60 characters, and cosmetic: nothing ever joins on it.
- The id prefix says what the record is, and it must belong to this module
  (**F-03**).
- **The title is the H1.** Exactly one `# ` line, and it is the first
  non-blank line of the body (**F-04**). There is no `title:` key.
- **One fact, one home.** A fact is stored twice only when it is immutable
  and machine-written. Anything derivable — backlinks, "superseded", "past",
  "needs reply", an account's contacts — is computed, never stored.

### The frontmatter grammar — a strict subset of YAML

Any YAML tool can read these files; the validator accepts only this subset
and names the line it rejects (**F-05**).

```yaml
---
# comments are whole lines
id: CARD-0042
tags: [family, climbing]
name: {given: Jane, family: Doe}
email:
  - {label: work, value: jane@acme.com, pref: true}
x-source_system: legacy-crm
---
```

- Keys are lower-case (`a-z 0-9 _`); `x-<name>` is the extension namespace,
  kept verbatim and never interpreted. Any other key the record type does not
  define is an error (**F-06**). A key appears once (**F-07**).
- A value is a scalar, a flow list `[a, b]`, a flow map `{k: v}`, or a block
  list of scalars or flow maps (`  - ` two spaces, dash, space). Nothing
  nests deeper. No null, no `~`, no anchors, no multi-line values, no comment
  after a value. **To say nothing, omit the key.**
- Every value is read as text; the record type's JSON Schema says what it
  must look like. The tools write keys in the schema's order and quote a
  value whenever another YAML reader could misread it.

### Ids and references

- Every record has one id, never reused and never renumbered (**F-08**
  unique, **F-09** grammar). Ids are `PREFIX-NNNN` (four digits or more);
  the one exception is the account, keyed `acct-<slug>`.

  | prefix | record | module |
  |---|---|---|
  | `NOTE`, `DEC` | note, decision | notes |
  | `EVT` | event | schedule |
  | `CARD`, `acct-<slug>`, `LEAD` | contact card, account, lead | crm |
  | `THR`, `MSG` | thread, message | messages |
  | `TASK` | task (read, never written) | `rasa.module.tasks` |

- **Ids are the only join key.** In frontmatter, a reference is a bare id
  (`about: [CARD-0042]`). In a body, it is a wiki-link `[[CARD-0042]]` or
  `[[CARD-0042|Jane]]`; `@acct-<slug>` in prose also names an account.
- References resolve across the whole family. A frontmatter reference into a
  mounted module that names no record is an error (**F-10**); a body link
  that names no record is a warning (**F-11**); a reference into a module
  that is not mounted here is unverifiable and only noted (**F-12**). No
  module ever requires another.

### The history log — `<root>/history.tsv`

```
at	id	verb	from	to	actor	note
2026-09-28T14:03:11Z	NOTE-0001	new	-	inbox	chazz
2026-09-28T14:09:40Z	NOTE-0001	move	inbox	work	chazz
```

- Seven tab-separated columns under that exact header (**F-13**); `at` is a
  UTC stamp and never runs backwards (**F-14**).
- `from` and `to` are the record's place (its directory inside the root) or a
  `key=value` status, or `-`.
- Every record on disk was filed by a `new` or `import` line (**F-15**), and
  sits where its last place line says (**F-16**). A filed id whose file is
  gone is reported (**F-17**); its number is never issued again.
- Only the tools append to it. **Never edit it by hand.** `check --fix`
  repairs F-15/F-16 with a `reconcile` line by `unknown`; it never invents
  a person or a date.

### `updated` is a fact

The tools keep a cache of each record's content in `<root>/.state/` (it has
its own `.gitignore`). A record whose content changed while `updated` did
not is an error (**F-18**) — run `<tool> touch <ID>`. Some records are
**frozen** (a ratified decision; a message once sent or received): changing
their content at all is an error (**F-19**). Frozen records are superseded
or followed by a new record, never rewritten.

### Archive, never delete

The tools never delete a record. `archive` moves it under `_archive/` and
`restore` brings it back; records with a lifecycle end in a terminal state
instead. Deleting by hand is detected (**F-17**). **Judgement:** a person
may still choose to erase personal data for a legal or privacy reason — do
it deliberately, outside the tools, and say so in the project's own record.

### Configuration — `<root>/<module>.config.yml`

- Same grammar; `schema: rasa.module.<module>/1` names the ledger format;
  unknown keys and malformed values are errors (**F-20**). A project with no
  config is valid, except for the one command behind the module's hard-stop.
- **Declare to constrain.** Every vocabulary — tags, types, notebooks,
  calendars, groups, stages, channels, labels — follows one rule: absent or
  `[]` means free (only the grammar is checked); a non-empty list is closed,
  and anything undeclared is an error (**F-21**).
- `actors` (declare to constrain) and `default_actor` are common to all four.

### Actors, dates and times

- Every `created_by` and every history actor is a handle
  (`^[a-z0-9][a-z0-9._-]{0,31}$`) or `unknown` (**F-22**). The tools take
  `--by`, else `$RASA_ACTOR`, else `default_actor`, else they refuse —
  attribution is never invented.
- `created` and `updated` are real `YYYY-MM-DD` dates, never in the future,
  and `updated` is never before `created` (**F-23**).
- A moment is RFC 3339 **with an offset** (`2026-09-28T14:00:00-04:00`),
  never a bare local time (**F-24**). A timezone is an IANA name that
  resolves (**F-25**).
- Relative input — `today`, `tomorrow`, `+3d`, `fri 9am` — is resolved when
  it is captured and stored absolute.
- Every other field obeys its record type's JSON Schema, installed under
  `.claude/schemas/<module>/` (**F-26**).
- A `.md` file inside a root that is not a record is listed once and left
  alone (**F-27**).

### The tools

- Two programs per module under `.claude/bin/`: the tool (`notes`,
  `schedule`, `crm`, `messages`) and its validator (`check-notes`, …).
  Pure Python standard library: no network, no version control, nothing to
  install.
- **Every change goes through the tool.** One command validates, writes the
  record atomically, appends the history line and refreshes the cache — one
  act, under a lock. A refused command writes nothing and exits 1; an
  unusable environment exits 2. `--dry-run` shows what would happen;
  `--json` gives machine output.
- The validator exits 0 when there are no errors (warnings allowed). Run it
  before calling anything finished.

### The outside world

These records hold personal data about other people. **No tool in this
family opens a network connection, sends anything, or syncs anything** — each
module's gate refuses to ship one that tries. Moving data in and out is done with files
(`.ics`, `.vcf`, `.eml`, mbox, SMS backup XML). Sending and syncing belong
to Connections (canon task SA-031), not to this family. **Judgement:**
record about people only what the project's seam allows.
<!-- END records-family/1 -->

## 1. What this module keeps

One record: the **event**, aligned with the iCalendar `VEVENT` (RFC 5545)
so that a calendar file from any other program can come in and go out
without losing its meaning. A business booking — a call, a site visit, an
appointment with a customer — is an event with a `type` and an `account`;
there is no separate booking record.

```
schedule/
  schedule.config.yml    what the project declares
  history.tsv            every change, one line each
  main/                  the default calendar
    EVT-0001-kickoff-call.md
  family/                any other calendar — one directory each
    EVT-0002-dentist.md
```

**Records, not an engine.** This module stores events and **expands the
recurrence they declare** so a person can read the calendar. It does not
decide when things *should* happen: availability solving, generating a
roster of visits from constraints, assigning people or rooms, and resolving
clashes belong to `rasa.module.scheduler`, which writes its results here as
ordinary events. `schedule conflicts` *reports* overlaps; it never moves
anything — what to move is *judgement* (§10, §13).

## 2. Calendars

- **A calendar is a directory** directly under `schedule/`; there is no
  `calendar:` key. Its id is lower-case words joined by `-` (`work`,
  `family`, `site-visits`), one level only. Every event lives in one — never
  at the top of `schedule/`, never nested, never under `_archive/` or
  `.state/` (**S-01**).
- If `calendars` is declared in the config, events may live only in the
  declared ones (**S-02**), and `default_calendar` must be one of them
  (**F-20**). Otherwise calendars appear as you file into them.
- `default_calendar` (default `main`) is where `schedule new` files an event
  given no `--in` (**F-20** when it names an undeclared calendar). A
  declared calendar may carry a display `name` and a `color`; both are
  presentation only.
- **This calendar keeps no archive.** An event that will not happen ends as
  `cancelled` and stays where it is; the record that it was planned is the
  point (**S-01**).

## 3. The event

```yaml
---
id: EVT-0007
created: 2026-09-28
created_by: chazz
updated: 2026-09-30
status: confirmed
start: 2026-10-05T09:00:00-04:00
end: 2026-10-05T09:30:00-04:00
tz: America/New_York
location: Zoom
type: call
account: acct-acme
organizer: CARD-0001
attendees:
  - {who: CARD-0042, role: required, rsvp: accepted}
  - {who: mailto:ops@acme.example, name: Acme Ops, role: optional, rsvp: needs-action}
alarms:
  - {trigger: -PT15M, action: display}
---

# Kickoff call with Acme

Agenda: scope for the two sites; pricing is open.
```

| key | required | what it is (iCalendar) |
|---|---|---|
| `id` | yes | `EVT-nnnn`, minted by `schedule new` / `schedule import` |
| `created`, `created_by`, `updated` | yes | bookkeeping; the tools write them |
| `status` | yes | `tentative` · `confirmed` · `cancelled` (STATUS) — §6 |
| `start`, `end` | yes | DTSTART / DTEND — §4 |
| `tz` | when timed | the IANA timezone the event lives in (**F-26**, **F-25**) |
| `location` | no | LOCATION: a place, an address, a link |
| `type` | no | the booking type; declare `types` to constrain (**F-21**) |
| `account` | no | `acct-<slug>`, the customer the booking is for — §9 |
| `organizer` | no | ORGANIZER: `CARD-nnnn` or `mailto:` — §7 |
| `attendees` | no | ATTENDEE list — §7 |
| `rrule`, `exdate`, `rdate` | no | the recurrence — §5 |
| `recurrence_of`, `recurrence_id` | together | an override of one instance — §5 (**F-26**) |
| `alarms` | no | VALARM intents — §8 |
| `transparency` | no | TRANSP: `free` never blocks time; absent means busy |
| `class` | no | CLASS: `public` · `private` · `confidential` |
| `tags` | no | CATEGORIES; declare `tags` to constrain (**F-21**) |
| `url` | no | URL |
| `uid` | no | the outside UID, kept so a file round trip is idempotent — §11 |

- **The title is the H1** (SUMMARY) (**F-04**); the rest of the body is
  the description (DESCRIPTION). Agendas, notes and links go there.
- **Derived, never stored:** all-day (from the form of `start`), "past",
  "happening now", and "done" (a confirmed event that has ended). There is
  no `all_day`, `done` or `duration` key — one fact, one home (**F-06**).

## 4. Time

- **Timed events** store `start` and `end` as RFC 3339 **with the offset in
  force in `tz` at that instant** (**F-24**, **S-04**). `2026-10-05T09:00:00-04:00`
  with `tz: America/New_York` is right; `-05:00` on that date is an error,
  because New York is on daylight time then. The offset makes every stored
  moment unambiguous to any reader; `tz` says how the event recurs and how it
  shows.
- **All-day events** store `start` and `end` as dates, and **`end` is
  exclusive** (RFC 5545): a one-day event on 2026-10-01 has
  `end: 2026-10-02`; a three-day conference from the 1st through the 3rd has
  `end: 2026-10-04` (**S-03**). `tz` is optional on an all-day event. On
  the command line, `--end` for an all-day event names the **last** day and
  the tool stores the day after.
- `start` and `end` have the same form, and the event ends after it starts
  (**S-03**). There is no zero-length event; a moment worth noting is
  given a length.
- **The home timezone is the hard-stop.** Every writing command refuses
  until `timezone` is declared — *judgement* about whose clock it is belongs
  to the project, and once declared it must resolve (**F-20**). An event in
  another city keeps its own `tz` (`schedule new --tz Europe/Paris`).
- **Relative input is resolved when it is captured** — `tomorrow 2pm`,
  `fri 9am`, `+3d` — and stored absolute (**F-24**). A time that does not
  exist on that day (inside a daylight-saving gap) is **refused** at
  capture: pick another time.
- **Length.** `--for 30m` or `--end`; with neither, a timed event lasts one
  hour and an all-day event one day, and the tool says so. Length is
  `end − start`; it is never stored twice (**F-06**).

## 5. Recurrence

A recurring event is one record — the **series** — whose `rrule` says how it
repeats. The instances are computed, never stored.

- `rrule` is the RFC 5545 subset this module expands (**S-05**):
  `FREQ` = `DAILY` · `WEEKLY` · `MONTHLY` · `YEARLY`; `INTERVAL`; `COUNT`
  **or** `UNTIL` (never both); `BYDAY` (`MO`…`SU`, and for `MONTHLY` /
  `YEARLY` an ordinal: `1MO` the first Monday, `-1FR` the last Friday);
  `BYMONTHDAY` (`1`…`31`, `-1` the last day); `BYMONTH`; `BYSETPOS`
  (`-1` with `BYDAY=MO,TU,WE,TH,FR` = the last working day); `WKST`.
  Anything else — hourly rules, `BYHOUR`, `BYWEEKNO`, `BYYEARDAY` — is
  refused, never half-understood.
- `UNTIL` is a date (`20261231`) for an all-day series and a UTC moment
  (`20261231T235959Z`) for a timed one (**S-06**). On the command line
  `--repeat "FREQ=WEEKLY;UNTIL=2026-12-31"` is accepted and stored in the
  right form (the end of that day, in the event's zone).
- **The start is the first instance**, and counts toward `COUNT`, even when
  the rule would not produce it (RFC 5545). When it would not, the
  validator warns (**S-06**): the series probably does not mean what it says.
- **Expansion follows the wall clock of `tz`** (**S-04** keeps every
  stored offset true to it). A weekly 09:00 meeting in New York stays at
  09:00 local on both sides of a daylight-saving change; its UTC moment
  moves by an hour. An instance that would fall in a spring-forward gap is
  read with the offset in force before the gap, so a 02:30 instance lands at
  03:30 (RFC 5545 §3.3.5); an instance in the repeated fall-back hour is the
  first of the two.
- `exdate` removes instances and `rdate` adds them; both use the same form
  as `start` and carry the same offsets (**S-06**, **S-04**). `exdate`
  belongs only on an event that recurs (**S-06**). An `exdate` that removes
  nothing is warned about (**S-06**).
- **Cancelling one instance** (`schedule cancel ID --occurrence WHEN`) adds
  it to the series' `exdate` (**S-06**). The instance is gone from the
  calendar; the history line records which one and why.
- **Moving one instance** (`schedule reschedule ID --occurrence WHEN
  --start …`) files an **override**: a separate event with
  `recurrence_of: EVT-…` and `recurrence_id:` = the original start of the
  instance it replaces. It copies the series' details and can then be
  changed, confirmed, cancelled or given its own description like any
  event. An override (**S-07**):
  - names a recurring event in this calendar that is not itself an override;
  - names a live instance of it — not one already excluded — using the same
    form, and the series' own offset;
  - is the only override of that instance;
  - lives in its series' calendar, and moves with it;
  - carries no `rrule`, `rdate`, `exdate` or `uid` of its own — it exports
    under its series' UID.
- **Moving a whole series** shifts its `exdate`, `rdate` and overrides by
  the same wall-clock amount; if any of them would no longer land on an
  instance, the tool refuses and names them (**S-06**, **S-07**). A series
  keeps its form (timed or all-day) and its timezone for life; to change
  either, cancel it and file a new one — *judgement* which is meant.
- **Expansion is bounded.** Every read asks for a window, and no series
  expands past 5,000 instances or 50,000 periods in one read; one that hits
  the ceiling says so instead of pretending to be complete — *judgement*:
  narrow the window rather than report a partial answer as whole.

## 6. Status

```
tentative ──schedule confirm──▶ confirmed
    │                               │
    └────────schedule cancel────────┴──▶ cancelled   (final)
```

- `tentative` is a hold — pencilled in, not agreed. `confirmed` is agreed.
  `cancelled` is final: the tool refuses to confirm, reschedule or re-cancel a
  cancelled event, and every status change is on the record (**S-08**);
  *judgement*: file a new event rather than revive an old one by hand.
- `schedule new` files `confirmed` unless `--tentative` is given.
  **What "confirmed" requires is the project's call** — *judgement*, stated
  in `.claude/schedule-gate.md` (for example: the customer agreed in
  writing). Confirm only when it is met, and let the person it binds say so.
- Status changes go through `confirm` and `cancel`, each logged as
  `status=<old>` → `status=<new>`. **The status on disk equals the last
  status the history recorded** for that event, when it recorded one
  (**S-08**). A hand edit of `status` is caught; `check --fix` records it
  as a `reconcile` line by `unknown` rather than guessing who made it.
- Cancelling a series cancels its overrides with it, one history line each.
  An override left live under a cancelled series is warned about (**S-07**).
- "Done", "past" and "happening now" are read from the clock, never written.
  A confirmed event that has ended is done; a tentative one that has ended
  simply never happened — *judgement* whether to cancel it for the record.

## 7. People

- `organizer` and each attendee's `who` is a **contact card** (`CARD-nnnn`,
  from `rasa.module.crm`) or `mailto:<address>`. A card is checked against
  `crm/` when crm is mounted (**F-10**) and is unverifiable but allowed when
  it is not (**F-12**). Prefer the card: it is the one home of that person's
  name and address.
- An attendee is `{who, role, rsvp}`: `role` is `chair` · `required` ·
  `optional` · `non-participant`; `rsvp` is `needs-action` · `accepted` ·
  `declined` · `tentative` · `delegated`. A `mailto:` attendee may carry a
  display `name`; a card never does — the card has one (**F-26**).
- Each person appears once in `attendees` (**S-09**).
- `schedule invite` / `uninvite` change the list; `schedule rsvp` records an
  answer the person actually gave — *judgement*: never record an answer
  nobody gave.
- **Nothing is sent** (the family conventions, "The outside world").
  Inviting someone here records the intent; telling them is a message
  (`rasa.module.messages`) or a person's job — *judgement*.

## 8. Alarms

- `alarms` is a list of `{trigger, action}`: `trigger` is an ISO 8601
  offset from the start (`-PT15M`, `-P1D`) or an absolute moment; `action`
  is `display` or `audio` (**F-26**). On the command line `--alarm 15m`
  (or `1d`, `15m before`) means before the start, `--alarm "10m after"`
  after it, and an exact ISO offset is written `--alarm=-PT15M`.
- **An alarm is an intent. This module delivers nothing.** `schedule alarms
  --from … --to …` lists what is due in a window, so something else — a
  person, a scheduled job, a phone — can act on it.
- `default_alarms` in the config are added to every new event unless
  `--alarm` or `--no-alarm` is given. Which events deserve which alarms is
  the project's reminder policy — *judgement*, in the gate.

## 9. Bookings: types and accounts

- A **booking** is an event with a `type` (declare `types` to constrain,
  **F-21**) and, when it is for a customer, an `account`.
- `account: acct-<slug>` is the stable customer handle shared by the
  business modules (`leads`, `contracts`, `invoices`, `field-log`,
  `rasa.module.crm`). It is a join key: this module never owns or changes
  the account itself. When crm is mounted the account must exist in
  `crm/accounts/` (**F-10**); `@acct-<slug>` in a description is read as the
  same reference. An internal event omits `account`.
- **Working hours** in the config say when the project normally works;
  `schedule free` searches inside them and `schedule new` notes an event
  that falls outside them. Nothing refuses an out-of-hours event — whether
  it is acceptable is *judgement*, stated in the gate.

## 10. Reading the calendar

| verb | answers |
|---|---|
| `schedule agenda [--day D \| --week [D] \| --month [D] \| --from D --to D]` | what is on, instance by instance, in order, with its calendar |
| `schedule free --from D --to D [--min 30m]` | the gaps inside working hours (whole days if none are declared) |
| `schedule conflicts [--from D --to D]` | busy instances that overlap (next 30 days by default) |
| `schedule alarms [--from WHEN --to WHEN]` | alarm intents due in a window (next 24 hours by default) |
| `schedule show ID` · `list` · `calendars` · `history [ID]` | one event and what derives from it · records · calendars · the log |

- Times show in the home timezone (`--tz` for another). With none declared
  they show in UTC, and every read says so.
- **Busy** means not cancelled and not `transparency: free`. Tentative
  events are busy: a hold holds. An all-day busy event blocks its whole
  days; mark holidays and birthdays `free` — *judgement* which events block.
- `conflicts` is detection only — *judgement* what to move, and the
  person's call.

## 11. Files in and out — `.ics`

- `schedule export [--in CAL] [--from D --to D] [--out FILE]` writes an
  iCalendar file: one `VTIMEZONE` per zone in use (generated from this
  machine's zone data), `VEVENT`s with SUMMARY, DESCRIPTION, LOCATION,
  STATUS, TRANSP, CLASS, CATEGORIES, URL, ORGANIZER, ATTENDEE (ROLE,
  PARTSTAT, CN), RRULE, EXDATE, RDATE, RECURRENCE-ID and VALARM. A card
  attendee exports the card's name and preferred email when crm is mounted,
  and always its `CARD-…` id (`X-RASA-REF`). Type, account and calendar
  travel as `X-RASA-*` properties. The UID is `uid`, or `<id>@rasa.local`.
- `schedule import FILE.ics [--into CAL] [--update]` reads one. An event
  whose UID is already here is left alone (`--update` refreshes it, logging
  any status change as a status line); a file imported twice changes
  nothing. A time with no zone ("floating") is read in the home timezone;
  a `TZID` must be an IANA zone (the common Windows names are translated).
  Whatever cannot be kept faithfully — a rule outside §5, a zero-length
  event, an unknown zone — is **skipped with its reason**, and a type, tag,
  account or card this project does not have is dropped with a note. The
  importer never invents; every event it files is held to the same law as
  one typed in (**F-26**, **S-03**…**S-10**).
- UIDs of the form `EVT-nnnn@rasa.local` are read as this calendar's own:
  a file exported here and imported back finds its events again. Every
  series has one UID — its `uid`, or its id's (**S-10**).

## 12. The tool

| verb | does |
|---|---|
| `schedule new "Title" --start WHEN [--end WHEN \| --for LEN] [--all-day] [--in CAL] [--tz TZ] [--tentative] [--with WHO]… [--organizer WHO] [--repeat RRULE] [--at PLACE] [--type T] [--account acct-…] [--alarm TRIG]… [--no-alarm] [--tag T]… [--free] [--class C] [--url U] [--body …]` | file an event (notes overlaps and out-of-hours) |
| `schedule confirm ID` | tentative → confirmed |
| `schedule cancel ID [--occurrence WHEN]` | cancel an event and its overrides · or one instance (exdate) |
| `schedule reschedule ID --start WHEN [--end \| --for] [--occurrence WHEN]` | move an event or a whole series · or one instance (an override) |
| `schedule rsvp ID --who WHO --status S` | record an answer |
| `schedule invite ID WHO… [--role R]` · `schedule uninvite ID WHO…` | change who is invited |
| `schedule move ID --to CAL` | move an event, with its overrides, to another calendar |
| `schedule touch ID` | record a hand edit (stamps `updated`) |
| `schedule import FILE.ics` · `schedule export` | files in and out (§11) |
| `schedule agenda · free · conflicts · alarms · show · list · calendars · history` | read (§10) |
| `schedule check [--fix]` | validate (same as `check-schedule`) |

Edit a description by hand whenever you like, then `schedule touch ID`.
Every other change goes through a verb.

## 13. Soft cross-references

This module stands alone and plays well with its neighbours when they are
mounted. None is ever a `requires.elements[]` dependency.

- **`rasa.module.scheduler`** — the generation engine. When the question is
  *which* visits, shifts or matches should exist given availability and
  constraints, the scheduler computes the answer and files the resulting
  events here. The line between the two: **schedule stores events and
  expands the recurrence they declare; scheduler generates new events from
  constraints.**
- **`rasa.module.crm`** — attendees and organizers are contact cards;
  bookings name accounts. Resolved when mounted.
- **`rasa.module.notes`** — a meeting note is `about` an event; a decision's
  `sources` may name one. **`rasa.module.messages`** — the invitation and
  the replies are messages. **`rasa.module.tasks`** — a description can link
  `[[TASK-…]]`.
- **`rasa.module.jobs`** — a scheduled job that runs `schedule alarms` and
  hands the result to someone is the natural way to act on alarm intents.
- **Connections** (canon task SA-031) — two-way sync with an outside
  calendar service is not this module's job and is not implemented. The
  files in §11 are how events move today.

## 14. What no machine will catch

Every invariant is cited at the rule it enforces: F-01…F-27 in the family
conventions above; S-01 S-02 §2 · S-03 S-04 §4 · S-05 S-06 S-07 §5 · S-08
§6 · S-09 §7 · S-10 §11. These are the ones nobody checks but you:

- whose clock "the home timezone" should be, and whether an event really
  belongs in another zone (§4)
- whether an event is confirmed by the standard the gate sets, and by the
  person it binds (§6)
- whether an RSVP was actually given (§7)
- which events deserve which alarms, and who acts when one is due (§8)
- whether an out-of-hours booking or an overlap is acceptable, and what to
  move (§9, §10)
- whether a recurring rule says what the person meant — the tool expands
  exactly what is written (§5)
- what personal detail about attendees belongs in a description at all
  (the family conventions, "The outside world")
