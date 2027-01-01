# SPDX-License-Identifier: GPL-3.0-or-later
"""Another side's tasks, read-only: what ``ww tasks``, ``ww status`` and
``ww visualize`` show of a peer's store.

A peer's tasks are read through :class:`ww.peer_store.PeerStore` alone, and
only as far as their envelope goes (see :mod:`ww.task_envelope`): the runs,
their workflow, status, times and description, the step artifacts' names
and text, and the headless launches as the peer recorded them. Nothing here
decodes a plan, a step value or a command, nothing probes whether a launch
is alive, and nothing is written: a peer's task is data to show, labelled
with its side, never work to select or run.

A peer's task is named ``<side>/<task>`` and its runs ``<side>/<task>/<run>``,
so neither is ever mistaken for a task of this side; its codename is shown
as ``<side>/<codename>`` and never resolves here. Two stores hold the same
task only when the project's tasks carry external IDs (``task_format:
explicit``) and both use the same one; a task handed to a sandbox will join
that rule.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ww.contracts import BOOTSTRAP_REQUEST_PREFIX
from ww.errors import StateError
from ww.peer_store import PeerStore, PeerUnreadableError
from ww.sides import Peer
from ww.storage_adapters.task_document import TASK_STATE_SCHEMA_VERSION
from ww.task_envelope import (
    RUNS_DIRECTORY,
    STEPS_DIRECTORY,
    TASK_STATE_FILE,
    TaskEnvelope,
    envelope_from,
)
from ww.task_ids import natural_order
from ww.usage.store import USAGE_DIRECTORY, Stretch

TASKS_DIRECTORY = "tasks"
# How deep child tasks nest under a peer's task, at most.
MAX_CHILD_DEPTH = 6
# How many step artifacts of one run are listed, at most.
MAX_ARTIFACTS = 500
# The directory of a run's headless launch records (``ww.headless.records``).
HEADLESS_DIRECTORY = "headless"
_MARKERS = (TASK_STATE_FILE, "direct-work.json")


@dataclass(frozen=True)
class PeerLaunch:
    """One headless launch as the peer recorded it, never probed here."""

    launch_id: str
    step: str | None
    agent: str | None
    status: str | None
    started_at: str | None
    ended_at: str | None
    exit_code: int | None

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.launch_id,
            "step": self.step,
            "agent": self.agent,
            "status": self.status,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "exit_code": self.exit_code,
        }


@dataclass(frozen=True)
class PeerTask:
    """One task of a peer, as its envelope has it."""

    peer: Peer
    task_id: str
    envelope: TaskEnvelope
    codename: str | None = None
    # The tokens its side recorded for it (``ww usage``).
    tokens: int = 0

    @property
    def side(self) -> str:
        return self.peer.side

    @property
    def reference(self) -> str:
        return f"{self.side}/{self.task_id}"

    @property
    def shown_codename(self) -> str | None:
        return f"{self.side}/{self.codename}" if self.codename else None

    def run_reference(self, run_id: str) -> str:
        return f"{self.reference}/{run_id}"


@dataclass(frozen=True)
class PeerTasks:
    """A peer's tasks, or why its store could not be read."""

    peer: Peer
    tasks: tuple[PeerTask, ...] = ()
    unreadable: str | None = None


def read_peer_tasks(peer: Peer) -> PeerTasks:
    """Every task in ``peer``'s store, children after their parent."""
    store = PeerStore(peer)
    try:
        listed = store.entries(TASKS_DIRECTORY)
    except PeerUnreadableError as error:
        return PeerTasks(peer, unreadable=str(error))
    tasks: list[PeerTask] = []
    names = sorted(
        (
            entry.name
            for entry in listed
            if entry.kind == "directory"
            and not entry.name.startswith(BOOTSTRAP_REQUEST_PREFIX)
        ),
        key=natural_order,
    )
    for name in names:
        for task_id in _with_children(store, name):
            tasks.append(_task(store, task_id))
    return PeerTasks(peer, tuple(tasks))


def read_peer_task(peer: Peer, task_id: str) -> PeerTask:
    """One task of ``peer``; a :class:`StateError` when it has none such."""
    store = PeerStore(peer)
    parts = _task_parts(task_id)
    try:
        names = {entry.name for entry in store.entries(TASKS_DIRECTORY, *parts)}
    except PeerUnreadableError as error:
        raise StateError(f"{peer.side} has no task {task_id!r}: {error}") from error
    if not names & set(_MARKERS):
        raise StateError(f"{peer.side} has no task {task_id!r}")
    return _task(store, task_id)


