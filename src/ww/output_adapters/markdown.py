# SPDX-License-Identifier: GPL-3.0-or-later
"""Human-first rendering for normalized execution instructions."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import textwrap
from collections.abc import Collection, Iterable
from pathlib import Path

from ww.agents import FOREGROUND, PLAIN_TEXT, WAIT_VARIABLE
from ww.assessments import AssessmentOutcome
from ww.changes import Scope, is_scoped
from ww.children import ChildTask
from ww.config_files import SETTINGS_FILE
from ww.contracts import BOOTSTRAP_REQUEST_PREFIX, OperatorReason
from ww.direct_work import SHORT_SHA
from ww.executable import DEFAULT_EXECUTABLE, ww_command
from ww.features import FEATURE_MAPS_HEADING
from ww.instructions import Instruction, InteractCommands
from ww.instructions.commands import (
    RULE_RESULTS_INLINE,
    artifacts_command,
    check_command,
    dispute_command,
    fail_command,
    handoff_command,
    instruction_command,
    next_command,
    replan_command,
    reset_command,
    rule_command,
    rules_list_command,
    start_command,
)
from ww.instructions.handoff import (
    HANDOFF_TITLE,
    handoff_markdown,
    repeat_brief,
    repeat_markdown,
)
from ww.instructions.models import (
    CheckUnavailable,
    FixFailure,
    HandoffBlock,
    VerificationPage,
)
from ww.instructions.policy import Audience, audience
from ww.instructions.text import NO_SUBAGENTS
from ww.output_adapters.base import OutputAdapter
from ww.output_adapters.headless_pages import (
    branch_lines,
    render_headless,
    wait_lines,
)
from ww.output_adapters.terminal import initialization_progress, terminal_accent
from ww.results import (
    INITIALIZATION_NEXT_STEP,
    NO_WORKFLOWS_ACTION,
    InitializationResult,
    ResetResult,
)
from ww.reviews import SNOOZE_RUNS
from ww.runtimes import requested_setting
from ww.state_directory import state_label

Lines = list[str]


class MarkdownOutputAdapter(OutputAdapter):
    def render_instruction(self, instruction: Instruction) -> str:
        page = self._page(instruction)
        if instruction.handoff_block is None:
            return page
        return _document([page.rstrip("\n"), *_handoff(instruction.handoff_block)])

    def _page(self, instruction: Instruction) -> str:
        """The instruction page itself, before any handoff block."""
        if instruction.status == "task_summary":
            return _document(_task_summary(instruction))
        lines = _header(instruction)
        if instruction.plan_change is not None:
            _plan_changed(lines, instruction)
            return _document(lines)
        if instruction.status == "completed":
            _completed(lines, instruction)
            return _document(lines)
        if instruction.status == "abandoned":
            lines.extend(
                [
                    "## Run abandoned",
                    "",
                    f"Run `{instruction.run_id}` was abandoned by a later start of "
                    "the workflow and is kept as history. Nothing is to be done "
                    "in it; work on the task's current run.",
                ]
            )
            return _document(lines)
        if instruction.manager_only:
            _manager_only(lines, instruction)
            return _document(lines)
        if instruction.headless is not None:
            lines.extend(render_headless(instruction, instruction.headless))
            return _document(lines)
        verification_repair = (
            instruction.repeat_communication is not None
            and instruction.repeat_communication.get("kind") == "rule_verification"
        )
        if (
            instruction.fix_required is not None
            and instruction.status != "failed"
            and not verification_repair
        ):
            _fix_required(lines, instruction)
            _continuation(lines, instruction)
            return _document(lines)
        _heading(lines, instruction)
        if instruction.repeat_communication is not None:
            # In auto the manager relays the protocol between sessions.
            brief = _continues(instruction) and instruction.workflow_runtime == "single"
            relay = repeat_brief if brief else repeat_markdown
            if lines[-1]:
                lines.append("")
            lines.extend(relay(instruction.repeat_communication))
        if verification_repair and instruction.fix_required is not None:
            _fix_failures(lines, instruction.fix_required.failures)
            lines.extend(
                [
                    "",
                    "If a reported rule is wrong for this change, "
                    "dispute it with evidence:",
                    "",
                    "```console",
                    dispute_command(
                        instruction.task_id, assignment=instruction.assignment_token
                    ),
                    "```",
                ]
            )
        _worker_selection(lines, instruction)
        _assignment_preview(lines, instruction)
        delegating = audience(instruction) is Audience.MANAGER_DELEGATING
        if delegating and instruction.role == "worker":
            _assignment_explicit_guidance(lines, instruction)
            _worker_bootstrap(lines, instruction)
            return _document(lines)
        _working_directory(lines, instruction)
        _profile(lines, instruction)
        _task_requirements(lines, instruction)
        _goto_notice(lines, instruction)
        _previous_step_result(lines, instruction)
        _work(lines, instruction)
        _parallel_branches(lines, instruction)
        _explicit_guidance(lines, instruction)
        _feature_maps(lines, instruction)
        _feature_maps_due(lines, instruction)
        _modes(lines, instruction)
        _rules(lines, instruction)
        _verification(lines, instruction)
        _interaction(lines, instruction)
        _documents(lines, instruction)
        _run_handovers(lines, instruction)
        _input_context(lines, instruction)
        _next_steps(lines, instruction)
        _previous_artifacts(lines, instruction)
        _error(lines, instruction)
        _failure(lines, instruction)
        _interrupted(lines, instruction)
        if instruction.artifact:
            lines.extend(["", f"Artifact: `{instruction.artifact}`"])
        _continuation(lines, instruction)
        return _document(lines)

    def render_reset(self, result: ResetResult) -> str:
        if result.identity_request:
            if result.removed:
                return (
                    f"Identity request {result.task_id} was reset: its record "
                    "was removed and its parent's child is pending again, so "
                    "`start-child` opens a fresh request.\n"
                )
            return (
                f"Identity request {result.task_id} was not found; nothing was "
                "removed.\n"
            )
        text = (
            f"Task {result.task_id} was reset. Its state, plan, artifacts, "
            "and handoff marker were removed.\n"
            if result.removed
            else f"Task {result.task_id} was not found; nothing was removed.\n"
        )
        return text + "".join(
            f"A headless run may still be going: {each}.\n" for each in result.by_hand
        )

    def render_initialization(self, result: InitializationResult) -> str:
        lines = [
            f"{initialization_progress(100)} ww setup completed successfully in: "
            f"{result.root}"
        ]
        for title, entries in (
            ("Created or restored:", result.created),
            ("Already present and preserved:", result.preserved),
            (
                "Setup notes:",
                tuple(
                    action for action in result.actions if action != NO_WORKFLOWS_ACTION
                ),
            ),
        ):
            if entries:
                lines.extend(["", title, *(f"- {item}" for item in entries)])
        if _git_extension_active(result.root):
            lines.extend(
                [
                    "",
                    terminal_accent("Git support is enabled"),
                    "  The ww/git extension is configured in ww.json",
                    "  with its default settings. See:",
                    "  https://github.com/from-developers-for-developers/agentic-workflows/blob/main/documentation/features.md#configuring-one",
                ]
            )
        lines.append("")
        if result.permission_notice:
            lines.extend(
                _permission_notice(
                    result.executable,
                    result.commands,
                    result.permissions,
                    result.other_agents,
                )
            )
        # Getting started matters only until the first workflow exists.
        if NO_WORKFLOWS_ACTION in result.actions:
            lines.extend(
                [
                    terminal_accent("Getting started"),
                    "",
                    "  " + terminal_accent("1. Create your first workflow"),
                    "     Define the steps in ww.yaml.",
                    "",
                    "  " + terminal_accent("2. Start developing with your agent"),
                    "     For example, type:",
                    "",
                    f"     {result.start_example}",
                    "",
                    "  " + terminal_accent("Run commands manually"),
                    "     Use the project launcher for any ww command:",
                    "",
                    f"     {shlex.quote(result.command)} workflows",
                    "",
                    *_initialization_shortcut(result.executable),
                ]
            )
        lines.extend(
            [
                terminal_accent("Documentation"),
                "",
                "  " + terminal_accent("README"),
                "    https://github.com/from-developers-for-developers/agentic-workflows",
                "",
                "  " + terminal_accent("Workflow specification"),
                "    https://github.com/from-developers-for-developers/agentic-workflows/blob/main/documentation/specification.md",
                "",
                "  " + terminal_accent("Examples"),
                "    https://github.com/from-developers-for-developers/agentic-workflows/blob/main/documentation/examples.md",
                "",
                "  " + terminal_accent("All features"),
                "    https://github.com/from-developers-for-developers/agentic-workflows/blob/main/documentation/features.md",
                "",
                terminal_accent("Next steps"),
                "",
                f"  {INITIALIZATION_NEXT_STEP}",
                f"  In {result.example_agent}, for example, type "
                f"{result.setup_command}.",
            ]
        )
        return _document(lines)


def _git_extension_active(root: str) -> bool:
    try:
        config = json.loads((Path(root) / SETTINGS_FILE).read_text())
        extensions = config.get("extensions", {})
        return isinstance(extensions, dict) and isinstance(
            extensions.get("ww/git"), dict
        )
    except (OSError, json.JSONDecodeError, AttributeError):
        return False


def _permission_notice(
    executable: str = DEFAULT_EXECUTABLE,
    commands: tuple[str, ...] = (),
    permissions: tuple[tuple[str, str, str], ...] = (),
    other_agents: tuple[str, ...] = (),
) -> Lines:
    """The one setup step that fails loudly later if it is skipped.

    Left as a trailing "tip" it was routinely missed, and the symptoms arrive
    much later looking unrelated: a confirmation prompt on every ww command,
    and an interactive step whose operator page cannot open a local port at
    all. It gets a boxed heading of its own, above the next steps, for that
    reason, and wraps to the terminal so the box never breaks.

    For each agent whose permission format ww knows it names the file and the
    exact entries; every other agent gets the command prefixes to allow.
    """
    width = max(44, min(72, shutil.get_terminal_size((80, 24))[0]))
    commands = commands or tuple(dict.fromkeys((executable, "./ww", "ww")))
    heading = "Allow ww to run without confirmation"
    rule = "─" * (width - 2)

    def wrapped(paragraph: str) -> Lines:
        return textwrap.wrap(
            paragraph,
            width - 2,
            initial_indent="  ",
            subsequent_indent="  ",
            break_on_hyphens=False,
        )

    lines: Lines = [
        terminal_accent(f"┌{rule}┐"),
        *(
            # Padded before it is coloured, so the escape codes never count
            # toward the width and the right edge always lines up.
            terminal_accent(f"│ {row.ljust(width - 4)} │")
            for row in textwrap.wrap(heading, width - 4)
        ),
        terminal_accent(f"└{rule}┘"),
        "",
        *wrapped(
            "ww runs the commands your ww.yaml configures — "
            "your tests, linters, and commits — so an agent treats it as a "
            "command needing confirmation and asks every single time. Allow "
            "it once:"
        ),
        "",
    ]
    for agent, file, entries in permissions:
        lines.extend(wrapped(f"{agent}: merge these entries into {file}"))
        lines.extend(["", *(f"     {row}" for row in entries.splitlines()), ""])
    if other_agents or not permissions:
        who = (
            f"{', '.join(other_agents)}: allow"
            if other_agents
            else "In your agent, allow"
        )
        lines.extend(wrapped(f"{who} every command starting with:"))
        lines.append("")
        shortcut = "   (when the shortcut exists)"
        lines.extend(
            f"     {command}{shortcut if command == 'ww' else ''}"
            for command in commands
        )
        lines.append("")
    for paragraph in (
        "Without this you get a prompt per step, and an interactive step's "
        "operator page cannot open its local port from inside an agent "
        "sandbox — it fails with a permission error rather than a busy port.",
        "What you are trusting is your own ww.yaml, with its local and user "
        "levels (ww.local.yaml here, ww.yaml in your user configuration "
        "directory): review changes to them like a CI config, since whoever "
        "edits them can run commands here.",
    ):
        lines.extend(wrapped(paragraph))
        lines.append("")
    return lines


def _initialization_shortcut(name: str) -> Lines:
    lines = ["  " + terminal_accent("Optional global shortcut")]
    executable = shutil.which(name)
    if executable:
        source = Path(executable).absolute()
        target = source.with_name("ww")
        if os.path.lexists(target):
            lines.extend(
                [f"     A ww shortcut or executable already exists: {target}", ""]
            )
            return lines
        lines.extend(
            [
                "     Link the installed executable as ww in the same PATH directory:",
                "",
                f"     ln -s {shlex.quote(str(source))} {shlex.quote(str(target))}",
            ]
        )
    else:
        lines.extend(
            [
                f"     After installing {name}, create a ww shortcut:",
                "",
                f"     ww_bin=$(command -v {shlex.quote(name)})",
                '     ln -s "$ww_bin" "$(dirname "$ww_bin")/ww"',
            ]
        )
    lines.extend(["", "     Then run: ww workflows", ""])
    return lines


def _handoff(block: HandoffBlock) -> Lines:
    """ww's report of the ended assignment, which the worker returns verbatim."""
    lines: Lines = []
    _append_section(lines, HANDOFF_TITLE)
    lines.extend(
        [
            "Return the block below verbatim as your final message, nothing "
            "else, and run no further `ww` command.",
            "",
            "```text",
            handoff_markdown(block),
            "```",
            "",
            "Lost it? "
            f"`{handoff_command(block.task_id, block.token)}` prints it again.",
        ]
    )
    return lines


