# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure, named state transitions for workflow execution.

The lifecycle service decides when a transition is allowed and when it is
committed.  This module owns the corresponding immutable record changes so the
item, run, and step-projection invariants are changed together.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import replace

from ww.assessments import outcome_of, outcome_region, pending_assessment
from ww.children import ChildTask
from ww.contracts import StepStatus
from ww.errors import StateError
from ww.execution_models import (
    CheckReport,
    CommandExecution,
    Dispute,
    ExecutionState,
    GotoRequest,
    InputRequest,
    PlanItemExecution,
    PlanSnapshot,
    StepProgress,
    build_step_projection,
    new_item_execution,
    operation_scope_for,
)
from ww.execution_models.records import RuleResolution
from ww.plan import (
    PlanItem,
    PlannedCheck,
    WorkflowPlan,
    number_step_paths,
)
from ww.plan.gotos import step_span
from ww.workflow_config import ProvidedVariable

Clock = Callable[[], str]


def release_provided_values(
    values: dict[str, str], item: PlanItem, keep: Collection[str] = ()
) -> tuple[tuple[str, str], ...]:
    """Drop the values ``item`` asked for from ``values`` and return them.

    A value a handler consumed is asked for afresh by its next consumer;
    ``keep`` names those a later item of the same completion window still
    needs, which stay until that item has run.
    """
    return tuple(
        (value.name, values.pop(value.name))
        for value in item.provide
        if value.name in values and value.name not in keep
    )


def retry_failed_item(
    state: ExecutionState, plan: WorkflowPlan, now: Clock
) -> ExecutionState:
    """Return the current failed item to pending for another attempt."""
    records = list(state.item_executions)
    values = dict(state.workflow_values)
    if state.cursor < len(records):
        record = records[state.cursor]
        item = plan.items[state.cursor]
        supplied = record.supplied_values
        if item.owner == "ww" and item.execution == "automatic" and item.provide:
            # The handler failed with the values it was given; ask for them
            # again rather than replaying them.  They stay on the record so
            # the request can show what was supplied last time.
            supplied = release_provided_values(values, item) or supplied
        # Commands are replaced in-place when a failed automatic item is
        # retried.  Preserve the prior attempt so its stream references remain
        # discoverable through the public artifact listing.
        history = (*state.execution_history, record)
        records[state.cursor] = replace(
            record,
            status="pending",
            error=None,
            repair_pending=False,
            retry_errors=(),
            repair_failures=0
            if state.failure_kind == "fix_limit"
            else record.repair_failures,
            supplied_values=supplied,
            # A retry after the fix limit gives the worker a fresh count; the
            # rejected attempts stay in the history record. A retry after a
            # dispute keeps the count: the check stands.
            check_reports=(
                () if state.failure_kind == "fix_limit" else record.check_reports
            ),
            disputes=(),
        )
    else:
        history = state.execution_history
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=None,
            item_executions=tuple(records),
            execution_history=history,
            workflow_values=tuple(values.items()),
            last_error=None,
            failure_kind=None,
            updated_at=now(),
        ),
        plan,
        now,
    )


def waive_checks(
    state: ExecutionState,
    plan: WorkflowPlan,
    waived: tuple[str, ...],
    reason: str,
    now: Clock,
) -> ExecutionState:
    """Return a stopped step to its worker without the ``waived`` checks.

    At the fix limit every check and rule of the step is waived, after a
    dispute the one it named. The next completion skips them, their rules
    are not verified, and its artifact records the waiver with its reason;
    nothing else about the step changes.
    """
    records = list(state.item_executions)
    record = records[state.cursor]
    waivers = dict(record.checks_waived)
    waivers.update(dict.fromkeys(waived, reason))
    records[state.cursor] = replace(
        record,
        status="pending",
        error=None,
        checks_waived=tuple(waivers.items()),
        disputes=(),
        verification_repair_pending=False,
    )
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=None,
            item_executions=tuple(records),
            last_error=None,
            failure_kind=None,
            updated_at=now(),
        ),
        plan,
        now,
    )


def fix_limits(item: PlanItem, record: PlanItemExecution) -> dict[str, int]:
    """How often each check of an agent item may fail before the operator decides.

    A verifier's verdict on a rule counts under the rule's ID, a derived check
    under its name.
    """
    limits = {rule.id: rule.max_fixes for rule in item.rules}
    limits.update(
        {check.id: check.max_fixes for check in (*item.checks, *record.resolved_checks)}
    )
    return limits


