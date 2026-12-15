# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs that were open while this side's store was shared with a sandbox.

In agbox's shared mode a sandbox writes this checkout's ``.ww``, and a run's
saved plan holds the commands ww runs for it. When the project moves to
isolated mode, ``ww peer isolate`` marks every run then open as untrusted in
``.ww/untrusted-runs.json``: any of its saved plan could have been edited.
A command that would act on such a run is refused until the operator, having
looked at it, accepts it with ``ww peer trust <task> --yes``, or discards it
with ``ww reset``. Recompiling cannot vouch for a run instead: the plan ww
runs is the concrete one, which items, gotos and replans change on purpose,
so no fresh compile can tell an edit from progress.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ww.contracts import run_is_open
from ww.errors import StateError
from ww.storage import Storage

UNTRUSTED_FILE = "untrusted-runs.json"
# What a command naming an untrusted task may still do: look at it, or drop it.
ALLOWED_COMMANDS = frozenset(
    {
        "status",
        "instruction",
        "requirements",
        "handoff",
        "artifacts",
        "items",
        "item",
        "documents",
        "metadata",
        "codename",
        "lookup",
        "reset",
        "peer",
    }
)


@dataclass(frozen=True)
class UntrustedRun:
    task_id: str
    run_id: str
    marked_at: str

    def to_dict(self) -> dict[str, str]:
        return {
            "task_id": self.task_id,
            "run_id": self.run_id,
            "marked_at": self.marked_at,
        }


def _path(storage: Storage) -> Path:
    return storage.runtime_path / UNTRUSTED_FILE


def untrusted_runs(storage: Storage) -> tuple[UntrustedRun, ...]:
    """The runs marked untrusted, oldest first; none when no file is there."""
    path = _path(storage)
    if not path.is_file():
        return ()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise StateError(f"cannot read {path}: {error}") from error
    entries = data.get("runs") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise StateError(f"{path} holds no list of runs")
    found = []
    for entry in entries:
        if isinstance(entry, dict) and all(
            isinstance(entry.get(key), str)
            for key in ("task_id", "run_id", "marked_at")
        ):
            found.append(
                UntrustedRun(entry["task_id"], entry["run_id"], entry["marked_at"])
            )
    return tuple(found)


def _write(storage: Storage, runs: tuple[UntrustedRun, ...]) -> None:
    path = _path(storage)
    if not runs:
        path.unlink(missing_ok=True)
        return
    storage.locks.atomic_write(
        path, json.dumps({"runs": [run.to_dict() for run in runs]}, indent=2) + "\n"
    )


def mark_open_runs(storage: Storage) -> tuple[UntrustedRun, ...]:
    """Mark every open run of this side's store untrusted; return them."""
    tasks = storage.task_persistence
    moment = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    known = {(run.task_id, run.run_id) for run in untrusted_runs(storage)}
    marked = list(untrusted_runs(storage))
    for top in tasks.task_ids():
        for task_id in (top, *tasks.child_task_ids(top)):
            try:
                runs, _, _ = tasks.read_task_record(task_id)
            except StateError:
                continue
            for run in runs:
                key = (task_id, run.run_id)
                if run_is_open(run.state.status) and key not in known:
                    marked.append(UntrustedRun(task_id, run.run_id, moment))
                    known.add(key)
    _write(storage, tuple(marked))
    return tuple(marked)


def trust(storage: Storage, task_id: str) -> tuple[UntrustedRun, ...]:
    """Clear the task's marks; return those cleared."""
    runs = untrusted_runs(storage)
    cleared = tuple(run for run in runs if run.task_id == task_id)
    if not cleared:
        raise StateError(f"{task_id} has no run marked untrusted")
    _write(storage, tuple(run for run in runs if run.task_id != task_id))
    return cleared


def clear_marks(storage: Storage, task_id: str) -> None:
    """Drop the task's marks, if any: ``reset`` discarded the runs they named."""
    runs = untrusted_runs(storage)
    kept = tuple(run for run in runs if run.task_id != task_id)
    if len(kept) != len(runs):
        _write(storage, kept)


def untrusted_refusal(storage: Storage, command: str, task_id: str) -> str | None:
    """Why ``command`` may not act on ``task_id``, while a run of it is marked."""
    if command in ALLOWED_COMMANDS:
        return None
    marked = [run for run in untrusted_runs(storage) if run.task_id == task_id]
    if not marked:
        return None
    runs = ", ".join(run.run_id for run in marked)
    return (
        f"{task_id} run {runs} was open while this checkout was shared with a "
        "sandbox, which could edit the commands its saved plan runs; look at it "
        f"(`ww status {task_id}`), then accept it with `ww peer trust {task_id} "
        f"--yes`, or discard it with `ww reset {task_id} --yes`"
    )