def _document(lines: Lines) -> str:
    return "\n".join(lines) + "\n"


def _task_summary(instruction: Instruction) -> Lines:
    lines = [
        f"# {instruction.task_id}",
        "",
        "> Generated by `ww`; authoritative for this task.",
        "",
    ]
    if instruction.manager_intro:
        lines.extend(_manager_intro())
    lines.extend(["## Manager: choose a workflow run", ""])
    for run in instruction.task_runs:
        summary = f" — {run.summary}" if run.summary else ""
        lines.append(f"- `{run.run_id}` · `{run.workflow}` · {run.status}{summary}")
    lines.extend(
        [
            "",
            "Use `"
            + instruction_command(instruction.task_id, "<run-id>", role="manager")
            + "` for one run's detailed status.",
        ]
    )
    return lines


def _continues(instruction: Instruction) -> bool:
    """Whether the page continues the session that just read the page before.

    The reply to a session's own ``complete`` or ``next --outcome`` goes to
    the agent that read the full page a moment ago (in ``single`` the one
    session; in ``auto`` the manager, or a worker whose assignment goes on):
    it leaves out what that page already said and keeps what is new. A stop
    for the operator, a failure, an interruption and a worker's handback are
    shown in full.
    """
    return (
        instruction.session_continues
        and instruction.operator_reason is None
        and instruction.handoff_block is None
        and instruction.status not in {"failed", "interrupted"}
    )


def _header(instruction: Instruction) -> Lines:
    codename = f" ({instruction.task_codename})" if instruction.task_codename else ""
    lines = [f"# {instruction.task_id}{codename} · {instruction.workflow}", ""]
    if not _continues(instruction):
        lines.append("> Generated by `ww`; authoritative for the current task state.")
    if instruction.completion_held and instruction.fix_required is None:
        lines.extend(
            [
                "> Completion accepted by `ww` and held: it is recorded once "
                "its rules are verified.",
                "",
            ]
        )
    elif (
        instruction.completion_registered
        and instruction.error is None
        and instruction.fix_required is None
        and instruction.status not in {"failed", "interrupted"}
    ):
        lines.extend(["> Completion recorded successfully by `ww`.", ""])
    elif not _continues(instruction):
        lines.append("")
    if instruction.manager_intro and not _continues(instruction):
        lines.extend(_manager_intro())
    if instruction.rules_notice and not _continues(instruction):
        lines.extend([instruction.rules_notice, ""])
    for notice in instruction.notices:
        lines.extend([f"> {notice}", ""])
    return lines


def _completed(lines: Lines, instruction: Instruction) -> None:
    lines.extend(
        [
            "## Manager: workflow complete",
            "",
            "All agent work and automated handlers completed successfully.",
        ]
    )
    if instruction.feedback_deduction_command:
        lines.extend(
            [
                "",
                "Eligible `learnable: true` artifacts are available. Suggest that the "
                "agent run the `ww-deduce-feedback` skill to deduce negative feedback "
                "points after this workflow. This is optional follow-up work; the "
                "workflow is already complete. "
                "It does not install rules or prune points.",
                "",
                "```console",
                instruction.feedback_deduction_command,
                "```",
            ]
        )
    _debug_report_check(lines, instruction)
    _review_suggestions(lines, instruction)
    if instruction.handoff:
        lines.extend(["", f"Handoff: `{instruction.handoff}`"])
    if instruction.parent_task_id is not None:
        lines.extend(
            [
                "",
                f"This is a child task; its parent `{instruction.parent_task_id}` "
                "continues with:",
                "",
                "```console",
                next_command(instruction.parent_task_id),
                "```",
            ]
        )
    elif instruction.control == "handoff_manager":
        lines.extend(["", "Control is with the manager for final reporting."])
    _recommendation(lines, instruction)


def _debug_report_check(lines: Lines, instruction: Instruction) -> None:
    """Have the manager start the sensitivity check of the run's debug report."""
    if instruction.debug_report_check is None:
        return
    report, command = instruction.debug_report_check
    lines.extend(
        [
            "",
            f"This run wrote the debug report `{report}`, on the operator's yes. "
            "Before your final report, check it for anything that may not be "
            "shared: start ww's `ww-check-debug-report` workflow with the "
            "command below and follow its pages. Its `review` step goes to a "
            "separate worker on the cheapest model with low reasoning, which "
            "flags the report with a warning if it finds project-identifying "
            "or sensitive content. Tell the operator the verdict; `"
            + f"{ww_command()} debug show {report}` prints the report.",
            "",
            "```console",
            command,
            "```",
        ]
    )


def _review_suggestions(lines: Lines, instruction: Instruction) -> None:
    """Suggest reviewing gathered feedback that piled up; the operator decides."""
    if not instruction.review_suggestions:
        return
    lines.extend(
        [
            "",
            "Gathered feedback has piled up since its last review. Optionally, "
            "suggest these reviews to the operator in your final report; run "
            "none of them on your own:",
            "",
        ]
    )
    lines.extend(
        f"- {suggestion.unreviewed} unreviewed {suggestion.entries}: the "
        f"`{suggestion.skill}` skill reviews them."
        for suggestion in instruction.review_suggestions
    )
    lines.extend(
        [
            "",
            "If the operator declines one, record it with that kind's command "
            f"below, which snoozes its suggestion for the next {SNOOZE_RUNS} "
            "completed runs:",
            "",
            "```console",
            *(
                suggestion.decline_command
                for suggestion in instruction.review_suggestions
            ),
            "```",
        ]
    )


def _recommendation(lines: Lines, instruction: Instruction) -> None:
    """Offer the recommended next workflow; only the operator may accept it."""
    workflow = instruction.recommended_workflow
    if workflow is None:
        return
    start = f"Start {workflow}"
    lines.extend(
        [
            "",
            "### Recommended next workflow",
            "",
            f"This workflow recommends `{workflow}` next, on the same task. Do "
            "not start it on your own: after your final report, ask the operator.",
            "",
            (instruction.host.choices if instruction.host else PLAIN_TEXT).instruction,
            "",
            f"1. **{start}** — Start the `{workflow}` workflow on "
            f"`{instruction.task_id}`.",
            "2. **Stop here** — End with this workflow and start nothing else.",
            "",
            f"If the operator picks **{start}**, run the command below and follow "
            "each ww response from there; otherwise stop.",
            "",
            "```console",
            start_command(instruction.task_id, workflow, instruction.agent),
            "```",
        ]
    )


def _heading(lines: Lines, instruction: Instruction) -> None:
    heading = f"{_role(instruction)}: {_action_heading(instruction)}"
    if instruction.item_status == "awaiting_input" and (
        audience(instruction) is not Audience.MANAGER_DELEGATING
    ):
        # A delegating manager keeps the "delegate the assignment" heading:
        # the worker it selects is the one who provides the input.
        heading = f"{_role(instruction)}: provide required input"
    if instruction.operator_reason is not None:
        reason = _OPERATOR_REASONS[instruction.operator_reason]
        if instruction.operator_reason == "fix_limit" and instruction.handler_repair:
            reason = "the handler repair reached its fix limit"
        heading = f"Operator decision: {reason}"
    if instruction.operation_id and instruction.item_status == "in_progress":
        heading = "Manager: resolve the active automatic handler"
    lines.extend([f"## {heading}", ""])
    lines.extend(_awaiting_operator(instruction))
    lines.extend(_role_instruction(instruction))


_OPERATOR_REASONS: dict[OperatorReason, str] = {
    "handler_failed": "the automatic handler failed",
    "work_failed": "the step's work failed",
    "child_failed": "a child task failed",
    "handler_interrupted": "an automatic handler was interrupted",
    "fix_limit": "the step's checks reached their fix limit",
    "check_disputed": "the step's worker disputed a check",
    "value_unavailable": "a value the step reads is not available yet",
    "goto_limit": "a goto reached its limit",
    "assessment_limit": "a repeating assessment reached its round limit",
}


def _awaiting_operator(instruction: Instruction) -> Lines:
    """Say that ww now waits for the operator, to whoever may reach them."""
    if instruction.operator_reason is None or (
        instruction.workflow_runtime != "single" and instruction.caller_role == "worker"
    ):
        return []
    return [
        "`ww` is waiting for the operator, the user "
        f"(`operator_reason: {instruction.operator_reason}`). Stop and ask "
        "them: the recovery commands below are theirs to choose, and nothing "
        "runs until they do. If they already gave a standing authorization "
        "for routine repairs of this kind (dependency installation, "
        "formatting, retries), apply it without asking again; ask only for a "
        "material decision or an action it does not cover.",
        "",
    ]


def _worker_selection(lines: Lines, instruction: Instruction) -> None:
    """The worker the step requests, for the manager who selects it."""
    if audience(instruction) is Audience.WORKER or not (
        instruction.workflow_runtime == "auto"
        and instruction.next_role == "worker"
        and (
            instruction.requested_agent
            or requested_setting(instruction.requested_model)
            or requested_setting(instruction.requested_reasoning)
            or instruction.requested_profile
        )
    ):
        return
    lines.extend(
        [
            "Requested worker:",
            "",
            *(
                [f"- Agent: `{instruction.requested_agent}` (advisory)"]
                if instruction.requested_agent
                else []
            ),
            *requested_setting_lines(
                instruction.requested_model, instruction.requested_reasoning
            ),
            f"- Profile: `{instruction.requested_profile or 'none'}`",
            "",
            "These settings are this assignment's own: a previous step's model, "
            "reasoning and worker do not carry over. A setting not listed here "
            "keeps the worker's default; launch a new worker rather than reuse "
            "one launched with other settings.",
            "",
        ]
    )
    if (
        instruction.selected_agent
        or instruction.selected_model
        or instruction.selected_reasoning
    ):
        lines.extend(
            [
                "Selected worker:",
                "",
                *(
                    f"- {label}: `{value}`"
                    for label, value in (
                        ("Agent", instruction.selected_agent),
                        ("Model", instruction.selected_model),
                        ("Reasoning", instruction.selected_reasoning),
                    )
                    if value
                ),
                "",
            ]
        )