def reject_completion(
    state: ExecutionState,
    plan: WorkflowPlan,
    item: PlanItem,
    report: CheckReport,
    artifact: str | None,
    now: Clock,
    *,
    keep_active: bool = True,
) -> ExecutionState:
    """Record a completion ww refused because checks failed.

    The step stays in progress for its worker to fix, with the supplied
    artifact kept as the draft to revise. A check that has now failed as many
    times as its ``max_fixes`` allows stops the run for the operator instead.
    ``keep_active`` is false when someone other than the step's worker
    learned of the failure, a verifier or the operator's approval: the step
    then waits to be handed back to a worker.
    """
    records = list(state.item_executions)
    record = replace(
        records[state.cursor],
        check_reports=(*records[state.cursor].check_reports, report),
        draft_artifact=artifact,
        held_completion=None,
        rules_not_applicable=(),
        rules_left_out=(),
    )
    limits = fix_limits(item, record)
    exhausted = [
        result.id
        for result in report.failed
        if record.check_failures(result.id) >= limits.get(result.id, 1)
    ]
    if not exhausted and keep_active:
        records[state.cursor] = record
        return replace(state, item_executions=tuple(records), updated_at=now())
    if not exhausted:
        records[state.cursor] = replace(record, status="pending")
        return project_steps(
            replace(
                state,
                status="pending",
                active_item_id=None,
                item_executions=tuple(records),
                assignment_item_id=None,
                assignment_token=None,
                assignment_model=None,
                assignment_reasoning=None,
                assignment_selected_agent=None,
                assignment_selected_model=None,
                assignment_selected_reasoning=None,
                updated_at=now(),
            ),
            plan,
            now,
        )
    message = "check limit reached: " + ", ".join(exhausted)
    records[state.cursor] = replace(record, status="failed", error=message)
    return project_steps(
        replace(
            state,
            status="failed",
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=message,
            failure_kind="fix_limit",
            updated_at=now(),
        ),
        plan,
        now,
    )


def dispute_checks(
    state: ExecutionState,
    plan: WorkflowPlan,
    disputes: tuple[Dispute, ...],
    now: Clock,
) -> ExecutionState:
    """Stop the run for the operator: the step's worker disputes checks.

    Nothing about the rejections changes; the operator either lets the
    checks stand (``next --retry``) or waives them all for this step
    (``next --force``).
    """
    message = "check disputed: " + ", ".join(dispute.check for dispute in disputes)
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor], status="failed", error=message, disputes=disputes
    )
    return project_steps(
        replace(
            state,
            status="failed",
            item_executions=tuple(records),
            last_error=message,
            failure_kind="check_disputed",
            updated_at=now(),
        ),
        plan,
        now,
    )


def stop_for_values(
    state: ExecutionState,
    plan: WorkflowPlan,
    item: PlanItem,
    message: str,
    now: Clock,
) -> ExecutionState:
    """Stop the run for the operator: a ``ww.`` value the step reads is missing.

    The step does not start. ``next --retry`` checks the values again, for
    example after the operator created the branch they come from; ``next
    --force`` skips the step.
    """
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor], status="failed", error=message
    )
    return project_steps(
        replace(
            state,
            status="failed",
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=message,
            failure_kind="value_unavailable",
            updated_at=now(),
        ),
        plan,
        now,
    )


def skip_failed_item(
    state: ExecutionState,
    plan: WorkflowPlan,
    now: Clock,
    reason: str | None = None,
    *,
    note: str | None = None,
) -> ExecutionState:
    """Advance past the current failed item after an explicit force request,
    or, with ``note``, past a failure a readonly run reports and goes on from.

    The item keeps its failed record and its error, followed by the force
    reason or the note.
    """
    records = list(state.item_executions)
    if state.cursor < len(records) and (reason or note):
        prior_error = records[state.cursor].error
        records[state.cursor] = replace(
            records[state.cursor],
            error=f"{prior_error or 'operator force-skipped'}\nForce reason: {reason}"
            if reason
            else f"{prior_error}\n{note}"
            if prior_error
            else note,
        )
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=None,
            cursor=state.cursor + 1,
            item_executions=tuple(records),
            last_error=None,
            failure_kind=None,
            updated_at=now(),
        ),
        plan,
        now,
    )


