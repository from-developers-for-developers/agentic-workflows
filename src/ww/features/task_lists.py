# SPDX-License-Identifier: GPL-3.0-or-later
"""The tasks that changed a feature: ``.ww/features/<name>.tasks``.

One line per task, its ID and its one-line description, oldest first:
``TASK-65  Collect token usage per task, step, role and model``. ww writes the
file, never an agent. Parallel branches each append a line, and Git keeps both
when merging (``init`` marks the files ``merge=union``), so a reader keeps the
first line of each task and ignores any repeat.
"""

from __future__ import annotations

import fcntl
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ww.state_directory import state_directory

from .maps import FEATURES_DIRECTORY

SUFFIX = ".tasks"
_SEPARATOR = "  "


@dataclass(frozen=True)
class TaskEntry:
    task_id: str
    description: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"id": self.task_id, "description": self.description}

    def line(self) -> str:
        return f"{self.task_id}{_SEPARATOR}{self.description}".rstrip()


def task_list_path(root: Path, name: str) -> Path:
    return root / FEATURES_DIRECTORY / f"{name}{SUFFIX}"


def read_task_list(root: Path, name: str) -> tuple[TaskEntry, ...]:
    """The tasks recorded for map ``name``, oldest first, each once."""
    path = task_list_path(root, name)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ()
    entries: dict[str, TaskEntry] = {}
    for line in text.splitlines():
        task_id, _, description = line.strip().partition(" ")
        if task_id and task_id not in entries:
            entries[task_id] = TaskEntry(task_id, description.strip())
    return tuple(entries.values())


def record_task(root: Path, name: str, task_id: str, description: str) -> bool:
    """Add ``task_id`` to map ``name``'s list unless it is there already.

    The description is kept to one line. Returns whether the file changed.
    """
    with _locked(root):
        if any(entry.task_id == task_id for entry in read_task_list(root, name)):
            return False
        path = task_list_path(root, name)
        existing = path.read_text(encoding="utf-8") if path.is_file() else ""
        separator = "" if not existing or existing.endswith("\n") else "\n"
        entry = TaskEntry(task_id, " ".join(description.split()))
        _replace(path, existing + separator + entry.line() + "\n")
    return True


@contextmanager
def _locked(root: Path) -> Iterator[None]:
    """One task-list write at a time: each reads, adds and replaces its file."""
    path = state_directory(root) / "locks" / "feature-task-lists.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def _replace(path: Path, text: str) -> None:
    """Write ``path`` whole in one step, never through a link at its name."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temporary, 0o644)  # noqa: PTH101 - a committed file
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