def _assignment_preview(lines: Lines, instruction: Instruction) -> None:
    preview = instruction.assignment_preview
    if not preview or audience(instruction) is Audience.WORKER_RETURNING:
        return
    if "selection_item_name" in preview:
        _append_section(lines, "Upcoming assignment")
        lines.extend(
            [
                f"Selection item: `{preview['selection_item_name']}`  ",
                f"Requested agent: `{preview['requested_agent']}`  ",
                *(
                    f"Requested {label}: `{value}`  "
                    for label, value in (
                        ("model", requested_setting(preview["requested_model"])),
                        (
                            "reasoning",
                            requested_setting(preview["requested_reasoning"]),
                        ),
                    )
                    if value is not None
                ),
                f"Requested profile: `{preview['requested_profile'] or 'none'}`",
                *(
                    [
                        "Explicit work guidance applies to: "
                        + ", ".join(
                            f"`{step}`" for step in _strings(preview["explicit_steps"])
                        )
                        + "."
                    ]
                    if preview.get("explicit_steps")
                    else []
                ),
            ]
        )
        items = _strings(preview.get("items"))
        if len(items) > 1:
            covered = _item_list(items, _strings(preview.get("automatic_items")))
            lines.extend(["", f"The assignment covers, in order: {covered}."])
    else:
        coordinator = "coordinator_item_id" in preview
        title = "Coordinator work" if coordinator else "Upcoming assignment"
        _append_section(lines, title)
        lines.append(str(preview["message"]))


def _strings(value: object) -> list[str]:
    return [str(entry) for entry in value] if isinstance(value, list) else []


def _assignment_explicit_guidance(lines: Lines, instruction: Instruction) -> None:
    if not instruction.assignment_explicit_steps:
        return
    lines.extend(
        [
            "",
            "Explicit work guidance applies to: "
            + ", ".join(f"`{step}`" for step in instruction.assignment_explicit_steps)
            + ". Their own pages carry the operation and per-file diff details.",
        ]
    )


def _worker_bootstrap(lines: Lines, instruction: Instruction) -> None:
    _append_section(lines, "Worker bootstrap")
    lines.extend(
        [
            "Pass only this command to the selected worker, with no task "
            "details or commentary; it gives the worker its whole assignment. "
            "Host or environment context a worker needs belongs in an automatic "
            "mode, which every agent step page shows (for example in the "
            'untracked `ww.local.yaml` with `workflows: "*"`), not in notes '
            "passed with the command:",
            "",
            "```console",
            instruction_command(
                instruction.task_id,
                instruction.run_id,
                role="worker",
                assignment=instruction.assignment_token,
            ),
            "```",
            "",
            *(
                [
                    "The work this assignment repairs, "
                    f"`{instruction.repaired_step}`, was performed by the "
                    f"worker of assignment `{instruction.repaired_assignment}`: "
                    "if that worker is still available, give this command to "
                    "it rather than to a new one.",
                    "",
                ]
                if instruction.repaired_assignment
                else []
            ),
            f"The worker's final message is `ww`'s \"{HANDOFF_TITLE}\" block "
            f"for assignment `{instruction.assignment_token or '<token>'}`: read "
            "the outcome there; nothing else the worker says is a `ww` result. "
            "If it ends without that block, its step is not recorded: send the "
            "same worker back to run the completion command its page shows, "
            "rather than reassigning the step.",
        ]
    )


def _working_directory(lines: Lines, instruction: Instruction) -> None:
    if instruction.working_directory:
        _append_section(lines, "Working directory")
        lines.extend(
            [
                "Before doing any task work, switch to this task workspace "
                "and keep it as your current directory:",
                "",
                "```console",
                f"cd {shlex.quote(instruction.working_directory)}",
                "```",
            ]
        )
    if not instruction.config_root:
        return
    if not instruction.working_directory:
        _append_section(lines, "Configuration")
    else:
        lines.append("")
    if instruction.config_commit is None:
        lines.append(
            "ww's configuration (`ww.yaml`, `ww.json`, `.ww/`, rule files "
            "and checks) is read from the project root, "
            f"`{instruction.config_root}`, not from this workspace, whose "
            "branch may hold an older copy or none: read it there, never "
            "the copy here."
        )
        return
    source = f"commit `{instruction.config_commit[:SHORT_SHA]}`" + (
        f" of `{instruction.config_ref}`" if instruction.config_ref else ""
    )
    lines.append(
        "ww's configuration (`ww.yaml`, `ww.json`, rule files and checks) is "
        f"read from `{instruction.config_root}`, a read-only copy of {source}, "
        "not from this workspace or the checkout, whose branches may hold "
        "another copy: read it through the paths this page gives or "
        "`$WW_ROOT`, and never browse the other copies beside it."
    )


def _profile(lines: Lines, instruction: Instruction) -> None:
    if instruction.item_status == "in_progress" and instruction.profile_instruction:
        lines.extend(["", "### Profile", "", instruction.profile_instruction])


# A paragraph shorter than this is not worth replacing by a pointer.
_DUPLICATE_PARAGRAPH = 80


def _task_requirements(lines: Lines, instruction: Instruction) -> None:
    """Show the requirements once per session, then point; amendments always show.

    The first work page of a session carries the user's wording in full; its
    later pages name the command that prints it again.  What the work
    instruction already quotes verbatim is not printed twice.
    """
    if instruction.item_status != "in_progress":
        return
    text = instruction.task_requirements
    amendments = instruction.task_amendments
    if not text and not amendments:
        return
    if (
        _continues(instruction)
        and not amendments
        and not instruction.requirements_in_full
    ):
        # The session has them; a pointer to print them again would repeat.
        return
    _append_section(lines, "Task requirements")
    if text and instruction.requirements_in_full:
        lines.append(_without_duplicates(text, instruction.action_text))
    elif text and instruction.requirements_command and not _continues(instruction):
        lines.append(
            "The full task requirements are not repeated on this page; "
            f"print them with `{instruction.requirements_command}`."
        )
    if amendments:
        lines.extend(["", "Amendments to the requirements, oldest first:", ""])
        lines.extend(
            f"- {entry.at} · {entry.role}: {entry.text}"
            + (
                " (arrived after ww accepted the completion of "
                + ", ".join(f"`{step}`" for step in entry.not_reflected_in)
                + "; not reflected in "
                + ("its artifact" if len(entry.not_reflected_in) == 1 else "theirs")
                + ")"
                if entry.not_reflected_in
                else ""
            )
            for entry in amendments
        )


def _without_duplicates(requirements: str, work: str | None) -> str:
    """The requirements with every paragraph the work text already quotes cut.

    Only whole paragraphs found verbatim in the work instruction are replaced,
    so nothing the work instruction does not repeat is ever dropped.
    """
    if not work:
        return requirements
    paragraphs = requirements.split("\n\n")
    marker = "(quoted in the work instruction below)"
    kept: list[str] = []
    for paragraph in paragraphs:
        quoted = len(paragraph.strip()) >= _DUPLICATE_PARAGRAPH and (
            paragraph.strip() in work
        )
        if quoted and kept[-1:] == [marker]:
            continue
        kept.append(marker if quoted else paragraph)
    return "\n\n".join(kept)


def _previous_step_result(lines: Lines, instruction: Instruction) -> None:
    """Hand the previous step's summary and artifact reference to this step."""
    if instruction.item_status != "in_progress" or not instruction.previous_step:
        return
    _append_section(lines, "Previous step result")
    if instruction.previous_step_summary:
        lines.extend(
            [
                f"The `{instruction.previous_step}` step left this summary for you:",
                "",
                *_blockquote(instruction.previous_step_summary),
                "",
            ]
        )
    if instruction.previous_step_adjustments:
        lines.extend(
            [
                "The operator asked for these changes during "
                f"`{instruction.previous_step}`:",
                "",
                *_blockquote(instruction.previous_step_adjustments),
                "",
            ]
        )
    lines.append(
        f"Its full result, when you need more: `{instruction.previous_step_artifact}`"
    )


def _work(lines: Lines, instruction: Instruction) -> None:
    if not instruction.action_text:
        return
    _append_section(
        lines,
        "Work instruction",
    )
    if instruction.ui and instruction.item_status == "in_progress":
        lines.extend(
            [
                "> **Operator page.** This stage is answered by the operator on "
                "the operator page and completed by ww from the answer. Do not "
                "present the item or ask the operator yourself; read the "
                "Operator page section below and run its command.",
                "",
            ]
        )
    lines.append(instruction.action_text)
    if not instruction.subagents and instruction.item_status == "in_progress":
        lines.extend(["", f"> **No subagents.** {NO_SUBAGENTS}"])
    _assessment_answers(lines, instruction)


def _explicit_guidance(lines: Lines, instruction: Instruction) -> None:
    if not instruction.explicit or instruction.item_status != "in_progress":
        return
    _append_section(lines, "Visible work")
    lines.extend(
        [
            "Before each meaningful operation, describe what you are about to do. "
            "After changing each file, show its concrete edits or a focused diff. "
            "For large changes, provide a concrete diff artifact. Name every "
            "changed file, and redact secrets. You may group related files into "
            "batches, but do not hide edits behind a vague summary.",
        ]
    )


def _feature_maps(lines: Lines, instruction: Instruction) -> None:
    """How a step that reads feature maps finds code, and what it reports."""
    if not instruction.read_feature_maps or instruction.item_status != "in_progress":
        return
    _append_section(lines, "Feature maps")
    lines.extend(
        [
            "This project keeps feature maps: each says where one feature's code, "
            "tests and documents live. Before searching the code, run "
            f"`{ww_command()} features lookup <words or paths>` and read the maps "
            f"it finds with `{ww_command()} features show <name>`. A map lists "
            "where code lives and does not explain it: confirm what you need in "
            "the code, and treat a pointer the lookup reports as no longer "
            "resolving, or a map behind its files, as a hint only.",
            "",
            "End your artifact with this section:",
            "",
            "```markdown",
            FEATURE_MAPS_HEADING,
            "Used: <the maps you relied on, comma-separated, or none>",
            "Gaps: <what a map got wrong or left out, one per line, or none>",
            "```",
        ]
    )


