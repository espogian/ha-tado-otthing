"""Unit tests for the pure-Python DST-safe weekly schedule engine."""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest

from custom_components.tado_otthing.models import ScheduleEntry, ScheduleMode
from custom_components.tado_otthing.schedule import (
    ALL_DAYS,
    default_two_slot_schedule,
    evaluate_schedule,
    format_days,
    format_entry_label,
    format_schedule_summary,
    validate_schedule,
    weekday_weekend_preset,
)

ROME = ZoneInfo("Europe/Rome")


def test_two_slot_daily_heat_and_off_midnight_wrap() -> None:
    sched = default_two_slot_schedule(
        comfort_start=time(6, 0),
        maintenance_start=time(19, 30),
        comfort_temp=19.0,
        maintenance_mode=ScheduleMode.OFF,
    )

    # Just before midnight -> maintenance OFF until 06:00 next day
    ev_late = evaluate_schedule(sched, datetime(2026, 12, 22, 23, 59, tzinfo=ROME))
    assert ev_late.active_entry.mode == ScheduleMode.OFF
    assert ev_late.active_entry.target_temp is None
    assert ev_late.next_transition == datetime(2026, 12, 23, 6, 0, tzinfo=ROME)

    # Just after midnight -> still maintenance OFF until 06:00
    ev_early = evaluate_schedule(sched, datetime(2026, 12, 23, 0, 1, tzinfo=ROME))
    assert ev_early.active_entry.mode == ScheduleMode.OFF
    assert ev_early.next_transition == datetime(2026, 12, 23, 6, 0, tzinfo=ROME)

    # Exact transition boundary [start, end)
    ev_start = evaluate_schedule(sched, datetime(2026, 12, 23, 6, 0, tzinfo=ROME))
    assert ev_start.active_entry.mode == ScheduleMode.HEAT
    assert ev_start.active_entry.target_temp == 19.0
    assert ev_start.next_transition == datetime(2026, 12, 23, 19, 30, tzinfo=ROME)


def test_two_slot_daily_heat_and_heat() -> None:
    sched = default_two_slot_schedule(
        comfort_start=time(6, 0),
        maintenance_start=time(20, 0),
        comfort_temp=20.0,
        maintenance_mode=ScheduleMode.HEAT,
        maintenance_temp=16.5,
    )
    ev = evaluate_schedule(sched, datetime(2026, 12, 22, 21, 0, tzinfo=ROME))
    assert ev.active_entry.mode == ScheduleMode.HEAT
    assert ev.active_entry.target_temp == 16.5
    assert ev.next_transition == datetime(2026, 12, 23, 6, 0, tzinfo=ROME)


def test_weekday_weekend_transitions() -> None:
    sched = weekday_weekend_preset()

    # Friday night -> next transition is Saturday morning 07:30
    friday_night = datetime(2026, 12, 18, 23, 0, tzinfo=ROME)
    ev_fri = evaluate_schedule(sched, friday_night)
    assert ev_fri.active_entry.entry_id == "weekday_night"
    assert ev_fri.next_transition == datetime(2026, 12, 19, 7, 30, tzinfo=ROME)
    assert ev_fri.next_entry.entry_id == "weekend_comfort"

    # Sunday night -> next transition is Monday morning 06:00
    sunday_night = datetime(2026, 12, 20, 23, 0, tzinfo=ROME)
    ev_sun = evaluate_schedule(sched, sunday_night)
    assert ev_sun.active_entry.entry_id == "weekend_night"
    assert ev_sun.next_transition == datetime(2026, 12, 21, 6, 0, tzinfo=ROME)
    assert ev_sun.next_entry.entry_id == "weekday_morning"


def test_single_entry_weekly_schedule() -> None:
    sched = [
        ScheduleEntry(
            entry_id="weekly_monday",
            days=(0,),
            start_time=time(8, 0),
            mode=ScheduleMode.HEAT,
            target_temp=18.5,
        )
    ]
    now = datetime(2026, 12, 23, 12, 0, tzinfo=ROME)  # Wednesday
    ev = evaluate_schedule(sched, now)
    assert ev.active_entry.entry_id == "weekly_monday"
    assert ev.next_transition == datetime(2026, 12, 28, 8, 0, tzinfo=ROME)


