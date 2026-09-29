# content/ — what `rasa.module.schedule` installs

Everything under `content/` is Element-owned: refreshed on every upgrade,
never project state. `bin/init` reads `rasa.json` and applies each entry by
its policy; this table mirrors the manifest and must change with it.

| from | to | policy | what |
|---|---|---|---|
| `content/schedule-rules.md` | `.claude/schedule-rules.md` | file-replace | the law: the records-family/1 conventions + the calendar law |
| `content/schemas/` | `.claude/schemas/schedule/` | directory-mirror | JSON Schemas: event, config |
| `content/skills/` | `.claude/skills/` | directory-mirror | `/event`, `/agenda` |
| `content/bin/` | `.claude/bin/` | directory-mirror | `schedule`, `check-schedule`, and the `rasa_schedule/` package |
| `content/README.md` | — | opt-in | this file (not installed) |
| `content/BUILD_PLAN.md` | — | opt-in | the design record (not installed) |

Project-owned, copied once (`seed/`, never overwritten):

| from | to | policy |
|---|---|---|
| `seed/schedule-gate.md.template` | `.claude/schedule-gate.md` | skip-if-exists |
| `seed/schedule/schedule.config.yml.template` | `schedule/schedule.config.yml` | skip-if-exists |
| `seed/schedule/history.tsv.template` | `schedule/history.tsv` | skip-if-exists |
| `seed/schedule/main/.keep` | `schedule/main/.keep` | skip-if-exists |
| `seed/rasa.lock.json.template` | `.claude/rasa.lock.json` | init-only-with-sha |

`content/bin/rasa_schedule/records.py` is the records-family/1 core,
byte-identical in notes, schedule, crm and messages;
`content/bin/rasa_schedule/FAMILY` records its hash and the hash of the family
block in `schedule-rules.md`. The module's own engines are
`rasa_schedule/rrule.py` (recurrence expansion) and `rasa_schedule/ics.py`
(iCalendar files).

The config seed ships with `timezone` commented out on purpose: every
command that writes an event refuses until the project declares it.