def _feature_maps_due(lines: Lines, instruction: Instruction) -> None:
    """What a writing step brings up to date, and how it answers for it."""
    due = instruction.feature_maps_due
    if due is None or instruction.item_status != "in_progress":
        return
    _append_section(lines, "Feature maps to update")
    if not due.measured:
        lines.append(
            "This workspace is not a Git checkout, so ww cannot tell which feature "
            "maps the run's changes touch; nothing is checked at completion."
        )
        return
    if not (due.maps or due.unmapped or due.broken):
        lines.append(
            "The run's changes touch no feature map and leave no file unmapped: "
            "there is nothing to update."
        )
        return
    lines.append(
        "The changes cover code the feature maps below point to. Bring each one "
        "up to date with them: add, move or remove the pointers they changed, "
        "and keep each entry one line about where code lives, not how it works."
    )
    if due.maps:
        lines.extend(["", "Maps the changes touch:", ""])
        for name, docs in due.maps:
            reminder = (
                "; its documents may need the change too: "
                + ", ".join(f"`{doc}`" for doc in docs)
                if docs
                else ""
            )
            lines.append(
                f"- `{name}` (`{ww_command()} features show {name}`){reminder}"
            )
    if due.unmapped:
        lines.extend(["", "Changed files no map covers:", ""])
        lines.extend(f"- `{path}`" for path in due.unmapped)
        lines.extend(
            [
                "",
                "Add each to the map of its feature, start a map for a new feature "
                f"from `{ww_command()} features template`, or answer that it is "
                "not feature code.",
            ]
        )
    if due.broken:
        lines.extend(
            ["", "Pointers that no longer resolve; completion waits for them:", ""]
        )
        lines.extend(f"- {problem}" for problem in due.broken)
    if due.gaps:
        lines.extend(["", "Gaps this run's research found in the maps:", ""])
        lines.extend(f"- {gap}" for gap in due.gaps)
    subjects = [*(name for name, _ in due.maps), *due.unmapped]
    if subjects:
        lines.extend(
            [
                "",
                "End your artifact with one answer for each:",
                "",
                "```markdown",
                FEATURE_MAPS_HEADING,
                *(
                    f"{subject}: <updated | no change needed | added to <map> | "
                    "not feature code>"
                    for subject in subjects
                ),
                "```",
                "",
                "ww refuses the completion while a pointer does not resolve or an "
                "answer is missing; it checks that each is answered, not how.",
            ]
        )


def _parallel_branches(lines: Lines, instruction: Instruction) -> None:
    """A parallel step's branches: launch them all at once, then complete."""
    branches = instruction.parallel_branches
    if not branches or instruction.item_status != "in_progress":
        return
    _append_section(lines, "Parallel branches")
    headless = [branch.headless for branch in branches if branch.headless is not None]
    others = "for each other branch" if headless else "per branch"
    lines.extend(
        [
            f"This step runs {len(branches)} branches at the same time."
            + (
                " ww runs the branches marked headless itself; do not launch "
                "subagents for them."
                if headless
                else ""
            )
            + f" Launch one subagent {others} now, all of them together, "
            "not one after another, and do not do a branch's work yourself. Give "
            "each the model and reasoning listed for it; where none is listed, "
            "choose them as you would for any subagent. Tell each subagent to "
            "run its page command first and follow the page it prints: it does "
            "its branch's work, records its artifact with `complete --branch`, "
            "and reports back.",
            "",
        ]
    )
    for branch in branches:
        lines.append(f"- `{branch.name}`: {branch.description}")
        details = requested_setting_lines(
            branch.requested_model, branch.requested_reasoning
        )
        if branch.requested_agent and branch.requested_agent != instruction.agent:
            details.insert(0, f"- Agent: `{branch.requested_agent}`")
        if branch.profile_instruction:
            details.append(f"- Profile: {branch.profile_instruction}")
        if branch.headless is not None:
            details.extend(branch_lines(branch.headless))
        details.append(f"- Page: `{branch.instruction_command}`")
        details.append(
            f"- Artifact: `{branch.artifact}`"
            if branch.artifact
            else "- Artifact: not recorded yet"
        )
        lines.extend(f"  {detail}" for detail in details)
    pending = [
        view for view in headless if view.state in {"running", "queued", "not_started"}
    ]
    if pending:
        lines.extend(
            [
                "",
                "Wait for the headless branches; waiting also starts those "
                "waiting for room:",
                "",
                *wait_lines(instruction, pending[0].wait_command),
            ]
        )
    lines.extend(
        [
            "",
            "Once every branch has reported, read the branches' artifacts, do "
            "this step's own work with them, and complete the step. Its "
            "completion is refused while a branch has not recorded its "
            "artifact; relaunch that branch's subagent instead of doing its "
            "work yourself.",
        ]
    )


def _modes(lines: Lines, instruction: Instruction) -> None:
    """The modes the step works in, each with its guidance."""
    if not instruction.modes or instruction.item_status != "in_progress":
        return
    _append_section(lines, "Modes")
    lines.append("Work in these modes throughout this step:")
    lines.append("")
    for mode in instruction.modes:
        guidance = " ".join(mode.description)
        lines.append(f"- `{mode.name}`" + (f" — {guidance}" if guidance else ""))


# A step page lists its rules itself up to this many; beyond it, the page
# counts them and names the command that lists them, so a project with many
# rules does not repeat them all on every page.
RULES_LISTED_INLINE = 5


def _rules(lines: Lines, instruction: Instruction) -> None:
    """The rules the step's worker follows, and those ww checks at completion."""
    if (
        not (instruction.rules or instruction.rules_left_out)
        or instruction.item_status != "in_progress"
    ):
        return
    task = instruction.task_id
    _append_section(lines, "Rules")
    if len(instruction.rules) > RULES_LISTED_INLINE:
        judged = sum(not rule.has_command for rule in instruction.rules)
        checked = len(instruction.rules) - judged
        kinds = [
            f"{number} that {who}"
            for number, who in (
                (
                    judged,
                    "a verifier judges against the files you changed after "
                    "you complete",
                ),
                (checked, "ww checks when you complete"),
            )
            if number
        ]
        lines.append(
            f"This step has {len(instruction.rules)} rules: "
            + ", and ".join(kinds)
            + ". Before you start, list them with their scope and summary "
            f"with `{rules_list_command(task)}`, and follow them while "
            f"working; read a full rule with `{rule_command(task)}`, and "
            f"preview the checks with `{check_command(task)}`."
        )
    else:
        lines.append(
            "Follow these while working; ww checks them when you complete. "
            f"Preview with `{check_command(task)}`; read a full "
            f"rule with `{rule_command(task)}`."
        )
        lines.extend(_rule_list(instruction))
    _rules_left_out(lines, instruction)
    for reason, waived in _waivers(instruction.checks_waived):
        names = ", ".join(f"`{check_id}`" for check_id in waived)
        lines.extend(
            [
                "",
                f"The operator waived these checks for this step ({names}): "
                f"{reason}. ww does not run or verify them when you complete, "
                "and the artifact records the waiver.",
            ]
        )
    lines.extend(
        [
            "",
            "State in your artifact, under a **Rules** heading, which rules you "
            "applied and any deviation with its reason.",
        ]
    )


def _rule_list(instruction: Instruction) -> Lines:
    """The step's rules one by one: the judged ones with their scope and
    summary, then the IDs of those ww checks."""
    lines: Lines = []
    judged = [rule for rule in instruction.rules if not rule.has_command]
    checked = [rule for rule in instruction.rules if rule.has_command]
    if judged:
        lines.append("")
        for rule in judged:
            scope = rule_scope(rule)
            lines.append(f"- `{rule.id}`{scope} — {rule.summary}")
            if rule.interpretation:
                lines.append(f"  {rule.interpretation}")
            if rule.missing is not None:
                lines.append(
                    f"  Its check `{rule.check}` does not run: `{rule.missing}` "
                    "is missing where ww reads its configuration."
                )
        lines.extend(
            [
                "",
                "A verifier, not you, judges these rules against the files you "
                "changed after you complete.",
            ]
        )
    if checked:
        lines.extend(
            [
                "",
                "Checked automatically when you complete: "
                + ", ".join(f"`{rule.id}`" for rule in checked)
                + ".",
            ]
        )
    return lines


def _rules_left_out(lines: Lines, instruction: Instruction) -> None:
    if not instruction.rules_left_out:
        return
    lines.extend(
        [
            "",
            f"`{instruction.rules_left_out_by}` left out "
            f"{instruction.rules_left_out} more judged rule"
            f"{'s' * (instruction.rules_left_out != 1)}; a scoped one is "
            "still judged if your change reaches its files, and "
            f"`{check_command(instruction.task_id)}` names it then.",
        ]
    )


def render_step_rules(instruction: Instruction) -> str:
    """``ww rule <task>``: the rules of the step in progress, one by one."""
    task = instruction.task_id
    if instruction.item_status != "in_progress" or instruction.step is None:
        return _document([f"# Rules · {task}", "", "No step is in progress."])
    lines: Lines = [f"# Rules of `{instruction.step}` · {task}", ""]
    if not (instruction.rules or instruction.rules_left_out):
        lines.append("The step in progress has no rules.")
        return _document(lines)
    lines.append(
        "Follow these while working; ww checks them when you complete. "
        f"Preview with `{check_command(task)}`; read a full rule with "
        f"`{rule_command(task)}`."
    )
    lines.extend(_rule_list(instruction))
    _rules_left_out(lines, instruction)
    return _document(lines)


def rule_scope(scope: Scope) -> str:
    """What a rule line says its files are, as a dash-led clause, or nothing."""
    text = scope_text(scope)
    return f" — {text}" if text else ""


def scope_text(scope: Scope) -> str:
    """A rule's scope: its globs, then the strings its files hold, in the
    file's text (``in file``) or in the lines the step changed (``in diff``).
    """
    strings = (
        ("in file", scope.contains_in_file),
        ("in diff", scope.contains_in_diff),
    )
    parts = [
        *([", ".join(scope.paths)] if scope.paths else []),
        *(
            f"{where} " + ", ".join(f'"{text}"' for text in texts)
            for where, texts in strings
            if texts
        ),
    ]
    return "; ".join(parts)


def _fix_required(lines: Lines, instruction: Instruction) -> None:
    """The page after ww rejected a completion: what failed, and how to go on."""
    fix = instruction.fix_required
    assert fix is not None
    failed = len(fix.failures)
    lines.extend(
        [
            f"## Fix required: {failed} of {fix.checks} checks failed "
            f"(attempt {fix.attempt} of {fix.max_fixes} for `{fix.limiting}`)",
            "",
            "ww did not record your completion: the checks below failed on the "
            "files this step changed. The step is still yours. Each check "
            "counts its own failures; the step stops for the operator when any "
            "one reaches its limit.",
        ]
    )
    _fix_failures(lines, fix.failures)
    _checks_unavailable(lines, fix.unavailable)
    lines.extend(
        [
            "",
            "Fix the causes, then complete again with the whole result as the "
            "artifact: it replaces "
            + (
                "the draft you submitted"
                if _continues(instruction)
                else "the draft below"
            )
            + f" entirely; `{check_command(instruction.task_id)}` previews the checks.",
            "",
            "If a check is wrong for this change, do not work around it: "
            "dispute it with the evidence, and the operator decides; repeat "
            "`--rule` for several checks:",
            "",
            "```console",
            dispute_command(
                instruction.task_id, assignment=instruction.assignment_token
            ),
            "```",
        ]
    )
    if fix.draft_artifact is not None and not _continues(instruction):
        lines.extend(["", "### Draft artifact", "", *_fenced(fix.draft_artifact)])


def _fenced(text: str) -> list[str]:
    """``text`` in a code fence longer than any backtick run it contains."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return [fence + "markdown", text.rstrip(), fence]


def _waivers(
    waived: tuple[tuple[str, str], ...],
) -> list[tuple[str, list[str]]]:
    """Waived check IDs grouped by the operator's reason, in waiver order."""
    reasons: dict[str, list[str]] = {}
    for check_id, reason in waived:
        reasons.setdefault(reason, []).append(check_id)
    return list(reasons.items())