def test_dst_spring_forward_and_fall_back() -> None:
    # 2026-03-29 in Europe/Rome skips 02:00..02:59
    sched = [
        ScheduleEntry(
            entry_id="gap_entry",
            days=ALL_DAYS,
            start_time=time(2, 30),
            mode=ScheduleMode.HEAT,
            target_temp=17.5,
        ),
        ScheduleEntry(
            entry_id="day_entry",
            days=ALL_DAYS,
            start_time=time(7, 0),
            mode=ScheduleMode.HEAT,
            target_temp=20.0,
        ),
    ]
    ev_spring = evaluate_schedule(sched, datetime(2026, 3, 29, 1, 30, tzinfo=ROME))
    assert ev_spring.next_entry.entry_id == "gap_entry"
    assert ev_spring.next_transition.hour == 3
    assert ev_spring.next_transition.minute == 30

    # 2026-10-25 in Europe/Rome repeats 02:00..02:59
    ev_fall = evaluate_schedule(sched, datetime(2026, 10, 25, 1, 30, tzinfo=ROME))
    assert ev_fall.next_entry.entry_id == "gap_entry"
    assert ev_fall.next_transition.hour == 2
    assert ev_fall.next_transition.minute == 30


def test_validation_rejects_invalid_schedules() -> None:
    with pytest.raises(ValueError, match="at least one"):
        validate_schedule([])

    with pytest.raises(ValueError, match="Duplicate schedule transition"):
        validate_schedule(
            [
                ScheduleEntry("a", (0, 1), time(6, 0), ScheduleMode.HEAT, 19.0),
                ScheduleEntry("b", (1, 2), time(6, 0), ScheduleMode.OFF, None),
            ]
        )

    with pytest.raises(ValueError, match="requires target_temp"):
        validate_schedule([ScheduleEntry("a", ALL_DAYS, time(6, 0), ScheduleMode.HEAT, None)])

    with pytest.raises(ValueError, match="between"):
        validate_schedule([ScheduleEntry("a", ALL_DAYS, time(6, 0), ScheduleMode.HEAT, 35.0)])

    with pytest.raises(ValueError, match="Invalid weekday"):
        validate_schedule([ScheduleEntry("a", (7,), time(6, 0), ScheduleMode.OFF, None)])

    with pytest.raises(ValueError, match="timezone-aware"):
        evaluate_schedule(default_two_slot_schedule(), datetime(2026, 12, 22, 10, 0))


def test_format_helpers_and_summary_table() -> None:
    assert format_days((0, 1, 2, 3, 4, 5, 6)) == "Mon-Sun"
    assert format_days((0, 1, 2, 3, 4)) == "Mon-Fri"
    assert format_days((5, 6)) == "Sat-Sun"
    assert format_days((2, 0, 4)) == "Mon, Wed, Fri"

    heat_entry = ScheduleEntry("morning", ALL_DAYS, time(6, 0), ScheduleMode.HEAT, 19.0, "Comfort")
    off_entry = ScheduleEntry("night", (0, 2, 4), time(21, 30), ScheduleMode.OFF, None, "Night")
    assert format_entry_label(heat_entry) == "Comfort — Mon-Sun 06:00 (heat 19.0°C)"
    assert format_entry_label(off_entry) == "Night — Mon, Wed, Fri 21:30 (off)"

    table = format_schedule_summary([off_entry, heat_entry])
    assert "| Block | Days | Start | Target |" in table
    assert "| Comfort | Mon-Sun | 06:00 | 19.0°C |" in table
    assert "| Night | Mon, Wed, Fri | 21:30 | OFF |" in table
    # Sorted by (min(day), start_time) -> Comfort (day 0, 06:00) before Night (day 0, 21:30)
    assert table.index("Comfort") < table.index("Night")
    assert format_schedule_summary([]) == "No schedule blocks configured."
