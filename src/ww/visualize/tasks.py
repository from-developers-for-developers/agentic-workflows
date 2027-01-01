# SPDX-License-Identifier: GPL-3.0-or-later
"""The Tasks tab: the task store as the page shows it, read through the core.

Tasks, runs, metadata and direct work come from the task store adapter;
which tasks cannot be read, from ``unreadable_tasks``; why a run waits for
the operator, from the instruction policy; a step's rules, from the same
``rule_outcomes`` its artifact's ``## Rules`` section is written from; and
artifacts, from the service's listing, the only files the page will serve.

A task this build cannot read in full, such as one an older ww wrote, is
shown reduced: its runs as ``ww.task_envelope`` reads them, the step
artifacts found under its runs, and its commits.

Another side's task (see :mod:`ww.sides`) is shown reduced the same way,
read through its read-only store (:mod:`ww.peer_tasks`), named
``<side>/<task>`` and badged with its side; the page escapes its text like
everything else it shows.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ww.completion_artifacts import rule_outcomes
from ww.direct_work import DirectWork, task_commits
from ww.errors import StateError, WwError
from ww.execution_models import ExecutionState, PlanItemExecution, TaskRunAggregate
from ww.instructions.policy import operator_reason
from ww.open_work import unreadable_tasks
from ww.operations import ChildWorkflowRun, WorkflowHandoff
from ww.peer_tasks import (
    PeerTask,
    peer_artifact_text,
    peer_step_artifacts,
    read_peer_task,
    read_peer_tasks,
)
from ww.plan import PlanItem, WorkflowPlan
from ww.rule_checks import item_reports
from ww.rule_verification import recorded_verdicts
from ww.service import WorkflowService
from ww.sides import Peer, configured_peers, split_peer_reference
from ww.state_directory import resolve_reference, state_reference
from ww.storage_adapters.base import TaskStorageAdapter
from ww.storage_adapters.task_document import (
    TASK_STATE_FORMAT,
    TASK_STATE_SCHEMA_VERSION,
)
from ww.task_descriptions import task_description
from ww.task_envelope import (
    RUNS_DIRECTORY,
    STEPS_DIRECTORY,
    RunEnvelope,
    TaskEnvelope,
    read_task_envelope,
    run_directories,
    step_artifacts,
)
from ww.task_ids import validate_task_id
from ww.task_list import run_status
from ww.usage import UsageStore, task_total

from .project import Project

JSON = dict[str, Any]
# What the page says for an envelope value a task's files do not have.
UNKNOWN = "unknown"


def task_list(project: Project) -> JSON:
    """Every task, children after their parent, unreadable ones reduced."""
    tasks = project.storage.task_persistence
    usage = UsageStore(project.storage)
    unreadable = {entry.task_id: entry.reason for entry in unreadable_tasks(tasks)}
    listed: list[JSON] = []
    for task_id in tasks.task_ids():
        for candidate in (task_id, *tasks.child_task_ids(task_id)):
            if candidate in unreadable:
                summary = _reduced_summary(project, candidate, unreadable[candidate])
            else:
                summary = _summary(tasks, candidate)
            listed.append({**summary, "tokens": task_total(usage, candidate)})
    return {"tasks": listed}


def _summary(tasks: TaskStorageAdapter, task_id: str) -> JSON:
    runs, _, _ = tasks.read_task_record(task_id)
    ledger = {run.run_id: run for run in tasks.summarize_runs(runs)}
    direct = tasks.read_direct_work(task_id)
    last = runs[-1] if runs else None
    status = run_status(last) if last else "direct"
    summary = ledger[last.run_id].summary if last else None
    if last and not summary:
        summary = next(
            (
                record.summary_for_next
                for record in reversed(last.state.item_executions)
                if record.summary_for_next
            ),
            None,
        )
    if not summary and direct:
        summary = direct[-1].summary
    times = [run.state.updated_at for run in runs] + [
        entry.recorded_at for entry in direct
    ]
    return {
        "id": task_id,
        "description": task_description(run.state.description for run in runs) or "",
        "codename": _codename(tasks, task_id),
        "status": status,
        "workflows": [run.workflow for run in runs],
        "summary": summary or "",
        "updated_at": max(times) if times else None,
        "current_step": _current_step(last) if last and status != "completed" else None,
        "direct_work": len(direct),
    }


def _current_step(run: TaskRunAggregate) -> str | None:
    state, plan = run.state, run.snapshot.plan
    if state.cursor >= len(plan.items):
        return None
    return plan.items[state.cursor].step


def peer_task_list(project: Project) -> JSON:
    """Every peer's tasks, reduced and badged with their side, read-only."""
    listed: list[JSON] = []
    unreadable: list[JSON] = []
    for peer in _peers(project):
        group = read_peer_tasks(peer)
        if group.unreadable:
            unreadable.append({"side": peer.side, "reason": group.unreadable})
        listed.extend(_peer_summary(task) for task in group.tasks)
    return {"tasks": listed, "unreadable_peers": unreadable}


