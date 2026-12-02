# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct work an agent session registers without the agent doing anything.

With ww's hooks installed, ``session-start`` notes where the session began
(its directory and commit) and ``stop``, after every turn, registers the
commits the session made since as direct work on the session's task. The
agent only chats, edits and commits; ``record`` remains for naming a ticket
or giving a better summary, and for sessions without the hooks.

A commit counts as the session's only when all of these hold, so in doubt
nothing is registered and ``record`` or reconciliation still can:

- it is on the session's branch since the last check (first parent only, so
  a merge brings in none of the merged branch's commits);
- the local git user committed it, after the session began (a pull brings in
  other people's commits, which stay out);
- ww does not know it already: a ww handler made it, or it is registered as
  some task's direct work;
- it was not made while a workflow run worked in the same directory, which
  makes it that run's work.

The session's task is the one it last registered on: the task an agent's
``record`` put one of these commits on, or else one ww assigns on the first
commit. A project whose task IDs are explicit gets none assigned; there the
agent's ``record`` names the task.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ww.contracts import CLOSED_RUN_STATUSES
from ww.direct_work import (
    GIT_EXTENSION,
    DirectCommit,
    DirectWork,
    reconciled_summary,
)
from ww.errors import StateError
from ww.extensions.store import ExtensionStore
from ww.task_ids import EXPLICIT_TASK_FORMAT, candidate_task_ids, task_id_claimed
from ww.workspace import resolve_workspace

if TYPE_CHECKING:
    from ww.extensions import ExtensionRegistry
    from ww.storage import Storage

SESSIONS_DIRECTORY = "sessions"
# A session ID becomes a file name, so only these characters are accepted.
_SESSION_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_LOG_FORMAT = "%H%x1f%s%x1f%cI%x1f%ce"
_LOG_FIELDS = 4


@dataclass(frozen=True)
class SessionRecord:
    """Where a session began and how far ww has looked at its commits."""

    agent: str
    session: str
    directory: str
    started_at: str
    head: str
    task_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "session": self.session,
            "directory": self.directory,
            "started_at": self.started_at,
            "head": self.head,
            "task_id": self.task_id,
        }

    @classmethod
    def from_dict(cls, data: object) -> SessionRecord | None:
        if not isinstance(data, dict):
            return None
        fields = ("agent", "session", "directory", "started_at", "head")
        if not all(isinstance(data.get(key), str) for key in fields):
            return None
        task_id = data.get("task_id")
        return cls(
            agent=data["agent"],
            session=data["session"],
            directory=data["directory"],
            started_at=data["started_at"],
            head=data["head"],
            task_id=task_id if isinstance(task_id, str) else None,
        )


def begin_session(
    storage: Storage, agent: str, session: str | None, directory: Path | None
) -> str:
    """Note where ``session`` begins; a resumed session keeps its record."""
    path = _record_path(storage, agent, session)
    if path is None:
        return "no session ID"
    if _read(path) is not None:
        return "session known"
    where = (directory or storage.root).resolve()
    head = _git(where, "rev-parse", "HEAD")
    if head is None:
        return "not a git checkout"
    record = SessionRecord(agent, str(session), str(where), _now(), head.strip())
    storage.locks.atomic_write(path, json.dumps(record.to_dict(), indent=2) + "\n")
    return "session noted"


def register_session_commits(
    storage: Storage,
    extensions: ExtensionRegistry,
    agent: str,
    session: str | None,
    directory: Path | None,
) -> str:
    """Register the session's new commits as direct work; a word on what happened.

    A session ww has no record of, because it began before the hooks were
    installed, is noted now and registers from here on.
    """
    path = _record_path(storage, agent, session)
    if path is None:
        return "no session ID"
    record = _read(path)
    if record is None:
        begin_session(storage, agent, session, directory)
        return "session noted"
    where = Path(record.directory)
    head = (_git(where, "rev-parse", "HEAD") or "").strip()
    if not head or head == record.head:
        return "no new commits"
    candidates = _session_commits(where, record)
    known = _known_commits(storage)
    task_id = record.task_id
    for commit in candidates:
        owner = known.get(commit.sha)
        if owner:
            # The agent registered this one itself: its task is the session's.
            task_id = owner
    fresh = tuple(
        commit
        for commit in candidates
        if commit.sha not in known
        and not _inside_run(storage, where, commit.committed_at)
    )
    decision = "no new commits of the session's"
    if fresh:
        task_id = task_id or _assign_task(storage, extensions)
        if task_id is None:
            decision = "no task ID to assign: the project's task IDs are explicit"
        else:
            tasks = storage.task_persistence
            with tasks.lock_task(task_id):
                tasks.append_direct_work(
                    task_id,
                    DirectWork(_now(), reconciled_summary(fresh), "session", fresh),
                )
            decision = f"registered {len(fresh)} commit(s) on {task_id}"
    updated = SessionRecord(
        record.agent,
        record.session,
        record.directory,
        record.started_at,
        head,
        task_id,
    )
    storage.locks.atomic_write(path, json.dumps(updated.to_dict(), indent=2) + "\n")
    return decision