def skip_span(plan: WorkflowPlan, index: int) -> range:
    """The plan positions ``next --skip`` passes over from ``index``.

    A step goes with the rest of its own work: its completion hooks, its
    substeps and its assessment's outcomes, so nothing of it runs. A hook, or
    any other item that is not a step, goes alone.
    """
    item = plan.items[index]
    if item.phase != "step":
        return range(index, index + 1)
    span = step_span(plan.items, item.step)
    stop = span[1] + 1 if span is not None and span[1] >= index else index + 1
    return range(index, stop)


def skip_items(
    state: ExecutionState,
    plan: WorkflowPlan,
    reason: str,
    artifact_reference: str | None,
    now: Clock,
) -> ExecutionState:
    """Pass over the current item's ``skip_span`` without running any of it.

    Each skipped record is completed with the operator's reason as its
    result; the item at the cursor keeps the artifact given for it. An
    assessment among them is answered ``skipped``, so it asks for no outcome,
    takes no goto and repeats no round. The open assignment ends with it: a
    worker still holding its token can no longer act.
    """
    span = skip_span(plan, state.cursor)
    records = list(state.item_executions)
    for index in span:
        item = plan.items[index]
        records[index] = replace(
            records[index],
            status="completed",
            completed_at=now(),
            result=f"skipped by the operator: {reason}",
            error=None,
            artifact=artifact_reference if index == state.cursor else None,
            summary_for_next=None,
            repair_pending=False,
            draft_artifact=None,
            held_completion=None,
            verification_repair_pending=False,
            assessment_outcome=(
                "skipped"
                if item.assessment_question is not None
                else records[index].assessment_outcome
            ),
            repeat_waived=(
                reason
                if item.repeat_until is not None
                else records[index].repeat_waived
            ),
        )
    skipped_steps = {plan.items[index].step for index in span}
    pending_goto = state.pending_goto
    if pending_goto is not None and pending_goto.source in skipped_steps:
        pending_goto = None
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=None,
            cursor=span.stop,
            item_executions=tuple(records),
            pending_input_request=None,
            pending_goto=pending_goto,
            last_error=None,
            failure_kind=None,
            assignment_item_id=None,
            assignment_token=None,
            assignment_model=None,
            assignment_reasoning=None,
            assignment_selected_agent=None,
            assignment_selected_model=None,
            assignment_selected_reasoning=None,
            updated_at=now(),
        ),
        plan,
        now,
    )


def begin_agent_item(
    state: ExecutionState,
    plan: WorkflowPlan,
    item: PlanItem,
    *,
    model: str,
    reasoning: str,
    selected_agent: str | None = None,
    selected_model: str | None = None,
    selected_reasoning: str | None = None,
    change_mark: str | None = None,
    resolution: tuple[tuple[RuleResolution, ...], tuple[PlannedCheck, ...]]
    | None = None,
    now: Clock,
) -> ExecutionState:
    """Mark one agent-owned item and its run as in progress.

    ``change_mark`` is the tree the step's change set starts from, and
    ``resolution`` how its rules without a command are enforced; a step that
    began before keeps what it began with.
    """
    records = list(state.item_executions)
    record = records[state.cursor]
    if resolution is not None and not record.rule_resolutions:
        records[state.cursor] = replace(
            record,
            status="in_progress",
            started_at=record.started_at or now(),
            attempts=record.attempts + 1,
            model=model,
            reasoning=reasoning,
            selected_agent=selected_agent,
            selected_model=selected_model,
            selected_reasoning=selected_reasoning,
            change_mark=record.change_mark or change_mark,
            rule_resolutions=resolution[0],
            resolved_checks=resolution[1],
        )
    else:
        records[state.cursor] = replace(
            record,
            status="in_progress",
            started_at=record.started_at or now(),
            attempts=record.attempts + 1,
            model=model,
            reasoning=reasoning,
            selected_agent=selected_agent,
            selected_model=selected_model,
            selected_reasoning=selected_reasoning,
            change_mark=record.change_mark or change_mark,
        )
    return project_steps(
        replace(
            state,
            status="in_progress",
            active_item_id=item.id,
            item_executions=tuple(records),
            updated_at=now(),
        ),
        plan,
        now,
    )


