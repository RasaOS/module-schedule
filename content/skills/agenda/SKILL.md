---
name: agenda
description: Read the calendar — what's on today, tomorrow, this week or month; when is there free time for a two-hour block; what clashes; which reminders are due; what a given event or series looks like and when it next happens. Read-only; runs .claude/bin/schedule agenda / free / conflicts / alarms / show / list / calendars. Use for "/agenda", "what's on today", "what does my week look like", "am I free Thursday afternoon", "find me an hour with nothing booked", "anything double-booked?", "what reminders are due", "when is the next standup". To put something on the calendar or change it, use /event.
---

# /agenda — the calendar, read

Answer from the tool, not from memory: `.claude/bin/schedule` expands every
recurring series, applies cancellations and moved instances, and converts
times into the home timezone. Reading never changes anything.

The law is `.claude/schedule-rules.md` §10.

## The questions and the commands

```
.claude/bin/schedule agenda                          # today
.claude/bin/schedule agenda --day tomorrow
.claude/bin/schedule agenda --week                   # this week, Monday to Sunday
.claude/bin/schedule agenda --week 2026-10-12        # the week containing that day
.claude/bin/schedule agenda --month 2026-11
.claude/bin/schedule agenda --from 2026-10-01 --to 2026-10-15 --in work
.claude/bin/schedule free --from mon --to fri --min 2h
.claude/bin/schedule conflicts                        # the next 30 days
.claude/bin/schedule alarms                           # due in the next 24 hours
.claude/bin/schedule show EVT-0003                    # one event, its overrides, its next instances
.claude/bin/schedule list --account acct-acme         # every booking for a customer
.claude/bin/schedule calendars
```

Add `--json` when you need to process the result, and `--tz Europe/Paris`
to read the calendar in another zone.

## Answering well

- **Lead with the answer**, in the user's terms: "Tuesday is clear after 2;
  Wednesday has the Acme call 14:00–14:30 (still tentative)". Name ids when
  the user may act on them.
- **Say what is tentative.** A hold is not a commitment; the agenda marks it.
- **If no timezone is declared**, the tool shows UTC and says so. Pass that
  on — and suggest declaring one (the user decides which; see /event).
- **Free time** is searched inside the declared working hours (whole days
  when none are declared). Tentative events count as busy; events marked
  `free` do not. Mention the gate's buffers or protected time
  (`.claude/schedule-gate.md`) when they narrow the answer.
- **Conflicts are reported, not solved.** Show the overlapping pair and let
  the user choose what to move; then use /event.
- **Alarms are intents.** `schedule alarms` lists what is due; nothing has
  been delivered. If the gate names who acts on due alarms, say so.
- If a read prints a note that a series hit the expansion ceiling, narrow
  the window and ask again rather than reporting a partial answer as whole.

## Finish

Keep it short: the answer, the ids that matter, and one line on anything
the user should decide (a tentative hold, a clash, a missing timezone).
