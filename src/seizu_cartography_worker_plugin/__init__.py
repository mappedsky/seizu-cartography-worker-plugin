"""Scheduled cartography syncs for Seizu, run by a separate worker image.

Seizu loads :data:`seizu_cartography_worker_plugin.plugin.PLUGIN`. The worker image
installs this package too, for ``registry``, ``payloads`` and ``contract_check``,
which import only the standard library. This module imports nothing: it is loaded
with each of them, and with ``workflows`` in Temporal's workflow sandbox.
"""