def find_peer_task(peers: tuple[Peer, ...], name: str) -> PeerTask | None:
    """The peer task ``name`` would mean there, by ID or codename, if any.

    Only to tell the operator whose task it is: it never resolves to one.
    """
    folded = name.strip().casefold()
    for peer in peers:
        for task in read_peer_tasks(peer).tasks:
            if folded in {task.task_id.casefold(), (task.codename or "").casefold()}:
                return task
    return None


def peer_step_artifacts(peer: Peer, task_id: str, run_id: str) -> tuple[str, ...]:
    """The Markdown files under the run's ``steps``, relative and sorted.

    Unreadable directories and links are left out, not reported.
    """
    store = PeerStore(peer)
    base = (TASKS_DIRECTORY, *_task_parts(task_id), RUNS_DIRECTORY, run_id)
    found: list[str] = []
    pending: list[tuple[str, ...]] = [(STEPS_DIRECTORY,)]
    while pending and len(found) < MAX_ARTIFACTS:
        relative = pending.pop()
        try:
            entries = store.entries(*base, *relative)
        except PeerUnreadableError:
            continue
        for entry in entries:
            path = (*relative, entry.name)
            if entry.kind == "directory" and len(path) <= MAX_CHILD_DEPTH:
                pending.append(path)
            elif entry.kind == "file" and entry.name.endswith(".md"):
                found.append("/".join(path[1:]))
    return tuple(sorted(found)[:MAX_ARTIFACTS])


def peer_artifact_text(peer: Peer, task_id: str, run_id: str, reference: str) -> str:
    """The text of one step artifact of a peer's run."""
    parts = tuple(part for part in reference.split("/") if part)
    if not reference.endswith(".md") or not parts:
        raise StateError(f"{reference!r} is not a step artifact")
    try:
        return PeerStore(peer).read_text(
            TASKS_DIRECTORY,
            *_task_parts(task_id),
            RUNS_DIRECTORY,
            run_id,
            STEPS_DIRECTORY,
            *parts,
        )
    except PeerUnreadableError as error:
        raise StateError(str(error)) from error


def peer_launches(peer: Peer, task_id: str, run_id: str) -> tuple[PeerLaunch, ...]:
    """The run's headless launches as the peer recorded them, oldest first."""
    store = PeerStore(peer)
    directory = (
        TASKS_DIRECTORY,
        *_task_parts(task_id),
        RUNS_DIRECTORY,
        run_id,
        HEADLESS_DIRECTORY,
    )
    try:
        entries = store.entries(*directory)
    except PeerUnreadableError:
        return ()
    launches = []
    for entry in entries:
        if entry.kind != "file" or not entry.name.endswith(".json"):
            continue
        record = store.load_json(*directory, entry.name)
        if isinstance(record, dict):
            launches.append(_launch(entry.name.removesuffix(".json"), record))
    return tuple(
        sorted(launches, key=lambda each: (each.started_at or "", each.launch_id))
    )


def _task(store: PeerStore, task_id: str) -> PeerTask:
    parts = _task_parts(task_id)

    def load(*relative: str) -> object:
        try:
            return store.read_json(TASKS_DIRECTORY, *parts, *relative)
        except PeerUnreadableError as error:
            raise ValueError(str(error)) from error

    codename = store.load_json(TASKS_DIRECTORY, *parts, "codename.json")
    named = codename.get("codename") if isinstance(codename, dict) else None
    try:
        names = {entry.name for entry in store.entries(TASKS_DIRECTORY, *parts)}
    except PeerUnreadableError:
        names = set()
    # A task registered only through direct work has no index and no runs.
    direct_only = TASK_STATE_FILE not in names and "direct-work.json" in names
    return PeerTask(
        store.peer,
        task_id,
        TaskEnvelope(task_id) if direct_only else envelope_from(load, task_id),
        named if isinstance(named, str) and named else None,
        _tokens(store, parts),
    )


def _tokens(store: PeerStore, parts: tuple[str, ...]) -> int:
    *parents, name = parts
    try:
        records = store.read_json_lines(
            USAGE_DIRECTORY, TASKS_DIRECTORY, *parents, f"{name}.jsonl"
        )
    except PeerUnreadableError:
        return 0
    return sum(Stretch.from_dict(record).counts.total for record in records)