def _peers(project: Project) -> tuple[Peer, ...]:
    try:
        return configured_peers(project.storage.root)
    except WwError:
        return ()


def _peer_summary(task: PeerTask) -> JSON:
    envelope = task.envelope
    times = [
        moment
        for run in envelope.runs
        if (moment := run.updated_at or run.created_at) is not None
    ]
    return {
        "id": task.reference,
        "side": task.side,
        "description": _envelope_description(envelope),
        "codename": task.shown_codename,
        "status": _envelope_status(envelope),
        "workflows": [run.workflow or UNKNOWN for run in envelope.runs],
        "summary": "",
        "updated_at": max(times, default=None),
        "current_step": None,
        "direct_work": 0,
        "tokens": 0,
        "reduced": _peer_reduced(task),
    }


def _peer_reduced(task: PeerTask) -> JSON:
    reason = f"written by {task.side} in its own store; ww never acts on it here"
    if task.envelope.problem:
        reason += f"; {task.envelope.problem}"
    return {
        "kind": "peer",
        "side": task.side,
        "badge": f"{task.side} · read-only",
        "reason": reason,
        "schema_version": task.envelope.schema_version,
        "written_by": task.envelope.written_by,
    }


def _peer_detail(peer: Peer, task_id: str) -> JSON:
    task = read_peer_task(peer, task_id)
    return {
        **_peer_summary(task),
        "handoff": None,
        "metadata": {},
        "direct_work": [],
        "values": {},
        "commits": [],
        "documents": [],
        "children": [],
        "runs": [
            {
                "id": run.run_id,
                "workflow": run.workflow or UNKNOWN,
                "status": run.status or UNKNOWN,
                "created_at": run.created_at,
                "updated_at": run.updated_at,
                "written_by": run.written_by,
                "artifacts": [
                    {"ref": path, "path": path}
                    for path in peer_step_artifacts(peer, task_id, run.run_id)
                ],
            }
            for run in task.envelope.runs
        ],
    }


def task_detail(project: Project, task_id: str) -> JSON:
    """One task with every run, its items, their rules and their artifacts."""
    target = split_peer_reference(task_id, _peers(project))
    if target is not None:
        return _peer_detail(*target)
    tasks = project.storage.task_persistence
    try:
        runs, handoff, _ = tasks.read_task_record(task_id)
    except StateError as error:
        return _reduced_detail(project, task_id, str(error))
    metadata = tasks.read_task_metadata(task_id)
    direct = tasks.read_direct_work(task_id)
    ledger = {run.run_id: run for run in tasks.summarize_runs(runs)}
    service = project.service()
    detail_runs = []
    for run in runs:
        try:
            artifacts = service.artifacts(task_id, run.run_id)
        except (WwError, ValueError):
            artifacts = ()
        detail_runs.append(_run(project, run, ledger[run.run_id].summary, artifacts))
    last = runs[-1] if runs else None
    return {
        "id": task_id,
        "description": task_description(run.state.description for run in runs) or "",
        "codename": _codename(tasks, task_id),
        "status": run_status(last) if last else "direct",
        "handoff": handoff,
        "metadata": dict(metadata.values) if metadata else {},
        "direct_work": [entry.to_dict() for entry in direct],
        "values": _namespace_values(project, last) if last else {},
        "commits": _commits(project, task_id, direct),
        "documents": _documents(service, task_id),
        "children": list(tasks.child_task_ids(task_id)),
        "runs": detail_runs,
    }


