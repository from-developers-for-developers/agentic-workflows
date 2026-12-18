# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Handoff to manager" block, built by ww when an assignment ends.

The facts of a delegated worker's assignment are all in the saved state, so ww
reports them to the manager itself rather than leaving it to the worker's text:
the items performed and how each ended, the artifacts, the files changed,
the checks run and waived, and the fix rounds. The worker's judgment reaches
the manager only through its short ``--summary``, and the
worker returns the block verbatim.
"""

from __future__ import annotations

import json
from pathlib import Path

from ww.execution_models import CheckReport, PlanItemExecution
from ww.plan import PlanItem

from .commands import next_command, status_command
from .models import HandoffBlock, HandoffStep

HANDOFF_TITLE = "Handoff to manager"


def handoff_block(
    task_id: str,
    token: str,
    performed: tuple[tuple[PlanItem, PlanItemExecution], ...],
    *,
    root: Path,
    files: tuple[str, ...] | None,
    files_reproducible: bool = True,
    error: str | None,
    continuation_task_id: str | None = None,
    run_completed: bool = False,
    choosing_outcome_of: str | None = None,
    outcomes: tuple[str, ...] = (),
    repeat_communication: dict[str, object] | None = None,
) -> HandoffBlock:
    """Report the agent items of one ended assignment, in plan order.

    ``performed`` pairs each agent item of the assignment with its latest
    record; items the worker never reached are left out. ``error`` is the
    run's failure, such as a handler that failed after the last completion.
    which it did. ``continuation_task_id`` names the task the manager
    continues with when that is not ``task_id``: the parent of a child whose
    run has ended; ``run_completed`` says that run has nothing left to run.
    ``outcomes`` are the answers the manager chooses from when the
    assignment ended with the assessment ``choosing_outcome_of``.
    """
    steps = tuple(
        step
        for item, record in performed
        if (step := _step(item, record, root)) is not None
    )
    summary = next(
        (
            record.summary_for_next
            for _, record in reversed(performed)
            if record.summary_for_next
        ),
        None,
    )
    if error is not None and any(step.error == error for step in steps):
        # A failed step already carries it.
        error = None
    return HandoffBlock(
        task_id=task_id,
        token=token,
        steps=steps,
        files=files,
        files_reproducible=files_reproducible,
        summary=summary,
        error=error,
        continuation_task_id=continuation_task_id,
        run_completed=run_completed,
        choosing_outcome_of=choosing_outcome_of,
        outcomes=outcomes,
        repeat_communication=repeat_communication,
    )


def _step(
    item: PlanItem,
    record: PlanItemExecution,
    root: Path,
) -> HandoffStep | None:
    if (
        record.status == "completed"
        and not record.attempts
        and not record.repair_artifacts
    ):
        return None
    if record.status == "completed":
        outcome = "completed"
    elif record.status == "failed":
        outcome = "failed"
    elif record.held_completion is not None:
        outcome = "held for verification"
    elif record.attempts:
        outcome = "not completed"
    else:
        return None
    # The results of a held completion live with it until it is recorded;
    # the record's own last report is then the rejected attempt before it.
    note = None
    last: CheckReport | None
    if record.held_completion is not None:
        if record.verification_failed_by is not None and record.check_reports:
            last = record.check_reports[-1]
            note = "held completion rejected; focused repair and verification pending"
        else:
            last = record.held_completion.report
            note = "checks passed; rules being verified"
    else:
        last = record.check_reports[-1] if record.check_reports else None
        if record.status in {"pending", "in_progress"}:
            note = "last rejected attempt, re-checked on the next complete"
    checks = (
        tuple((result.id, result.status) for result in last.results)
        if last is not None
        else ()
    )
    return HandoffStep(
        name=item.name,
        outcome=outcome,
        artifact=str((root / record.repair_artifacts[-1]).resolve())
        if record.repair_artifacts
        else str((root / record.artifact).resolve())
        if record.artifact
        else None,
        checks=checks,
        checks_note=note if checks else None,
        checks_waived=tuple(check_id for check_id, _ in record.checks_waived),
        fix_rounds=record.repair_failures
        or sum(1 for report in record.check_reports if report.failed),
        error=record.error if record.status == "failed" else None,
    )


def handoff_markdown(block: HandoffBlock) -> str:
    """The block's text, as the worker returns it and the manager reads it."""
    lines = [f"{HANDOFF_TITLE} · assignment {block.token}", ""]
    lines.append("Steps:")
    if not block.steps:
        lines.append("- none recorded")
    for step in block.steps:
        lines.append(f"- {step.name}: {step.outcome}")
        if step.artifact:
            lines.append(f"  artifact: {step.artifact}")
        if step.checks:
            results = ", ".join(f"{check} {status}" for check, status in step.checks)
            note = f" ({step.checks_note})" if step.checks_note else ""
            lines.append(f"  checks: {results}{note}")
        if step.checks_waived:
            lines.append("  waived: " + ", ".join(step.checks_waived))
        if step.fix_rounds:
            lines.append(f"  fix rounds: {step.fix_rounds}")
        if step.error:
            lines.append(f"  error: {_one_line(step.error)}")
    lines.append("")
    if not block.files_reproducible:
        lines.append("Files changed: not reproducible after the assignment ended")
    elif block.files is None:
        lines.append("Files changed: not tracked (no step here has rules or checks)")
    elif block.files:
        lines.extend(["Files changed:", *(f"- {path}" for path in block.files)])
    else:
        lines.append("Files changed: none")
    if block.error:
        lines.extend(["", f"Error: {_one_line(block.error)}"])
    if block.summary:
        lines.extend(["", f"Worker summary: {_one_line(block.summary)}"])
    if block.repeat_communication is not None:
        lines.extend(["", *repeat_markdown(block.repeat_communication)])
    target = block.continuation_task_id or block.task_id
    if block.outcomes:
        # The assessment is the worker's; choosing its outcome is the
        # manager's, with the same one command per answer as the choose page.
        lines.extend(
            [
                "",
                f"Manager: `{block.choosing_outcome_of}` is complete. Read its "
                "artifact, choose the outcome it supports, and continue with "
                "that outcome's command:",
                *(
                    f"- {label}: `{next_command(target, outcome=label)}`"
                    for label in block.outcomes
                ),
            ]
        )
        return "\n".join(lines)
    if block.run_completed:
        lines.extend(
            [
                "",
                "Manager: the workflow is complete; "
                f"`{status_command(target)}` shows the result.",
            ]
        )
        return "\n".join(lines)
    manager = next_command(target)
    label = (
        "continue with the parent task:" if target != block.task_id else "continue with"
    )
    lines.extend(["", f"Manager: {label} `{manager}`"])
    return "\n".join(lines)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def repeat_brief(message: dict[str, object]) -> list[str]:
    """The protocol in one line, for a session continuing in the single runtime.

    The relay below is for separate sessions; one session that keeps going
    needs only the round and when the repetition ends.
    """
    if message.get("kind") == "rule_verification":
        return [
            f"Rule verification, round {message['round']}: judge only the rules "
            "below; the step's completion stays held until they all pass."
        ]
    return [
        f"Repeating assessment, round {message['round']}: it repeats until the "
        f"outcome is `{message['until']}`."
    ]