def _manager_only(lines: Lines, instruction: Instruction) -> None:
    """A worker asked for an item the manager performs: no command for it."""
    why = (
        "is interactive: only the manager's session can talk to the operator"
        if instruction.interactive
        else "is the manager's (`role: manager`)"
    )
    lines.extend(
        [
            f"## `{instruction.item_name}` is the manager's",
            "",
            f"`{instruction.item_name}` {why}, so the manager performs it in "
            "its own session; a worker never does. Your assignment has ended: "
            "do not perform this item and run no further `ww` command. Return "
            "to the manager with your last `ww` response.",
        ]
    )


def _fix_failures(lines: Lines, failures: tuple[FixFailure, ...]) -> None:
    for failure in failures:
        if failure.hook:
            suffix = " (hook)"
        elif failure.judged:
            suffix = " (verifier's verdict)"
        elif failure.covers:
            suffix = (
                " (check covering "
                + ", ".join(f"`{rule_id}`" for rule_id in failure.covers)
                + ")"
            )
        else:
            suffix = ""
        _append_section(lines, f"`{failure.id}`{suffix}")
        if failure.text:
            lines.extend([failure.text, ""])
        if failure.failures:
            lines.append(
                f"Failures: {failure.failures} of {failure.max_fixes} allowed."
            )
        if failure.command:
            lines.append(f"Command: {failure.command}")
        output = failure.output.strip()
        if failure.judged:
            lines.append("The verifier found:")
        else:
            lines.append("Output:" if output else "Output: nothing")
        lines.extend(f"    {line}" for line in output.splitlines())


def _checks_unavailable(lines: Lines, checks: tuple[CheckUnavailable, ...]) -> None:
    """The checks that could not run: neither passed nor failed, judged instead."""
    if not checks:
        return
    lines.extend(
        [
            "",
            "These checks could not run here; they count neither as passed nor "
            "as failed, and a verifier judges their rules instead:",
            "",
            *(
                f"- `{check.id}`{' (hook)' if check.hook else ''}: check "
                f"unavailable: {check.reason}"
                for check in checks
            ),
        ]
    )


def _verification(lines: Lines, instruction: Instruction) -> None:
    """A verification item's rules, evidence, instructions, and result shape."""
    page = instruction.verification
    if page is None or instruction.item_status != "in_progress":
        return
    _append_section(lines, "Verification")
    if instruction.workflow_runtime == "single":
        lines.extend(
            [
                "This session also did that step's work: read the change as a "
                "reviewer would, not from memory of writing it.",
                "",
            ]
        )
    lines.extend(["#### Rules", ""])
    for rule in page.rules:
        lines.append(f"- `{rule.id}`")
        lines.extend(f"  {line}" for line in rule.text.splitlines())
        if rule.interpretation:
            lines.append(f"  Interpretation: {rule.interpretation}")
        if rule.missing is not None:
            lines.append(
                f"  Its check `{rule.check}` does not run: `{rule.missing}` "
                "is missing where ww reads its configuration, so judge it instead."
            )
        if rule.unavailable is not None:
            lines.append(
                f"  Its check `{rule.check}` could not run here (check "
                f"unavailable: {rule.unavailable}), so judge it instead."
            )
        if is_scoped(rule):
            lines.append(f"  Scope: {scope_text(rule)}")
            if rule.files != page.files:
                lines.append(
                    f"  Changed files in its scope ({len(rule.files)}): "
                    + ", ".join(f"`{path}`" for path in rule.files)
                )
        if rule.previous_failures:
            lines.append("  Failed the previous round, on:")
            lines.extend(f"  - {failure}" for failure in rule.previous_failures)
    _verification_evidence(lines, page)
    _verification_results(lines, page)


def _verification_evidence(lines: Lines, page: VerificationPage) -> None:
    if page.adjustments:
        lines.extend(
            [
                "",
                "#### Operator adjustments",
                "",
                f"The operator asked the `{page.step}` worker for these changes "
                "during the step; they are part of what it was asked to do:",
                "",
                *_blockquote(page.adjustments),
            ]
        )
    lines.extend(["", "#### Change set", ""])
    if page.all_files:
        lines.append(
            "There is no git change set here: every file in the directory is in scope."
        )
    elif page.files:
        lines.append(
            f"Files to judge, each whole ({len(page.files)}):"
            if page.subject == "files"
            else f"Files the branch changed ({len(page.files)}):"
            if page.subject == "branch"
            else f"Files the step changed ({len(page.files)}):"
        )
        lines.append("")
        lines.extend(f"- `{path}`" for path in page.files)
    else:
        lines.append("The step changed no files.")
    if page.diff_command:
        lines.extend(
            ["", "Show the change itself:", "", "```console", page.diff_command, "```"]
        )
    if page.draft_artifact:
        lines.extend(
            [
                "",
                "The step worker's artifact, held until you finish: "
                f"`{page.draft_artifact}`",
            ]
        )


# What a verifier judges: the step's change, or a readonly run's subject.
_VERIFICATION_SUBJECTS: dict[str | None, str] = {
    None: "Judge what this step changed. Start from the diff, and read the "
    "code around it only as far as a rule needs to judge the changed "
    "lines, such as the loop a new query sits in. A violation in code "
    "the step did not change is not this step's: leave it out of your "
    "verdicts, unless the change brings it about, for example a new "
    "call placed inside an existing loop.",
    "branch": "This run is readonly: judge what the branch changed, committed "
    "and uncommitted, not the step's own work, which changed nothing. Start "
    "from the diff, and read the code around it only as far as a rule needs "
    "to judge the changed lines. A violation in code the branch did not "
    "change is left out of your verdicts, unless the change brings it about.",
    "files": "This run is readonly: judge the listed files as they are, each "
    "whole; every line of them is in scope, whoever wrote it. Report every "
    "violation you find in them.",
}


def _verification_results(lines: Lines, page: VerificationPage) -> None:
    lines.extend(["", "#### What to report", ""])
    if any(rule.previous_failures for rule in page.rules):
        lines.extend(
            [
                "The rules the previous round failed come first: check that "
                "each of those failures is fixed, then judge every rule, "
                "those included, against the whole change set as for a first "
                "round.",
                "",
            ]
        )
    lines.extend(
        [
            _VERIFICATION_SUBJECTS.get(page.subject, _VERIFICATION_SUBJECTS[None]),
            "",
            "Judge each rule on its own against the change set: a verdict "
            "`pass` or `fail`, with evidence `file:line — what` for each "
            "failure, and for a pass what you checked. When a rule says how "
            "to establish it, such as running a test with the change "
            "reverted, do that; a pass from reading alone is no pass for such "
            "a rule. "
            + (
                "Complete with your findings as the artifact and your verdicts "
                "in one file, passed with `--rule-results-file` (`-` reads it "
                "from standard input, when you cannot write a file): a JSON "
                "array holding one object per rule, each one of:"
                if len(page.rules) > RULE_RESULTS_INLINE
                else "Complete with your findings as the artifact and one "
                "`--rule-result` JSON object per rule:"
            ),
            "",
            '`{"id": "<rule>", "status": "judged", "verdict": "fail", '
            '"failures": [{"file": "<path>", "line": 12, "what": "<what>"}]}`, '
            'or `{"id": "<rule>", "status": "judged", "verdict": "pass", '
            '"checked": "<what you checked>"}`.',
        ]
    )


def _outcome_effect(outcome: AssessmentOutcome) -> str:
    if outcome.stops:
        return "ends the workflow here, skipping everything after it"
    if outcome.goto is not None:
        return f"sends the flow to `{outcome.goto}` with a goto"
    if not outcome.declared:
        return (
            f"runs nothing extra and continues with `{outcome.first_step}`"
            if outcome.first_step is not None
            else "runs nothing extra and continues the workflow"
        )
    if outcome.first_step is not None:
        return f"continues with `{outcome.first_step}`"
    return "continues the workflow"


def _assessment_answers(lines: Lines, instruction: Instruction) -> None:
    if not instruction.assessment_outcomes or instruction.choosing_outcome_of:
        return
    if instruction.assessment_prompt is not None:
        _append_section(lines, "Assessment")
        lines.extend([instruction.assessment_prompt, ""])
    _append_section(lines, "Possible outcomes")
    lines.append(
        "Your answer decides what runs next. Say plainly in the artifact which "
        "of these outcomes your assessment supports:"
    )
    lines.append("")
    lines.extend(
        f"- `{outcome.label}` — {_outcome_effect(outcome)}."
        for outcome in instruction.assessment_outcomes
    )
    lines.extend(
        [
            "",
            "Once this step is complete, the manager records the outcome with "
            f"`{next_command(instruction.task_id, outcome='<label>')}`.",
        ]
    )


def _interaction(lines: Lines, instruction: Instruction) -> None:
    """The contract of an interactive step: talk first, then record it once."""
    if instruction.item_status != "in_progress" or not instruction.interactive:
        return
    commands = instruction.interact_commands
    if commands is None:  # pragma: no cover - the builder sets them together
        raise ValueError("an interactive step needs its interact commands")
    if instruction.ui:
        _operator_page(lines, instruction, commands)
        return
    _append_section(lines, "Interaction with the operator")
    if instruction.interaction_ended:
        state = "The operator has ended this interaction; complete the step now."
    elif instruction.operator_paused:
        state = (
            "The operator is done for now. Stop here: do not complete the step, "
            "do not wait for them again, and do not delegate. The task keeps "
            "this state; when the operator returns, show this page with "
            f"`{commands.resume}` and go on."
        )
    elif instruction.interaction_entries:
        count = instruction.interaction_entries
        state = f"{count} entries recorded so far; the interaction is still open."
    else:
        state = "Nothing is recorded yet."
    lines.extend(
        [
            "Hold this conversation with the operator in this session, "
            "because a delegated worker cannot talk to them: present the matter, "
            "ask, listen, and clarify. Record nothing while you talk. "
            "Respond to the operator's questions and corrections until the "
            "conversation covers what this step needs. Treat clear contextual "
            "completion, such as `done`, `I'm done`, `looks good, continue`, "
            "or an appropriate final choice, as permission to end; if it is "
            "ambiguous, ask naturally whether they want to continue or finish. "
            "`Done for today` means pause: record the conversation and use the "
            "pause command, leaving the interaction open to resume later.",
            "",
            "When it ends, record both sides verbatim and end the interaction "
            "in one command, then complete the step; completion is refused "
            "while it is open.",
            "",
            "```console",
            commands.transcript,
            "```",
            "",
            state,
        ]
    )
    _choices(lines, instruction)
    _conversation(lines, instruction)


def _choices(lines: Lines, instruction: Instruction) -> None:
    if not instruction.choices:
        return
    lines.extend(["", "#### Choices", ""])
    lines.extend(
        f"{number}. `{option.label}`"
        + (f" — {option.description}" if option.description else "")
        for number, option in enumerate(instruction.choices, 1)
    )
    lines.extend(
        [
            "",
            str(instruction.choice_mechanism),
            "",
            "The pick is required; it goes in `--choice` above.",
            "",
            (
                f"Chosen so far: `{instruction.chosen}`."
                if instruction.chosen
                else "Nothing chosen yet."
            ),
        ]
    )


