# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct work an agent session registers without the agent doing anything.

With ww's hooks installed, ``session-start`` notes where the session began
(its repository and commit) and ``stop``, after every turn, registers the
commits the session made since as direct work. The agent only chats, edits
and commits; ``record`` remains for sessions without the hooks and for a
better summary.

A commit counts as the session's only when all of these hold, so in doubt
nothing is registered and ``record`` or reconciliation still can:

- it is on the session's branch since the last check (first parent only, so
  a merge brings in none of the merged branch's commits);
- the local git user committed it, and wrote it since the last check: an
  amend, a rebase or a cherry-pick keeps the author date of the work it
  rewrites, so rewritten commits are not registered twice, and a pull brings
  in other people's commits, which stay out;
- ww does not know it already: a ww handler made it, or it is registered as
  some task's direct work;
- no workflow run worked in the same repository when it was made, which makes
  it that run's work. A run left open counts for twelve hours after its last
  change, so a forgotten one does not hold registration back for good.

Each commit goes to the task its message names, when that is a task ww holds;
otherwise to the session's task. The session's task is the last one a commit
named, or the one the agent's own ``record`` put a session commit on, or else
one ww assigns on the first commit, claimed under the task's lock as
``start`` claims one.

Registration is refused up front, and the session is told nothing about it,
where it cannot work: no session ID, no git checkout, no ``user.email``, or a
project whose task IDs are explicit. Two sessions in the same checkout cannot
be told apart by git: each may register the other's commits, so such sessions
should work in separate worktrees.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ww.contracts import CLOSED_RUN_STATUSES
from ww.direct_work import (
    GIT_EXTENSION,
    NO_SIGNATURES,
    DirectCommit,
    DirectWork,
    project_checkout,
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
# The decisions of a session whose commits ww registers.
REGISTERING = ("session noted", "session known")
# A session ID becomes a file name, so only these characters are accepted.
_SESSION_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
# Per commit: SHA, author date, commit date, committer email, subject, message.
_LOG_FORMAT = "%H%x1f%aI%x1f%cI%x1f%ce%x1f%s%x1f%B%x1e"
_LOG_FIELDS = 6
# How long an unclosed run still counts as working in its directory.
OPEN_RUN_GRACE = timedelta(hours=12)
# How many registered commits a session remembers by author date and subject.
AUTHORED_KEPT = 200
# Session records untouched this long are removed when a session begins.
SESSION_RETENTION_SECONDS = 30 * 24 * 3600


@dataclass(frozen=True)
class SessionRecord:
    """Where a session began and how far ww has looked at its commits."""

    agent: str
    session: str
    # The repository's top level, whatever subdirectory the session runs in.
    directory: str
    started_at: str
    head: str
    # When ``head`` was read; commits written before it were seen then.
    checked_at: str
    task_id: str | None = None
    # The author date and subject of each commit it registered, newest last:
    # a rewritten commit keeps both, so it is not registered again.
    authored: tuple[str, ...] = ()
    # The tip of every local branch when last checked, so a task branch that
    # moved (in its worktree, say) is found without reading every task.
    tips: tuple[tuple[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "session": self.session,
            "directory": self.directory,
            "started_at": self.started_at,
            "head": self.head,
            "checked_at": self.checked_at,
            "task_id": self.task_id,
            "authored": list(self.authored),
            "tips": dict(self.tips),
        }

    @classmethod
    def from_dict(cls, data: object) -> SessionRecord | None:
        if not isinstance(data, dict):
            return None
        fields = ("agent", "session", "directory", "started_at", "head")
        if not all(isinstance(data.get(key), str) for key in fields):
            return None
        checked_at = data.get("checked_at")
        task_id = data.get("task_id")
        authored = data.get("authored")
        tips = data.get("tips")
        return cls(
            agent=data["agent"],
            session=data["session"],
            directory=data["directory"],
            started_at=data["started_at"],
            head=data["head"],
            checked_at=checked_at
            if isinstance(checked_at, str)
            else data["started_at"],
            task_id=task_id if isinstance(task_id, str) else None,
            authored=tuple(
                value
                for value in (authored if isinstance(authored, list) else ())
                if isinstance(value, str)
            ),
            tips=tuple(
                (branch, sha)
                for branch, sha in (tips.items() if isinstance(tips, dict) else ())
                if isinstance(branch, str) and isinstance(sha, str)
            ),
        )


def begin_session(
    storage: Storage,
    extensions: ExtensionRegistry,
    agent: str,
    session: str | None,
    directory: Path | None,
) -> str:
    """Note where ``session`` begins; a resumed session keeps its record.

    The decision is one of ``REGISTERING`` only when ww will register the
    session's commits; anything else says why it will not.
    """
    path = _record_path(storage, agent, session)
    if path is None:
        return "no session ID"
    if extensions.task_format() == EXPLICIT_TASK_FORMAT:
        return "not registering: the project's task IDs are explicit"
    if _read(path) is not None:
        return "session known"
    where = directory or storage.root
    now = _now()
    top = (_git(where, "rev-parse", "--show-toplevel") or "").strip()
    head = (_git(where, "rev-parse", "HEAD") or "").strip()
    if not top or not head:
        return "not registering: not a git checkout with a commit"
    if not _same_repository(where, storage.root):
        # A submodule, a vendored or a sibling checkout: its commits are not
        # this project's work.
        return "not registering: the session works outside this project"
    if not (_git(where, "config", "user.email") or "").strip():
        return "not registering: git has no user.email"
    _prune(path.parent.parent)
    record = SessionRecord(
        agent,
        str(session),
        str(Path(top).resolve()),
        now,
        head,
        now,
        tips=_tips(Path(top)),
    )
    _write(storage, path, record)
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
        return begin_session(storage, extensions, agent, session, directory)
    if not project_checkout(storage.root, record.directory):
        # The record is in ww's store, which an agent may have written.
        return "not registering: the session's checkout is not this project's"
    where = Path(record.directory)
    # Read before HEAD, so a commit made in between is written after it.
    checked_at = _now()
    head = (_git(where, "rev-parse", "HEAD") or "").strip()
    tips = _tips(where)
    if (not head or head == record.head) and tips == record.tips:
        return "no new commits"
    branches = _task_branches(storage)
    current = (_git(where, "branch", "--show-current") or "").strip()
    task_id = branches.get(current) or record.task_id
    counts: list[str] = []
    authored = list(record.authored)
    if head and head != record.head:
        task_id = _register_checkout(
            storage, extensions, record, where, task_id, authored, counts
        )
    # Task branches that moved elsewhere, in a task's worktree say.
    previous = dict(record.tips)
    for branch, sha in tips:
        owner = branches.get(branch)
        if owner is None or branch == current or previous.get(branch) == sha:
            continue
        commits = _branch_commits(
            storage, where, record, owner, previous.get(branch), sha, authored
        )
        if commits:
            _append(storage, extensions, owner, commits)
            counts.append(f"{len(commits)} commit(s) on {owner}")
    _write(
        storage,
        path,
        SessionRecord(
            record.agent,
            record.session,
            record.directory,
            record.started_at,
            head or record.head,
            checked_at,
            task_id,
            tuple(authored[-AUTHORED_KEPT:]),
            tips,
        ),
    )
    return (
        "registered " + ", ".join(counts)
        if counts
        else "no new commits of the session's"
    )


def _register_checkout(
    storage: Storage,
    extensions: ExtensionRegistry,
    record: SessionRecord,
    where: Path,
    task_id: str | None,
    authored: list[str],
    counts: list[str],
) -> str | None:
    """Register the session checkout's new commits; the session's task after."""
    candidates = _session_commits(where, record)
    registered = _registered_commits(storage)
    task_ids = set(_every_task(storage))
    for commit, _, _ in candidates:
        owner = registered.get(commit.sha)
        if owner is not None and owner[1] == "agent":
            # The agent registered this one itself: its task is the session's.
            task_id = owner[0]
    windows = _run_windows(storage, where)
    batches: list[tuple[str | None, list[DirectCommit]]] = []
    for commit, authored_at, message in candidates:
        key = f"{authored_at} {commit.subject}"
        if (
            commit.sha in registered
            or key in authored
            or _inside(commit.committed_at, windows)
        ):
            continue
        authored.append(key)
        named = _named_task(message, task_ids)
        target = named or task_id
        if named:
            task_id = named
        if batches and batches[-1][0] == target:
            batches[-1][1].append(commit)
        else:
            batches.append((target, [commit]))
    for target, commits in batches:
        placed = _append(storage, extensions, target, tuple(commits))
        if target is None:
            task_id = placed
        counts.append(f"{len(commits)} commit(s) on {placed}")
    return task_id


def _branch_commits(
    storage: Storage,
    where: Path,
    record: SessionRecord,
    task_id: str,
    previous: str | None,
    tip: str,
    authored: list[str],
) -> tuple[DirectCommit, ...]:
    """The local user's new commits on ``task_id``'s branch since the last check.

    Read from the tip the branch had at the last check, on its first-parent
    line, with the same filters as the session's own checkout: the commit's
    author is the local user and its author date is after the last check. A
    rebase or a pull moves the tip with commits that fail them (rebased ones
    keep their author date, pulled ones their author), so neither is
    registered as the session's work.
    """
    since = previous if previous is not None else record.head
    candidates = _new_commits(where, f"{since}..{tip}", record.checked_at)
    if not candidates:
        return ()
    try:
        runs, _, _ = storage.task_persistence.read_task_record(task_id)
    except (StateError, ValueError, OSError):
        runs = ()
    windows = []
    for run in runs:
        start = _moment(run.state.created_at)
        last = _moment(run.state.updated_at)
        if start is None or last is None:
            continue
        closed = run.state.status in CLOSED_RUN_STATUSES
        windows.append((start, last if closed else last + OPEN_RUN_GRACE))
    registered = _registered_commits(storage)
    commits = []
    for commit, authored_at, _ in candidates:
        key = f"{authored_at} {commit.subject}"
        if (
            commit.sha in registered
            or key in authored
            or _inside(commit.committed_at, tuple(windows))
        ):
            continue
        authored.append(key)
        commits.append(commit)
    return tuple(commits)


def _task_branches(storage: Storage) -> dict[str, str]:
    """Each branch ww/git recorded for a task, with the task, latest record last."""
    owners: dict[str, str] = {}
    store = ExtensionStore(storage.root, GIT_EXTENSION)
    for line in store.read_lines("branches.jsonl"):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("branch"), str)
            and isinstance(entry.get("task_id"), str)
        ):
            owners[entry["branch"]] = entry["task_id"]
    return owners


