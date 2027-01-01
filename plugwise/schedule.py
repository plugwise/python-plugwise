"""Plugwise weekly schedules as switch points per day.

The gateway stores a schedule as slots with a start and an end. A slot applies
from its start until the next start, so with overlapping slots the latest start wins.
"""

from __future__ import annotations

import re
from typing import Any

from plugwise.constants import (
    MAX_SETPOINT,
    MIN_SETPOINT,
    SCHEDULE_DAYS,
    SCHEDULE_POINT,
    SCHEDULE_PRESETS,
    SCHEDULE_WEEKDAYS,
    ScheduleBlock,
    ScheduleSlot,
    SwitchPoint,
)
from plugwise.exceptions import InvalidScheduleError, ScheduleNotWritableError

MINUTES_PER_DAY = 24 * 60
MINUTES_PER_WEEK = 7 * MINUTES_PER_DAY
# ASCII only, so a time with other digits cannot slip past the duplicate check
CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d", re.ASCII)
SETPOINT_KEYS = ("setpoint", "heating_setpoint", "cooling_setpoint")
WRITABLE_KEYS = frozenset({"start", "end", "preset", *SETPOINT_KEYS})
# The settings a switch point can hold besides its time
POINT_SETTINGS = (
    frozenset({"preset"}),
    frozenset({"setpoint"}),
    frozenset({"heating_setpoint", "cooling_setpoint"}),
)

type Points = dict[int, ScheduleSlot]


def schedule_days(slots: list[ScheduleSlot]) -> dict[str, list[SwitchPoint]]:
    """Return a schedule's switch points per day, each day sorted by time."""
    days: dict[str, list[SwitchPoint]] = {day: [] for day in SCHEDULE_WEEKDAYS}
    for minute, settings in sorted(_points(slots).items()):
        day, rest = divmod(minute, MINUTES_PER_DAY)
        days[SCHEDULE_WEEKDAYS[day]].append({"at": _clock(rest), **settings})
    return days


def schedule_blocks(days: dict[str, list[SwitchPoint]]) -> list[ScheduleBlock]:
    """Return a schedule's switch points as blocks with a start and an end, for display.

    Each block runs from its switch point to the next one, so a block can cross
    midnight and the last block of the week ends on the first switch point of the
    next week. A schedule with one switch point is one block of a whole week.
    The blocks are read-only: changes are written as switch points.
    """
    points = sorted(
        (
            (
                SCHEDULE_WEEKDAYS.index(day) * MINUTES_PER_DAY
                + _clock_minute(str(point["at"])),
                point,
            )
            for day, day_points in days.items()
            for point in day_points
        ),
        # Sort on the time alone; switch points are not comparable
        key=lambda item: item[0],
    )
    blocks: list[ScheduleBlock] = []
    for index, (minute, point) in enumerate(points):
        end = points[(index + 1) % len(points)][0]
        blocks.append(
            {
                "start_day": _weekday(minute),
                "start": _clock(minute % MINUTES_PER_DAY),
                "end_day": _weekday(end),
                "end": _clock(end % MINUTES_PER_DAY),
                **{key: value for key, value in point.items() if key != "at"},
            }
        )
    return blocks


def not_writable_reason(slots: list[ScheduleSlot]) -> str | None:
    """Return why the slots cannot be written back unchanged, or None when they can."""
    starts = [slot.get("start") for slot in slots]
    if not all(_has_period(slot) for slot in slots) or len(set(starts)) != len(starts):
        return "unreadable_slots"
    if any(set(slot) - WRITABLE_KEYS for slot in slots):
        return "other_settings"
    if not all(_has_setting(slot) for slot in slots):
        return "unreadable_slots"
    if _has_gap(slots):
        return "gap"
    return None


def check_writable(slots: list[ScheduleSlot]) -> None:
    """Raise when the slots cannot be written back unchanged."""
    if (reason := not_writable_reason(slots)) is not None:
        raise ScheduleNotWritableError(reason)


def merge_days(
    current: list[ScheduleSlot],
    days: dict[str, list[dict[str, Any]]],
    cooling: bool = True,
) -> list[ScheduleSlot]:
    """Replace the given days' switch points and return the slots to write.

    Days that are not given keep their switch points.
    """
    check_days(days, cooling)
    replaced = {SCHEDULE_WEEKDAYS.index(day) for day in days}
    points = {
        minute: settings
        for minute, settings in _points(current).items()
        if minute // MINUTES_PER_DAY not in replaced
    }
    for day, entries in days.items():
        offset = SCHEDULE_WEEKDAYS.index(day) * MINUTES_PER_DAY
        for entry in entries:
            settings = {key: value for key, value in entry.items() if key != "at"}
            points[offset + _clock_minute(entry["at"])] = settings
    if len(points) < 2:
        raise InvalidScheduleError("too_few_points")

    ordered = sorted(points)
    return [
        {
            "start": _notation(minute),
            "end": _notation(ordered[(index + 1) % len(ordered)]),
            **points[minute],
        }
        for index, minute in enumerate(ordered)
    ]