def _with_children(store: PeerStore, task_id: str) -> tuple[str, ...]:
    """``task_id`` when it holds a task, then every child task under it."""
    found: list[str] = []
    pending: list[tuple[str, ...]] = [(task_id,)]
    while pending:
        parts = pending.pop(0)
        try:
            entries = store.entries(TASKS_DIRECTORY, *parts)
        except PeerUnreadableError:
            continue
        names = {entry.name for entry in entries}
        if names & set(_MARKERS) or len(parts) == 1:
            found.append("/".join(parts))
        if len(parts) < MAX_CHILD_DEPTH:
            pending.extend(
                (*parts, entry.name)
                for entry in entries
                if entry.kind == "directory" and entry.name != RUNS_DIRECTORY
            )
    return tuple(found)


def _task_parts(task_id: str) -> tuple[str, ...]:
    parts = tuple(task_id.split("/"))
    if not all(parts):
        raise StateError(f"{task_id!r} is not a task ID")
    return parts


def _launch(launch_id: str, record: dict[str, Any]) -> PeerLaunch:
    def text(name: str) -> str | None:
        value = record.get(name)
        return value if isinstance(value, str) and value else None

    exit_code = record.get("exit_code")
    return PeerLaunch(
        launch_id,
        text("step"),
        text("agent"),
        text("status"),
        text("started_at"),
        text("ended_at"),
        exit_code
        if isinstance(exit_code, int) and not isinstance(exit_code, bool)
        else None,
    )


def render_peer_status(task: PeerTask, run_id: str | None, as_json: bool) -> str:
    """``ww status <side>/<task>``: the task as its side recorded it, read-only.

    ``run_id`` narrows it to one run. Every value is the peer's own record;
    nothing is probed or decoded beyond the envelope.
    """
    runs = [run for run in task.envelope.runs if run_id in {None, run.run_id}]
    if run_id is not None and not runs:
        raise StateError(f"{task.reference} has no run {run_id!r}")
    views = [
        (
            run,
            peer_step_artifacts(task.peer, task.task_id, run.run_id),
            peer_launches(task.peer, task.task_id, run.run_id),
        )
        for run in runs
    ]
    status = (runs[-1].status if runs else None) or "unreadable"
    if as_json:
        body = {
            "side": task.side,
            "task_id": task.task_id,
            "reference": task.reference,
            "codename": task.shown_codename,
            "status": status,
            "unreadable": task.envelope.problem,
            "schema_version": task.envelope.schema_version,
            "written_by": task.envelope.written_by,
            "read_only": True,
            "runs": [
                {
                    "run": run.run_id,
                    "reference": task.run_reference(run.run_id),
                    "workflow": run.workflow,
                    "status": run.status,
                    "created_at": run.created_at,
                    "updated_at": run.updated_at,
                    "written_by": run.written_by,
                    "description": run.description,
                    "artifacts": list(artifacts),
                    "headless": [launch.to_dict() for launch in launches],
                }
                for run, artifacts, launches in views
            ],
        }
        return json.dumps(body, indent=2) + "\n"
    lines = [
        f"# {task.reference} · read-only",
        "",
        f"Written by {task.side} in its own store and shown as it recorded it: "
        "ww never acts on it here (`ww adopt` takes a run over).",
        "",
        f"status: {status}",
    ]
    if task.shown_codename:
        lines.append(f"codename: {task.shown_codename}")
    if task.envelope.problem:
        lines.append(f"unreadable: {task.envelope.problem}")
    version = task.envelope.schema_version
    if version is not None and version != TASK_STATE_SCHEMA_VERSION:
        writer = task.envelope.written_by
        lines.append(
            f"schema: {version}"
            + (f", written by ww {writer}" if writer else "")
            + f" (this ww writes {TASK_STATE_SCHEMA_VERSION}; shown from its "
            "envelope)"
        )
    for run, artifacts, launches in views:
        lines += [
            "",
            f"## {task.run_reference(run.run_id)}",
            "",
            f"workflow: {run.workflow or 'unknown'}",
            f"status: {run.status or 'unknown'}",
            f"started: {run.created_at or 'unknown'}",
            f"updated: {run.updated_at or 'unknown'}",
        ]
        if run.description:
            lines.append(f"description ({task.side}): {run.description}")
        if artifacts:
            lines.append("step artifacts: " + ", ".join(artifacts))
        for launch in launches:
            ended = f", exit {launch.exit_code}" if launch.exit_code is not None else ""
            lines.append(
                f"headless {launch.launch_id}: {launch.step or '?'} by "
                f"{launch.agent or '?'}, {launch.status or 'unknown'}{ended} "
                f"(as {task.side} recorded it)"
            )
    return "\n".join(lines) + "\n"
