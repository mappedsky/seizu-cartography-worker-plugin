"""Settings, read from the environment of Seizu's web and Temporal worker services."""

import os


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise ValueError(f"{name} must be a positive integer, not {raw!r}")
    return value


def task_queue() -> str:
    """The task queue the cartography worker polls. Set the same value on the worker."""
    return os.environ.get("CARTOGRAPHY_TASK_QUEUE", "").strip() or "seizu-cartography"


def module_timeout_seconds() -> int:
    """Default limit for one module run; an activity's ``timeout_minutes`` overrides it."""
    return _positive_int("CARTOGRAPHY_MODULE_TIMEOUT_SECONDS", 3600)


def module_wait_seconds() -> int:
    """How long a module run may wait for an overlapping run of the same module."""
    return _positive_int("CARTOGRAPHY_MODULE_WAIT_SECONDS", 3600)


def retry_attempts() -> int:
    """Attempts for one module run. Configuration errors are never retried."""
    return _positive_int("CARTOGRAPHY_SYNC_RETRY_ATTEMPTS", 2)


def validate() -> None:
    """Raise on an invalid value, at startup rather than in a request or a run."""
    module_timeout_seconds()
    module_wait_seconds()
    retry_attempts()
