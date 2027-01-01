"""Test the conversion between gateway time slots and switch points per day."""

import copy
from pathlib import Path

from plugwise.constants import SCHEDULE_TAG
from plugwise.exceptions import InvalidScheduleError, ScheduleNotWritableError
from plugwise.helper import rule_slots
from plugwise.schedule import (
    merge_days,
    not_writable_reason,
    schedule_blocks,
    schedule_days,
)
import pytest

from defusedxml import ElementTree as etree

USERDATA = Path(__file__).parent.parent / "userdata"
OVERLAPPING = [
    {"start": "tu 10:00", "end": "mo 10:00", "setpoint": 16.0},
    {"start": "mo 10:00", "end": "we 10:00", "setpoint": 15.0},
]


def _userdata_schedules():
    """Return the time slots of every schedule rule in the captured gateway data."""
    schedules = []
    for path in sorted(USERDATA.glob("*/core.domain_objects.xml")):
        tree = etree.parse(path).getroot()
        for rule in tree.findall("rule"):
            if rule.find(f'template[@tag="{SCHEDULE_TAG}"]') is not None:
                schedules.append(rule_slots(rule))
    return schedules


def test_round_trip_userdata_schedules():
    """Test that rewriting every captured schedule keeps its days and stays writable."""
    schedules = [
        slots
        for slots in _userdata_schedules()
        if not_writable_reason(slots) is None and len(slots) > 1
    ]
    assert schedules
    for slots in schedules:
        rewritten = merge_days(slots, {})
        assert schedule_days(rewritten) == schedule_days(slots)
        assert not_writable_reason(rewritten) is None


def test_overlapping_slots_become_switch_points():
    """Test that each slot runs until the next start, whatever its end."""
    days = schedule_days(OVERLAPPING)
    assert days["monday"] == [{"at": "10:00", "setpoint": 15.0}]
    assert days["tuesday"] == [{"at": "10:00", "setpoint": 16.0}]
    assert not_writable_reason(OVERLAPPING) is None

    slots = merge_days(OVERLAPPING, {"friday": [{"at": "08:00", "preset": "home"}]})
    assert [(slot["start"], slot["end"]) for slot in slots] == [
        ("mo 10:00", "tu 10:00"),
        ("tu 10:00", "fr 08:00"),
        ("fr 08:00", "mo 10:00"),
    ]


def test_merge_replaces_only_the_given_days():
    """Test that a change to one day keeps the others, also when emptying a day."""
    week = [*OVERLAPPING, {"start": "we 18:00", "end": "mo 10:00", "preset": "away"}]
    slots = merge_days(week, {"tuesday": []})
    assert slots == [
        {"start": "mo 10:00", "end": "we 18:00", "setpoint": 15.0},
        {"start": "we 18:00", "end": "mo 10:00", "preset": "away"},
    ]


def test_heating_and_cooling_setpoints_are_kept():
    """Test that a rewrite keeps the heating and cooling setpoints of other days."""
    slots = [
        {"start": "mo 07:00", "end": "sa 23:00", "preset": "home"},
        {
            "start": "sa 23:00",
            "end": "mo 07:00",
            "heating_setpoint": 18.5,
            "cooling_setpoint": 23.5,
        },
    ]
    assert not_writable_reason(slots) is None
    rewritten = merge_days(slots, {"monday": [{"at": "08:00", "preset": "away"}]})
    assert rewritten[-1] == {
        "start": "sa 23:00",
        "end": "mo 08:00",
        "heating_setpoint": 18.5,
        "cooling_setpoint": 23.5,
    }


def test_schedule_errors_can_be_copied():
    """Test that a schedule error survives a copy and a rebuild with its reason."""
    for error in (
        InvalidScheduleError("too_few_points"),
        ScheduleNotWritableError("gap"),
    ):
        rebuild, args = error.__reduce__()[:2]
        for copied in (copy.copy(error), copy.deepcopy(error), rebuild(*args)):
            assert copied.reason == error.reason
            assert str(copied) == str(error)
        assert "at least two switch points" in str(
            InvalidScheduleError("too_few_points")
        )
    with pytest.raises(InvalidScheduleError):
        merge_days([], {"monday": [{"at": "07:00", "preset": "home"}]})