def _tips(where: Path) -> tuple[tuple[str, str], ...]:
    """Every local branch with the commit it points at, sorted by name."""
    output = _git(
        where, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads"
    )
    pairs = []
    for line in (output or "").splitlines():
        branch, _, sha = line.partition(" ")
        if branch and sha:
            pairs.append((branch, sha))
    return tuple(sorted(pairs))


def _append(
    storage: Storage,
    extensions: ExtensionRegistry,
    task_id: str | None,
    commits: tuple[DirectCommit, ...],
) -> str:
    """Append one ``session`` entry; without a task, claim a new one for it."""
    tasks = storage.task_persistence
    if task_id is not None:
        with tasks.lock_task(task_id):
            # Another session's hook may have registered them meanwhile.
            known = {
                commit.sha
                for work in tasks.read_direct_work(task_id)
                for commit in work.commits
            }
            fresh = tuple(commit for commit in commits if commit.sha not in known)
            if fresh:
                tasks.append_direct_work(
                    task_id,
                    DirectWork(_now(), reconciled_summary(fresh), "session", fresh),
                )
        return task_id
    entry = DirectWork(_now(), reconciled_summary(commits), "session", commits)
    for candidate in candidate_task_ids(extensions.task_format()):
        with tasks.lock_task(candidate):
            if task_id_claimed(candidate, tasks=tasks, extensions=extensions):
                continue
            tasks.append_direct_work(candidate, entry)
            return candidate
    raise StateError("could not generate an unused task ID")


