"""DST-safe weekly multi-block schedule evaluation (pure Python)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from .models import ScheduleEntry, ScheduleEvaluation, ScheduleMode

ALL_DAYS: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
WEEKDAYS: tuple[int, ...] = (0, 1, 2, 3, 4)
WEEKENDS: tuple[int, ...] = (5, 6)
DAY_NAMES: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def format_days(days: Sequence[int]) -> str:
    """Format a sequence of weekday indices (0=Mon..6=Sun) compactly."""
    unique = tuple(sorted({int(d) for d in days}))
    if unique == ALL_DAYS:
        return "Mon-Sun"
    if unique == WEEKDAYS:
        return "Mon-Fri"
    if unique == WEEKENDS:
        return "Sat-Sun"
    return ", ".join(DAY_NAMES[d] for d in unique if 0 <= d <= 6)


def format_entry_label(entry: ScheduleEntry) -> str:
    """Format a concise human-readable label for a schedule entry."""
    name = entry.label or entry.entry_id
    days_label = format_days(entry.days)
    time_label = entry.start_time.strftime("%H:%M")
    if entry.mode == ScheduleMode.HEAT and entry.target_temp is not None:
        return f"{name} — {days_label} {time_label} (heat {entry.target_temp:.1f}°C)"
    return f"{name} — {days_label} {time_label} (off)"


def format_schedule_summary(entries: Sequence[ScheduleEntry]) -> str:
    """Render the active weekly schedule as a compact Markdown table."""
    if not entries:
        return "No schedule blocks configured."
    sorted_entries = sorted(
        entries,
        key=lambda e: (min(e.days) if e.days else 7, e.start_time),
    )
    lines = [
        "| Block | Days | Start | Target |",
        "| :--- | :--- | :---: | :---: |",
    ]
    for entry in sorted_entries:
        name = entry.label or entry.entry_id
        days_label = format_days(entry.days)
        time_label = entry.start_time.strftime("%H:%M")
        target = (
            f"{entry.target_temp:.1f}°C"
            if entry.mode == ScheduleMode.HEAT and entry.target_temp is not None
            else "OFF"
        )
        lines.append(f"| {name} | {days_label} | {time_label} | {target} |")
    return "\n".join(lines)


def default_two_slot_schedule(
    comfort_start: time = time(6, 0),
    maintenance_start: time = time(19, 30),
    comfort_temp: float = 19.0,
    maintenance_mode: ScheduleMode = ScheduleMode.OFF,
    maintenance_temp: float | None = None,
) -> list[ScheduleEntry]:
    """Build a simple daily 2-slot schedule (comfort + maintenance)."""
    if comfort_start == maintenance_start:
        raise ValueError("comfort_start and maintenance_start must be different")
    if maintenance_mode == ScheduleMode.HEAT and maintenance_temp is None:
        maintenance_temp = 17.0
    if maintenance_mode == ScheduleMode.OFF:
        maintenance_temp = None
    return [
        ScheduleEntry(
            entry_id="comfort_daily",
            days=ALL_DAYS,
            start_time=comfort_start,
            mode=ScheduleMode.HEAT,
            target_temp=comfort_temp,
            label="Comfort",
        ),
        ScheduleEntry(
            entry_id="maintenance_daily",
            days=ALL_DAYS,
            start_time=maintenance_start,
            mode=maintenance_mode,
            target_temp=maintenance_temp,
            label="Maintenance",
        ),
    ]


def weekday_weekend_preset() -> list[ScheduleEntry]:
    """Build a standard weekday/weekend schedule preset."""
    return [
        ScheduleEntry(
            entry_id="weekday_morning",
            days=WEEKDAYS,
            start_time=time(6, 0),
            mode=ScheduleMode.HEAT,
            target_temp=19.5,
            label="Weekday Morning",
        ),
        ScheduleEntry(
            entry_id="weekday_away",
            days=WEEKDAYS,
            start_time=time(8, 30),
            mode=ScheduleMode.HEAT,
            target_temp=17.0,
            label="Weekday Away",
        ),
        ScheduleEntry(
            entry_id="weekday_evening",
            days=WEEKDAYS,
            start_time=time(17, 30),
            mode=ScheduleMode.HEAT,
            target_temp=19.5,
            label="Weekday Evening",
        ),
        ScheduleEntry(
            entry_id="weekday_night",
            days=WEEKDAYS,
            start_time=time(22, 0),
            mode=ScheduleMode.OFF,
            target_temp=None,
            label="Weekday Night",
        ),
        ScheduleEntry(
            entry_id="weekend_comfort",
            days=WEEKENDS,
            start_time=time(7, 30),
            mode=ScheduleMode.HEAT,
            target_temp=19.5,
            label="Weekend Comfort",
        ),
        ScheduleEntry(
            entry_id="weekend_night",
            days=WEEKENDS,
            start_time=time(22, 30),
            mode=ScheduleMode.OFF,
            target_temp=None,
            label="Weekend Night",
        ),
    ]


def validate_schedule(
    entries: Sequence[ScheduleEntry],
    target_min: float = 5.0,
    target_max: float = 25.0,
) -> None:
    """Validate schedule entries, raising ValueError on any conflict or invalid value."""
    if not entries:
        raise ValueError("Schedule must contain at least one entry")

    seen_slots: set[tuple[int, time]] = set()
    seen_ids: set[str] = set()

    for entry in entries:
        if not entry.entry_id:
            raise ValueError("Schedule entry_id must not be empty")
        if entry.entry_id in seen_ids:
            raise ValueError(f"Duplicate schedule entry_id: {entry.entry_id}")
        seen_ids.add(entry.entry_id)

        if not entry.days:
            raise ValueError(f"Schedule entry '{entry.entry_id}' must specify at least one day")

        for day in entry.days:
            if day < 0 or day > 6:
                raise ValueError(f"Invalid weekday index {day} in entry '{entry.entry_id}'")
            key = (day, entry.start_time)
            if key in seen_slots:
                raise ValueError(
                    f"Duplicate schedule transition on day {day} at {entry.start_time.isoformat()}"
                )
            seen_slots.add(key)

        if entry.mode == ScheduleMode.HEAT:
            if entry.target_temp is None:
                raise ValueError(
                    f"Schedule entry '{entry.entry_id}' in heat mode requires target_temp"
                )
            if entry.target_temp < target_min or entry.target_temp > target_max:
                raise ValueError(
                    f"target_temp {entry.target_temp} in entry '{entry.entry_id}' "
                    f"must be between {target_min} and {target_max}"
                )


def _localize_dst_safe(local_date: date, wall_time: time, tz: tzinfo) -> datetime:
    """Convert a local date and wall time into a valid timezone-aware datetime.

    - For ambiguous fall-back times, ``fold=0`` (first occurrence) is chosen.
    - For nonexistent spring-forward times, the instant is advanced past the DST gap
      deterministically so the transition still fires cleanly on that day.
    """
    naive = datetime.combine(local_date, wall_time)
    candidate = naive.replace(tzinfo=tz, fold=0)
    roundtrip = candidate.astimezone(UTC).astimezone(tz)
    if roundtrip.replace(tzinfo=None) != naive:
        # Spring-forward gap: compute the gap duration and advance to the valid post-gap time.
        probe_before = (naive - timedelta(hours=1)).replace(tzinfo=tz, fold=0)
        offset_before = probe_before.utcoffset() or timedelta(0)
        probe_after = (naive + timedelta(hours=2)).replace(tzinfo=tz, fold=0)
        offset_after = probe_after.utcoffset() or timedelta(0)
        gap = offset_after - offset_before
        if gap > timedelta(0):
            return (naive + gap).replace(tzinfo=tz, fold=0)
        return roundtrip
    return candidate


def evaluate_schedule(entries: Sequence[ScheduleEntry], now: datetime) -> ScheduleEvaluation:
    """Evaluate which schedule entry is active at ``now`` and when the next transition occurs."""
    if now.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime")

    validate_schedule(entries)
    tz = now.tzinfo
    local_now = now.astimezone(tz)
    today = local_now.date()

    transitions: list[tuple[datetime, ScheduleEntry]] = []
    # Build transitions from -7 days to +7 days so single-entry weekly schedules
    # always have both a previous and a next transition.
    for offset in range(-7, 8):
        target_date = today + timedelta(days=offset)
        weekday = target_date.weekday()
        for entry in entries:
            if weekday in entry.days:
                ts = _localize_dst_safe(target_date, entry.start_time, tz)
                transitions.append((ts, entry))

    transitions.sort(key=lambda item: item[0].astimezone(UTC))
    now_utc = now.astimezone(UTC)

    active: tuple[datetime, ScheduleEntry] | None = None
    upcoming: tuple[datetime, ScheduleEntry] | None = None

    for ts, entry in transitions:
        ts_utc = ts.astimezone(UTC)
        if ts_utc <= now_utc:
            active = (ts, entry)
        elif upcoming is None:
            upcoming = (ts, entry)
            break

    if active is None or upcoming is None:
        raise ValueError("Unable to resolve schedule transitions around the given time")

    return ScheduleEvaluation(
        active_entry=active[1],
        started_at=active[0],
        next_transition=upcoming[0],
        next_entry=upcoming[1],
    )