def _operator_page(
    lines: Lines, instruction: Instruction, commands: InteractCommands
) -> None:
    """A stage answered on the operator page: the agent waits, ww applies."""
    _append_section(lines, "Operator page")
    if instruction.operator_paused:
        situation = (
            "The operator is done for now. Stop here: do not wait again and do "
            f"not delegate. When they return, show this page with "
            f"`{commands.resume}` and wait again."
        )
    else:
        situation = "Wait for the operator's answers:"
    mechanism = instruction.host.waiting if instruction.host else FOREGROUND
    command = commands.wait
    if mechanism.wait_seconds is not None:
        command = f"{WAIT_VARIABLE}={mechanism.wait_seconds} {command}"
    lines.extend(
        [
            "This stage is answered on the operator page, a local page that "
            "lists every item of the run. The operator answers each item there, "
            "in any order, with a pick and a comment. You do not talk to the "
            "operator for this stage and you do not complete it yourself: when "
            "the wait ends, ww applies the answers, completing this stage and "
            "every following item stage whose item was answered, in order, and "
            "the command prints what it applied and what remains, after the "
            "next page.",
            "",
            situation,
            "",
            "```console",
            command,
            "```",
            "",
            "The command returns when every item is answered, when the operator "
            "says they are done for now or closes the page, or after a while "
            "with nothing new. " + mechanism.instruction,
        ]
    )


def _conversation(lines: Lines, instruction: Instruction) -> None:
    if not instruction.conversation:
        return
    lines.extend(["", "#### Conversation so far", ""])
    for entry in instruction.conversation:
        lines.append(f"**{entry.speaker}** · {entry.at}")
        lines.extend(_blockquote(entry.text))
        lines.append("")
    while lines and lines[-1] == "":
        lines.pop()


def _documents(lines: Lines, instruction: Instruction) -> None:
    """Name the documents this step edits in place, the one exception under .ww."""
    if instruction.item_status != "in_progress" or not instruction.documents:
        return
    _append_section(lines, "Documents to update")
    lines.extend(
        [
            "Create or edit these files in place; they are the only files under "
            f"`{state_label()}` you may write. Keep whatever format the "
            "document already has. Each must exist when you complete, and `ww` "
            "then records that this step updated it.",
            "",
        ]
    )
    for document in instruction.documents:
        state = "exists" if document.exists else "does not exist yet; create it"
        lines.append(f"- `{document.name}` at `{document.path}` ({state})")
        if document.instruction:
            lines.append(f"  {document.instruction}")


def _run_handovers(lines: Lines, instruction: Instruction) -> None:
    """Give the workflow summary its inputs: each step's own handover."""
    if instruction.item_status != "in_progress" or not instruction.run_handovers:
        return
    _append_section(lines, "Step handovers of this run")
    lines.extend(
        [
            "Build the summary from these handovers, in order; each names its "
            "artifact for detail. State only what they, or the artifacts you "
            "actually read, contain: no counts, test results, or statuses from "
            "anywhere else, and nothing from other runs of this task.",
            "",
        ]
    )
    for handover in instruction.run_handovers:
        text = handover.summary or "(no handover recorded)"
        lines.append(f"- `{handover.step}`: {text} (artifact: `{handover.artifact}`)")


def _goto_limit(lines: Lines, instruction: Instruction) -> None:
    """A goto asked once more than ``limits.gotos`` allows: the operator says."""
    if instruction.workflow_runtime != "single" and instruction.caller_role == "worker":
        return
    _append_section(lines, "Operator recovery")
    lines.append(
        "Tell the user, who is the `ww` operator, that the work keeps going "
        "round this goto, quoting the reason the last step gave, and wait for "
        "their choice; do not pick for them. Run exactly the option they choose:"
    )
    for command in instruction.recovery_commands:
        purpose = (
            "To take the goto once more"
            if command.action == "retry"
            else "To leave it untaken and continue after the step that asked, "
            "with their reason"
        )
        lines.extend(["", f"{purpose}:", "", "```console", command.command, "```"])


def _goto_notice(lines: Lines, instruction: Instruction) -> None:
    """Say how a goto brought the flow here, so the step builds on what was."""
    notice = instruction.goto_notice
    if notice is None or instruction.item_status != "in_progress":
        return
    source, target = f"`{notice.source}`", f"`{notice.target}`"
    if notice.kind == "target":
        _append_section(lines, "Sent back by a goto")
        lead = (
            f"{source} sent the flow back to this step (goto round "
            f"{notice.round}). This is not a fresh start: this step's earlier "
            "result is among the previous artifacts. Rework it for the reason "
            f"below, then complete as usual; the steps after this one, up to "
            f"{source}, run again too."
        )
    elif notice.kind == "path":
        _append_section(lines, "Running again after a goto")
        lead = (
            f"{source} sent the flow back to {target} (goto round "
            f"{notice.round}), and this step runs again on the way back to "
            f"{source}. This is not a fresh start: build on this step's "
            "earlier result, among the previous artifacts, and on what "
            "changed since."
        )
    elif notice.kind == "source":
        _append_section(lines, "Running again after a goto")
        lines.append(
            f"This step sent the flow back to {target} (goto round "
            f"{notice.round}), and the steps from {target} to here ran again "
            "since. This is not a fresh start: judge the new work against "
            "your earlier result, and send it back again only for what is "
            "still not done."
        )
        if notice.artifact:
            lines.extend(["", f"Your earlier result: `{notice.artifact}`"])
        return
    else:
        _append_section(lines, "Reached by a goto")
        lead = (
            f"{source} sent the flow ahead to this step; the steps between "
            "were skipped."
        )
    lines.append(lead)
    if (
        instruction.previous_step == notice.source
        and instruction.previous_step_summary == notice.text
    ):
        # The previous step result below is the one the goto came with.
        lines.extend(["", f"Why: {source}'s result, below."])
        return
    if notice.text:
        lines.extend(["", f"Why, from {source}: {notice.text}"])
    if notice.artifact:
        lines.extend(["", f"{source}'s artifact: `{notice.artifact}`"])


def _input_context(lines: Lines, instruction: Instruction) -> None:
    """Show a value-waiting handler the work its values are about."""
    if instruction.item_status != "awaiting_input" or not instruction.input_context:
        return
    handler = instruction.item_name or "this handler"
    _append_section(lines, "Work these values describe")
    lines.extend(
        [
            f"Steps completed since `{handler}` last ran in this run, in order. "
            "Base the values on this work only, not on earlier rounds or runs:",
            "",
        ]
    )
    for handover in instruction.input_context:
        text = handover.summary or "(no handover recorded)"
        lines.append(f"- `{handover.step}`: {text} (artifact: `{handover.artifact}`)")


def _next_steps(lines: Lines, instruction: Instruction) -> None:
    if instruction.next_steps and not _continues(instruction):
        _append_section(lines, "Next steps")
        lines.extend(["Leave to them the work they cover:", ""])
        lines.extend(f"- {step}" for step in instruction.next_steps)


def _previous_artifacts(lines: Lines, instruction: Instruction) -> None:
    if (
        instruction.item_status == "in_progress"
        and instruction.has_previous_artifacts
        and not _continues(instruction)
    ):
        _append_section(lines, "Previous artifacts")
        lines.append(
            "Earlier steps' artifacts, listed as JSON with absolute paths: "
            f"`{artifacts_command(instruction.task_id, instruction.run_id)}`"
        )


def _error(lines: Lines, instruction: Instruction) -> None:
    if instruction.error:
        _append_section(lines, "Error")
        lines.append(instruction.error)
        if instruction.operator_reason == "work_failed":
            lines.extend(
                [
                    "",
                    "The worker reported this failure itself with `ww fail`; "
                    "the error above is its recorded reason.",
                ]
            )
        elif instruction.result_saved is not None:
            saved = "was" if instruction.result_saved else "was not"
            lines.extend(["", f"The worker result {saved} saved before this stop."])


def _failure(lines: Lines, instruction: Instruction) -> None:
    if instruction.status != "failed":
        return
    if instruction.fix_required is not None:
        _fix_limit(lines, instruction)
        return
    if instruction.disputes:
        _check_disputed(lines, instruction)
        return
    if instruction.operator_reason == "value_unavailable":
        _value_unavailable(lines, instruction)
        return
    if instruction.operator_reason == "goto_limit":
        _goto_limit(lines, instruction)
        return
    if instruction.operator_reason == "assessment_limit":
        _append_section(lines, "Operator recovery")
        lines.append(
            "The assessment has not reached its terminal outcome. Its findings "
            "and branch results are saved. Ask the operator whether to allow "
            "one more round or explicitly waive the remaining assessment; "
            "do not decide for them."
        )
        for command in instruction.recovery_commands:
            purpose = (
                "To allow one more round"
                if command.action == "retry"
                else "To waive the remaining assessment with the operator's reason"
            )
            lines.extend(["", purpose + ":", "", "```console", command.command, "```"])
        return
    if instruction.task_id.startswith(BOOTSTRAP_REQUEST_PREFIX):
        _identity_failed(lines, instruction)
        return
    child = _failed_child(instruction)
    if child is None:
        lines.extend(["", *_failed_handler_guidance(instruction)])
        if instruction.recovery_commands and not (
            instruction.workflow_runtime != "single"
            and instruction.caller_role == "worker"
        ):
            _append_section(lines, "Operator recovery")
            lines.append(
                "Tell the user, who is the `ww` operator, what failed, quoting "
                "its output, and that the work so far is saved and nothing after "
                "this step has run. Then wait for their choice; do not pick for "
                "them or move on to another task. Run exactly the option they "
                "choose:"
            )
            for command in instruction.recovery_commands:
                purpose = (
                    "to run the failed handler again, once they fixed the cause"
                    if command.action == "retry"
                    else "to skip it, only with their explicit approval and a reason"
                )
                lines.extend(
                    [
                        "",
                        f"{purpose.capitalize()}:",
                        "",
                        "```console",
                        command.command,
                        "```",
                    ]
                )
        return
    _append_section(lines, "Child task recovery")
    lines.extend(
        [
            f"Child `{child.id}` failed. This requires an operator "
            "decision. After addressing the child failure, resume its "
            "workflow with:",
            "",
            "```console",
            next_command(child.task_id),
            "```",
            "",
            "When the child completes, `ww` resumes the parent workflow automatically.",
        ]
    )


def _plan_changed(lines: Lines, instruction: Instruction) -> None:
    """The operator's stop when the workflow's definition changed mid-run."""
    change = instruction.plan_change
    assert change is not None
    lines.extend(
        [
            "## Operator: the workflow changed",
            "",
            f"The definition of workflow `{instruction.workflow}` changed since "
            "this run's plan was saved, and ww stopped before going on. Tell "
            "the user, who is the `ww` operator, what changed, as listed "
            "below, and wait for their choice; do not pick for them. Run "
            "exactly the option they choose.",
        ]
    )
    _append_section(lines, "What changed")
    for item in change.changes:
        lines.append(f"- {item.kind.capitalize()}: {item.label}")
        for field in item.fields:
            lines.extend(
                [
                    f"  - field `{field.name}`:",
                    f"    - before: {_plan_value(field.before)}",
                    f"    - after: {_plan_value(field.after)}",
                ]
            )
    if change.refusal is not None:
        _append_section(lines, "Options")
        lines.extend(
            [
                f"This change cannot be applied to this run: {change.refusal}.",
                "",
                "To carry on with the saved plan; ww does not ask again for "
                "this configuration:",
                "",
                "```console",
                replan_command(instruction.task_id, keep=True),
                "```",
            ]
        )
        return
    _append_section(lines, "Options")
    take = (
        "To take the new definition. The steps and hooks it changed run, "
        "with the rest of their step; every other step keeps its result. "
        "This reruns "
        "finished steps, which needs the operator's explicit agreement: "
        + ", ".join(change.reruns)
        + "."
        if change.reruns
        else "To take the new definition. The steps and hooks it changed run; "
        "nothing that already finished runs again."
    )
    lines.extend(
        [
            take,
            "",
            "```console",
            replan_command(instruction.task_id, rerun=bool(change.reruns)),
            "```",
            "",
            "To carry on with the saved plan; ww does not ask again for this "
            "configuration:",
            "",
            "```console",
            replan_command(instruction.task_id, keep=True),
            "```",
        ]
    )


