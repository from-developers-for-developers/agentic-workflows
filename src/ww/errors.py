# SPDX-License-Identifier: GPL-3.0-or-later
"""Domain errors exposed as clear CLI failures."""


class WwError(Exception):
    """Base error for expected workflow failures."""


class ConfigurationError(WwError):
    """A workflow definition is missing or invalid."""


class StateError(WwError):
    """A task state is missing, invalid, or cannot transition."""


class UnreadableTaskError(StateError):
    """A task's stored state that this build of ww cannot read."""


class AlteredTaskError(UnreadableTaskError):
    """A task's state is not what this side's ww last wrote (``state_seals``)."""


# Printed after an ``UnreadableTaskError``: what an agent that hits one does.
UNREADABLE_TASK_ADVICE = (
    "ww cannot read this task; other tasks and new work are unaffected. Ask "
    "the operator, whose choice it is to repair, reset, or delete the task's "
    "directory; do not edit its state yourself."
)


class LockError(WwError):
    """A file lock could not be acquired within the configured wait bound."""
