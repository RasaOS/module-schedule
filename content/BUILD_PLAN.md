# `rasa.module.schedule` — design record

Author-time document; not installed (`opt-in`). The installed law is
`content/schedule-rules.md`; this file is the *why* behind it.

---

## 1. What changed in 0.2.0, and why

**Owner direction, 2026-09-28:** *"we need modules for each of the following…
notes, calendar events, messages, contacts — we need as much structure and
organization as we can get."* Asked where calendar events should live, the
owner chose to **fold them into `rasa.module.schedule`**: the v0.1.x Booking
becomes the iCalendar (RFC 5545)-aligned **Event**. A booking is no longer a
separate kind of record — it is an event with a `type` and, for a customer,
an `account`. Asked how deep, the owner chose the **`rasa.module.tasks`
v1.0.0 standard**: numbered invariants, JSON Schemas, one record per file,
an atomic tool, an append-only history, a validator and a release gate.

The v0.1.x shell held one `schedule/SCHEDULE.md` ledger of `BKG-NNN`
entries described in prose. What stays true from it, carried into the rules:

- **Records, not the engine** — this module holds what is on the calendar;
  computing what *should* be on it is `rasa.module.scheduler`'s (moved, see §4).
- **The lifecycle** tentative → confirmed → cancelled, cancel over delete,
  the human confirms.
- **The date discipline** — absolute, timezone-qualified moments;
  relative input resolved at capture; duration = end − start, never stored.
- **The account spine** — `acct-<slug>` as the opaque customer join key
  shared with leads / contracts / invoices / field-log; this module never
  owns the account record. (0.1.x attributed the account hub to canon task
  "SA-032 — engagement-hub primitive". That task number is wrong — SA-032
  is unrelated — so the citation is removed. The account record now lives in
  `rasa.module.crm`.)
- **Reminders are intents** — nothing here delivers anything.
- **No calendar-service sync** — a Connections concern (canon task SA-031).

**No consumer ever installed 0.1.x** (every `rasa.lock.json` and `rasa.json`
under the workspace volume and the home directory was searched on
2026-09-28), so the reshape ships **no migration tool**. If one surfaces, the
conversion is mechanical — see §3.

## 2. The records family

schedule 0.2.0 is one of four modules built together to one standard,
**records-family/1**:

| module | concern | records |
|---|---|---|
| `rasa.module.notes` 0.2.0 | notes + decisions | NOTE, DEC |
| `rasa.module.schedule` 0.2.0 | the calendar (Booking folded into Event) | EVT |
| `rasa.module.crm` 0.2.0 | the address book + accounts + sales funnel | CARD, acct-, LEAD |
| `rasa.module.messages` 0.1.0 | email, texts, chat, calls, voicemail, letters | THR, MSG |

The shared conventions (F-01…F-27) are stated once — the family block in each
rules file — and enforced once, by `records.py`, byte-identical in all four.
The family's design choices are recorded in `rasa.module.notes`'s
`content/BUILD_PLAN.md` §2; they apply here unchanged. Schedule needed two
things the core does not have, and adds them from `model.py` without touching
the core: the `rrule` and `cal-address` schema formats
(`R.register_format`).

## 3. Booking → Event

| 0.1.x Booking | 0.2.0 Event | why |
|---|---|---|
| `BKG-NNN` in `schedule/SCHEDULE.md` | `EVT-nnnn`, one file in `schedule/<calendar>/` | one record, one file; the family prefix registry reserves `EVT` |
| `title` | the H1 (SUMMARY) | the family's title rule |
| `notes` | the body (DESCRIPTION) | free text belongs in the body |
| `status` tentative / confirmed / cancelled | kept; changed only by `confirm` / `cancel`; logged as `status=` tokens; S-08 | RFC 5545 STATUS has exactly these three |
| `status` done | **derived**: confirmed and ended | a fact the clock already knows; storing it would drift |
| `all_day: true` | **derived** from the value form (dates) | one fact, one home |
| `end` optional | `end` required; all-day `end` **exclusive** | RFC 5545; "duration implied by type" hid a fact |
| `reminder` | `alarms: [{trigger, action}]` | VALARM shape; several alarms per event |
| `attendees` (names) | `[{who, role, rsvp}]`, `who` a CARD or `mailto:` | joinable people; RFC ROLE / PARTSTAT |
| `account: @acct-<slug>` | `account: acct-<slug>` | the family stores bare ids; `@acct-` stays the prose form |
| type list in the gate | `types` in the config | the tool must check it |

A mechanical 0.1.x → 0.2.0 conversion, if ever needed: each `## BKG-…`
section → `schedule new` with the same title/start/end/type/account, then
`confirm` / `cancel` to reach its status; a `done` booking is simply a
confirmed one in the past.

## 4. The scheduler boundary moves

0.1.x drew the line as "recurrence, conflict resolution and availability are
the scheduler's". Folding calendar events in makes that untenable: a calendar
that cannot say when its own weekly meeting next happens is not a calendar,
and `.ics` files carry RRULEs that must survive a round trip.

**New line:** `rasa.module.schedule` **stores events and expands the
recurrence they declare** (for display, free time and conflict *detection*);
`rasa.module.scheduler` **generates new events from constraints**
(availability solving, rosters, assigning people and rooms, resolving
clashes) and files its results here through the `schedule` tool.
`schedule conflicts` reports; it never moves anything.

**Follow-up (not done here):** `rasa.module.scheduler`'s rules text still
says recurrence expansion is the engine's. Align it in that module's own
change.

## 5. Decisions

