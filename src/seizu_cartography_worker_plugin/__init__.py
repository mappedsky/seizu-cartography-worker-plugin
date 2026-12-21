"""Scheduled cartography syncs for Seizu, run by a separate worker image.

Seizu loads :data:`seizu_cartography_worker_plugin.plugin.PLUGIN`. This module
imports nothing: Temporal's workflow sandbox imports it with ``workflows``.
"""
