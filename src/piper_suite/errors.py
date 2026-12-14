"""Unified exception hierarchy and CLI exit code mapping."""

from __future__ import annotations

EXIT_OK = 0
EXIT_RUNTIME = 1
EXIT_USAGE = 2
EXIT_VALIDATION = 3
EXIT_INTERRUPT = 130


class PiperSuiteError(Exception):
    """Base error with an associated CLI exit code."""

    exit_code: int = EXIT_RUNTIME


class RuntimeFailure(PiperSuiteError):
    """Runtime, hardware communication, or execution failure (exit code 1)."""

    exit_code = EXIT_RUNTIME


class UsageError(PiperSuiteError):
    """CLI argument or file I/O usage error (exit code 2)."""

    exit_code = EXIT_USAGE


class ValidationError(PiperSuiteError):
    """Configuration, schema, contract, or dataset validation error (exit code 3)."""

    exit_code = EXIT_VALIDATION


def exit_code_for(exc: BaseException) -> int:
    """Map an exception instance to the suite's standard CLI exit code."""
    if isinstance(exc, KeyboardInterrupt):
        return EXIT_INTERRUPT
    if isinstance(exc, PiperSuiteError):
        return exc.exit_code
    return EXIT_RUNTIME