def interrupt_automatic_item(
    state: ExecutionState, plan: WorkflowPlan, item: PlanItem, now: Clock
) -> ExecutionState:
    """Record an automatic action whose externally visible outcome is unknown."""
    message = f"automatic handler {item.name!r} was interrupted; its outcome is unknown"
    records = list(state.item_executions)
    record = records[state.cursor]
    records[state.cursor] = replace(
        record,
        status="interrupted",
        commands=tuple(
            replace(command, status="interrupted")
            if command.status == "in_progress"
            else command
            for command in record.commands
        ),
        error=message,
    )
    return project_steps(
        replace(
            state,
            status="interrupted",
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=message,
            updated_at=now(),
        ),
        plan,
        now,
    )


def settle_stale_automatic_item(
    state: ExecutionState, plan: WorkflowPlan, item: PlanItem, now: Clock
) -> ExecutionState:
    """Classify an automatic item whose process died before it recorded an end.

    A command segment that already recorded its non-zero exit is a known
    failure: the external process finished, only ww's bookkeeping was cut
    short.  Any other stale record still has an operation unaccounted for and
    stays an unknown outcome.
    """
    commands = state.item_executions[state.cursor].commands
    if any(command.status == "in_progress" for command in commands):
        return interrupt_automatic_item(state, plan, item, now)
    failed = next((command for command in commands if command.status == "failed"), None)
    if failed is None:
        return interrupt_automatic_item(state, plan, item, now)
    return _fail_stale_automatic_item(state, plan, item, failed, now)


def _fail_stale_automatic_item(
    state: ExecutionState,
    plan: WorkflowPlan,
    item: PlanItem,
    command: CommandExecution,
    now: Clock,
) -> ExecutionState:
    exit_code = f" ({command.exit_code})" if command.exit_code is not None else ""
    # ``CommandExecution.index`` is the segment's one-based declaration ordinal.
    message = (
        f"automatic handler {item.name!r} failed{exit_code} at command "
        f"{command.index}; ww was interrupted before it recorded the failure"
    )
    detail = command.stderr.strip() or command.stdout.strip()
    if detail:
        message = f"{message}\n\n{detail}"
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor], status="failed", error=message
    )
    return project_steps(
        replace(
            state,
            status="failed",
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=message,
            updated_at=now(),
        ),
        plan,
        now,
    )


def resume_interrupted_item(
    state: ExecutionState,
    plan: WorkflowPlan,
    item: PlanItem,
    *,
    now: Clock,
) -> ExecutionState:
    """Make an interrupted action runnable after its outcome is resolved."""
    records = list(state.item_executions)
    record = records[state.cursor]
    records[state.cursor] = replace(
        record,
        status="pending",
        error=None,
        commands=tuple(
            replace(command, status="pending")
            if command.status == "interrupted"
            else command
            for command in record.commands
        ),
    )
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=None,
            updated_at=now(),
        ),
        plan,
        now,
    )


def record_recovery_uncertainty(
    state: ExecutionState, error: str, now: Clock
) -> ExecutionState:
    """Keep an interrupted item intact while exposing a checker diagnostic."""
    return replace(state, last_error=error, updated_at=now())


def attest_cli_command(
    state: ExecutionState,
    plan: WorkflowPlan,
    item: PlanItem,
    command_index: int,
    output: str,
    output_reference: str | None,
    now: Clock,
) -> ExecutionState:
    """Record operator attestation for one interrupted CLI command segment."""
    records = list(state.item_executions)
    record = records[state.cursor]
    commands = list(record.commands)
    commands[command_index] = replace(
        commands[command_index],
        status="completed",
        completed_at=now(),
        exit_code=0,
        stdout=output,
        stdout_ref=output_reference,
    )
    records[state.cursor] = replace(
        record, status="pending", error=None, commands=tuple(commands)
    )
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=None,
            updated_at=now(),
        ),
        plan,
        now,
    )


def attest_extension_item(
    state: ExecutionState,
    plan: WorkflowPlan,
    values: dict[str, str],
    result: str,
    working_directory: str | None,
    now: Clock,
) -> ExecutionState:
    """Complete an interrupted extension from an operator/checker attestation."""
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor],
        status="completed",
        completed_at=now(),
        error=None,
        output_values=tuple(values.items()),
        result=result,
    )
    workflow_values = {**dict(state.workflow_values), **values}
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=None,
            cursor=state.cursor + 1,
            item_executions=tuple(records),
            last_error=None,
            updated_at=now(),
            working_directory=working_directory or state.working_directory,
            workflow_values=tuple(workflow_values.items()),
        ),
        plan,
        now,
    )


