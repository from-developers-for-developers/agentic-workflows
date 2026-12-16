# SPDX-License-Identifier: GPL-3.0-or-later
"""Abandoning a task's open run when another workflow run starts on the task.

A task has one open run. A ``start`` on a task whose run is unfinished is
refused unless it is given ``--abandon-open-run``; then it abandons that
run: it stays in the task's history with everything it recorded, and is no
longer the open run. Before it closes, ww runs the run's
``before_abandon_workflow`` hooks, compiled with its plan when it started:
they are appended to the run's plan and run by the same executor as every
other automatic item, so a command cut off half-way is recovered the usual
way. When the last one finishes, the run is ``abandoned``.

A hook that fails leaves the run open where it stopped, waiting for the
operator as any failed handler does; the start that wanted it gone is
refused until they retry it or skip it (``next --retry``, ``next --force``),
after which the run is abandoned and the start can be made again.

With debug or feedback collection on, the run then asks the agent what a
finished run would, as ``manager`` items after the hooks: ``start`` shows the
first of them instead of starting, and once they are answered the run is
abandoned, its reports are written, and the start is made again.

Uncommitted changes in the run's workspace stop the start before anything
happens: whether they are committed, set aside, dropped or kept for the new
run is the operator's decision, not ww's.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

from ww.errors import WwError
from ww.execution_models import ExecutionState, PlanSnapshot, operation_scope_for
from ww.execution_models.construction import build_step_projection, new_item_execution
from ww.plan.models import number_step_paths
from ww.transitions import Clock, project_steps
from ww.workspace import resolve_workspace

_UNFINISHED = frozenset({"in_progress", "awaiting_input", "interrupted"})


class AbandonmentAwaitsAgentError(WwError):
    """The run being abandoned asks the agent for its reports first.

    ``start`` catches it outside the task lock and shows the run's page; the
    agent answers it, and the run is abandoned when it completes.
    """

    def __init__(self, task_id: str, run_id: str, workflow: str, by: str) -> None:
        super().__init__(f"run {run_id!r} of task {task_id!r} awaits its reports")
        self.task_id = task_id
        self.run_id = run_id
        self.workflow = workflow
        self.by = by

    @property
    def notice(self) -> str:
        return (
            f"Run `{self.run_id}` of `{self.workflow}` on {self.task_id} is being "
            f"abandoned so that `{self.by}` can start. Before it closes, it asks "
            "what a finished run would: answer this page as usual. When its "
            "completion says the run was abandoned, run the same `start` "
            f"command again to start `{self.by}`."
        )


def begin_abandonment(
    state: ExecutionState, snapshot: PlanSnapshot, by: str, now: Clock
) -> tuple[ExecutionState, PlanSnapshot]:
    """Append the run's abandon hooks after its items and point the run at them.

    Every earlier record stays as it is, but for the one the run stood on:
    left unfinished, it is closed as failed, so no reader takes an abandoned
    run for one still working. Whatever the run was waiting on (an agent, an
    answer, the operator) is dropped with it.
    """
    plan = snapshot.plan
    earlier = list(state.item_executions)
    if state.cursor < len(earlier) and earlier[state.cursor].status in _UNFINISHED:
        earlier[state.cursor] = replace(
            earlier[state.cursor],
            status="failed",
            error=f"the run was abandoned for {by!r} before this finished",
            completed_at=now(),
        )
    start = len(plan.items)
    appended = tuple(
        replace(item, position=start + index)
        for index, item in enumerate(plan.abandon_items, 1)
    )
    items = number_step_paths((*plan.items, *appended))
    revised_plan = replace(plan, items=items)
    revised = replace(snapshot, plan=revised_plan)
    scope = f"{operation_scope_for(state)}:abandon"
    records = (
        *earlier,
        *(new_item_execution(state.task_id, scope, item) for item in items[start:]),
    )
    state = replace(
        state,
        item_executions=records,
        steps=build_step_projection(revised_plan, state.steps),
        plan_digest=revised.plan_digest if state.plan_digest is not None else None,
        cursor=start,
        status="pending",
        active_item_id=None,
        pending_input_request=None,
        last_error=None,
        failure_kind=None,
        operator_paused=False,
        pending_goto=None,
        assignment_item_id=None,
        assignment_token=None,
        assignment_model=None,
        assignment_reasoning=None,
        assignment_selected_agent=None,
        assignment_selected_model=None,
        assignment_selected_reasoning=None,
        abandoned_by=by,
        updated_at=now(),
    )
    return project_steps(state, revised_plan, now), revised


def finish_abandonment(state: ExecutionState, now: Clock) -> ExecutionState:
    """Close a run whose abandon hooks have all run."""
    return replace(
        state,
        status="abandoned",
        active_item_id=None,
        last_error=f"abandoned by a new start of {state.abandoned_by!r}",
        updated_at=now(),
    )


def uncommitted_files(directory: Path) -> tuple[str, ...] | None:
    """The uncommitted paths of the Git checkout at ``directory``.

    ``None`` when the directory is not inside a Git checkout or Git is not
    available: there is nothing ww can say about it then.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z", "--untracked-files=normal"],
            cwd=directory,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    # NUL-separated: names are not quoted, and a rename's source follows it.
    entries = iter(result.stdout.split("\0"))
    files = []
    for entry in entries:
        if len(entry) < 4:  # noqa: PLR2004 - "XY " and at least one character
            continue
        files.append(entry[3:])
        if entry[0] in "RC":
            next(entries, None)
    return tuple(files)


def run_workspace(root: Path, state: ExecutionState) -> Path | None:
    """The directory the run works in: its recorded workspace, else the root.

    ``None`` when its recorded workspace is gone: nothing there to lose, and
    the root's changes are not the run's.
    """
    if state.working_directory is None:
        return root
    workspace = resolve_workspace(root, state.working_directory)
    return workspace if workspace is not None and workspace.is_dir() else None