def _commits(
    project: Project, task_id: str, direct: tuple[DirectWork, ...]
) -> list[JSON]:
    config = project.extensions.config if project.extensions else None
    if config is None:
        return []
    return [
        commit.to_dict()
        for commit in task_commits(project.storage.root, config, task_id, direct)
    ]


def _documents(service: WorkflowService, task_id: str) -> list[JSON]:
    """The task's own documents that have a file, with their last update.

    Project and user documents are shared by every task; the library lists them.
    """
    try:
        listing = service.documents_listing(task_id)
    except (WwError, OSError, ValueError):
        return []
    return [
        {key: entry[key] for key in ("name", "description", "scope", "last_update")}
        for entry in listing
        if entry["exists"] and entry["scope"] == "task"
    ]


def document_text(project: Project, task_id: str | None, name: str) -> str:
    """A declared document's text, where the service lists its file.

    Without a task only project and user documents are listed.
    """
    for entry in project.service().documents_listing(task_id):
        if entry["name"] == name and entry["exists"]:
            return Path(str(entry["path"])).read_text(
                encoding="utf-8", errors="replace"
            )
    owner = task_id or "the project"
    raise StateError(f"{owner} has no document {name!r} with a file")


def _namespace_values(project: Project, run: TaskRunAggregate) -> dict[str, str]:
    """What the configured extensions know about the task, such as its branch."""
    extensions = project.extensions
    if extensions is None:
        return {}
    state = run.state
    try:
        return extensions.namespace_values(
            extensions.namespace_variables(),
            task_id=state.task_id,
            run_id=state.run_id,
            workflow=state.workflow,
            workflow_values=dict(state.workflow_values),
            workspace=Path(state.working_directory)
            if state.working_directory
            else None,
            project=None,
            lane=run.snapshot.plan.hooks_from,
        )
    except (WwError, OSError, ValueError):
        return {}


def _run(
    project: Project,
    run: TaskRunAggregate,
    summary: str | None,
    artifacts: tuple[dict[str, str], ...],
) -> JSON:
    state, plan = run.state, run.snapshot.plan
    references = {entry["artifact"] for entry in artifacts if "artifact" in entry}
    # Each assessment's answer: only the outcome it chose ran, or will run.
    chosen = {
        item.step: record.assessment_outcome
        for item, record in zip(plan.items, state.item_executions, strict=True)
        if item.assessment_question
    }
    # The containers an item sits in that the page shows as rows: steps and
    # plain groups, not an assessment's outcome or a child's stage slot.
    outcomes = {
        f"{item.step}/{label}"
        for item in plan.items
        for label in (*item.assessment_outcomes, "positive", "negative", "mixed")
        if item.assessment_question
    }
    items = []
    # A verification item is part of the step it verifies, not a row of its
    # own: ww runs it as a separate assignment before recording that step.
    rows: dict[str, JSON] = {}
    verifiers: dict[str, list[JSON]] = {}
    previous: PlanItem | None = None
    for index, (item, record) in enumerate(
        zip(plan.items, state.item_executions, strict=True)
    ):
        if item.verifies is not None:
            if record.status != "pending":
                verifiers.setdefault(item.verifies.item_id, []).append(
                    _item(state, plan, index, item, record, references)
                )
            continue
        if (
            item.assessment_parent is not None
            and chosen.get(item.assessment_parent) != item.assessment_outcome
            and _never_ran(record)
        ):
            continue
        depth = sum(
            1
            for ancestor in item.ancestors
            if not ancestor.endswith(("/{child}", "/{item}"))
            and ancestor not in outcomes
        )
        # A step's own hooks sit under it, and so does every member of a
        # handler group after its first.
        if item.phase in {"before_start", "before_complete", "after_complete"} or (
            previous is not None
            and previous.phase == "step"
            and item.phase == "step"
            and previous.step == item.step
        ):
            depth += 1
        previous = item
        row = {**_item(state, plan, index, item, record, references), "depth": depth}
        rows[item.id] = row
        items.append(row)
    for target, found in verifiers.items():
        if target in rows:
            rows[target]["verifiers"] = found
    reason = operator_reason(state, plan)
    return {
        "id": run.run_id,
        "workflow": run.workflow,
        "status": run_status(run),
        "operator_reason": reason,
        "last_error": state.last_error if reason else None,
        "agent": state.agent,
        "runtime": state.workflow_runtime,
        "created_at": state.created_at,
        "updated_at": state.updated_at,
        "config_ref": state.config_ref,
        "config_commit": state.config_commit,
        "modes": list(state.modes),
        "summary": summary,
        "cursor": state.cursor,
        "gotos": [goto.to_dict() for goto in state.gotos],
        "items": items,
        "history": [
            _history(plan, record)
            for record in state.execution_history
            if record.status in {"completed", "failed"}
        ],
        # Repair results and command output, which no item row shows.
        "extra_artifacts": [entry for entry in artifacts if "artifact" not in entry],
    }


