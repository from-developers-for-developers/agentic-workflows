# SPDX-License-Identifier: GPL-3.0-or-later
"""What ww knows about each headless run: one JSON record per launch.

A launch's record is its single authority.  ww writes it before starting the
supervisor, the supervisor (:mod:`ww.headless.supervisor`) updates it while
the agent runs and when it ends, and ``ww wait`` and the pages only read it.
Records live beside the run's other files, under
``.ww/tasks/<task>/runs/<run>/headless/``, with the agent's output and
error streams next to each record.  The environment the agent ran with is
never written down: it may hold secrets.

A record says a run is going; only its locks say whether anything still runs.
The supervisor holds ``<id>.supervisor.lock`` and the agent ``<id>.agent.lock``
for as long as each lives, and the system frees them when it ends, however it
ends: a crash, a kill or a restart of the machine.  A run whose locks are both
free is ``lost``, and nothing is signalled that does not hold its lock, so a
process ID the system gave to another program is never stopped.

A record is read only where it says it belongs: its own task, run and ID name
the file it is in, so writing it back never reaches another file.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import stat
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from ww.agents import TokenCounts
from ww.errors import StateError
from ww.state_directory import state_directory
from ww.task_ids import validate_task_id

LaunchStatus = Literal[
    # Recorded, supervisor not yet reporting.
    "starting",
    "running",
    # The agent's program ended by itself, with ``exit_code``.
    "exited",
    # The supervisor stopped it: it ran longer than its timeout, or printed
    # nothing for longer than its idle timeout.
    "timed_out",
    "idle",
    # The program could not be started at all.
    "could_not_start",
    # Someone stopped it, such as ``reset``.
    "stopped",
    # Its supervisor ended without saying how the run ended: ww or the
    # machine stopped under it.
    "lost",
]
FINISHED: frozenset[LaunchStatus] = frozenset(
    {"exited", "timed_out", "idle", "could_not_start", "stopped", "lost"}
)
DIRECTORY = "headless"
# How long a just-written record may wait for its supervisor to take its lock.
STARTUP_SECONDS = 60.0
# What ww names a launch (``new_id``); a record naming anything else is not
# one ww wrote.
_ID = re.compile(r"[0-9a-f]{8}")
LOST = (
    "its supervisor ended without recording how the run ended, as when ww is "
    "stopped or the machine restarts"
)


def new_id() -> str:
    return secrets.token_hex(4)


@dataclass(frozen=True)
class LaunchRecord:
    """One start of an agent's program for one step of one run."""

    id: str
    task_id: str
    run_id: str
    item_id: str
    step: str
    agent: str
    argv: tuple[str, ...]
    workspace: str
    started_at: str
    assignment: str | None = None
    # The parallel branch it works on, when the step is a parallel group.
    branch: str | None = None
    # The launch this one resumes, continuing its agent session.
    resumes: str | None = None
    # ww resumed the session by itself, once, because the agent ended
    # cleanly without recording its result.
    reminder: bool = False
    timeout_minutes: float | None = None
    idle_timeout_minutes: float | None = None
    status: LaunchStatus = "starting"
    supervisor_pid: int | None = None
    agent_pid: int | None = None
    session_id: str | None = None
    exit_code: int | None = None
    ended_at: str | None = None
    # Why it could not start, or how it was stopped.
    error: str | None = None
    usage: TokenCounts = field(default_factory=TokenCounts)
    # The manager gave the step back to a session: ww no longer waits on it.
    released: bool = False
    # When it was recorded, in nanoseconds: orders launches of one second.
    sequence: int = 0

    @property
    def finished(self) -> bool:
        return self.status in FINISHED

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["argv"] = list(self.argv)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LaunchRecord:
        known = {each.name for each in fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        values["argv"] = tuple(values.get("argv", ()))
        usage = values.get("usage")
        values["usage"] = (
            TokenCounts(**usage) if isinstance(usage, dict) else TokenCounts()
        )
        return cls(**values)


class LaunchStore:
    """The launch records of one task's runs, under ``root/.ww/tasks``."""

    def __init__(self, root: Path) -> None:
        self.tasks = state_directory(root) / "tasks"

    def directory(self, task_id: str, run_id: str) -> Path:
        validate_task_id(task_id)
        return self.tasks / task_id / "runs" / run_id / DIRECTORY

    def path(self, record: LaunchRecord) -> Path:
        return self.directory(record.task_id, record.run_id) / f"{record.id}.json"

    def output_path(self, record: LaunchRecord) -> Path:
        return self.directory(record.task_id, record.run_id) / f"{record.id}.out.jsonl"

    def error_path(self, record: LaunchRecord) -> Path:
        return self.directory(record.task_id, record.run_id) / f"{record.id}.err.log"

    def write(self, record: LaunchRecord) -> None:
        write_record(self.path(record), record)

    def read(self, path: Path) -> LaunchRecord | None:
        """The record at ``path``; ``None`` unless its task, run and ID name
        that very file, as in every record ww writes.  A sandbox may have
        written the file: its fields must never steer ww to another path."""
        record = read_record(path)
        if record is None or not _ID.fullmatch(record.id):
            return None
        try:
            belongs = self.path(record) == path
        except StateError:
            return None
        return record if belongs else None

    def runs(self, task_id: str, run_id: str) -> tuple[LaunchRecord, ...]:
        """The run's launches, oldest first."""
        directory = self.directory(task_id, run_id)
        records = []
        for path in sorted(directory.glob("*.json")):
            record = self.read(path)
            if record is not None:
                records.append(self.reconcile(record))
        return tuple(
            sorted(records, key=lambda each: (each.sequence, each.started_at, each.id))
        )

    def latest(
        self, task_id: str, run_id: str, item_id: str, branch: str | None = None
    ) -> LaunchRecord | None:
        """The newest launch for ``item_id`` (and ``branch``) in the run."""
        found = [
            each
            for each in self.runs(task_id, run_id)
            if each.item_id == item_id and each.branch == branch
        ]
        return found[-1] if found else None

    def running(self, agent: str) -> int:
        """How many of ``agent``'s launches are going, in every task."""
        return sum(
            1
            for path in self.tasks.glob(f"**/{DIRECTORY}/*.json")
            if (record := self.read(path)) is not None
            and record.agent == agent
            and not self.reconcile(record).finished
        )

    def supervisor_lock(self, record: LaunchRecord) -> Path:
        directory = self.directory(record.task_id, record.run_id)
        return directory / f"{record.id}.supervisor.lock"

    def agent_lock(self, record: LaunchRecord) -> Path:
        return self.directory(record.task_id, record.run_id) / f"{record.id}.agent.lock"

    def alive(self, record: LaunchRecord) -> tuple[bool | None, bool | None]:
        """Whether the supervisor and the agent still run; ``None`` when unknown."""
        return held(self.supervisor_lock(record)), held(self.agent_lock(record))

    def reconcile(self, record: LaunchRecord) -> LaunchRecord:
        """``record``, recorded ``lost`` when nothing of its run runs any more."""
        if record.finished:
            return record
        supervisor, agent = self.alive(record)
        if supervisor or agent:
            return record
        if supervisor is None and agent is None:
            if not _older_than(record, STARTUP_SECONDS):
                return record
            if record.status == "running" and _pid_alive(record.supervisor_pid):
                # Written by an earlier ww, without locks: trust a live pid.
                return record
        lost = replace(record, status="lost", error=LOST, ended_at=_now())
        self.write(lost)
        return lost

    def release(self, record: LaunchRecord) -> LaunchRecord:
        released = replace(record, released=True)
        self.write(released)
        return released


def held(path: Path) -> bool | None:
    """Whether a live process holds the lock file ``path``; ``None`` without one.

    Only the run's own lock file counts.  A symbolic link, or a file linked
    under another name too, could lend it the lock of any process, ww's own
    included, so it counts as free: nothing is signalled for it.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        opened, found = os.fstat(descriptor), os.lstat(path)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (found.st_dev, found.st_ino)
        ):
            return False
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return None
    finally:
        os.close(descriptor)
    return False


def take(path: Path) -> int | None:
    """Hold the lock file ``path`` for as long as the returned descriptor is open.

    ``None`` when another process holds it already.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    return descriptor


def _older_than(record: LaunchRecord, seconds: float) -> bool:
    if record.sequence:
        return time.time_ns() - record.sequence > seconds * 1e9
    try:
        started = datetime.fromisoformat(record.started_at)
    except ValueError:
        return True
    return (datetime.now(timezone.utc) - started).total_seconds() > seconds


def _pid_alive(pid: int | None) -> bool:
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_record(path: Path) -> LaunchRecord | None:
    """The record at ``path``; ``None`` unless it is a readable regular file.

    It is opened without following a link or waiting on a pipe, so a planted
    FIFO cannot hang ww.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        with os.fdopen(descriptor, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            data = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        return LaunchRecord.from_dict(data)
    except TypeError:
        return None


def write_record(path: Path, record: LaunchRecord) -> None:
    """Replace the record at ``path`` in one step, so a reader never sees half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(record.to_dict(), handle, indent=2)
            handle.write("\n")
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
