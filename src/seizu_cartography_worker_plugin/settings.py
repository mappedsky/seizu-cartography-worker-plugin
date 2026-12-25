"""Settings, read from the environment of Seizu's web and Temporal worker services."""

import os
import re

from seizu_cartography_worker_plugin.registry import (
    ALWAYS_ENABLED_MODULES,
    MODULE_REGISTRY,
    OCI_REGISTRY_ID_PATTERN,
    parse_enabled_modules,
)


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


def enabled_modules() -> list[str]:
    """The modules a workflow may use, sorted.

    ``CARTOGRAPHY_ENABLED_MODULES`` empty means every module. Names this release
    does not have are ignored, and the structural stages are always included. Set
    it on the worker as well, which is where it is enforced.
    """
    configured = parse_enabled_modules(os.environ.get("CARTOGRAPHY_ENABLED_MODULES"))
    if not configured:
        return sorted(MODULE_REGISTRY)
    return sorted({name for name in configured if name in MODULE_REGISTRY} | ALWAYS_ENABLED_MODULES)


def module_timeout_seconds() -> int:
    """Default limit for one module run; an activity's ``timeout_minutes`` overrides it."""
    return _positive_int("CARTOGRAPHY_MODULE_TIMEOUT_SECONDS", 3600)


def _oci_registry_ids(variable: str) -> list[str]:
    names = parse_enabled_modules(os.environ.get(variable))
    if any(not re.fullmatch(OCI_REGISTRY_ID_PATTERN, name) for name in names):
        raise ValueError(f"{variable} must contain comma-separated registry IDs")
    return sorted(names)


def oci_registry_ids() -> list[str]:
    """The names the operator exposes to workflows."""
    return _oci_registry_ids("CARTOGRAPHY_OCI_REGISTRY_IDS")


def oci_query_registry_ids() -> list[str]:
    """The named registries whose inventory comes from an input query."""
    ids = _oci_registry_ids("CARTOGRAPHY_OCI_QUERY_REGISTRY_IDS")
    if set(ids) - set(oci_registry_ids()):
        raise ValueError("CARTOGRAPHY_OCI_QUERY_REGISTRY_IDS must be a subset of CARTOGRAPHY_OCI_REGISTRY_IDS")
    return ids


def module_wait_seconds() -> int:
    """How long a module run may wait for an overlapping run of the same module."""
    return _positive_int("CARTOGRAPHY_MODULE_WAIT_SECONDS", 3600)


def queue_wait_seconds() -> int:
    """How long a module run may wait for a cartography worker to pick it up."""
    return _positive_int("CARTOGRAPHY_QUEUE_WAIT_SECONDS", 600)


def retry_attempts() -> int:
    """Attempts for one module run. Configuration errors are never retried."""
    return _positive_int("CARTOGRAPHY_SYNC_RETRY_ATTEMPTS", 2)


def validate() -> None:
    """Raise on an invalid value, at startup rather than in a request or a run."""
    module_timeout_seconds()
    module_wait_seconds()
    queue_wait_seconds()
    retry_attempts()
    oci_query_registry_ids()
