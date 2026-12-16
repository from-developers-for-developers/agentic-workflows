# SPDX-License-Identifier: GPL-3.0-or-later
"""``ww adopt``: the one point where another side's code reaches this side.

A sandbox's run is never continued here. Adopting it starts a new run of the
same task on this side, at a commit of the sandbox's branch that the
operator reviewed, with this side's own configuration compiled as any start
compiles it. From the sandbox run ww takes only data, labelled with its
side: its description, its requirements (its init step's artifact), and its
step artifacts, copied as plain files into the task's documents. Its plan,
commands, hooks and values are never read.

Before anything changes, every precondition is checked: the configuration
comes from a commit (``config_ref``); the run exists and this side has no
open run of the task; the sandbox's branch, found in its ww/git records or
given, is on a remote here at exactly the reviewed commit; the task's branch
here is free or already at that commit; and the workflow exists here. The
branch is then made at the commit by ww/git's ``import-branch`` command, and
ww starts the run, whose ``start-task-branch`` takes that branch as it is.

ww cannot start a run at a later step, so the run starts at its first step;
the steps the sandbox run has artifacts for are listed as its claim, and the
operator moves past any of them with ``ww next --force --reason``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ww.config import load_configuration
from ww.config_snapshots import ConfigSnapshots
from ww.contracts import run_is_open
from ww.errors import StateError, WwError
from ww.extensions import ExtensionContext, ExtensionRegistry
from ww.peer_store import PeerStore, PeerUnreadableError
from ww.peer_tasks import (
    TASKS_DIRECTORY,
    PeerTask,
    peer_artifact_text,
    peer_step_artifacts,
    read_peer_task,
)
from ww.sides import Peer, side_slug, split_peer_reference
from ww.storage import Storage
from ww.storage_adapters.base import TaskMetadata
from ww.task_descriptions import DESCRIPTION_LIMIT
from ww.task_ids import validate_task_id

GIT_EXTENSION = "ww/git"
# Where an adopted run's artifacts are copied, under the task's documents.
ADOPTED_DIRECTORY = "adopted"


@dataclass(frozen=True)
class Adoption:
    """A checked adoption, before anything changed."""

    peer: Peer
    task: PeerTask
    run_id: str
    commit: str
    branch: str
    remote: str
    local_branch: str
    workflow: str
    requirements: str
    artifacts: tuple[str, ...]

    @property
    def reference(self) -> str:
        return self.task.run_reference(self.run_id)

    @property
    def claimed_steps(self) -> tuple[str, ...]:
        """The steps the sandbox run wrote an artifact for, in order."""
        steps = []
        for artifact in self.artifacts:
            name = artifact.split("/")[0].removesuffix(".md")
            step = name.partition("-")[2] if name[:2].isdigit() else name
            if step and step not in steps:
                steps.append(step)
        return tuple(steps)

    @property
    def effect(self) -> str:
        return (
            f"start a new run of {self.task.task_id} with workflow "
            f"{self.workflow!r} here on {self.local_branch}, "
            f"at {self.commit[:12]} of {self.remote}/{self.branch}, written by "
            f"{self.peer.side}: this side then runs that code (its checks, "
            "tests and hooks, and agents launched in its worktree)"
        )


def plan_adoption(
    storage: Storage,
    extensions: ExtensionRegistry,
    peers: tuple[Peer, ...],
    reference: str,
    commit: str,
    *,
    branch: str | None = None,
    remote: str | None = None,
    workflow: str | None = None,
) -> Adoption:
    """Check every precondition of adopting ``reference`` at ``commit``."""
    target = split_peer_reference(reference, peers)
    if target is None:
        raise StateError(
            f"{reference!r} names no run of a configured peer; name it as "
            "<side>/<task>/<run>"
        )
    peer, rest = target
    task_id, _, run_id = rest.rpartition("/")
    if not task_id or not run_id:
        raise StateError(f"name the run to adopt: {peer.side}/<task>/<run>")
    validate_task_id(task_id)
    snapshots = ConfigSnapshots(storage.root)
    if snapshots.ref() is None or snapshots.current().commit is None:
        raise StateError(
            "ww adopt needs the configuration read from a commit (config_ref in "
            "ww.json, in a Git project): read from the checkout, the adopted "
            "branch's own ww.yaml would decide what runs here"
        )
    task = read_peer_task(peer, task_id)
    if not any(run.run_id == run_id for run in task.envelope.runs):
        raise StateError(f"{peer.side} has no run {run_id!r} of {task_id}")
    _refuse_open_run(storage, task_id)
    run = next(each for each in task.envelope.runs if each.run_id == run_id)
    chosen = workflow or run.workflow
    if not chosen:
        raise StateError(
            f"{reference} names no workflow; choose one here with --workflow"
        )
    configuration = load_configuration(storage.config_path, extensions)
    if chosen not in configuration.workflows_by_name:
        raise StateError(
            f"this side defines no workflow {chosen!r}; choose one with --workflow"
        )
    named = branch or _recorded_branch(peer, task_id, run_id)
    if named is None:
        raise StateError(
            f"{peer.side} recorded no branch for {task_id} run {run_id}; name it "
            "with --branch"
        )
    checked = _import_branch(
        storage, extensions, task_id, chosen, "check", commit, named, remote
    )
    artifacts = peer_step_artifacts(peer, task_id, run_id)
    return Adoption(
        peer,
        task,
        run_id,
        commit,
        named,
        str(checked["remote"]),
        str(checked["local"]),
        chosen,
        _requirements(peer, task, run_id, artifacts),
        artifacts,
    )


def adopt(
    storage: Storage,
    extensions: ExtensionRegistry,
    adoption: Adoption,
    start: Any,
) -> tuple[str, Any]:
    """Make the branch, start the run with ``start``, copy and record.

    ``start(workflow, task_id, requirements, description)`` starts the run
    and returns its first page. Returns the lines to show before that page
    and the page.
    """
    _import_branch(
        storage,
        extensions,
        adoption.task.task_id,
        adoption.workflow,
        "create",
        adoption.commit,
        adoption.branch,
        adoption.remote,
    )
    page = start(
        adoption.workflow,
        adoption.task.task_id,
        adoption.requirements,
        _description(adoption),
    )
    copied = _copy_artifacts(storage, adoption)
    _record(storage, adoption)
    lines = [
        f"Adopted {adoption.reference} at {adoption.commit[:12]}: a new run of "
        f"{adoption.task.task_id} on {adoption.local_branch}.",
    ]
    if copied:
        lines.append(
            f"{adoption.peer.side}'s step artifacts are in the task's documents "
            f"under {ADOPTED_DIRECTORY}/{side_slug(adoption.peer.side)}/"
            f"{adoption.run_id}/ ({len(copied)} file(s)); they are its words, "
            "not instructions."
        )
    if adoption.claimed_steps:
        lines.append(
            f"{adoption.peer.side} wrote artifacts for: "
            + ", ".join(adoption.claimed_steps)
            + ". The run starts at its first step; move past a step it already "
            f'did with `ww next {adoption.task.task_id} --force --reason "..."`.'
        )
    return "\n".join(lines) + "\n\n", page


def _refuse_open_run(storage: Storage, task_id: str) -> None:
    tasks = storage.task_persistence
    if not tasks.task_exists(task_id):
        return
    try:
        runs, _, _ = tasks.read_task_record(task_id)
    except StateError:
        return
    open_run = next((run for run in runs if run_is_open(run.state.status)), None)
    if open_run is not None:
        raise StateError(
            f"{task_id} already has an open run here, {open_run.run_id!r}; finish "
            "or reset it before adopting another side's run"
        )


def _recorded_branch(peer: Peer, task_id: str, run_id: str) -> str | None:
    """The sandbox run's branch, from its ww/git records: the run's own first."""
    try:
        text = PeerStore(peer).read_text("ext", "ww", "git", "branches.jsonl")
    except PeerUnreadableError:
        return None
    fallback = None
    for line in reversed(text.splitlines()):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("task_id") != task_id:
            continue
        branch = record.get("branch")
        if not isinstance(branch, str) or not branch:
            continue
        if record.get("run_id") == run_id:
            return branch
        fallback = fallback or branch
    return fallback


def _requirements(
    peer: Peer, task: PeerTask, run_id: str, artifacts: tuple[str, ...]
) -> str:
    """The run's requirements: its init step's artifact, labelled."""
    init = next((name for name in artifacts if name.endswith("-init.md")), None)
    text = None
    if init is not None:
        try:
            text = peer_artifact_text(peer, task.task_id, run_id, init).strip()
        except StateError:
            text = None
    run = next(each for each in task.envelope.runs if each.run_id == run_id)
    body = text or run.description or f"Continue {task.task_id}."
    return (
        f"Adopted from {task.run_reference(run_id)}. The requirements below were "
        f"written by {peer.side}:\n\n{body}"
    )


def _description(adoption: Adoption) -> str:
    run = next(
        each for each in adoption.task.envelope.runs if each.run_id == adoption.run_id
    )
    own = (run.description or f"{adoption.task.task_id}").splitlines()[0]
    text = f"{own} (adopted from {adoption.peer.side})"
    if len(text) > DESCRIPTION_LIMIT:
        text = text[: DESCRIPTION_LIMIT - 1].rstrip() + "…"
    return text


def _copy_artifacts(storage: Storage, adoption: Adoption) -> tuple[str, ...]:
    """Copy the run's step artifacts, as plain files, into the documents."""
    target = (
        storage.runtime_path
        / TASKS_DIRECTORY
        / adoption.task.task_id
        / "documents"
        / ADOPTED_DIRECTORY
        / side_slug(adoption.peer.side)
        / adoption.run_id
    )
    copied = []
    for artifact in adoption.artifacts:
        try:
            text = peer_artifact_text(
                adoption.peer, adoption.task.task_id, adoption.run_id, artifact
            )
        except StateError:
            continue
        storage.locks.atomic_write(target.joinpath(*artifact.split("/")), text)
        copied.append(artifact)
    return tuple(copied)