def _plan_value(value: str) -> str:
    """A field's compact JSON as one code span, whatever backticks it holds."""
    longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
    fence = "`" * (longest + 1)
    padded = f" {value} " if value.startswith("`") or value.endswith("`") else value
    return f"{fence}{padded}{fence}"


def _fix_limit(lines: Lines, instruction: Instruction) -> None:
    """A step whose checks failed as often as they allow: the operator decides."""
    fix = instruction.fix_required
    assert fix is not None
    worker = (
        instruction.workflow_runtime != "single" and instruction.caller_role == "worker"
    )
    lines.extend(
        [
            "",
            f"ww rejected this step's completion: `{fix.limiting}` failed "
            f"{fix.attempt} of {fix.max_fixes} times allowed. The last attempt "
            "failed these checks:",
        ]
    )
    _fix_failures(lines, fix.failures)
    _checks_unavailable(lines, fix.unavailable)
    if worker:
        lines.extend(
            [
                "",
                f"Stop here. {_return_phrase(instruction)}: the operator "
                "decides how the step continues.",
            ]
        )
        return
    _append_section(lines, "Operator recovery")
    lines.extend(
        [
            "The step is paused and nothing else runs until the user, who is "
            "the `ww` operator, decides. Show them the failures above, quoted, "
            "and ask for one of these choices; do not pick for them.",
        ]
    )
    for command in instruction.recovery_commands:
        purpose = (
            "to give the worker another round of fixes, after the cause is understood"
            if command.action == "retry"
            else "to complete the step without these checks, only with the "
            "operator's explicit approval; the artifact records the reason"
        )
        lines.extend(
            ["", f"{purpose.capitalize()}:", "", "```console", command.command, "```"]
        )


def _check_disputed(lines: Lines, instruction: Instruction) -> None:
    """The worker disputes checks: its argument, the checks, the choices."""
    disputes = instruction.disputes
    assert disputes
    worker = (
        instruction.workflow_runtime != "single" and instruction.caller_role == "worker"
    )
    names = ", ".join(f"`{dispute.failure.id}`" for dispute in disputes)
    several = len(disputes) > 1
    attempts = ", ".join(
        str(attempt) for attempt in dict.fromkeys(d.attempt for d in disputes)
    )
    # One command raises every dispute, with one argument for them all.
    reasons = dict.fromkeys(dispute.reason for dispute in disputes)
    lines.extend(
        [
            "",
            f"The step's worker disputes {names}, which rejected completion "
            f"attempt{'s' if ',' in attempts else ''} {attempts}. Its argument:",
            "",
            *(f"> {line}" for reason in reasons for line in reason.splitlines()),
        ]
    )
    _fix_failures(lines, tuple(dispute.failure for dispute in disputes))
    if worker:
        lines.extend(
            [
                "",
                f"Stop here. {_return_phrase(instruction)}: the operator "
                f"decides whether the check{'s' if several else ''} "
                f"stand{'' if several else 's'}.",
            ]
        )
        return
    _append_section(lines, "Operator recovery")
    lines.extend(
        [
            "The step is paused and nothing else runs until the user, who is "
            f"the `ww` operator, decides. Show them the check{'s' if several else ''}, "
            f"{'their' if several else 'its'} output and the worker's argument "
            "above, quoted, and ask for one of these choices; do not pick for "
            "them.",
        ]
    )
    for command in instruction.recovery_commands:
        purpose = (
            f"to let the check{'s' if several else ''} stand: the worker fixes "
            "its work, and the rejection still counts toward the fix limit"
            if command.action == "retry"
            else f"to waive {names} for this step, only with the "
            "operator's explicit approval; the artifact records the reason"
        )
        lines.extend(
            ["", f"{purpose.capitalize()}:", "", "```console", command.command, "```"]
        )


def _value_unavailable(lines: Lines, instruction: Instruction) -> None:
    """A ``ww.`` value the step reads is missing: the step has not started."""
    worker = (
        instruction.workflow_runtime != "single" and instruction.caller_role == "worker"
    )
    lines.extend(
        [
            "",
            "The step has not started: its text reads the value(s) named in the "
            "error above, and what provides them has none for this task yet.",
        ]
    )
    if worker:
        lines.extend(
            [
                "",
                f"Stop here. {_return_phrase(instruction)}: the operator decides "
                "how to go on.",
            ]
        )
        return
    _append_section(lines, "Operator recovery")
    lines.extend(
        [
            "Nothing else runs until the user, who is the `ww` operator, "
            "decides. Show them the error above and ask for one of these "
            "choices; do not pick for them, and do not create what is missing "
            "yourself unless they ask you to.",
        ]
    )
    for command in instruction.recovery_commands:
        purpose = (
            "to check the values again, once the operator made them available "
            "(for example created the task's branch)"
            if command.action == "retry"
            else "to skip the step, only with the operator's explicit approval"
        )
        lines.extend(
            ["", f"{purpose.capitalize()}:", "", "```console", command.command, "```"]
        )


def _identity_failed(lines: Lines, instruction: Instruction) -> None:
    """An identity request's step failed: it is retried or reset, never skipped."""
    lines.extend(
        [
            "",
            "No task exists until this step obtains the external ID, so it "
            "cannot be skipped. Do not retry on your own.",
        ]
    )
    if instruction.workflow_runtime != "single" and instruction.caller_role == "worker":
        lines.extend(
            [
                "",
                f"Stop here. {_return_phrase(instruction)}: the operator "
                "decides how the step continues.",
            ]
        )
        return
    _append_section(lines, "Operator recovery")
    lines.append(
        "Tell the user, who is the `ww` operator, what failed, quoting the "
        "error above. Then wait for their choice; do not pick for them. Run "
        "exactly the option they choose:"
    )
    for command in instruction.recovery_commands:
        lines.extend(
            [
                "",
                "To run the identity step again, once they fixed the cause:",
                "",
                "```console",
                command.command,
                "```",
            ]
        )
    lines.extend(
        [
            "",
            "To drop the request instead; `start-child` (or `start`, for a "
            "task of its own) then opens a fresh one:",
            "",
            "```console",
            reset_command(instruction.task_id),
            "```",
        ]
    )


def _interrupted(lines: Lines, instruction: Instruction) -> None:
    locked_next = f"```console\n{next_command(instruction.task_id)}\n```"
    if instruction.item_status == "interrupted":
        lines.extend(
            [
                "",
                "The external outcome is unknown. Inspect it before choosing "
                "whether to retry or attest success:",
                "",
                locked_next,
                "",
                "Use `next --retry` to replay it, or `next --force "
                "--reason` to skip it after operator confirmation.",
            ]
        )
        if instruction.recovery_commands:
            lines.extend(
                [
                    "",
                    "Recovery actions:",
                    "",
                    *(
                        f"- `{recovery.action}`: `{recovery.command}`"
                        for recovery in instruction.recovery_commands
                    ),
                ]
            )
    elif instruction.operation_id and instruction.item_status == "in_progress":
        lines.extend(
            [
                "",
                "This automatic operation is still marked in progress. "
                "Use the locked next command if the process that owns "
                "it is no longer running:",
                "",
                locked_next,
            ]
        )


def _continuation(lines: Lines, instruction: Instruction) -> None:
    if not instruction.continuation_command or instruction.status == "failed":
        return
    if instruction.handoff_block is not None:
        # The worker's turn ended: its block names the manager's command.
        return
    if instruction.choosing_outcome_of is not None:
        _outcome_commands(lines, instruction)
        return
    command = instruction.continuation_command
    if instruction.status == "interrupted":
        title = "Recover"
    elif instruction.item_status == "pending" or instruction.manager_input:
        title = "Manager command"
    elif instruction.workflow_runtime == "auto" and instruction.role == "manager":
        title = "Manager completion command"
    else:
        title = "Worker completion command"
    _append_section(lines, title)
    if instruction.item_status == "pending":
        worker_caller = (
            instruction.workflow_runtime == "auto"
            and instruction.caller_role == "worker"
        )
        if worker_caller:
            lines.extend(["Return this response to the manager. The manager runs:", ""])
        else:
            preview = instruction.assignment_preview
            if (
                instruction.workflow_runtime == "auto"
                and preview
                and "selection_item_name" in preview
            ):
                command = next_command(
                    instruction.task_id,
                    selected_agent=str(preview["requested_agent"]),
                    model=requested_setting(preview["requested_model"]),
                    reasoning=requested_setting(preview["requested_reasoning"]),
                )
                lines.extend(
                    [
                        "To continue the workflow, run this; its worker values "
                        "follow the request (`--selected-agent`, `--model`, "
                        "`--reasoning`); replace them if you select a "
                        "different available worker:",
                        "",
                    ]
                )
            else:
                lines.extend(["To continue the workflow, run:", ""])
    elif instruction.manager_input:
        lines.extend(["Provide the values and run:", ""])
    lead: list[str] = []
    if _continues(instruction):
        # The guidance before the command, and the way out with ``fail``,
        # were on the page this session just read.
        _required_values(lines, instruction)
        _required_metadata(lines, instruction)
        lines.extend(["```console", command, "```"])
        _goto_permission(lines, instruction)
        return
    if (
        instruction.item_status != "pending"
        and not instruction.manager_input
        and (instruction.next_role == "worker")
    ):
        lead.append("When the work is finished, run this with every `<...>` replaced.")
    if instruction.summary_required and instruction.item_status == "in_progress":
        lead.append(_SUMMARY_GUIDANCE)
    if (
        instruction.item_status == "in_progress"
        and instruction.next_role == "worker"
        and not instruction.manager_input
        and instruction.verification is None
        and not instruction.handler_repair
    ):
        lead.append(_ADJUSTMENTS_GUIDANCE)
    if lead:
        lines.extend([" ".join(lead), ""])
    _required_values(lines, instruction)
    _required_metadata(lines, instruction)
    lines.extend(["```console", command, "```"])
    _goto_permission(lines, instruction)
    if (
        title == "Worker completion command"
        and instruction.item_status == "in_progress"
        and instruction.next_role == "worker"
        and not instruction.manager_input
    ):
        lines.extend(
            [
                "",
                "If the work cannot be done, record why instead of completing:",
                "",
                "```console",
                fail_command(
                    instruction.task_id, assignment=instruction.assignment_token
                ),
                "```",
            ]
        )


def _goto_permission(lines: Lines, instruction: Instruction) -> None:
    """The gotos the step's completion may ask for, when it declares any."""
    if instruction.goto_targets and instruction.item_status == "in_progress":
        targets = instruction.goto_targets
        flag = (
            f"`--goto {targets[0]}`"
            if len(targets) == 1
            else "`--goto <step>`, `<step>` one of "
            + ", ".join(f"`{target}`" for target in targets)
        )
        lines.extend(
            [
                "",
                f"Declared assessment destinations permit {flag}. Select the "
                "assessment outcome with `next --outcome <label>`; its declared "
                "branch determines the route. The destination receives your "
                "summary and artifact as the reason.",
            ]
        )