| decision | why |
|---|---|
| A calendar is a directory, one level, slug-named | the family's "the directory is the fact" — like a notebook; one level because calendars are a flat list in every calendar program |
| No archive; a finished event is just past, an abandoned one `cancelled` | the lifecycle already has a terminal state; `_archive/` would be a second way to say "not happening" |
| Timed values carry an offset **and** `tz` names the zone | the offset makes every stored moment unambiguous to any reader; the zone is what recurrence and display need. S-04 keeps them in agreement |
| The home timezone is the hard-stop, on **every** write | a bare "9am" is meaningless without it, and a wrong guess silently shifts every event; reads fall back to UTC and say so |
| All-day `end` exclusive | RFC 5545; the CLI takes the *last* day as `--end` because that is how people say it |
| No zero-length events | "end after start" (S-03) keeps overlap and free-time arithmetic honest; import skips a zero-length VEVENT with its reason rather than inventing a length |
| Expansion in the wall clock of `tz`, then localized | what people mean by "every Monday at 9"; UTC arithmetic breaks at every daylight-saving change |
| A spring-forward-gap instance shifts forward (the offset before the gap) | RFC 5545 §3.3.5 says so, and it is the least surprising choice; *capture* still refuses a nonexistent time, because a person can choose another one |
| DTSTART always counts as the first instance | RFC 5545 §3.8.5.3; the validator warns when the rule would not produce it (S-06), because such a series rarely means what it says |
| Cancelling one instance = EXDATE on the series (not a cancelled override) | one fact, one home: the instance simply is not there; an override exists only when an instance is *different* |
| Moving one instance = an override event (`recurrence_of` + `recurrence_id`) | RFC 5545's own model; the override is a full record that can be confirmed, cancelled and described |
| Moving a whole series shifts its exceptions and overrides, or refuses | silently orphaning an override would lose a real change |
| A series keeps its form and timezone | changing either reinterprets every instance; cancel and re-file is honest |
| Status changes are history tokens; S-08 holds the file to the last one | a hand edit of `status` is the edit most worth catching; `--fix` records it as `reconcile` by `unknown`, never a guessed person |
| `transparency` absent = busy; tentative counts as busy | RFC defaults; a hold holds |
| Attendee `name` only for `mailto:` | a card is the one home of a person's name |
| UID = `uid` or `<id>@rasa.local`; S-10 unique | idempotent round trips; a new event whose derived UID is already taken by an imported one gets an explicit `<id>.<n>@rasa.local` |
| VTIMEZONE generated from zoneinfo | RFC 5545 requires one per TZID; the zone's yearly RRULE when its transitions are regular over seven years, else every transition listed. Imported VTIMEZONEs are not interpreted — IANA TZIDs are |
| Floating import times → the home timezone | this module stores no floating times; the home zone is the declared meaning of a bare time |
| Bounded expansion (window + 5,000 instances + 50,000 periods) | an unbounded rule must never hang a read; hitting the ceiling is reported |

## 6. Invariant map

| id | rule | where |
|---|---|---|
| F-01…F-27 | the family conventions | `records.py`, family block |
| S-01 | an event lives in a calendar: one slug directory under `schedule/`, not reserved, no archive | `validate.check_event` |
| S-02 | declared calendars are closed | `validate.check_event` |
| S-03 | start and end share a form; end after start (all-day end exclusive) | `validate.check_event` |
| S-04 | every stored offset (start, end, exdate, rdate) is the `tz` offset at that instant | `validate.check_event` |
| S-05 | `rrule` is in the supported RFC 5545 subset | schema format `rrule` (registered in `model.py`) + `validate.explain_rule` |
| S-06 | recurrence values agree with the start: UNTIL form, exdate/rdate form, exdate only on a recurring event; warnings for an unsynchronized start and an exdate that removes nothing | `validate.check_event` |
| S-07 | overrides name a live instance of a recurring series in the same calendar, once, with no rule/uid of their own; warning for a live override of a cancelled series | `validate.check_event`, `validate.check_overrides` |
| S-08 | the status on disk equals the last `status=` history token | `validate.check_status_history` |
| S-09 | an attendee appears once | `validate.check_event` |
| S-10 | one UID per series (`uid` or `<id>@rasa.local`) | `validate.check_uids` |
| (F-26) | `tz` required on a timed event; `recurrence_of` ↔ `recurrence_id`; card attendees carry no `name` | `event.schema.json` `allOf` / `if`-`then` |

## 7. Deferred, deliberately

- **Calendar-service sync** — Connections (SA-031). Files only.
- **`VFREEBUSY`, `VTODO`, `VJOURNAL`** — tasks and notes have their own modules.
- **`RANGE=THISANDFUTURE`**, RDATE periods, BYHOUR/BYMINUTE/BYWEEKNO/BYYEARDAY,
  HOURLY and finer frequencies — refused with a reason, never half-read.
- **Changing a series' rule in place** (`reschedule --repeat`) — cancel and
  re-file today; an in-place rule change needs a decision about existing
  exceptions that nobody has asked for yet.
- **Reading VTIMEZONE definitions** from imported files — IANA TZIDs (and a
  table of common Windows names) cover real-world exports; a custom zone is
  skipped with its reason.
- **Resources and rooms** — the scheduler's world.

## 8. Version plan

- **0.2.0** — this: the calendar to the records-family/1 standard. Local
  branch; merge/tag/push on the owner's go-ahead.
- **0.2.x** — fixes from the first real consumer; align
  `rasa.module.scheduler`'s rules text with the moved boundary (§4).
- **1.0.0** — the event shape, the seam and the install layout locked, after
  at least two real projects have run the calendar unchanged. A shape change
  after that is a major version with a migration tool, as in
  `rasa.module.tasks`.