def fail_agent_item(
    state: ExecutionState,
    plan: WorkflowPlan,
    item: PlanItem,
    error: str,
    now: Clock,
) -> ExecutionState:
    """Fail the active agent item and preserve the same error on the run."""
    message = f"agent item {item.name!r} failed: {error}"
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor], status="failed", error=message
    )
    return project_steps(
        replace(
            state,
            status="failed",
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=message,
            updated_at=now(),
        ),
        plan,
        now,
    )


def supply_requested_input(
    state: ExecutionState,
    item_index: int,
    supplied: dict[str, str],
    now: Clock,
    selected_agent: str | None = None,
    selected_model: str | None = None,
    selected_reasoning: str | None = None,
) -> ExecutionState:
    """Satisfy a pending input request and make its item runnable again."""
    values = {**dict(state.workflow_values), **supplied}
    records = list(state.item_executions)
    records[item_index] = replace(
        records[item_index],
        status="pending",
        supplied_values=tuple(supplied.items()),
        error=None,
        selected_agent=selected_agent,
        selected_model=selected_model,
        selected_reasoning=selected_reasoning,
    )
    return replace(
        state,
        status="pending",
        pending_input_request=None,
        workflow_values=tuple(values.items()),
        item_executions=tuple(records),
        updated_at=now(),
    )


def complete_agent_item(
    state: ExecutionState,
    plan: WorkflowPlan,
    supplied: dict[str, str],
    artifact_reference: str | None,
    now: Clock,
    selected_agent: str | None = None,
    selected_model: str | None = None,
    selected_reasoning: str | None = None,
    clear_selected_model: bool = False,
    clear_selected_reasoning: bool = False,
    summary_for_next: str | None = None,
    check_report: CheckReport | None = None,
    adjustments: str | None = None,
    result_text: str | None = None,
) -> ExecutionState:
    """Complete the active agent item and merge its provided values.

    ``check_report`` is the passing report of the checks ww ran, if any.
    """
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor],
        check_reports=(
            (*records[state.cursor].check_reports, check_report)
            if check_report is not None
            else records[state.cursor].check_reports
        ),
        draft_artifact=None,
        held_completion=None,
        status="completed",
        completed_at=now(),
        supplied_values=tuple(supplied.items()),
        artifact=artifact_reference,
        summary_for_next=summary_for_next,
        result_text=result_text,
        adjustments=adjustments,
        selected_agent=selected_agent or records[state.cursor].selected_agent,
        selected_model=(
            None
            if clear_selected_model
            else selected_model
            if selected_model is not None
            else records[state.cursor].selected_model
        ),
        selected_reasoning=(
            None
            if clear_selected_reasoning
            else selected_reasoning
            if selected_reasoning is not None
            else records[state.cursor].selected_reasoning
        ),
    )
    values = {**dict(state.workflow_values), **supplied}
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=None,
            cursor=state.cursor + 1,
            item_executions=tuple(records),
            workflow_values=tuple(values.items()),
            updated_at=now(),
        ),
        plan,
        now,
    )


def begin_child_workflow(
    state: ExecutionState, item: PlanItem, now: Clock
) -> ExecutionState:
    """Enter the coordinator-owned wait state for a child workflow item."""
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor], status="in_progress", started_at=now()
    )
    return replace(
        state,
        status="in_progress",
        active_item_id=item.id,
        item_executions=tuple(records),
        updated_at=now(),
    )


def fail_child_workflow(
    state: ExecutionState,
    plan: WorkflowPlan,
    item: PlanItem,
    child_id: str,
    now: Clock,
    message: str | None = None,
) -> ExecutionState:
    """Fail the active child coordinator when one of its children fails.

    ``message`` names another cause: ww could not start the child itself.
    """
    message = message or f"child {child_id!r} failed"
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor], status="failed", error=message
    )
    return project_steps(
        replace(
            state,
            status="failed",
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=message,
            updated_at=now(),
        ),
        plan,
        now,
    )


def complete_child_workflow(
    state: ExecutionState,
    plan: WorkflowPlan,
    now: Clock,
    artifact: str | None = None,
) -> ExecutionState:
    """Complete a child coordinator after its children finish.

    ``artifact`` is the saved result of a per-child run: the child's summary.
    """
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor],
        status="completed",
        completed_at=now(),
        artifact=artifact,
    )
    return project_steps(
        replace(
            state,
            status="pending",
            active_item_id=None,
            cursor=state.cursor + 1,
            item_executions=tuple(records),
            updated_at=now(),
        ),
        plan,
        now,
    )


