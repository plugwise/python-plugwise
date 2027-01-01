"""Plugwise Smile Exceptions."""

from plugwise.constants import MAX_SETPOINT, MIN_SETPOINT


class PlugwiseException(Exception):
    """Base error class for this Plugwise library."""


class ConnectionFailedError(PlugwiseException):
    """Raised when unable to connect."""


class DataMissingError(PlugwiseException):
    """Raised when expected data is missing."""


class InvalidAuthentication(PlugwiseException):
    """Raised when unable to authenticate."""


class InvalidSetupError(PlugwiseException):
    """Raised when adding an Anna while an Adam exists."""


class PlugwiseError(PlugwiseException):
    """Raise when a non-specific error happens."""


class UnsupportedDeviceError(PlugwiseException):
    """Raised when device is not supported."""


class DeviceSetupError(PlugwiseException):
    """Raised when device is missing critical setup data."""


class ResponseError(PlugwiseException):
    """Raised when empty or error in response returned."""


class InvalidXMLError(PlugwiseException):
    """Raised when response holds incomplete or invalid XML data."""


class XMLDataMissingError(PlugwiseException):
    """Raised when xml data is empty."""


SCHEDULE_ERRORS = {
    "duplicate_time": "a day has two switch points at the same time. Give each switch point on a day its own time.",
    "gap": "a time slot ends before the next one starts. Change the schedule in the Plugwise app.",
    "heating_above_cooling": "a heating setpoint is above its cooling setpoint. Give the cooling setpoint the higher value.",
    "invalid_time": "a switch point time is not written as HH:MM. Use a time such as 07:15.",
    "no_cooling": "the gateway cannot cool, so a switch point cannot have a heating and a cooling setpoint. Use a preset or a setpoint.",
    "other_settings": "it holds settings other than a preset or a setpoint. Change the schedule in the Plugwise app.",
    "preset_or_setpoint": "a switch point needs a time and either a preset, a setpoint, or a heating and a cooling setpoint. Give each switch point one of these.",
    "setpoint_range": f"a setpoint is outside the allowed range. Use a value between {MIN_SETPOINT:g} and {MAX_SETPOINT:g}.",
    "too_few_points": "a schedule needs at least two switch points in the week. Add a switch point.",
    "unknown_day": "a day is not one of monday to sunday. Use the English day names in lower case.",
    "unknown_preset": "a preset is unknown. Use home, asleep, away, vacation or no_frost.",
    "unreadable_slots": "a time slot on the gateway cannot be read. Change the schedule in the Plugwise app.",
}


class ScheduleError(PlugwiseError):
    """Raised when a schedule write is refused; reason says why."""

    def __init__(self, reason: str) -> None:
        """Keep the reason as the only argument, so the error can be copied."""
        self.reason = reason
        super().__init__(reason)

    def __str__(self) -> str:
        """Return the message for the reason."""
        return (
            "Plugwise: schedule not written because "
            f"{SCHEDULE_ERRORS.get(self.reason, self.reason)}"
        )


class InvalidScheduleError(ScheduleError):
    """Raised when the switch points given for a schedule are not valid."""


class ScheduleNotWritableError(ScheduleError):
    """Raised when the schedule on the gateway cannot be rewritten without losing data."""