def _record_path(storage: Storage, agent: str, session: str | None) -> Path | None:
    name = agent.replace(":", "-")
    if session is None or not _SESSION_ID.fullmatch(session):
        return None
    if not _SESSION_ID.fullmatch(name):
        return None
    return storage.runtime_path / SESSIONS_DIRECTORY / name / f"{session}.json"


def _read(path: Path) -> SessionRecord | None:
    try:
        return SessionRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return None


def _write(storage: Storage, path: Path, record: SessionRecord) -> None:
    storage.locks.atomic_write(path, json.dumps(record.to_dict(), indent=2) + "\n")


def _prune(sessions: Path) -> None:
    """Remove session records nothing has touched for a month."""
    cutoff = time.time() - SESSION_RETENTION_SECONDS
    for path in sessions.glob("*/*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def _session_commits(
    where: Path, record: SessionRecord
) -> tuple[tuple[DirectCommit, str, str], ...]:
    """The local user's commits written in the checkout since the last check."""
    return _new_commits(where, f"{record.head}..HEAD", record.checked_at)


def _new_commits(
    where: Path, revisions: str, since: str
) -> tuple[tuple[DirectCommit, str, str], ...]:
    """The local user's first-parent commits in ``revisions`` authored after ``since``.

    Each with its author date and its message, oldest first.
    """
    user = (_git(where, "config", "user.email") or "").strip().lower()
    output = _git(
        where,
        *NO_SIGNATURES,
        "log",
        "--reverse",
        "--first-parent",
        f"--format={_LOG_FORMAT}",
        "--end-of-options",
        revisions,
    )
    checked = _moment(since)
    commits = []
    for chunk in (output or "").split("\x1e"):
        fields = chunk.strip("\n").split("\x1f")
        if len(fields) != _LOG_FIELDS or not fields[0]:
            continue
        sha, authored_at, committed_at, email, subject, message = fields
        if not user or email.strip().lower() != user:
            continue
        moment = _moment(authored_at)
        if checked is None or moment is None or moment < checked:
            continue
        commits.append((DirectCommit(sha, subject, committed_at), authored_at, message))
    return tuple(commits)