def repeat_markdown(message: dict[str, object]) -> list[str]:
    """The same protocol on dispatch pages and the worker's durable handoff."""
    lines = [
        "Repeating assessment",
        "",
        "Manager and assessment agent: keep the assessor under WW session key "
        f"`{message['session']}` for "
        f"`{message['step']}` across rounds. This is round {message['round']}; "
        f"finish only on outcome `{message['until']}`.",
    ]
    if message.get("kind") == "rule_verification":
        lines[:3] = [
            "Repeating rule verification",
            "",
            f"Keep verifier `{message['step']}` under WW session key "
            f"`{message['session']}` across rounds (round {message['round']}). "
            "Judge only the selected rules and submit the structured "
            "--rule-result verdicts shown on the page. Do not use --outcome. "
            "The original step's completion stays held until all selected rules pass.",
        ]
    if message["delegation_required"]:
        lines.extend(
            [
                "Manager: when first launching the assessment agent, remember its "
                "actual "
                "host agent ID under this WW session key; the key itself is not "
                "a host agent ID.",
                "In runtime auto, every outcome assignment containing agent work "
                "must run in a separate subagent; neither the assessment agent "
                "nor the manager may do that work itself.",
                "Manager: run WW's manager commands and prepare each worker "
                "assignment. Ask the waiting assessment agent to launch that "
                "assignment as a nested subagent when its tools and subagent "
                "policy allow it. If they do not, the assessment agent asks "
                "the manager to launch "
                "the worker instead. The manager passes the exact findings "
                "below to that new subagent and returns its exact result to "
                "the same waiting assessment agent.",
                "Already launched outcome worker: perform your current WW "
                "assignment yourself. Do not launch another worker for that "
                "same assignment; the delegation and relay instructions above "
                "address the manager and assessment agent.",
                "Do not close or replace the assessment agent after its handoff. "
                "Resume that same session for the next assessment round, with "
                "the results below. If the session is lost and cannot be "
                "resumed, report that to the operator instead of silently "
                "starting a fresh assessment agent.",
            ]
        )
    else:
        lines.append(
            "In runtime single, perform the outcome and re-assessment in this "
            "same session without spawning subagents."
        )
    if message.get("kind") == "rule_verification":
        lines.extend(
            [
                "Manager and verifier: forward this JSON unchanged: do not "
                "summarize, reword, omit, or merge it. The verifier's findings "
                "are the file `findings_artifact` names, word for word; each "
                "failed rule's evidence is in `rule_results` and on the repair "
                "worker's page, and `ww rule <task> <id>` shows a rule in full. "
                "Return each repair worker's result text in `results` to the "
                "same waiting verifier unchanged. Each repair worker submits "
                "only its own WW assignment with its token and returns the WW "
                "handoff block unchanged.",
                "",
                "```json",
                json.dumps(message, ensure_ascii=False, indent=2),
                "```",
            ]
        )
        return lines
    lines.extend(
        [
            "Manager and assessment agent: forward the findings and result text "
            "values in this JSON unchanged: "
            "do not summarize, reword, omit, or merge messages. Artifact paths "
            "are references; they do not replace the message text. Each "
            "outcome worker submits only its own WW assignment with its token "
            "and returns the WW handoff block unchanged.",
            "",
            "```json",
            json.dumps(message, ensure_ascii=False, indent=2),
            "```",
        ]
    )
    return lines