def complete_child_summary(
    state: ExecutionState, summary: str, now: Clock
) -> ExecutionState:
    """Complete the summary item that immediately follows child coordination."""
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor], status="completed", completed_at=now()
    )
    values = {**dict(state.workflow_values), "summary": summary}
    return replace(
        state,
        status="pending",
        cursor=state.cursor + 1,
        item_executions=tuple(records),
        workflow_values=tuple(values.items()),
        updated_at=now(),
    )


def await_item_input(
    state: ExecutionState,
    item: PlanItem,
    missing: tuple[ProvidedVariable, ...],
    now: Clock,
) -> ExecutionState:
    """Pause an automatic item until all declared values are supplied.

    A value ww asks for is needed: the precondition that let a completion
    leave it out has already said so.
    """
    records = list(state.item_executions)
    records[state.cursor] = replace(records[state.cursor], status="awaiting_input")
    return replace(
        state,
        status="awaiting_input",
        item_executions=tuple(records),
        pending_input_request=InputRequest(
            item_id=item.id,
            values=tuple(replace(value, conditional=False) for value in missing),
        ),
        updated_at=now(),
    )


def advance_completed_item(state: ExecutionState, now: Clock) -> ExecutionState:
    """Move the cursor past an item already recorded as completed."""
    return replace(state, cursor=state.cursor + 1, updated_at=now())


def pause_for_agent(state: ExecutionState, now: Clock) -> ExecutionState:
    """Expose a pending agent item without activating it."""
    return replace(state, status="pending", updated_at=now())


def complete_run(
    state: ExecutionState, plan: WorkflowPlan, now: Clock
) -> ExecutionState:
    """Mark a run complete after its cursor reaches the end of the plan."""
    return project_steps(
        replace(state, status="completed", active_item_id=None, updated_at=now()),
        plan,
        now,
    )


def materialize_child_plan(
    state: ExecutionState,
    snapshot: PlanSnapshot,
    children: tuple[ChildTask, ...],
    now: Clock,
) -> tuple[ExecutionState, PlanSnapshot]:
    """Replace per-child stage templates with one lifecycle per child.

    Each child's stages carry its position in the run's children, which is
    stable: children are only ever appended, and a child keeps its position
    when it binds its own ID.
    """
    templates = tuple(
        entry
        for entry in snapshot.plan.items
        if entry.child_template and entry.child_stage is not None
    )
    if not templates:
        return state, snapshot
    if not children:
        raise StateError(
            "children step completed without recorded children; use add-child"
        )
    return _expand_templates(
        state,
        snapshot,
        templates,
        "{child}",
        tuple(
            (f"child-{number}", f"child:{number}", {"child_number": number})
            for number in range(1, len(children) + 1)
        ),
        now,
    )


def append_child_lifecycle(
    state: ExecutionState,
    snapshot: PlanSnapshot,
    child_count: int,
    now: Clock,
) -> tuple[ExecutionState, PlanSnapshot]:
    """Expand one per-child lifecycle for the child appended last.

    ``child_count`` is the number of children after the append, so the new
    child is ``child-{child_count}``.  The lifecycle goes right after the
    current last child's items, from the templates the snapshot keeps; the
    new records are pending in the run's scope.
    """
    template = snapshot.template_plan
    templates = tuple(
        entry
        for entry in (template.items if template is not None else ())
        if entry.child_template and entry.child_stage is not None
    )
    if not templates:
        raise StateError(
            "the run keeps no per-child stage templates; this child cannot be expanded"
        )
    last = next(
        (
            entry
            for entry in reversed(snapshot.plan.items)
            if entry.child_stage is not None
            and not entry.child_template
            and entry.child_number is not None
        ),
        None,
    )
    if last is None:
        raise StateError("the run has no per-child stages to extend")
    number = child_count
    return _expand_templates(
        state,
        snapshot,
        templates,
        "{child}",
        ((f"child-{number}", f"child:{number}", {"child_number": number}),),
        now,
        replaced=frozenset(),
        after=last.id,
    )