def test_schedule_error_with_unknown_reason_can_be_rendered():
    """Test that a reason added by a future gateway remains readable."""
    error = ScheduleNotWritableError("new_reason")
    assert str(error) == "Plugwise: schedule not written because new_reason"


def test_read_days_can_be_written_back():
    """Test that a day as read, with heating and cooling setpoints, can be written back."""
    slots = [
        {"start": "mo 07:00", "end": "sa 23:00", "preset": "home"},
        {
            "start": "sa 23:00",
            "end": "mo 07:00",
            "heating_setpoint": 18.5,
            "cooling_setpoint": 23.5,
        },
    ]
    saturday = schedule_days(slots)["saturday"]
    assert saturday == [
        {"at": "23:00", "heating_setpoint": 18.5, "cooling_setpoint": 23.5}
    ]
    assert merge_days(slots, {"saturday": saturday}) == slots


def test_written_days_have_no_gaps():
    """Test that each written slot ends where the next one starts."""
    slots = merge_days(
        [],
        {
            "monday": [{"at": "07:00", "preset": "home"}],
            "thursday": [{"at": "22:00", "setpoint": 16.0}],
        },
    )
    assert [(slot["start"], slot["end"]) for slot in slots] == [
        ("mo 07:00", "th 22:00"),
        ("th 22:00", "mo 07:00"),
    ]
    assert not_writable_reason(slots) is None


@pytest.mark.parametrize(
    ("point", "cooling", "reason"),
    [
        ({"heating_setpoint": 18.0, "cooling_setpoint": 24.0}, False, "no_cooling"),
        (
            {"heating_setpoint": 24.0, "cooling_setpoint": 18.0},
            True,
            "heating_above_cooling",
        ),
        ({"heating_setpoint": 18.0, "cooling_setpoint": 40.0}, True, "setpoint_range"),
        ({"heating_setpoint": 18.0}, True, "preset_or_setpoint"),
        ({"cooling_setpoint": 24.0, "setpoint": 20.0}, True, "preset_or_setpoint"),
    ],
)
def test_heating_and_cooling_setpoints_are_checked(point, cooling, reason):
    """Test that a heating and cooling pair is refused when it cannot be stored."""
    days = {"monday": [{"at": "07:00", "preset": "home"}, {"at": "22:00", **point}]}
    with pytest.raises(InvalidScheduleError) as err:
        merge_days([], days, cooling)
    assert err.value.reason == reason


def test_blocks_run_from_one_switch_point_to_the_next():
    """Test that blocks cross midnight and the last one runs into next week."""
    days = schedule_days(
        [
            {"start": "mo 07:00", "end": "mo 23:00", "preset": "home"},
            {"start": "mo 23:00", "end": "sa 08:30", "preset": "asleep"},
            {
                "start": "sa 08:30",
                "end": "mo 07:00",
                "heating_setpoint": 18.5,
                "cooling_setpoint": 23.5,
            },
        ]
    )
    assert schedule_blocks(days) == [
        {
            "start_day": "monday",
            "start": "07:00",
            "end_day": "monday",
            "end": "23:00",
            "preset": "home",
        },
        {
            "start_day": "monday",
            "start": "23:00",
            "end_day": "saturday",
            "end": "08:30",
            "preset": "asleep",
        },
        {
            "start_day": "saturday",
            "start": "08:30",
            "end_day": "monday",
            "end": "07:00",
            "heating_setpoint": 18.5,
            "cooling_setpoint": 23.5,
        },
    ]


def test_blocks_of_short_schedules():
    """Test that one switch point is a whole week and no switch points are no blocks."""
    assert schedule_blocks({"friday": [{"at": "10:00", "setpoint": 15.0}]}) == [
        {
            "start_day": "friday",
            "start": "10:00",
            "end_day": "friday",
            "end": "10:00",
            "setpoint": 15.0,
        }
    ]
    assert not schedule_blocks({"monday": []})


def test_blocks_of_every_captured_schedule_cover_the_week():
    """Test that the blocks of each captured schedule join up without gaps."""
    for slots in _userdata_schedules():
        blocks = schedule_blocks(schedule_days(slots))
        for block, following in zip(blocks, blocks[1:] + blocks[:1], strict=True):
            assert (block["end_day"], block["end"]) == (
                following["start_day"],
                following["start"],
            )