def _same_repository(where: Path, root: Path) -> bool:
    """Whether ``where`` is a checkout or worktree of the repository at ``root``."""

    def common(directory: Path) -> str:
        found = _git(
            directory, "rev-parse", "--path-format=absolute", "--git-common-dir"
        )
        return str(Path(found.strip()).resolve()) if found and found.strip() else ""

    mine = common(root)
    return bool(mine) and common(where) == mine


def _registered_commits(storage: Storage) -> dict[str, tuple[str, str]]:
    """Each commit ww knows, with the task and source registering it.

    A ww handler's commit has no task: ``("", "handler")``.
    """
    known: dict[str, tuple[str, str]] = {}
    store = ExtensionStore(storage.root, GIT_EXTENSION)
    for line in store.read_lines("commits.jsonl"):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("sha"), str):
            known[entry["sha"]] = ("", "handler")
    for task_id in _every_task(storage):
        try:
            registered = storage.task_persistence.read_direct_work(task_id)
        except (StateError, ValueError, OSError):
            continue
        for work in registered:
            for commit in work.commits:
                known[commit.sha] = (task_id, work.source)
    return known


def _named_task(message: str, task_ids: set[str]) -> str | None:
    """The first task ww holds whose ID the commit message names."""
    for match in re.finditer(r"[\w/-]+", message):
        token = match.group()
        if token in task_ids:
            return token
    return None


def _run_windows(
    storage: Storage, where: Path
) -> tuple[tuple[datetime, datetime], ...]:
    """When workflow runs worked in ``where``, read once per call."""
    resolved = where.resolve()
    windows = []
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
            start = _moment(state.created_at)
            last = _moment(state.updated_at)
            if directory != resolved or start is None or last is None:
                continue
            closed = state.status in CLOSED_RUN_STATUSES
            windows.append((start, last if closed else last + OPEN_RUN_GRACE))
    return tuple(windows)


def _inside(committed_at: str, windows: tuple[tuple[datetime, datetime], ...]) -> bool:
    moment = _moment(committed_at)
    if moment is None:
        return True
    return any(start <= moment <= end for start, end in windows)


def _every_task(storage: Storage) -> tuple[str, ...]:
    tasks = storage.task_persistence
    found: list[str] = []
    for task_id in tasks.task_ids():
        found.append(task_id)
        found.extend(tasks.child_task_ids(task_id))
    return tuple(found)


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