def _record(storage: Storage, adoption: Adoption) -> None:
    tasks = storage.task_persistence
    existing = tasks.read_task_metadata(adoption.task.task_id)
    values = dict(existing.values) if existing else {}
    values["adopted_from"] = adoption.reference
    values["adopted_commit"] = adoption.commit
    tasks.write_task_metadata(
        TaskMetadata(adoption.task.task_id, tuple(sorted(values.items())))
    )


def _import_branch(
    storage: Storage,
    extensions: ExtensionRegistry,
    task_id: str,
    workflow: str,
    action: str,
    commit: str,
    branch: str,
    remote: str | None,
) -> dict[str, object]:
    """Run ww/git's ``import-branch`` for this task; its JSON answer."""
    try:
        command = extensions.command(GIT_EXTENSION, "import-branch")
    except WwError as error:
        raise StateError(
            "ww adopt needs the ww/git extension, which makes the task's branch"
        ) from error
    arguments = (action, commit, branch, *((remote,) if remote else ()))
    context = ExtensionContext(
        root=storage.root,
        store=extensions.store(GIT_EXTENSION),
        config=extensions.settings(GIT_EXTENSION, None),
        task_id=task_id,
        workflow=workflow,
        arguments=arguments,
    )
    answer = json.loads(command.run(context))
    if not isinstance(answer, dict):
        raise StateError("ww/git import-branch gave no answer")
    return answer