def _expand_templates(
    state: ExecutionState,
    snapshot: PlanSnapshot,
    templates: tuple[PlanItem, ...],
    placeholder: str,
    units: tuple[tuple[str, str, dict[str, str | int]], ...],
    now: Clock,
    *,
    replaced: frozenset[str] | None = None,
    after: str | None = None,
    scope: str | None = None,
) -> tuple[ExecutionState, PlanSnapshot]:
    """Expand ``templates`` once per unit at the first template's position.

    Each unit is its path segment (replacing ``placeholder`` in every path),
    its plan-item ID suffix, and the fields binding the copy to its unit.
    ``replaced`` names the plan items the expansion replaces, the templates
    by default; with ``after`` the expansion goes right after that item
    instead.  New records are created in ``scope``, the run's by default.
    """
    template_ids = (
        replaced
        if replaced is not None
        else frozenset(template.id for template in templates)
    )

    def concrete_path(value: str, segment: str) -> str:
        return value.replace(placeholder, segment)

    def expand(
        template: PlanItem, segment: str, suffix: str, bind: dict[str, str | int]
    ) -> PlanItem:
        operation = template.operation
        return replace(
            template,
            id=f"{template.id}:{suffix}",
            operation=operation,
            step=concrete_path(template.step, segment),
            parent=(
                concrete_path(template.parent, segment)
                if template.parent is not None
                else None
            ),
            ancestors=tuple(
                concrete_path(path, segment) for path in template.ancestors
            ),
            artifact_dependencies=tuple(
                concrete_path(path, segment) for path in template.artifact_dependencies
            ),
            assessment_parent=(
                concrete_path(template.assessment_parent, segment)
                if template.assessment_parent is not None
                else None
            ),
            child_template=False,
            item_context=(
                concrete_path(template.item_context, segment)
                if template.item_context is not None
                else None
            ),
            child_number=(
                int(bind["child_number"])
                if "child_number" in bind
                else template.child_number
            ),
        )

    expansion = [
        expand(template, segment, suffix, bind)
        for segment, suffix, bind in units
        for template in templates
    ]
    concrete: list[PlanItem] = []
    expanded_templates = False
    for entry in snapshot.plan.items:
        if entry.id in template_ids:
            if after is None and not expanded_templates:
                concrete.extend(expansion)
                expanded_templates = True
            continue
        concrete.append(entry)
        if entry.id == after:
            concrete.extend(expansion)

    plan = replace(
        snapshot.plan,
        items=number_step_paths(
            tuple(
                replace(entry, position=index)
                for index, entry in enumerate(concrete, 1)
            )
        ),
    )
    old_records = {record.plan_item_id: record for record in state.item_executions}
    records = tuple(
        replace(old_records[entry.id], position=entry.position)
        if entry.id in old_records
        else new_item_execution(
            state.task_id, scope or operation_scope_for(state), entry
        )
        for entry in plan.items
    )
    revised_snapshot = replace(
        snapshot, plan=plan, plan_revision=snapshot.plan_revision + 1
    )
    revised_state = replace(
        state,
        item_executions=records,
        steps=build_step_projection(plan, state.steps),
        plan_revision=revised_snapshot.plan_revision,
        plan_digest=revised_snapshot.plan_digest,
    )
    return project_steps(revised_state, plan, now), revised_snapshot


def finish_selection(state: ExecutionState, target: str, now: Clock) -> ExecutionState:
    """Complete a handoff-selection run without performing coordination I/O."""
    records = list(state.item_executions)
    records[state.cursor] = replace(
        records[state.cursor], status="completed", completed_at=now()
    )
    return replace(
        state,
        status="completed",
        active_item_id=None,
        cursor=state.cursor + 1,
        item_executions=tuple(records),
        workflow_values=tuple(
            {
                **dict(state.workflow_values),
                "summary": f"handed off to {target}",
            }.items()
        ),
        updated_at=now(),
    )