_SUMMARY_GUIDANCE = (
    "`--summary` is the next step's handover in a sentence or two (what you "
    "did, what it must know); the detail belongs in the artifact."
)


_ADJUSTMENTS_GUIDANCE = (
    "Any explicit change the operator asked for in this session for this step "
    "goes into the artifact and into `complete --adjustments`."
)


def _required_values(lines: Lines, instruction: Instruction) -> None:
    if not instruction.required_values:
        return
    lines.extend(
        [
            "Values to supply in place of their `<...>` placeholders:",
            "",
            *(
                f"- `{value.name}` — {value.description}"
                + (
                    " Optional when nothing changed: leave it out, and ww asks "
                    "for it only if its handler needs it."
                    if value.conditional
                    else ""
                )
                for value in instruction.required_values
            ),
        ]
    )
    if any(value.name == "task_id" for value in instruction.required_values):
        lines.extend(
            [
                "",
                "Use the external ID returned by the tracker, such as "
                "`PROJ-482`; do not submit the literal `<task_id>` "
                "placeholder.",
            ]
        )
    if instruction.previous_values:
        lines.extend(
            [
                "",
                "The handler failed with the values it was given last time. "
                "Supply corrected ones, or the same again when the cause lay "
                "elsewhere:",
                "",
                *(
                    f"- `{name}`: {value.replace(chr(10), chr(92) + 'n')}"
                    for name, value in instruction.previous_values
                ),
            ]
        )
    if instruction.automatic_context:
        names = ", ".join(f"`{name}`" for name in instruction.automatic_context)
        lines.extend(
            ["", f"ww will run {names} automatically. Do not run it yourself."]
        )
    lines.append("")


def _required_metadata(lines: Lines, instruction: Instruction) -> None:
    if not instruction.required_metadata:
        return
    scopes = {value.scope for value in instruction.required_metadata}
    scope_label = (
        f"{next(iter(scopes))} metadata"
        if len(scopes) == 1
        else "task and project metadata"
    )
    lines.extend([f"Detect and preserve these {scope_label} values:", ""])
    lines.extend(
        f"- `{'project_metadata' if value.scope == 'project' else 'metadata'}"
        f".{value.key}`, passed as `--metadata {value.name}=<value>`"
        + (f" — {value.description}" if value.description else "")
        + (
            f" (a list: repeat `--metadata {value.name}=<value>` once per value, "
            "or omit it when there is none; earlier values are kept)"
            if value.append
            else ""
        )
        for value in instruction.required_metadata
    )
    lines.append("")


def _manager_intro() -> Lines:
    return [
        "`ww` keeps this task's plan and progress and names each role's next "
        "command: follow its pages, without reading `ww.yaml` "
        "or the `ww` source to work out what comes next.",
        "",
    ]


def _failed_handler_guidance(instruction: Instruction) -> Lines:
    if instruction.workflow_runtime != "single" and instruction.caller_role == "worker":
        return [
            f"Stop here. {_return_phrase(instruction)} for resolution. Do not "
            "fix, rerun, or work around the failed automatic handler.",
        ]
    return [
        "Do not retry on your own, and do not work around the failed automatic "
        "handler.",
    ]


def _failed_child(instruction: Instruction) -> ChildTask | None:
    if instruction.workflow_runtime != "single" and instruction.caller_role == "worker":
        return None
    if not instruction.is_child_workflow_control:
        return None
    return next(
        (child for child in instruction.child_tasks if child.status == "failed"), None
    )


def _append_section(lines: Lines, title: str) -> None:
    while lines and lines[-1] == "":
        lines.pop()
    lines.extend(["", f"### {title}", ""])


def _blockquote(value: str) -> Lines:
    return [f"> {line}" if line else ">" for line in value.splitlines()]


def _role(instruction: Instruction) -> str:
    match audience(instruction):
        case Audience.SINGLE_SESSION:
            return "Manager and worker"
        case Audience.MANAGER_DELEGATING | Audience.MANAGER:
            return "Manager"
        case Audience.WORKER_RETURNING | Audience.WORKER:
            return "Worker"


def _outcome_commands(lines: Lines, instruction: Instruction) -> None:
    _append_section(lines, "Choose the outcome")
    lines.extend(
        [
            f"`{instruction.choosing_outcome_of}` is complete. Read its result, "
            "choose the outcome it supports, and run that outcome's command:",
            "",
        ]
    )
    for outcome in instruction.assessment_outcomes:
        lines.extend(
            [
                f"- `{outcome.label}` — {_outcome_effect(outcome)}:",
                "",
                "  ```console",
                "  " + next_command(instruction.task_id, outcome=outcome.label),
                "  ```",
            ]
        )


def _action_heading(instruction: Instruction) -> str:
    name = instruction.item_name or "workflow"
    reader = audience(instruction)
    if instruction.handler_repair is not None:
        return (
            f"repair `{name}`"
            if instruction.item_status != "pending"
            else f"dispatch repair of `{name}`"
        )
    if instruction.choosing_outcome_of is not None:
        # Choosing is the manager's; the worker that assessed hands back.
        if reader is Audience.WORKER_RETURNING:
            return "return control to the manager"
        return f"choose the outcome of `{instruction.choosing_outcome_of}`"
    if reader is Audience.MANAGER_DELEGATING:
        verb = "delegate" if instruction.role == "worker" else "perform"
        return f"{verb} the `{instruction.assignment_step or name}` assignment"
    if instruction.item_status == "pending":
        if reader is Audience.WORKER_RETURNING:
            return "return control to the manager"
        return f"dispatch the `{name}` assignment"
    if name == "init":
        return "record the task requirements"
    return f"perform `{name}`"


_ASSIGNMENT_COMPLETE = (
    "This assignment is complete. Stop here: do not run a manager command "
    "or any further `ww` command."
)


def _return_phrase(instruction: Instruction) -> str:
    """What a worker whose turn ended hands back: ww's block when it has one."""
    if instruction.handoff_block is not None:
        return f'Return the "{HANDOFF_TITLE}" block below to the manager'
    return "Return this `ww` response to the manager"


def _assignment_complete(instruction: Instruction) -> Lines:
    if instruction.handoff_block is not None:
        # The block's own section says what to return, and to stop.
        return ["This assignment is complete.", ""]
    return [f"{_ASSIGNMENT_COMPLETE} {_return_phrase(instruction)}.", ""]


_RUN_MANAGER_COMMAND = (
    "You are the manager. Run the displayed manager command yourself."
)


def _item_list(names: Iterable[str], automatic: Collection[str]) -> str:
    """The item names in order; the ones ww runs itself are marked."""
    return ", ".join(
        f"`{name}` (run by `ww`)" if name in automatic else f"`{name}`"
        for name in names
    )


def _assignment_coverage(instruction: Instruction) -> Lines:
    """List this assignment's items in plan order, while more than one remains."""
    completed = instruction.completed_assignment_items
    remaining = [name for name in instruction.assignment_items if name not in completed]
    if not remaining[1:]:
        return []
    automatic = instruction.assignment_automatic_items
    coverage = (
        f"Already completed in this assignment: {_item_list(completed, automatic)}. "
        f"Remaining, in order: {_item_list(remaining, automatic)}."
        if completed
        else f"This assignment covers, in order: {_item_list(remaining, automatic)}."
    )
    performer = "One worker performs" if instruction.role == "worker" else "You perform"
    which = (
        "those not run by `ww`"
        if any(name in automatic for name in remaining)
        else "them all"
    )
    running = instruction.running_assignment_item
    return [
        f"{coverage} {performer} {which}; `ww` hands each one over after the "
        "previous completion."
        + (f" `ww` is now running `{running}`." if running else ""),
        "",
    ]


def _role_instruction(instruction: Instruction) -> Lines:
    reader = audience(instruction)
    if instruction.manager_input:
        return [
            "This assignment only supplies values to an automatic handler. You "
            "are the manager: provide them yourself with the command below. Do "
            "not delegate this to a worker.",
            "",
        ]
    match reader:
        case Audience.SINGLE_SESSION:
            active_role = "worker" if instruction.next_role == "worker" else "manager"
            if instruction.operator_reason is not None:
                # The operator decides; there is no work to do in either role.
                return []
            # Kept on a continuing page too: it bans subagents, and the role
            # it names may have just changed.
            if _runs_branches(instruction):
                return [
                    f"You play both roles in this session: act as the {active_role}. "
                    "This step is parallel: launch its branches as subagents, as "
                    "its Parallel branches section says, and do the rest of its "
                    "work yourself. It is the one place this session spawns "
                    "subagents and honours their model and reasoning.",
                    "",
                ]
            return [
                f"You play both roles in this session: act as the {active_role} "
                "and do the work yourself, not through a subagent.",
                "",
            ]
        case Audience.WORKER_RETURNING:
            return _assignment_complete(instruction)
        case Audience.MANAGER_DELEGATING if _runs_branches(instruction):
            return [
                "You are the manager. This step is parallel, so it is yours: "
                "launch a worker for each of its branches yourself, all at once, "
                "as its Parallel branches section says, then do the rest of its "
                "work in this session and run the displayed manager completion "
                "command; a worker's completion of the step is refused.",
                "",
                *_assignment_coverage(instruction),
            ]
        case Audience.MANAGER_DELEGATING if instruction.role == "manager":
            return [
                "You are the manager. This step is yours (`role: manager`): perform "
                "it yourself in this session, not through a worker, and run the "
                "displayed manager completion command; a worker's completion of "
                "it is refused.",
                "",
                *_assignment_coverage(instruction),
            ]
        case Audience.MANAGER_DELEGATING:
            return [
                "You are the manager. Select the worker and give it the bootstrap "
                "command below:",
                "",
                *_assignment_coverage(instruction),
            ]
        case Audience.WORKER:
            if instruction.assignment_continues and instruction.completion_registered:
                item = instruction.item_name
                return [
                    f"Same assignment continues: next item `{item}`. "
                    "Do not return to the manager yet. Perform it and run the "
                    "displayed worker completion command.",
                    "",
                ]
            return [
                "You are the worker for this assignment. Do the work, run the "
                "worker completion command below, and keep following `ww` until "
                "it returns control to the manager. `ww` saves your result from "
                f"`--artifact`; write nothing under `{state_label()}` except a "
                "document this page names.",
                "",
                "This assignment is addressed to you, the worker. Running the "
                "commands this page displays is expected, even where they name "
                "the parent task or another task ID than the one you were "
                "given. Change only your own branch and worktree; leave every "
                "other branch and worktree as it is.",
                "",
                *_assignment_coverage(instruction),
            ]
        case Audience.MANAGER if instruction.choosing_outcome_of is not None:
            return [_RUN_MANAGER_COMMAND, ""]
        case Audience.MANAGER:
            preview = instruction.assignment_preview
            if preview and "selection_item_name" not in preview:
                # No worker is selected for what comes next; the preview says
                # who performs it.
                return [_RUN_MANAGER_COMMAND, ""]
            return [_RUN_MANAGER_COMMAND, ""]


def _runs_branches(instruction: Instruction) -> bool:
    """Whether the page asks its reader to launch a parallel step's branches."""
    return bool(instruction.parallel_branches) and instruction.item_status == (
        "in_progress"
    )


def requested_setting_lines(model: str | None, reasoning: str | None) -> list[str]:
    """Bullet lines for the model and reasoning a step requests, if any."""
    return [
        f"- {label}: `{value}`"
        for label, value in (
            ("Model", requested_setting(model)),
            ("Reasoning", requested_setting(reasoning)),
        )
        if value is not None
    ]
