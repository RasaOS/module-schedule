# -*- coding: utf-8 -*-
"""rasa_schedule — the installed package behind .claude/bin/schedule and .claude/bin/check-schedule.

records.py is the records-family/1 core, byte-identical across rasa.module.notes,
rasa.module.schedule, rasa.module.crm and rasa.module.messages (see FAMILY).
rrule.py expands recurrence; ics.py reads and writes iCalendar files.
"""
