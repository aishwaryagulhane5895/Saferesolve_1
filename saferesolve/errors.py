"""Errors and exit codes shared by every command. Each exit code has one meaning, so a scheduler can rely on it."""
from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0               # every run read and verified
    NOT_VERIFIED = 1     # a run was read, but a file is changed, missing or unexpected: do not trust it
    NOT_FOUND = 2        # a named run does not exist in the source
    CONFIG = 3           # settings missing or invalid (env vars, key file)
    SOURCE_ERROR = 4     # the source could not be reached (Snowflake down, network, permission)


class SafeResolveError(Exception):
    exit_code = ExitCode.SOURCE_ERROR


class ConfigError(SafeResolveError):
    exit_code = ExitCode.CONFIG


class RunNotFound(SafeResolveError, LookupError):
    exit_code = ExitCode.NOT_FOUND


class SourceError(SafeResolveError):
    exit_code = ExitCode.SOURCE_ERROR


class UnsafeInput(SafeResolveError, ValueError):
    """A run name or file path from a source failed validation (never used in a command)."""
    exit_code = ExitCode.SOURCE_ERROR
