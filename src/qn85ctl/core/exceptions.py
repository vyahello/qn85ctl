"""Exception hierarchy. Every error maps to an honest, user-facing message."""


class Qn85Error(Exception):
    """Base class for all qn85ctl errors."""


class SdbNotFoundError(Qn85Error):
    """The sdb executable could not be located."""


class DeviceNotFoundError(Qn85Error):
    """No device (or not the selected device) is connected."""


class DeviceSelectionError(Qn85Error):
    """Several devices are attached and none was selected."""


class OperationNotAllowedError(Qn85Error):
    """The operation is not on the verified allowlist for this device."""


class UnsupportedOperationError(Qn85Error):
    """The operation is known to be unsupported on this retail firmware."""


class InvalidAppIdError(Qn85Error):
    """An application ID is malformed or absent from the device inventory."""


class SafetyAbortError(Qn85Error):
    """The user did not confirm a potentially destructive operation."""


class SdbCommandError(Qn85Error):
    """An sdb invocation failed (non-zero exit, disconnect, timeout)."""

    def __init__(self, message: str, result=None):
        super().__init__(message)
        self.result = result


class MeasurementValidationError(Qn85Error):
    """Incoming measurement data failed validation."""
