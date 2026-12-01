from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    GENERAL_ERROR = 1
    VALIDATION_ERROR = 2
    WINDOW_NOT_FOUND = 3
    PRIVILEGE_ERROR = 4
    TIMEOUT = 5
    CANCELLED = 130


class WinInputSimError(Exception):
    """Base error with an associated CLI exit code."""

    exit_code: int = int(ExitCode.GENERAL_ERROR)

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class SchemaValidationError(WinInputSimError):
    exit_code = int(ExitCode.VALIDATION_ERROR)


class WindowNotFoundError(WinInputSimError):
    exit_code = int(ExitCode.WINDOW_NOT_FOUND)


class PrivilegeError(WinInputSimError):
    """Raised when UIPI or insufficient Windows elevation blocks an operation."""

    exit_code = int(ExitCode.PRIVILEGE_ERROR)


class WaitTimeoutError(WinInputSimError):
    exit_code = int(ExitCode.TIMEOUT)


class ExecutionCancelledError(WinInputSimError):
    exit_code = int(ExitCode.CANCELLED)


class BackendUnavailableError(WinInputSimError):
    exit_code = int(ExitCode.GENERAL_ERROR)