def _never_ran(record: PlanItemExecution) -> bool:
    """Not run: still pending, or passed over when another outcome was chosen.

    A repeating assessment may run an outcome in an earlier round and choose
    another last; what ran stays on the page.
    """
    return record.status == "pending" or (record.result or "").startswith("skipped:")


def _item(
    state: ExecutionState,
    plan: WorkflowPlan,
    index: int,
    item: PlanItem,
    record: PlanItemExecution,
    references: set[str],
) -> JSON:
    return {
        "name": item.name,
        "path": item.step,
        "phase": item.phase,
        "owner": item.owner,
        "kind": _kind(item),
        "builtin": item.source == "internal" or item.step == "init",
        "verifies": _target_step(plan, item),
        "status": record.status,
        "current": index == state.cursor
        and state.status not in {"completed", "abandoned"},
        "started_at": record.started_at,
        "completed_at": record.completed_at,
        "attempts": record.attempts,
        "model": record.selected_model or record.model,
        "agent": record.selected_agent,
        "result": record.result,
        "error": record.error,
        "summary": record.summary_for_next,
        "outcome": record.assessment_outcome,
        "chosen": record.chosen,
        "round": record.goto_round or record.repeat_round or 0,
        "artifact": record.artifact if record.artifact in references else None,
        "draft_artifact": record.draft_artifact,
        "rules": _rules(state, plan, index, item, record),
    }


def _kind(item: PlanItem) -> str:
    if isinstance(item.operation, ChildWorkflowRun):
        return "workflow"
    if isinstance(item.operation, WorkflowHandoff):
        return "handoff"
    if item.verifies is not None:
        return "verification"
    if item.assessment_question:
        return "assess"
    return "ww" if item.owner == "ww" else "agent"


def _target_step(plan: WorkflowPlan, item: PlanItem) -> str | None:
    if item.verifies is None:
        return None
    target = next(
        (entry for entry in plan.items if entry.id == item.verifies.item_id), None
    )
    return target.step if target else None


def _rules(
    state: ExecutionState,
    plan: WorkflowPlan,
    index: int,
    item: PlanItem,
    record: PlanItemExecution,
) -> JSON | None:
    """How the step's rules and checks worked, as its artifact reports them.

    A step that has not been checked yet reports nothing but what applies.
    """
    if item.verifies is not None:
        return {
            "verifies": [rule.to_dict() for rule in record.verification],
            "results": list(record.verification_results),
        }
    if not item.rules and not item.checks:
        return None
    applied = [
        {"id": rule.id, "summary": rule.summary, "checked": rule.has_command}
        for rule in item.rules
    ] + [
        {"id": check.id, "summary": check.summary, "checked": True, "hook": True}
        for check in item.checks
        if check.source == "hook"
    ]
    reports = item_reports(state, index)
    checked = bool(reports) or record.status == "completed"
    summary = (
        rule_outcomes(
            state,
            item,
            None,
            index=index,
            verdicts=recorded_verdicts(plan, state, index),
        )
        if checked
        else None
    )
    return {
        "applied": applied,
        "outcomes": [
            {
                "id": outcome.id,
                "status": outcome.status,
                "hook": outcome.hook,
                "detail": outcome.detail,
            }
            for outcome in summary.outcomes
        ]
        if summary
        else [],
        "fix_attempts": summary.fix_attempts if summary else 0,
        "waived": [
            {"id": check, "reason": reason} for check, reason in record.checks_waived
        ],
        "reports": [report.to_dict() for report in reports],
        "disputes": [dispute.to_dict() for dispute in record.disputes],
        "resolutions": [entry.to_dict() for entry in record.rule_resolutions],
        "not_applicable": list(record.rules_not_applicable),
        "left_out": list(record.rules_left_out),
    }