def _record_path(storage: Storage, agent: str, session: str | None) -> Path | None:
    if session is None or not _SESSION_ID.fullmatch(session):
        return None
    if not _SESSION_ID.fullmatch(agent.replace(":", "-")):
        return None
    return (
        storage.runtime_path
        / SESSIONS_DIRECTORY
        / agent.replace(":", "-")
        / f"{session}.json"
    )


def _read(path: Path) -> SessionRecord | None:
    try:
        return SessionRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return None


def _session_commits(where: Path, record: SessionRecord) -> tuple[DirectCommit, ...]:
    """The local user's commits on the branch since the last check, oldest first."""
    user = (_git(where, "config", "user.email") or "").strip().lower()
    output = _git(
        where,
        "log",
        "--reverse",
        "--first-parent",
        f"--format={_LOG_FORMAT}",
        f"{record.head}..HEAD",
    )
    started = _moment(record.started_at)
    commits = []
    for line in (output or "").splitlines():
        fields = line.split("\x1f")
        if len(fields) != _LOG_FIELDS or not fields[0]:
            continue
        sha, subject, committed_at, email = fields
        if not user or email.strip().lower() != user:
            continue
        moment = _moment(committed_at)
        if started is None or moment is None or moment < started:
            continue
        commits.append(DirectCommit(sha, subject, committed_at))
    return tuple(commits)


def _known_commits(storage: Storage) -> dict[str, str]:
    """Each commit ww knows, with the task registering it ('' for a handler's)."""
    known: dict[str, str] = {}
    store = ExtensionStore(storage.root, GIT_EXTENSION)
    for line in store.read_lines("commits.jsonl"):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("sha"), str):
            known[entry["sha"]] = ""
    for task_id in _every_task(storage):
        try:
            registered = storage.task_persistence.read_direct_work(task_id)
        except (StateError, ValueError, OSError):
            continue
        for work in registered:
            for commit in work.commits:
                known[commit.sha] = task_id
    return known


def _inside_run(storage: Storage, where: Path, committed_at: str) -> bool:
    """Whether a workflow run worked in ``where`` when the commit was made."""
    moment = _moment(committed_at)
    if moment is None:
        return True
    resolved = where.resolve()
    tasks = storage.task_persistence
    for task_id in _every_task(storage):
        try:
            runs, _, _ = tasks.read_task_record(task_id)
        except (StateError, ValueError, OSError):
            continue
        for run in runs:
            state = run.state
            directory = (
                resolve_workspace(storage.root, state.working_directory)
                or storage.root.resolve()
            )
            if directory != resolved:
                continue
            start = _moment(state.created_at)
            end = (
                _moment(state.updated_at)
                if state.status in CLOSED_RUN_STATUSES
                else None
            )
            if start is not None and start <= moment and (end is None or moment <= end):
                return True
    return False


def _every_task(storage: Storage) -> tuple[str, ...]:
    tasks = storage.task_persistence
    found: list[str] = []
    for task_id in tasks.task_ids():
        found.append(task_id)
        found.extend(tasks.child_task_ids(task_id))
    return tuple(found)


def _assign_task(storage: Storage, extensions: ExtensionRegistry) -> str | None:
    task_format = extensions.task_format()
    if task_format == EXPLICIT_TASK_FORMAT:
        return None
    for candidate in candidate_task_ids(task_format):
        if not task_id_claimed(
            candidate, tasks=storage.task_persistence, extensions=extensions
        ):
            return candidate
    return None


def _git(cwd: Path, *arguments: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *arguments],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _moment(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