def project_steps(
    state: ExecutionState, plan: WorkflowPlan, now: Clock
) -> ExecutionState:
    """Rebuild human-facing step status from authoritative item records."""
    by_path: dict[str, list[str]] = {}
    for item, record in zip(plan.items, state.item_executions, strict=True):
        by_path.setdefault(item.step, []).append(
            "in_progress"
            if record.repair_pending and state.status != "failed"
            else record.status
        )

    def refresh(node: StepProgress) -> StepProgress:
        children = tuple(refresh(child) for child in node.children)
        statuses = [*by_path.get(node.path, []), *(child.status for child in children)]
        status: StepStatus
        if any(value == "failed" for value in statuses):
            status = "failed"
        elif statuses and all(value == "completed" for value in statuses):
            status = "completed"
        elif any(
            value in {"in_progress", "interrupted", "awaiting_input", "completed"}
            for value in statuses
        ):
            status = "in_progress"
        else:
            status = "pending"
        started = node.started_at or (
            now() if status in {"in_progress", "completed", "failed"} else None
        )
        completed = (
            now()
            if status == "completed" and node.completed_at is None
            else node.completed_at
        )
        return replace(
            node,
            status=status,
            started_at=started,
            completed_at=completed,
            children=children,
        )

    return replace(state, steps=tuple(refresh(node) for node in state.steps))


def select_assessment_outcome(
    state: ExecutionState, plan: WorkflowPlan, outcome: str | None, now: Clock
) -> ExecutionState:
    """Apply the answer to a completed assessment before its work is dispatched.

    An outcome with steps moves the cursor to them and skips the others; one
    that stops the workflow, including the compact form's ``negative``, skips
    everything left, so the run completes.
    """
    pending = pending_assessment(state, plan)
    if pending is None:
        if outcome is not None:
            raise StateError("--outcome is only valid when selecting a pending assess")
        return state
    if outcome is None:
        raise StateError(
            "pending assess requires --outcome <" + "|".join(pending.labels) + ">"
        )
    chosen = pending.outcome(outcome)
    if chosen is None:
        raise StateError(
            f"unknown assessment outcome {outcome!r}; expected "
            + ", ".join(pending.labels)
        )
    terminal = plan.items[pending.index].repeat_until
    if terminal is not None and outcome != terminal and not chosen.declared:
        raise StateError(
            f"repeating assess has no work for {outcome!r}; declare that outcome "
            f"to resolve the uncertainty, or choose {terminal!r} when established"
        )
    records = list(state.item_executions)
    records[pending.index] = replace(records[pending.index], assessment_outcome=outcome)
    if (
        state.pending_goto is not None
        and state.pending_goto.source == plan.items[pending.index].step
    ):
        state = replace(state, pending_goto=None)
    skipped = f"skipped: assessment selected {outcome}"
    if chosen.goto is not None:
        # The outcome's goto is taken once the assessment's step is done;
        # no outcome's work runs.
        group = outcome_region(plan, pending.index)
        for index in group:
            records[index] = replace(
                records[index], status="completed", completed_at=now(), result=skipped
            )
        source = plan.items[pending.index].step
        return replace(
            state,
            cursor=max(group) + 1 if group else state.cursor,
            item_executions=tuple(records),
            pending_goto=GotoRequest(
                source,
                chosen.goto,
                next(
                    goto.detail
                    for goto in plan.gotos
                    if goto.source == source and goto.outcome == outcome
                ),
            ),
        )
    if chosen.stops:
        for index in range(state.cursor, len(records)):
            records[index] = replace(
                records[index], status="completed", completed_at=now(), result=skipped
            )
        return replace(state, cursor=len(records), item_executions=tuple(records))
    if not pending.declared:
        return replace(state, item_executions=tuple(records))
    step = plan.items[pending.index].step
    group = outcome_region(plan, pending.index)
    for index in group:
        if outcome_of(plan, index, step) != outcome:
            records[index] = replace(
                records[index], status="completed", completed_at=now(), result=skipped
            )
    # An undeclared standard outcome has no work of its own: continue after
    # every outcome's work, if any outcome has some.
    selected = next(
        (index for index in group if outcome_of(plan, index, step) == outcome),
        max(group) + 1 if group else state.cursor,
    )
    return replace(state, cursor=selected, item_executions=tuple(records))


def fail_readonly_item(
    state: ExecutionState,
    plan: WorkflowPlan,
    index: int,
    message: str,
    now: Clock,
) -> ExecutionState:
    """Stop the run at ``index``, whose readonly run found the repository
    changed; ``on_failure`` never applies to it."""
    item = plan.items[index]
    records = list(state.item_executions)
    records[index] = replace(records[index], status="failed", error=message)
    return project_steps(
        replace(
            state,
            status="failed",
            failure_kind=None,
            cursor=index,
            active_item_id=item.id,
            item_executions=tuple(records),
            last_error=message,
            updated_at=now(),
        ),
        plan,
        now,
    )