def check_days(days: dict[str, list[dict[str, Any]]], cooling: bool = True) -> None:
    """Raise when the given days hold a switch point the gateway cannot store.

    Heating and cooling setpoints are only accepted on a gateway that can cool.
    """
    if not isinstance(days, dict):
        raise InvalidScheduleError("unknown_day")
    for day, entries in days.items():
        if day not in SCHEDULE_WEEKDAYS:
            raise InvalidScheduleError("unknown_day")
        if not isinstance(entries, list):
            raise InvalidScheduleError("preset_or_setpoint")
        times = []
        for entry in entries:
            _check_point(entry, cooling)
            times.append(entry["at"])
        if len(times) != len(set(times)):
            raise InvalidScheduleError("duplicate_time")


def _check_point(entry: Any, cooling: bool) -> None:
    """Raise when a switch point is not a time with a preset, a setpoint, or a heating and cooling setpoint."""
    if not isinstance(entry, dict):
        raise InvalidScheduleError("preset_or_setpoint")
    at = entry.get("at")
    if not isinstance(at, str) or not CLOCK.fullmatch(at):
        raise InvalidScheduleError("invalid_time")
    settings = frozenset(entry) - {"at"}
    if settings not in POINT_SETTINGS:
        raise InvalidScheduleError("preset_or_setpoint")
    if "preset" in entry and entry["preset"] not in SCHEDULE_PRESETS:
        raise InvalidScheduleError("unknown_preset")
    if not all(_in_range(entry[key]) for key in settings & set(SETPOINT_KEYS)):
        raise InvalidScheduleError("setpoint_range")
    if "cooling_setpoint" in settings:
        if not cooling:
            raise InvalidScheduleError("no_cooling")
        if entry["heating_setpoint"] > entry["cooling_setpoint"]:
            raise InvalidScheduleError("heating_above_cooling")


def _points(slots: list[ScheduleSlot]) -> Points:
    """Return the settings of each readable slot by its start, in minutes since Monday."""
    points: Points = {}
    for slot in slots:
        start = slot.get("start")
        if not isinstance(start, str) or not SCHEDULE_POINT.fullmatch(start):
            continue
        # A later slot with the same start replaces an earlier one
        points[_week_minute(start)] = {
            key: value for key, value in slot.items() if key not in ("start", "end")
        }
    return points


def _has_gap(slots: list[ScheduleSlot]) -> bool:
    """Return whether a slot ends before the next slot starts."""
    ordered = sorted(_week_minute(str(slot["start"])) for slot in slots)
    for slot in slots:
        start = _week_minute(str(slot["start"]))
        following = ordered[(ordered.index(start) + 1) % len(ordered)]
        if _length(start, _week_minute(str(slot["end"]))) < _length(start, following):
            return True
    return False


def _has_period(slot: ScheduleSlot) -> bool:
    """Return whether a slot has a valid start and end."""
    start, end = slot.get("start"), slot.get("end")
    return (
        isinstance(start, str)
        and isinstance(end, str)
        and SCHEDULE_POINT.fullmatch(start) is not None
        and SCHEDULE_POINT.fullmatch(end) is not None
    )


def _has_setting(slot: ScheduleSlot) -> bool:
    """Return whether a slot has a setting, with every setpoint a number in range."""
    numbers = [slot[key] for key in SETPOINT_KEYS if key in slot]
    if not all(_in_range(number) for number in numbers):
        return False
    heating, cooling = slot.get("heating_setpoint"), slot.get("cooling_setpoint")
    if heating is not None and cooling is not None and float(heating) > float(cooling):
        return False
    settings = frozenset(slot) - {"start", "end"}
    return settings in POINT_SETTINGS and (
        "preset" not in slot or slot["preset"] in SCHEDULE_PRESETS
    )


def _in_range(value: Any) -> bool:
    """Return whether a value is a number in the setpoint range."""
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and MIN_SETPOINT <= value <= MAX_SETPOINT
    )


def _length(start: int, end: int) -> int:
    """Return the minutes from start to end, a whole week when they are equal."""
    return (end - start) % MINUTES_PER_WEEK or MINUTES_PER_WEEK


def _week_minute(point: str) -> int:
    """Convert "mo 07:15" to minutes since Monday 00:00."""
    day, clock = point.split(" ")
    return SCHEDULE_DAYS.index(day) * MINUTES_PER_DAY + _clock_minute(clock)


def _clock_minute(clock: str) -> int:
    """Convert "07:15" to minutes since midnight."""
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


def _clock(minute: int) -> str:
    """Convert minutes since midnight to "07:15"."""
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _weekday(minute: int) -> str:
    """Return the day of minutes since Monday 00:00, as "monday"."""
    return SCHEDULE_WEEKDAYS[minute // MINUTES_PER_DAY]


def _notation(minute: int) -> str:
    """Convert minutes since Monday 00:00 to "mo 07:15"."""
    day, rest = divmod(minute, MINUTES_PER_DAY)
    return f"{SCHEDULE_DAYS[day]} {_clock(rest)}"