def _history(plan: WorkflowPlan, record: PlanItemExecution) -> JSON:
    """An earlier round of an item, kept when a goto or retry started it over."""
    item = next(
        (entry for entry in plan.items if entry.id == record.plan_item_id), None
    )
    return {
        "name": item.name if item else record.plan_item_id,
        "path": item.step if item else None,
        "status": record.status,
        "started_at": record.started_at,
        "completed_at": record.completed_at,
        "round": record.goto_round or record.repeat_round or 0,
        "result": record.result,
        "summary": record.summary_for_next,
        "artifact": record.artifact,
    }


def _reduced_summary(project: Project, task_id: str, reason: str) -> JSON:
    """A list row for a task read only through its envelope."""
    envelope = _envelope(project, task_id)
    reduced = _reduced(envelope, reason)
    times = [
        moment
        for run in envelope.runs
        if (moment := run.updated_at or run.created_at) is not None
    ]
    return {
        "id": task_id,
        "description": _envelope_description(envelope),
        "codename": _codename(project.storage.task_persistence, task_id),
        "status": _envelope_status(envelope),
        "workflows": [run.workflow or UNKNOWN for run in envelope.runs],
        # A format the page can name says enough; any other reason is shown.
        "summary": reason if reduced["kind"] == "other" else "",
        "updated_at": max(times, default=None),
        "current_step": None,
        "direct_work": len(_direct_work(project, task_id)),
        "reduced": reduced,
    }


def _reduced_detail(project: Project, task_id: str, reason: str) -> JSON:
    """What the page can still show of a task this build cannot read in full.

    The runs as their envelope has them, with any run directory the index
    does not name, each with the step artifacts found under it; the task's
    commits, metadata and direct work, where those files read. The plan, the
    steps' statuses, rules and the extension values need the full record.
    """
    validate_task_id(task_id)
    directory = _task_directory(project, task_id)
    envelope = read_task_envelope(directory, task_id)
    named = {run.run_id for run in envelope.runs}
    unnamed = (name for name in run_directories(directory) if name not in named)
    runs = (*envelope.runs, *(RunEnvelope(name) for name in unnamed))
    direct = _direct_work(project, task_id)
    return {
        "id": task_id,
        "description": _envelope_description(envelope),
        "codename": _codename(project.storage.task_persistence, task_id),
        "status": _envelope_status(envelope),
        "reduced": _reduced(envelope, reason),
        "handoff": None,
        "metadata": _metadata(project, task_id),
        "direct_work": [entry.to_dict() for entry in direct],
        "values": {},
        "commits": _commits(project, task_id, direct),
        "documents": [],
        "children": list(project.storage.task_persistence.child_task_ids(task_id)),
        "runs": [_reduced_run(project, directory, run) for run in runs],
    }


def _reduced(envelope: TaskEnvelope, reason: str) -> JSON:
    """Why the task is shown reduced, and the badge that says so.

    A task index in another schema than this build reads comes from an older
    ww, or from a newer one that recorded itself in ``written_by``: a file
    without that field predates it, so whatever its number it is older.
    """
    version = envelope.schema_version
    kind = "other"
    if (
        envelope.format == TASK_STATE_FORMAT
        and version is not None
        and version != TASK_STATE_SCHEMA_VERSION
    ):
        newer = version > TASK_STATE_SCHEMA_VERSION and envelope.written_by
        kind = "newer" if newer else "older"
    badge = "reduced view"
    if kind != "other":
        badge = f"{kind} format (schema {version}): {badge}"
    return {
        "kind": kind,
        "badge": badge,
        "reason": reason,
        "schema_version": version,
        "written_by": envelope.written_by,
    }


