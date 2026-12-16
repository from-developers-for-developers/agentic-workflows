# SPDX-License-Identifier: GPL-3.0-or-later
"""``lookup``: which task a direct change belongs to, and what to do next.

An agent about to change files outside any workflow runs ``lookup`` with what
the operator called the task, or with nothing when they named none. ww maps
the reference onto the project's task format and existing tasks and answers
with one next step: continue an open run, or work directly and register
it afterwards with ``record``. Only a reference that matches several tasks
asks the operator.

``lookup`` is read-only; the command it prints does the work.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from ww.agents import AgentRegistry
from ww.direct_work import GIT_EXTENSION, task_workspace
from ww.errors import StateError
from ww.executable import ww_command
from ww.extensions import ExtensionRegistry
from ww.instructions.commands import (
    TASK_PLACEHOLDER,
    instruction_command,
    record_command,
)
from ww.storage import Storage
from ww.storage_adapters import TaskStorageAdapter
from ww.task_codenames import codenames, resolve_task
from ww.task_ids import (
    EXPLICIT_TASK_FORMAT,
    candidate_task_ids,
    task_id_claimed,
)
from ww.task_references import resolve_task_reference

# Under ``"enabled": "on_request"`` lookup runs only because the user asked
# for ww; an unasked change is made without it, and without asking.
ON_REQUEST_NOTE = (
    "ww is used here only on request. Go on only if the user explicitly asked "
    "for ww; otherwise make the change without ww and do not ask."
)
DIRECT_NOTE = (
    "Work directly, as you would in a plain conversation, with no workflow, "
    "then register what you did, unless this session began with ww saying it "
    "registers the session's commits. If the registration fails or is "
    "forgotten, ww records the commits it had not seen on the next run; do "
    "not retry it endlessly."
)


@dataclass(frozen=True)
class _Choice:
    label: str
    description: str
    command: str

    def to_dict(self) -> dict[str, object]:
        return {
            "label": self.label,
            "description": self.description,
            "command": self.command,
        }


def lookup(
    storage: Storage,
    extensions: ExtensionRegistry,
    tasks: TaskStorageAdapter,
    reference: str | None,
    agent: str,
) -> dict[str, object]:
    """Resolve ``reference`` for a direct change and choose the next step.

    A direct change also learns where to work: ``workspace`` (see
    ``direct_work.task_workspace``), where ww/git keeps task branches.
    """
    report = _resolve(extensions, tasks, reference, agent)
    task_id = report.get("task_id")
    if (
        report.get("outcome") == "direct"
        and isinstance(task_id, str)
        and task_id != TASK_PLACEHOLDER
    ):
        workspace = task_workspace(
            storage.root,
            extensions.config,
            task_id,
            f"{ww_command()} extension {GIT_EXTENSION} open-task-workspace {task_id}",
        )
        report["workspace"] = workspace.to_dict() if workspace else None
    return report


def _resolve(
    extensions: ExtensionRegistry,
    tasks: TaskStorageAdapter,
    reference: str | None,
    agent: str,
) -> dict[str, object]:
    host = AgentRegistry.of(extensions).resolve(agent)
    task_format = extensions.task_format()
    known = tasks.task_ids()
    named = reference
    if reference is not None and "/" in reference:
        # A child task is named by its full ID, its parent perhaps by its
        # codename; top-level listing leaves children out.
        child = resolve_task(tasks, reference)
        if tasks.task_exists(child):
            known, named = (*known, child), child
    resolution = (
        resolve_task_reference(
            named,
            task_format,
            known,
            {codename: task_id for task_id, codename in codenames(tasks).items()},
        )
        if named is not None
        else None
    )
    report: dict[str, object] = {
        "on_request": extensions.config.on_request,
        "reference": reference,
        "matches": [
            _task(tasks, task_id)
            for task_id in (resolution.matches if resolution else ())
        ],
    }
    if resolution is not None and resolution.resolved is not None:
        return {**report, **_known_task(tasks, resolution.resolved, reference)}
    if resolution is not None and resolution.matches:
        choices = [
            _Choice(
                f"Use {task_id}",
                _describe(tasks, task_id),
                _continue_or_record(tasks, task_id),
            )
            for task_id in resolution.matches
        ]
        mechanism = host.choices
        return {
            **report,
            "outcome": "choose",
            "message": (
                f"`{reference}` matches several existing tasks. Ask the "
                "operator which one this change belongs to."
            ),
            "choice_mechanism": mechanism.name,
            "choice_instruction": mechanism.instruction,
            "choices": [choice.to_dict() for choice in choices],
        }
    unnamed = (
        "The request names no task"
        if reference is None
        else f"`{reference}` is not a valid task ID"
    )
    if resolution is not None and resolution.proposed is not None:
        task_id = resolution.proposed
        message = f"No task matches `{reference}`; `{task_id}` is a new task."
    elif task_format == EXPLICIT_TASK_FORMAT:
        task_id = TASK_PLACEHOLDER
        message = (
            f"{unnamed}, and this project requires an explicit "
            "task ID: use the external ticket key the request or conversation "
            f"works on in place of `{TASK_PLACEHOLDER}`."
        )
    else:
        task_id = _new_task_id(tasks, extensions, task_format)
        message = f"{unnamed}; ww assigned one for this change: `{task_id}`."
    return {
        **report,
        "outcome": "direct",
        "task_id": task_id,
        "message": f"{message} {DIRECT_NOTE}",
        "command": record_command(task_id),
    }


def _known_task(
    tasks: TaskStorageAdapter, task_id: str, reference: str | None
) -> dict[str, object]:
    open_run = _open_run(tasks, task_id)
    if open_run is not None:
        return {
            "outcome": "continue",
            "task_id": task_id,
            "message": (
                f"`{reference}` is task `{task_id}`, which has an open "
                f"`{open_run['workflow']}` run. The change belongs to that "
                "run: continue it instead of working outside it."
            ),
            "command": instruction_command(task_id, role="manager"),
        }
    return {
        "outcome": "direct",
        "task_id": task_id,
        "message": f"`{reference}` is task `{task_id}`. {DIRECT_NOTE}",
        "command": record_command(task_id),
    }


def _new_task_id(
    tasks: TaskStorageAdapter,
    extensions: ExtensionRegistry,
    task_format: str | None,
) -> str:
    for candidate in candidate_task_ids(task_format):
        if not task_id_claimed(candidate, tasks=tasks, extensions=extensions):
            return candidate
    raise StateError("could not generate an unused task ID")


def _open_run(tasks: TaskStorageAdapter, task_id: str) -> dict[str, str] | None:
    run_id = tasks.active_execution_run(task_id)
    if run_id is None:
        return None
    run = next(run for run in tasks.execution_runs(task_id) if run.run_id == run_id)
    return {"run_id": run.run_id, "workflow": run.workflow, "status": run.status}


def _task(tasks: TaskStorageAdapter, task_id: str) -> dict[str, object]:
    runs = tasks.execution_runs(task_id)
    return {
        "task_id": task_id,
        "codename": tasks.read_codename(task_id),
        "runs": len(runs),
        "last_workflow": runs[-1].workflow if runs else None,
        "open_run": _open_run(tasks, task_id),
    }


def _describe(tasks: TaskStorageAdapter, task_id: str) -> str:
    open_run = _open_run(tasks, task_id)
    if open_run is not None:
        return f"Existing task with an open `{open_run['workflow']}` run."
    runs = tasks.execution_runs(task_id)
    if runs:
        return f"Existing task; its last run was `{runs[-1].workflow}`."
    return "Existing task with no runs yet."


def _continue_or_record(tasks: TaskStorageAdapter, task_id: str) -> str:
    if _open_run(tasks, task_id) is not None:
        return instruction_command(task_id, role="manager")
    return record_command(task_id)


def render_lookup(
    storage: Storage,
    extensions: ExtensionRegistry,
    tasks: TaskStorageAdapter,
    reference: str | None,
    agent: str,
    json_output: bool,
) -> str:
    report = lookup(storage, extensions, tasks, reference, agent)
    if json_output:
        return json.dumps(report, indent=2)
    return "\n".join(_markdown(report))


def _markdown(report: dict[str, object]) -> list[str]:
    lines = ["# ww lookup", ""]
    if report.get("on_request"):
        lines.extend([f"**{ON_REQUEST_NOTE}**", ""])
    lines.append(str(report["message"]))
    workspace = report.get("workspace")
    if isinstance(workspace, dict):
        lines.extend(["", *_workspace_lines(workspace)])
    command = report.get("command")
    if isinstance(command, str):
        lead = (
            ["When the work is done, register it:", ""]
            if report.get("outcome") == "direct"
            else []
        )
        return [*lines, "", *lead, "```console", command, "```"]
    choices = report["choices"]
    if not isinstance(choices, list):  # pragma: no cover - built above
        raise StateError("lookup choices are missing")
    lines.extend(["", "### Ask the operator", "", str(report["choice_instruction"])])
    lines.append("")
    lines.extend(
        f"{index}. **{choice['label']}** — {choice['description']}"
        for index, choice in enumerate(choices, start=1)
    )
    lines.extend(["", "### After the answer", ""])
    for choice in choices:
        lines.extend(
            [
                f"- **{choice['label']}**:",
                "",
                "  ```console",
                f"  {choice['command']}",
                "  ```",
            ]
        )
    lines.extend(
        [
            "",
            "Run a command only after the operator picked its choice, and follow "
            "each ww response from there. A `record` command comes after the "
            "work it registers.",
        ]
    )
    return lines


def _workspace_lines(workspace: dict[str, object]) -> list[str]:
    """Where the direct change happens, as ww/git keeps task branches."""
    state, branch = workspace["state"], workspace.get("branch")
    if state == "current":
        lines = [f"The checkout is on the task's branch `{branch}`: work here."]
    elif state == "worktree":
        lines = [
            f"The task has a worktree at `{workspace['path']}` on `{branch}`: "
            "work there."
        ]
    else:
        lines = [
            "The task has no worktree. Before changing files, ask the operator, "
            "in one short question, whether to open a branch and worktree for "
            "it as a workflow would. If yes, run this and work where it says; "
            "if no, work in the current checkout:",
            "",
            "```console",
            str(workspace["open"]),
            "```",
        ]
    example = workspace.get("commit_format")
    if isinstance(example, str):
        lines.extend(["", f"Write commit messages as `{example}`."])
    return lines