def _reduced_run(project: Project, directory: Path, run: RunEnvelope) -> JSON:
    return {
        "id": run.run_id,
        "workflow": run.workflow or UNKNOWN,
        "status": run.status or UNKNOWN,
        "created_at": run.created_at,
        "updated_at": run.updated_at,
        "written_by": run.written_by,
        "artifacts": [
            {"ref": reference, "path": path}
            for path, reference in _step_artifacts(project, directory, run.run_id)
        ],
    }


def _envelope(project: Project, task_id: str) -> TaskEnvelope:
    return read_task_envelope(_task_directory(project, task_id), task_id)


def _envelope_status(envelope: TaskEnvelope) -> str:
    """The last run's status, as the envelope has it."""
    if not envelope.runs:
        return "unreadable"
    return envelope.runs[-1].status or UNKNOWN


def _codename(tasks: TaskStorageAdapter, task_id: str) -> str | None:
    try:
        return tasks.read_codename(task_id)
    except StateError:
        return None


def _envelope_description(envelope: TaskEnvelope) -> str:
    return task_description(run.description for run in envelope.runs) or ""


def _task_directory(project: Project, task_id: str) -> Path:
    return project.storage.runtime_path / "tasks" / task_id


def _step_artifacts(
    project: Project, directory: Path, run_id: str
) -> list[tuple[str, str]]:
    """Each step artifact of a run, by its path under ``steps`` and its reference.

    The reference is project-relative, as a readable run's artifacts are.
    """
    steps = directory / RUNS_DIRECTORY / run_id / STEPS_DIRECTORY
    return [
        (path.as_posix(), state_reference(project.storage.root, steps / path))
        for path in step_artifacts(directory, run_id)
    ]


def _direct_work(project: Project, task_id: str) -> tuple[DirectWork, ...]:
    try:
        return project.storage.task_persistence.read_direct_work(task_id)
    except StateError:
        return ()


def _metadata(project: Project, task_id: str) -> dict[str, Any]:
    try:
        metadata = project.storage.task_persistence.read_task_metadata(task_id)
    except StateError:
        return {}
    return dict(metadata.values) if metadata else {}


def artifact_text(project: Project, task_id: str, run_id: str, reference: str) -> str:
    """An artifact's text, when the run records it.

    The page may ask only for what the service lists for the run, or for an
    earlier round's artifact a goto or retry kept in the run's history, so it
    cannot be asked for any other file. Of a task shown reduced, only the
    step artifacts found under that run's ``steps`` directory are served; of
    another side's task, only those its store holds there.
    """
    target = split_peer_reference(task_id, _peers(project))
    if target is not None:
        peer, peer_task = target
        if reference not in peer_step_artifacts(peer, peer_task, run_id):
            raise StateError(
                f"{reference!r} is not an artifact of {task_id} run {run_id}"
            )
        return peer_artifact_text(peer, peer_task, run_id, reference)
    validate_task_id(task_id)
    try:
        project.storage.task_persistence.read_task_record(task_id)
    except StateError:
        return _reduced_artifact_text(project, task_id, run_id, reference)
    service = project.service()
    listed = {
        entry[key]: entry["path"]
        for entry in service.artifacts(task_id, run_id)
        for key in ("artifact", "repair_artifact", "command_output")
        if key in entry
    }
    if reference not in listed:
        state, _ = service.load(task_id, run_id)
        earlier = {
            ref
            for record in state.execution_history
            for ref in (record.artifact, record.draft_artifact)
            if ref is not None
        }
        if reference not in earlier:
            raise StateError(
                f"{reference!r} is not an artifact of {task_id} run {run_id}"
            )
        listed[reference] = str(resolve_reference(project.storage.root, reference))
    return Path(listed[reference]).read_text(encoding="utf-8", errors="replace")


def _reduced_artifact_text(
    project: Project, task_id: str, run_id: str, reference: str
) -> str:
    directory = _task_directory(project, task_id)
    listed = {ref: path for path, ref in _step_artifacts(project, directory, run_id)}
    if reference not in listed:
        raise StateError(f"{reference!r} is not an artifact of {task_id} run {run_id}")
    steps = directory / RUNS_DIRECTORY / run_id / STEPS_DIRECTORY
    return (steps / listed[reference]).read_text(encoding="utf-8", errors="replace")
