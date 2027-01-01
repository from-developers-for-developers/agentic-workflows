# SPDX-License-Identifier: GPL-3.0-or-later
"""Argument parser for the ww command line."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ww import STAGE, __version__
from ww.agents import HOOK_EVENTS, builtin_agents, hook_agents
from ww.contracts import CALLER_ROLES
from ww.design_docs import DOCUMENTS
from ww.errors import StateError
from ww.inspect import DEFAULT_COMMITS
from ww.reviews import KINDS as REVIEW_KINDS
from ww.runtimes import RUNTIME_INSTRUCTIONS

HOOK_SETUP_ACTIONS = ("install", "uninstall", "show")
# What the agent options' help names, from the built-in adapters.
_HOOK_AGENTS = tuple(agent.title for agent in hook_agents(builtin_agents()))
_PERMISSION_FILES = " or ".join(
    f"{agent.permissions.local_file} when {agent.title}"
    for agent in builtin_agents()
    if agent.permissions and agent.permissions.local_file
)
_LOCAL_HOOK_FILES = "; ".join(
    f"{agent.title}: {agent.hooks.local_settings_file}"
    for agent in builtin_agents()
    if agent.hooks and agent.hooks.local_settings_file
)


CHECK_ARGV = "--check-argv"


class _Parser(argparse.ArgumentParser):
    """An argument parser that accepts only complete flag names.

    ``--check-argv -- <arg>...`` takes every argument after ``--`` as the
    check's argv, options of the checked tool included (``ruff check
    --select E``), so it goes last on the command line.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def parse_known_args(  # type: ignore[override]
        self,
        args: Sequence[str] | None = None,
        namespace: argparse.Namespace | None = None,
    ) -> tuple[argparse.Namespace, list[str]]:
        arguments = list(sys.argv[1:] if args is None else args)
        split = _check_argv_after_separator(arguments)
        if split is None:
            return super().parse_known_args(arguments, namespace)
        head, argv = split
        # A stand-in keeps argparse's own checks (a required command, the
        # mutually exclusive --check-shell); the real argv replaces it.
        parsed, extras = super().parse_known_args([*head, CHECK_ARGV, "-"], namespace)
        parsed.check_argv = argv
        return parsed, extras


def _check_argv_after_separator(
    arguments: list[str],
) -> tuple[list[str], list[str]] | None:
    """The arguments before ``--check-argv --`` and the argv after it."""
    for index, argument in enumerate(arguments[:-2]):
        if argument == CHECK_ARGV and arguments[index + 1] == "--":
            return arguments[:index], arguments[index + 2 :]
    return None


def _shared(*add: str) -> _Parser:
    """Build a parent parser carrying the named shared options."""
    parent = _Parser(add_help=False)
    if "json" in add:
        parent.add_argument("--json", action="store_true", dest="json_output")
    if "role" in add:
        parent.add_argument(
            "--role",
            choices=CALLER_ROLES,
            default=None,
            help="Responsibility of the caller for this command.",
        )
        parent.add_argument(
            "--assignment",
            default=None,
            help="The open assignment's token, which every worker command of "
            "the auto runtime carries.",
        )
    if "run" in add:
        parent.add_argument("--run", dest="run_id")
    if "selection" in add:
        parent.add_argument("--selected-agent", default=None)
        parent.add_argument("--selected-model", default=None)
        parent.add_argument("--selected-reasoning", default=None)
    return parent


def _positive(value: str) -> int:
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError("choose a whole number of at least 1")
    return int(value)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="ww-agentic-workflows", description="Resumable agentic workflows."
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"ww-agentic-workflows {__version__} ({STAGE})",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Project root (default: detect the primary project checkout).",
    )
    json_output = _shared("json")
    json_and_role = _shared("json", "role")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser(
        "init", parents=[json_output], help="Initialize ww in the current project."
    )
    init.add_argument(
        "--no-input", action="store_true", help="Use defaults without prompting."
    )
    init.add_argument(
        "--force",
        action="store_true",
        help=(
            "Ask every question again, ignoring the saved answers; only adds, "
            "never removes what is already set up."
        ),
    )
    init.add_argument(
        "--link-instructions",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Add @WW_AGENT_INSTRUCTIONS.md to agent instruction files.",
    )
    init.add_argument(
        "--task-format",
        dest="task_id_format",
        choices=("digit", "timestamp", "uuid"),
        default=None,
        help="Generated task IDs: TASK-{{digit}}, TASK-{{timestamp}} or TASK-{{uuid}}",
    )
    init.add_argument(
        "--worktrees", action=argparse.BooleanOptionalAction, default=None
    )
    init.add_argument("--worktree-dir", default=None)
    init.add_argument(
        "--branch-format",
        action="append",
        default=[],
        metavar="WORKFLOW=FORMAT",
        help="Add a workflow-specific Git branch format; repeat as needed.",
    )
    init.add_argument(
        "--update-gitignore",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Keep .ww out of .gitignore but for the shared learning files.",
    )
    init.add_argument(
        "--skills",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Install the bundled ww skills (ww, noww, ww-rule, ww-setup and "
            "the skills it guides through) into every agent directory found "
            "in the project."
        ),
    )

    init.add_argument(
        "--hooks",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Install ww's hooks for every hook-capable agent set up in the "
            f"project ({', '.join(_HOOK_AGENTS)})."
        ),
    )

    init.add_argument(
        "--permissions",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Allow ww's role commands, through the project's wrapper, in "
            f"{_PERMISSION_FILES} is set up in the project (default: ask, "
            "answering no)."
        ),
    )

    lookup = subparsers.add_parser(
        "lookup",
        parents=[json_output],
        help=(
            "Find the task a change outside every workflow belongs to, and "
            "what to do next."
        ),
    )
    lookup.add_argument(
        "reference",
        nargs="?",
        help="What the operator called the task, such as 12345 or FOOBAR-12345.",
    )
    lookup.add_argument("-a", "--agent", required=True)
    discover = subparsers.add_parser(
        "discover",
        parents=[json_output],
        help="Show the workflows, modes, options, and commands for starting a task.",
    )
    discover.add_argument(
        "--handlers",
        nargs="?",
        const="",
        default=None,
        metavar="NAME",
        help=(
            "List the handlers that could follow finished direct work, one "
            "line each; with NAME, show that handler in full."
        ),
    )
    docs = subparsers.add_parser(
        "docs",
        help=(
            "Print one of ww's design documents, the same version as this "
            "installation: specification, features, examples, deprecations "
            "or upgrade."
        ),
    )
    docs.add_argument(
        "document",
        type=_document,
        metavar="{" + ",".join(DOCUMENTS) + "}[#section]",
        help="specification: exact syntax; features: design guidance; "
        "examples: runnable examples; upgrade (or deprecations): the upgrade "
        "guide, generated from ww's migrations. Add #<section> to print one "
        "section, such as the one a deprecation message names.",
    )
    inspect = subparsers.add_parser(
        "inspect",
        parents=[json_output],
        help=(
            "Print a read-only profile of the checkout: branches, activity, "
            "fixes, hot paths, layout and conventions, each with its evidence."
        ),
    )
    inspect.add_argument(
        "--commits",
        type=_positive,
        default=DEFAULT_COMMITS,
        metavar="N",
        help=f"How many recent commits to read (default {DEFAULT_COMMITS}).",
    )
    codename = subparsers.add_parser(
        "codename",
        parents=[json_output],
        help=(
            "Show, set, change or clear a task's codename, an alias every "
            "command addressing the task accepts in place of its ID."
        ),
    )
    codename.add_argument("task_id")
    codename_value = codename.add_mutually_exclusive_group()
    codename_value.add_argument(
        "name", nargs="?", default=None, help="The new codename, such as Atlas."
    )
    codename_value.add_argument(
        "--clear", action="store_true", help="Remove the task's codename."
    )
    subparsers.add_parser(
        "tasks",
        parents=[json_output],
        help=(
            "List every task with its one-line description, status and last "
            "change, children after their parent."
        ),
    )
    _features_parser(subparsers, json_output)
    usage = subparsers.add_parser(
        "usage",
        parents=[json_output],
        help=(
            "Show the tokens agents spent on a task by run, step, role and "
            "model, or every task's total; `usage collect [TASK]` reads the "
            "agents' session logs for past sessions too."
        ),
    )
    usage.add_argument(
        "usage_words",
        nargs="*",
        metavar="[collect] [TASK]",
        help="A task to show, or `collect` and an optional task to collect for.",
    )
    usage.add_argument(
        "--rescan",
        action="store_true",
        help=(
            "With collect: read the sessions' logs again from the start, "
            "replacing what was recorded from them."
        ),
    )
    visualize = subparsers.add_parser(
        "visualize",
        help=(
            "Open a live, read-only page of the project's workflows and tasks, "
            "served on 127.0.0.1 until interrupted."
        ),
    )
    visualize.add_argument(
        "--port",
        type=_positive,
        default=None,
        help="The port to listen on (default: one fixed for the project).",
    )
    visualize.add_argument(
        "--no-open",
        dest="open_browser",
        action="store_false",
        help="Print the page's address without opening a browser.",
    )
    subparsers.add_parser(
        "export-skills",
        help=(
            "Write one ww-start-<workflow> skill per workflow into the agent "
            "directories ww init installed its skills into."
        ),
    )
    for name, help_text in (
        ("modes", "List configured modes as JSON."),
        ("workflows", "List configured workflows as JSON."),
        ("runtimes", "List supported runtimes as JSON."),
        ("projects", "List configured projects as JSON."),
        ("extensions", "List discovered extensions as JSON."),
    ):
        subparsers.add_parser(name, help=help_text)
    agents = subparsers.add_parser(
        "agents",
        help="List supported agents as JSON, or check those ww can run headless.",
    )
    agents.add_argument(
        "--check",
        action="store_true",
        help=(
            "Check each agent's program: where it is, its version, its login, "
            "and the models and reasoning it takes."
        ),
    )
    agents.add_argument(
        "names",
        nargs="*",
        metavar="AGENT",
        help="With --check, the agents to check (default: every one ww can run "
        "headless).",
    )
    extension = subparsers.add_parser(
        "extension", help="Run a command an extension provides."
    )
    extension.add_argument("extension_id", metavar="VENDOR/NAME")
    extension.add_argument("extension_command", metavar="COMMAND")
    extension.add_argument(
        "--project",
        default=None,
        metavar="NAME",
        help="Use the extension settings a task in this configured project sees.",
    )
    extension.add_argument("extension_arguments", metavar="ARG", nargs="*", default=[])

    plan = subparsers.add_parser(
        "plan",
        parents=[json_output],
        help="Compile a workflow into its complete execution plan.",
    )
    plan.add_argument("-w", "--workflow", required=True)
    plan.add_argument("-a", "--agent", required=True)
    plan.add_argument("--task-id", default=None)
    plan.add_argument(
        "--project",
        default=None,
        metavar="NAME",
        help="Compile the plan as a task working in this configured project.",
    )
    subparsers.add_parser(
        "lint",
        help="Validate ww.yaml without compiling a workflow plan.",
    )

    run = subparsers.add_parser(
        "run",
        parents=[json_output],
        help="Run a fully automated workflow to completion.",
    )
    run.add_argument("workflow")
    run.add_argument(
        "--requirements", help="Requirements to save in the init artifact."
    )
    run.add_argument("--description", help="One-line description for the task list.")
    run.add_argument("--mode", action="append", default=[], dest="modes")
    run.add_argument("--project", help="Work in this configured project directory.")
    run.add_argument(
        "--separate-store",
        action="store_true",
        help="Allow a separate worktree task store.",
    )
    run.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=(
            "Report on standard error each thing ww does while it runs: the plan "
            "it checked, every item it starts, each command with its directory, "
            "exit status, duration and whole output, each extension handler, "
            "retries, failures and the values items produce."
        ),
    )

    start = subparsers.add_parser(
        "start", parents=[json_and_role], help="Start a task workflow."
    )
    start.add_argument("task_id", nargs="?")
    start.add_argument("-w", "--workflow", required=True)
    start.add_argument(
        "--abandon-open-run",
        action="store_true",
        dest="abandon_open_run",
        help=(
            "Abandon the task's unfinished run and start this workflow instead; "
            "only when the operator asked to replace that run."
        ),
    )
    start.add_argument(
        "--keep-uncommitted",
        action="store_true",
        dest="keep_uncommitted",
        help=(
            "Start even though the run this start abandons left uncommitted "
            "changes in its workspace; only when the operator chose to keep "
            "them for the new run."
        ),
    )
    start.add_argument(
        "--fresh-items",
        action="store_true",
        dest="fresh_items",
        help=(
            "Forget the items the task shares across runs, so the collection "
            "step splits anew."
        ),
    )
    start.add_argument(
        "--requirements",
        default=None,
        help=(
            "What the user asked, restated and normalized for grammar and style. "
            "Saved immediately as the built-in init artifact. Required unless "
            "--card gives it."
        ),
    )
    start.add_argument(
        "--card",
        type=Path,
        default=None,
        metavar="FILE",
        help=(
            "Start the task another side handed over (ww peer send): its ID, "
            "codename, description and requirements come from the card."
        ),
    )
    start.add_argument(
        "--description",
        default=None,
        help=(
            "The task in one short line, at most 120 characters, such as "
            "'Add a --quiet flag to the greet command'; ww tasks lists it."
        ),
    )
    start.add_argument(
        "--codename",
        default=None,
        metavar="NAME",
        help=(
            "An optional alias for the task, such as Atlas, that every command "
            "addressing the task accepts in place of its ID."
        ),
    )
    start.add_argument("--mode", action="append", default=[], dest="modes")
    start.add_argument("-a", "--agent", required=True)
    start.add_argument(
        "--branch-strategy",
        dest="branch_naming_strategy",
        default=None,
        metavar="NAME",
        help=(
            "Select a configured Git branch naming strategy for this run "
            "(default: use the workflow/configured default)."
        ),
    )
    start.add_argument(
        "--project",
        default=None,
        metavar="NAME",
        help="Work in this configured project directory instead of the root.",
    )
    start.add_argument(
        "--separate-store",
        action="store_true",
        dest="separate_store",
        help=(
            "Allow --root at a git worktree of a ww project, keeping the task "
            "in that worktree's own store, which ww without --root never reads."
        ),
    )
    start.add_argument(
        "-r",
        "--runtime",
        dest="workflow_runtime",
        default=None,
        choices=tuple(RUNTIME_INSTRUCTIONS),
        help=(
            "Agent orchestration guidance persisted with the run "
            "(default: the project's configured runtime, else single)."
        ),
    )
    start.add_argument(
        "--model", default="auto", help="Model used by the managing session."
    )
    start.add_argument(
        "--reasoning", default="auto", help="Reasoning used by the managing session."
    )

    next_step = subparsers.add_parser(
        "next", parents=[json_and_role], help="Start the next pending step."
    )
    next_step.add_argument("task_id")
    next_step.add_argument(
        "--model", default="auto", help="Model used for this agent-owned item."
    )
    next_step.add_argument(
        "--selected-agent", default=None, help="Agent selected for this assignment."
    )
    next_step.add_argument(
        "--reasoning", default="auto", help="Reasoning used for this agent-owned item."
    )
    next_actions = next_step.add_mutually_exclusive_group()
    next_actions.add_argument(
        "--force",
        action="store_true",
        help=("Skip a failed or interrupted item after operator confirmation."),
    )
    next_actions.add_argument(
        "--retry",
        action="store_true",
        help="Replay an interrupted automatic operation after operator confirmation.",
    )
    next_actions.add_argument(
        "--skip",
        action="store_true",
        help=(
            "Skip the current item, in any state, after operator confirmation: "
            "a step with its own hooks, substeps and assessment, or a hook "
            "alone. Nothing of it runs; --artifact records its result."
        ),
    )
    next_actions.add_argument(
        "--replan",
        action="store_true",
        help=(
            "At a plan_changed stop: take the workflow's new definition from "
            "the first changed item on; rerunning finished items is confirmed."
        ),
    )
    next_actions.add_argument(
        "--keep-plan",
        action="store_true",
        help="At a plan_changed stop: carry on with the run's saved plan.",
    )
    next_step.add_argument(
        "--reason",
        dest="force_reason",
        help=(
            "Required explanation for --force or --skip; retained with the "
            "skipped item."
        ),
    )
    next_step.add_argument(
        "--artifact",
        default=None,
        help=(
            "With --skip: the Markdown result recorded for the skipped item, "
            "such as its artifact from an earlier run."
        ),
    )
    next_step.add_argument(
        "--reassign",
        action="store_true",
        help=(
            "Give the open assignment a new token and dispatch it again; the "
            "worker holding the old token can no longer act."
        ),
    )
    next_step.add_argument(
        "--yes",
        action="store_true",
        help=(
            "Confirm --retry, --force, --skip or --replan without the y/N "
            "prompt. Only for carrying out a decision the operator stated."
        ),
    )
    next_step.add_argument(
        "--outcome", help="Selected outcome for the pending assess step."
    )

    completion = _shared("json", "role", "selection")
    complete = subparsers.add_parser(
        "complete", parents=[completion], help="Complete the current workflow step."
    )
    complete.add_argument("task_id")
    complete.add_argument(
        "--no-dispatch",
        action="store_true",
        help=(
            "With --role manager, do not dispatch the manager's own next step; "
            "the page names the next command instead."
        ),
    )
    complete.add_argument("--variable", action="append", default=[])
    complete.add_argument(
        "--metadata",
        action="append",
        default=[],
        help=(
            "A declared metadata value, as path=value with the path written as "
            "in saves (project_metadata.<path> for a project value)."
        ),
    )
    complete.add_argument(
        "--artifact",
        default=None,
        help="Full Markdown result produced by the step worker.",
    )
    complete.add_argument(
        "--summary",
        default=None,
        help=(
            "One or two sentences for whoever performs the next step; required "
            "for a step."
        ),
    )
    complete.add_argument(
        "--adjustments",
        default=None,
        help=(
            "Changes the operator asked for during this step, in one or two sentences."
        ),
    )
    complete.add_argument(
        "--goto",
        default=None,
        metavar="STEP",
        help=(
            "Send the flow to this step, by its full path, once this one is "
            "done; an assessment branch must declare this goto."
        ),
    )
    complete.add_argument(
        "--branch",
        default=None,
        metavar="NAME",
        help=(
            "Record the artifact of this branch of the parallel step in "
            "progress; the step itself stays in progress."
        ),
    )
    complete.add_argument(
        "--rule-result",
        action="append",
        default=[],
        metavar="JSON",
        help="A verification's verdict on one rule, as a JSON object. Repeatable.",
    )
    complete.add_argument(
        "--rule-results-file",
        default=None,
        metavar="PATH",
        help=(
            "A JSON file holding an array of a verification's verdicts, one "
            "object per rule, as --rule-result takes them; `-` reads it from "
            "standard input."
        ),
    )
    complete.add_argument(
        "--select-rules",
        action="append",
        default=[],
        metavar="STEP=IDS",
        help=(
            "A rule selection's choice for one step: <step>=<id>,<id>; "
            "<step>= selects none. One per step."
        ),
    )
    complete.add_argument(
        "--select-files",
        action="append",
        default=[],
        metavar="STEP=GLOBS",
        help=(
            "In a readonly run, the existing files one step's rules apply to, "
            "each whole: <step>=<glob>,<glob>. At most one per step."
        ),
    )
    feedback = subparsers.add_parser(
        "feedback",
        parents=[_shared("json", "role", "run")],
        help="List candidates, read learnable artifacts, record deductions or prune.",
    )
    feedback.add_argument(
        "feedback_action",
        choices=["list", "get", "sources", "show", "record", "prune"],
        nargs="?",
        default="list",
    )
    feedback.add_argument("task_id", nargs="?")
    feedback.add_argument("--analysis", metavar="PATH")
    feedback.add_argument("--dry-run", action="store_true")
    feedback.add_argument("--keep", action="append", default=[], metavar="POINT-ID")
    debug = subparsers.add_parser(
        "debug",
        parents=[json_output],
        help=(
            "List, show, note or flag the local debug reports about ww itself "
            "(ww.json debug.collect), each written only on the operator's yes. "
            "show prints one as Markdown to hand to ww's developers yourself; "
            "ww sends nothing. note keeps the operator's observation on a "
            "report, task or request; flag records a sensitivity check's verdict."
        ),
    )
    debug.add_argument(
        "debug_action",
        choices=["list", "show", "note", "flag"],
        nargs="?",
        default="list",
    )
    debug.add_argument(
        "record_id",
        nargs="?",
        help="A report ID; for note, also a task ID or a request ID.",
    )
    debug.add_argument(
        "--path",
        action="store_true",
        help="show: print the report file's path instead of its Markdown.",
    )
    debug.add_argument(
        "--summary",
        help=(
            "note: the operator's one-sentence note on how ww behaved, kept "
            "on the target's debug report or with its pending events."
        ),
    )
    debug.add_argument("--detail", help="note: what happened, in full.")
    flag = debug.add_mutually_exclusive_group()
    flag.add_argument(
        "--warning",
        help=(
            "flag: what in the report may not be shared, shown in debug list "
            "and at the top of debug show."
        ),
    )
    flag.add_argument(
        "--clean",
        action="store_true",
        help="flag: the sensitivity check found nothing that may not be shared.",
    )
    workflow_feedback = subparsers.add_parser(
        "workflow-feedback",
        parents=[json_output],
        help=(
            "List or show the feedback records collected about how each "
            "workflow was composed (ww.json feedback.collect); never sent anywhere."
        ),
    )
    workflow_feedback.add_argument(
        "workflow_feedback_action", choices=["list", "show"], nargs="?", default="list"
    )
    workflow_feedback.add_argument("record_id", nargs="?")
    review = subparsers.add_parser(
        "review",
        parents=[json_output],
        help=(
            "Show how much gathered feedback each review skill has not reviewed "
            "yet; done marks a kind reviewed, decline snoozes its suggestion "
            "for the next completed runs."
        ),
    )
    review.add_argument(
        "review_action",
        choices=["status", "done", "decline"],
        nargs="?",
        default="status",
    )
    review.add_argument(
        "review_kind",
        nargs="?",
        choices=list(REVIEW_KINDS),
        help=(
            "debug (ww-debug-report), workflow-feedback (ww-workflow-feedback) "
            "or feedback-candidates (ww-feedback-rules)."
        ),
    )
    interact = subparsers.add_parser(
        "interact",
        parents=[json_and_role],
        help="Record the conversation of an interactive step, or end its interaction.",
    )
    interact.add_argument("task_id")
    interact.add_argument(
        "--transcript",
        default=None,
        metavar="PATH",
        help=(
            "The whole conversation, both sides: lines starting with `Agent:` "
            "or `Operator:`, read from PATH, or from stdin with `-`."
        ),
    )
    interact.add_argument(
        "--operator-said", dest="operator", default=None, help="What the operator said."
    )
    interact.add_argument(
        "--agent-said", dest="agent", default=None, help="What you said or proposed."
    )
    interact.add_argument(
        "--choice",
        default=None,
        help="The option the operator picked: label or number.",
    )
    interact.add_argument(
        "--end",
        action="store_true",
        dest="end_interaction",
        help="The operator said the conversation is finished.",
    )
    interact.add_argument(
        "--pause",
        action="store_true",
        help="The operator said they are done for now; the conversation stays open.",
    )
    interact.add_argument(
        "--await",
        action="store_true",
        dest="await_operator",
        help=(
            "Serve the operator page for the current item stage, wait until the "
            "operator has answered or left, then apply the answers."
        ),
    )
    interactions = subparsers.add_parser(
        "interactions", help="Print the task's whole record of operator interactions."
    )
    interactions.add_argument("task_id")
    fail = subparsers.add_parser(
        "fail",
        parents=[json_and_role],
        help="Mark the current agent-owned workflow step as failed.",
    )
    fail.add_argument("task_id")
    fail.add_argument(
        "--error",
        required=True,
        help="Functional error that prevented the agent-owned work from completing.",
    )

    check = subparsers.add_parser(
        "check",
        parents=[json_output],
        help=(
            "Run the active step's checks now, without completing it; nothing "
            "is recorded."
        ),
    )
    check.add_argument("task_id")
    dispute = subparsers.add_parser(
        "dispute",
        parents=[json_and_role],
        help="Ask the operator to overrule a check that rejected the completion.",
    )
    dispute.add_argument("task_id")
    dispute.add_argument(
        "--rule",
        required=True,
        action="append",
        dest="check_ids",
        metavar="ID",
        help="A rule or check ID the fix page names; repeat for several.",
    )
    dispute.add_argument(
        "--reason",
        required=True,
        help="Why the check is wrong for this change, with the evidence.",
    )
    rule = subparsers.add_parser(
        "rule",
        parents=[json_output],
        help=(
            "Show one rule or check of a task in full, or list the rules of "
            "the step in progress."
        ),
    )
    rule.add_argument("task_id")
    rule.add_argument(
        "rule_id",
        metavar="ID",
        nargs="?",
        default=None,
        help="The rule to show; without it, list the rules of the step in progress.",
    )
    _rules_parser(subparsers, json_output)

    with_run = _shared("json", "role", "run")
    status = subparsers.add_parser(
        "status", parents=[with_run], help="Show a compact current-task summary."
    )
    status.add_argument("task_id")
    wait = subparsers.add_parser(
        "wait",
        parents=[_shared("json")],
        help=(
            "Wait for the headless run of the task's current step, then print "
            "the manager's page."
        ),
    )
    wait.add_argument("task_id")
    launch = subparsers.add_parser(
        "launch",
        parents=[_shared("json")],
        help=(
            "After a headless run ended without completing its step: start the "
            "step's agent again, or give the step back to a session."
        ),
    )
    launch.add_argument("task_id")
    launch.add_argument(
        "--branch",
        default=None,
        metavar="NAME",
        help="The branch of the parallel step in progress to act on.",
    )
    launch_mode = launch.add_mutually_exclusive_group()
    launch_mode.add_argument(
        "--resume",
        action="store_true",
        help="Continue the last run's agent session instead of starting afresh.",
    )
    launch_mode.add_argument(
        "--session",
        action="store_true",
        help=(
            "Stop running the step headless: the manager performs or delegates "
            "it as usual."
        ),
    )
    requirements = subparsers.add_parser(
        "requirements",
        parents=[with_run],
        help="Print the task's recorded requirements and their amendments.",
    )
    requirements.add_argument("task_id")
    handoff = subparsers.add_parser(
        "handoff",
        parents=[_shared("json", "run")],
        help="Print the handoff block of an ended assignment again.",
    )
    handoff.add_argument("task_id")
    handoff.add_argument(
        "--assignment",
        default=None,
        help="The ended assignment's token (default: the most recently ended).",
    )
    amend = subparsers.add_parser(
        "amend",
        parents=[_shared("json", "role")],
        help="Append a timestamped amendment to the task's requirements.",
    )
    amend.add_argument("task_id")
    amend.add_argument(
        "--requirements",
        required=True,
        dest="amendment",
        help=(
            "A short clarification to append; the recorded requirements are "
            "never rewritten."
        ),
    )
    record = subparsers.add_parser(
        "record",
        parents=[_shared("json")],
        help=(
            "Register work done directly, outside any workflow, with the "
            "commits ww finds for it."
        ),
    )
    record.add_argument("task_id")
    record.add_argument(
        "--summary",
        required=True,
        help="What was done, in a sentence or two.",
    )
    instruction = subparsers.add_parser(
        "instruction",
        parents=[with_run],
        help="Show the current detailed workflow instruction.",
    )
    instruction.add_argument("task_id")
    instruction.add_argument(
        "--branch",
        default=None,
        metavar="NAME",
        help="Show the page of this branch of the parallel step in progress.",
    )
    metadata = subparsers.add_parser(
        "metadata", help="Show task or project metadata as JSON."
    )
    metadata.add_argument("task_id", nargs="?")
    metadata.add_argument(
        "--project",
        action="store_true",
        help="Show metadata shared by every task in this project.",
    )

    documents = subparsers.add_parser(
        "documents", help="List the declared documents, their files and last updates."
    )
    documents.add_argument("task_id", nargs="?")

    onboarding = subparsers.add_parser(
        "onboarding",
        parents=[json_output],
        help=(
            "Show how far ww is set up for the operator and this project, or "
            "record a key with --set."
        ),
    )
    onboarding.add_argument(
        "--set",
        dest="assignments",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help=(
            "Record one key; repeatable: explain=true|false, "
            "setup.done=true|false, learned.project=now|<ISO>."
        ),
    )

    _setup_parser(subparsers, json_output)

    run_only = _shared("run")
    items = subparsers.add_parser(
        "items", parents=[run_only], help="List the latest workflow run's items."
    )
    items.add_argument("task_id")
    items.add_argument("--context")
    item = subparsers.add_parser(
        "item", parents=[run_only], help="Show one workflow item as JSON."
    )
    item.add_argument("task_id")
    item.add_argument("--context")
    item.add_argument("--get", dest="get_field")
    item.add_argument("--id", dest="item_id")
    item.add_argument(
        "--by",
        metavar="NAME=VALUE",
        help="Find the item whose custom field has this value.",
    )
    artifacts = subparsers.add_parser(
        "artifacts",
        parents=[run_only],
        help="List one workflow run's artifacts as JSON.",
    )
    artifacts.add_argument("task_id")
    add_item = subparsers.add_parser(
        "add-item",
        parents=[json_and_role],
        help="Register an obligation in the active context.",
    )
    add_item.add_argument("task_id")
    add_item.add_argument("--context")
    add_item.add_argument("--run", dest="run_id")
    add_item.add_argument("--id", required=True)
    add_item.add_argument("--text", required=True, help="The item's wording.")
    add_item.add_argument(
        "--refers-to", metavar="ID", help="The ID of the item this one refers to."
    )
    add_item.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="A custom field of the item; repeat for several.",
    )
    update_item = subparsers.add_parser(
        "update-item",
        parents=[json_and_role],
        help="Update an item of an items context.",
    )
    update_item.add_argument("task_id")
    update_item.add_argument("--context")
    update_item.add_argument("--run", dest="run_id")
    update_item.add_argument("--id", dest="item_id", required=True)
    update_item.add_argument(
        "--text",
        help="New item text; it reopens the item (not resolved, not reported).",
    )
    update_item.add_argument("--notes")
    update_item.add_argument("--refers-to", dest="reference_to_id")
    update_item.add_argument("--actual-solution")
    update_item.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="Set a custom field of the item; repeat for several in one call.",
    )
    remove_item = subparsers.add_parser(
        "remove-item",
        parents=[json_and_role],
        help="Remove an item that no other item refers to.",
    )
    remove_item.add_argument("task_id")
    remove_item.add_argument("--context")
    remove_item.add_argument("--run", dest="run_id")
    remove_item.add_argument("--id", dest="item_id", required=True)
    for command in ("resolve-item", "report-item"):
        transition = subparsers.add_parser(
            command, parents=[json_and_role], help="Record an explicit item transition."
        )
        transition.add_argument("task_id")
        transition.add_argument("--id", dest="item_id", required=True)
        transition.add_argument("--context")
        transition.add_argument("--run", dest="run_id")
        transition.add_argument("--reopen", action="store_true")
        if command == "resolve-item":
            transition.add_argument("--actual-solution")
    add_child = subparsers.add_parser("add-child", help="Add a child task.")
    add_child.add_argument("task_id")
    add_child.add_argument(
        "--id",
        help="Optional child ID; defaults to the configured task ID format.",
    )
    add_child.add_argument("--text", required=True, help="The child's text.")
    add_child.add_argument(
        "--project",
        default=None,
        metavar="NAME",
        help="Run the child in this configured project directory.",
    )
    add_child.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="A custom field of the child; repeat for several.",
    )
    update_child = subparsers.add_parser(
        "update-child", help="Change a child task's text, project, or fields."
    )
    update_child.add_argument("task_id")
    update_child.add_argument("child_id")
    update_child.add_argument("--text", help="The child's new text.")
    update_child.add_argument(
        "--project",
        default=None,
        metavar="NAME",
        help="Run the child in this configured project directory.",
    )
    update_child.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help=(
            "Set a custom field of the child; allowed at any time. Fields can "
            "record launch settings (workflow, runtime, model, reasoning, agent) "
            "that a stage's start_child reads."
        ),
    )
    start_child = subparsers.add_parser(
        "start-child", parents=[json_output], help="Start one child task."
    )
    start_child.add_argument("parent_task_id")
    start_child.add_argument("child_id")
    start_child.add_argument(
        "--workflow",
        dest="workflow_name",
        help="Child workflow (default: the parent's configured child workflow).",
    )
    start_child.add_argument(
        "-r",
        "--runtime",
        dest="workflow_runtime",
        choices=tuple(RUNTIME_INSTRUCTIONS),
        help="Child runtime (default: inherit the parent's runtime).",
    )
    start_child.add_argument(
        "-a",
        "--agent",
        help="Child agent (default: inherit the parent's agent).",
    )
    start_child.add_argument(
        "--model", help="Child session model (default: inherit the parent's model)."
    )
    start_child.add_argument(
        "--reasoning",
        help=(
            "Child session reasoning (default: inherit; changing the model "
            "without reasoning resets it to auto)."
        ),
    )
    reset = subparsers.add_parser(
        "reset", parents=[json_output], help="Delete a task's state and artifacts."
    )
    reset.add_argument("task_id")
    reset.add_argument(
        "--yes",
        action="store_true",
        help="Confirm deletion of the task workspace.",
    )
    subparsers.add_parser(
        "cleanup", parents=[json_output], help="Remove inactive ww lock sidecar files."
    )
    _config_parser(subparsers, json_output)
    _peer_parser(subparsers, json_output)
    adopt = subparsers.add_parser(
        "adopt",
        parents=[json_output],
        help=(
            "Take over another side's run at a commit you reviewed: a new run "
            "here, on a branch at that commit, compiled from this side's "
            "configuration."
        ),
    )
    adopt.add_argument("task_id", metavar="SIDE/TASK/RUN")
    adopt.add_argument("--commit", required=True, metavar="SHA")
    adopt.add_argument(
        "--branch", default=None, help="The sandbox run's branch, if not recorded."
    )
    adopt.add_argument(
        "--from",
        dest="remote",
        default=None,
        metavar="REMOTE",
        help="The remote holding that branch (default: the first branch source).",
    )
    adopt.add_argument(
        "-w",
        "--workflow",
        default=None,
        help="Run another workflow this side defines (default: the sandbox run's).",
    )
    adopt.add_argument("-a", "--agent", required=True)
    adopt.add_argument(
        "--yes",
        action="store_true",
        help="Confirm that this side will run the adopted code.",
    )
    updates = subparsers.add_parser(
        "updates",
        parents=[json_output],
        help="Show available ww updates from Git or PyPI.",
    )
    updates.add_argument(
        "--now",
        action="store_true",
        help="Look again now instead of waiting for the next scheduled check.",
    )
    _migrate_parser(subparsers, json_output)
    upgrade = subparsers.add_parser(
        "upgrade", help="Upgrade ww through its installer or editable Git checkout."
    )
    upgrade.add_argument(
        "--pre",
        action="store_true",
        help="Allow prereleases; automatic for installed prerelease versions.",
    )
    upgrade.add_argument(
        "--force",
        action="store_true",
        help=(
            "Install a new major version even while this project holds "
            "configuration or open runs it no longer reads."
        ),
    )
    hook = subparsers.add_parser(
        "hook",
        help=(
            "Answer an agent hook, or install, remove, or show ww's hooks for "
            "one agent."
        ),
    )
    hook.add_argument("hook_action", choices=(*HOOK_EVENTS, *HOOK_SETUP_ACTIONS))
    hook.add_argument(
        "--agent",
        required=True,
        help="The agent, as --agent names it for start: "
        + ", ".join(agent.name for agent in hook_agents(builtin_agents()))
        + ", or an extension's agent.",
    )
    hook.add_argument(
        "--local",
        action="store_true",
        help=(
            "Use the agent's project file kept out of version control "
            f"({_LOCAL_HOOK_FILES})."
        ),
    )
    return parser


def _document(value: str) -> str:
    """A document name, with an optional ``#section``."""
    name = value.partition("#")[0]
    if name not in DOCUMENTS:
        raise argparse.ArgumentTypeError(
            f"invalid choice: {name!r} (choose from {', '.join(DOCUMENTS)})"
        )
    return value


def _migrate_parser(
    subparsers: argparse._SubParsersAction[_Parser],
    json_output: _Parser,
) -> None:
    """``migrate``: bring configuration files, or stored tasks, up to date."""
    migrate = subparsers.add_parser(
        "migrate",
        parents=[json_output],
        help=(
            "Bring the configuration files up to date with ww's deprecations "
            "and removals, or with --tasks the stored task state. A dry run "
            "unless --apply."
        ),
    )
    mode = migrate.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Write the changes, then list what is left to change by hand.",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help=(
            "Change nothing; exit 1 while a removed construct is left (with "
            "--deprecations, while any construct is)."
        ),
    )
    migrate.add_argument(
        "--deprecations",
        action="store_true",
        help="With --check, fail on deprecated constructs too.",
    )
    migrate.add_argument(
        "--choose",
        action="append",
        default=[],
        metavar="MIGRATION=OPTION",
        help=(
            "The option to apply for a migration that has several; repeat for "
            "more. At a terminal, --apply asks for the ones not given."
        ),
    )
    migrate.add_argument(
        "--tasks",
        action="store_true",
        help=(
            "Rewrite every stored task's state in the current format instead, "
            "after copying it to .ww/backups/ (with --apply)."
        ),
    )


def _features_parser(
    subparsers: argparse._SubParsersAction[_Parser],
    json_output: _Parser,
) -> None:
    """``features``: the feature maps index, one map, a check, the template."""
    features = subparsers.add_parser(
        "features",
        parents=[json_output],
        help=(
            "List the project's feature maps (where each feature's code lives); "
            "`lookup`, `show NAME`, `changed [TASK]`, `stale`, `check` or "
            "`template`."
        ),
    )
    actions = features.add_subparsers(dest="features_action")
    after = _Parser(add_help=False)
    after.add_argument(
        "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS
    )
    lookup = actions.add_parser(
        "lookup",
        parents=[after],
        help=(
            "Find the maps for a name, an alias, words of a summary, a path or "
            "path#Name, with pointers that no longer resolve and staleness."
        ),
    )
    lookup.add_argument("query", nargs="+", metavar="QUERY")
    changed = actions.add_parser(
        "changed",
        parents=[after],
        help=(
            "The maps a task's run changes touch, and changed files no map "
            "covers; without a task, the checkout's uncommitted changes."
        ),
    )
    changed.add_argument("task", nargs="?", metavar="TASK")
    actions.add_parser(
        "stale",
        parents=[after],
        help="List the maps whose files changed in commits since the map did.",
    )
    show = actions.add_parser(
        "show",
        parents=[after],
        help="Print one map, with any pointer that no longer resolves.",
    )
    show.add_argument("feature_name", metavar="NAME")
    actions.add_parser(
        "check",
        parents=[after],
        help=("Check every map's shape and pointers; exits non-zero on a problem."),
    )
    actions.add_parser(
        "template", help="Print a commented map to start a new one from."
    )


def _config_parser(
    subparsers: argparse._SubParsersAction[_Parser],
    json_output: _Parser,
) -> None:
    """``config refresh`` and ``config prune``: the configuration tasks read."""
    config = subparsers.add_parser(
        "config",
        parents=[json_output],
        help="Manage the committed configuration tasks read in a Git project.",
    )
    actions = config.add_subparsers(dest="config_action", required=True)
    after = _Parser(add_help=False)
    after.add_argument(
        "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS
    )
    refresh = actions.add_parser(
        "refresh",
        parents=[after],
        help=(
            "Move a task to the configuration its ref holds now; the next "
            "`next` compares its plan with it."
        ),
    )
    refresh.add_argument("task_id")
    actions.add_parser(
        "prune",
        parents=[after],
        help="Remove configuration snapshots no open task reads.",
    )


def _peer_parser(
    subparsers: argparse._SubParsersAction[_Parser],
    json_output: _Parser,
) -> None:
    """``peer add``, ``peer list`` and ``peer remove``: stores ww may read."""
    peer = subparsers.add_parser(
        "peer",
        parents=[json_output],
        help=(
            "Manage the other sides' state stores, such as an agbox "
            "sandbox's, that ww reads but never writes (ww.local.json)."
        ),
    )
    actions = peer.add_subparsers(dest="peer_action", required=True)
    after = _Parser(add_help=False)
    after.add_argument(
        "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS
    )
    add = actions.add_parser(
        "add",
        parents=[after],
        help="Let ww read another side's state store, by its side id.",
    )
    add.add_argument("side", metavar="SIDE", help='The side id, e.g. "agbox:shop".')
    add.add_argument(
        "state", type=Path, metavar="PATH", help="The directory of its store."
    )
    add.add_argument(
        "--cards",
        type=Path,
        default=None,
        metavar="DIR",
        help="Where `ww peer send` writes task cards for that side.",
    )
    actions.add_parser("list", parents=[after], help="List the configured peers.")
    send = actions.add_parser(
        "send",
        parents=[after],
        help="Hand a task to a side: write its task card to that side's cards folder.",
    )
    send.add_argument("task_id", metavar="TASK")
    send.add_argument("side", metavar="SIDE")
    actions.add_parser(
        "isolate",
        parents=[after],
        help=(
            "Mark this checkout no longer shared with a sandbox: drop `sandbox` "
            "from ww.local.json and mark every open run untrusted."
        ),
    )
    trust = actions.add_parser(
        "trust",
        parents=[after],
        help=(
            "Accept a task whose state was changed outside ww, or that was open "
            "while the checkout was shared."
        ),
    )
    trust.add_argument("task_id", metavar="TASK")
    trust.add_argument(
        "--yes", action="store_true", help="Confirm you looked at the run."
    )
    remove = actions.add_parser(
        "remove", parents=[after], help="Stop reading a side's state store."
    )
    remove.add_argument("side", metavar="SIDE")


def _setup_parser(
    subparsers: argparse._SubParsersAction[_Parser],
    json_output: _Parser,
) -> None:
    """``setup apply`` and ``setup update``: place or change configuration."""
    setup = subparsers.add_parser(
        "setup",
        parents=[json_output],
        help="Place configuration a setup skill proposes, after asking.",
    )
    actions = setup.add_subparsers(dest="setup_action", required=True)
    after = _Parser(add_help=False)
    after.add_argument(
        "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS
    )
    apply = actions.add_parser(
        "apply",
        parents=[after],
        help=(
            "Validate a YAML fragment (workflows, modes, profiles, documents, "
            "handlers, hooks, rules, settings) and write it to ww-setup.yaml "
            "(--for team) or ww-setup.local.yaml (--for me)."
        ),
    )
    apply.add_argument("fragment", type=Path, metavar="FILE")
    apply.add_argument(
        "--for",
        dest="audience",
        required=True,
        choices=("me", "team"),
        help="me: local files kept out of Git; team: files shared in the repo.",
    )
    apply.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and show the change, then put every file back.",
    )
    apply.add_argument(
        "--inspect",
        metavar="WORKFLOW",
        help=(
            "With --dry-run, also compile this workflow as the change would "
            "leave it and print its execution plan (needs --agent)."
        ),
    )
    apply.add_argument("--agent", help="The agent the inspected plan is compiled for.")
    apply.add_argument(
        "--yes",
        action="store_true",
        help="Write without the y/N prompt, on the operator's word.",
    )
    update = actions.add_parser(
        "update",
        parents=[after],
        help=(
            "Replace one workflow the configuration already defines, in the "
            "file where it is written, with the one workflow a YAML fragment "
            "holds; unrelated lines stay."
        ),
    )
    update.add_argument("workflow", metavar="NAME")
    update.add_argument("fragment", type=Path, metavar="FILE")
    update.add_argument(
        "--level",
        choices=("local", "project", "global"),
        help=(
            "Edit the definition at this level; refused when a higher level "
            "hides it. Without it, the definition in force is edited."
        ),
    )
    update.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and show the change, then put every file back.",
    )
    update.add_argument(
        "--inspect",
        metavar="WORKFLOW",
        help=(
            "With --dry-run, also compile this workflow as the change would "
            "leave it and print its execution plan (needs --agent)."
        ),
    )
    update.add_argument("--agent", help="The agent the inspected plan is compiled for.")
    update.add_argument(
        "--yes",
        action="store_true",
        help="Write without the y/N prompt, on the operator's word.",
    )


def _rules_parser(
    subparsers: argparse._SubParsersAction[_Parser],
    json_output: _Parser,
) -> None:
    """``rules``: list, prune and revoke, and the validated writes the skill uses."""
    rules = subparsers.add_parser(
        "rules",
        parents=[json_output],
        help=(
            "List the rule groups with their filters and rules; its actions "
            "prune the store, revoke a check, and write rule files and groups."
        ),
    )
    actions = rules.add_subparsers(dest="rules_action", required=False)
    # ``--json`` after the action; SUPPRESS keeps one given before it.
    after = _Parser(add_help=False)
    after.add_argument(
        "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS
    )
    prune = actions.add_parser(
        "prune",
        parents=[after],
        help="Delete orphan rule-automation store entries after asking.",
    )
    prune.add_argument(
        "--yes",
        action="store_true",
        help="Delete without the y/N prompt, on the operator's word.",
    )
    revoke = actions.add_parser(
        "revoke",
        parents=[after],
        help=(
            "Reject a converted or proposed store check and the rules it "
            "covers, after asking; they are judged from then on."
        ),
    )
    revoke.add_argument("check_name", metavar="CHECK")
    revoke.add_argument(
        "--reason", default=None, help="Why the check is revoked; recorded."
    )
    revoke.add_argument(
        "--yes",
        action="store_true",
        help="Revoke without the y/N prompt, on the operator's word.",
    )
    candidates = actions.add_parser(
        "candidates",
        parents=[after],
        help=(
            "List the judged rules the rule selection in progress chooses "
            "among, for each step it chooses for."
        ),
    )
    candidates.add_argument("task_id", metavar="TASK")
    actions.add_parser(
        "stats",
        parents=[after],
        help=(
            "List every declared rule with the checkout's local counters, "
            "the most failing first; rules never applied are marked."
        ),
    )
    run = actions.add_parser(
        "run",
        parents=[after],
        help=(
            "Apply rule groups to the code now, outside any workflow: run "
            "their checks over the branch's changes, or --files, and list the "
            "rules without one for the agent to judge. Changes nothing."
        ),
    )
    run.add_argument(
        "groups",
        nargs="*",
        metavar="GROUP",
        help="The rule groups to apply (default: every group).",
    )
    run.add_argument(
        "--files",
        action="append",
        default=[],
        metavar="GLOB",
        help=(
            "Check the existing files matching this glob, relative to the "
            "checkout, each whole, instead of the branch's changes; repeatable."
        ),
    )
    dry_run = _Parser(add_help=False)
    dry_run.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate the write and report it, then put every file back.",
    )
    convert = actions.add_parser(
        "convert",
        parents=[after],
        help=(
            "Record an approved check in the rule-automation store, covering "
            "the rules named, after showing it and asking."
        ),
    )
    convert.add_argument("check_name", metavar="CHECK")
    convert.add_argument(
        "--covers",
        nargs="+",
        required=True,
        metavar="RULE",
        help="The IDs of the rules the check covers, as `rules` lists them.",
    )
    convert_command = convert.add_mutually_exclusive_group(required=True)
    convert_command.add_argument("--check-shell", metavar="SCRIPT", default=None)
    convert_command.add_argument(
        CHECK_ARGV,
        nargs="+",
        metavar="ARG",
        default=None,
        help=(
            "The check's command as argv; write `--check-argv -- <arg>...`, "
            "last, when an argument starts with `-`."
        ),
    )
    convert.add_argument(
        "--assert",
        dest="assertion",
        action="append",
        metavar="empty|equals:VALUE",
        help="A condition the check's output must meet; repeat for several.",
    )
    convert.add_argument(
        "--config",
        nargs="+",
        default=[],
        metavar="PATH",
        help=(
            "The project files holding the check's logic; the check runs only "
            "where they all exist."
        ),
    )
    convert.add_argument(
        "--proven",
        action="store_true",
        help="The check failed on a deliberate violation and passed otherwise.",
    )
    convert.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be recorded and change nothing.",
    )
    convert.add_argument(
        "--yes",
        action="store_true",
        help="Record without the y/N prompt, on the operator's word.",
    )
    decline = actions.add_parser(
        "decline",
        parents=[after],
        help=(
            "Record rules as not convertible, after asking: judged from then "
            "on and never proposed for scriptizing again."
        ),
    )
    decline.add_argument("rule_ids", nargs="+", metavar="RULE")
    decline.add_argument("--reason", required=True, help="Why; recorded.")
    decline.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be recorded and change nothing.",
    )
    decline.add_argument(
        "--yes",
        action="store_true",
        help="Record without the y/N prompt, on the operator's word.",
    )
    add = actions.add_parser(
        "add",
        parents=[dry_run],
        help=(
            "Add a rule file to a group (`add <group> --text`), or a new root "
            "group (`add --group <name> --dir <path>`)."
        ),
    )
    add.add_argument("group_name", nargs="?", metavar="GROUP")
    add.add_argument("--text", help="The rule: one imperative sentence, then its body.")
    add.add_argument("--paths", nargs="+", metavar="GLOB", default=None)
    _contains_options(add)
    command = add.add_mutually_exclusive_group()
    command.add_argument("--check-shell", metavar="SCRIPT", default=None)
    command.add_argument(
        CHECK_ARGV,
        nargs="+",
        metavar="ARG",
        default=None,
        help=(
            "The check's command as argv; write `--check-argv -- <arg>...`, "
            "last, when an argument starts with `-`."
        ),
    )
    add.add_argument(
        "--assert",
        dest="assertion",
        action="append",
        metavar="empty|equals:VALUE",
        help="A condition the check's output must meet; repeat for several.",
    )
    add.add_argument("--id", dest="stem", metavar="STEM", default=None)
    add.add_argument("--group", dest="new_group", metavar="NAME", default=None)
    add.add_argument(
        "--dir",
        dest="directory",
        type=Path,
        default=None,
        help=(
            "A new group's directory; with GROUP, where the rule file goes "
            "instead of the group's directory or beside its last file."
        ),
    )
    _filter_options(add)
    edit = actions.add_parser(
        "edit",
        parents=[dry_run],
        help="Replace a rule file's body or globs; the rest is kept.",
    )
    edit.add_argument("rule_id", metavar="ID")
    edit.add_argument("--text", default=None)
    edit.add_argument("--paths", nargs="+", metavar="GLOB", default=None)
    _contains_options(edit)
    move = actions.add_parser(
        "move",
        parents=[dry_run],
        help="Move a rule file into another group's directory.",
    )
    move.add_argument("rule_id", metavar="ID")
    move.add_argument("target_group", metavar="GROUP")
    filters = actions.add_parser(
        "filter",
        parents=[dry_run],
        help="Set the workflows and steps a group in ww-rules.yaml applies to.",
    )
    filters.add_argument("group_name", metavar="GROUP")
    _filter_options(filters)
    filters.add_argument(
        "--all-workflows",
        action="store_true",
        help="Remove the workflows filter: every workflow.",
    )
    filters.add_argument(
        "--all-steps", action="store_true", help="Remove the steps filter: every step."
    )
    promote = actions.add_parser(
        "promote",
        parents=[dry_run],
        help=(
            "Copy an approved store check into the `check` of every rule file "
            "it covers, and remove it from the store."
        ),
    )
    promote.add_argument("check_name", metavar="CHECK")


def _contains_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--contains-in-file",
        nargs="+",
        metavar="TEXT",
        default=None,
        help="Apply only to files whose text holds any of these strings (plain).",
    )
    parser.add_argument(
        "--contains-in-diff",
        nargs="+",
        metavar="TEXT",
        default=None,
        help=(
            "Apply only to files whose lines changed by the step, added or "
            "removed, hold any of these strings (plain)."
        ),
    )


def _filter_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--workflows",
        nargs="*",
        metavar="NAME",
        default=None,
        help=(
            "Only these workflows; '*' for all; with no name, none (only where "
            "a step names it)."
        ),
    )
    parser.add_argument(
        "--steps",
        nargs="*",
        metavar="NAME",
        default=None,
        help=(
            "Only these steps; '*' for all; with no name, none (only where a "
            "step names it)."
        ),
    )


def _variables(values: list[str]) -> tuple[tuple[str, str], ...]:
    return _named_values(values, "--variable")


def _metadata_values(values: list[str]) -> tuple[tuple[str, str], ...]:
    return _named_values(values, "--metadata")


def _named_values(values: list[str], option: str) -> tuple[tuple[str, str], ...]:
    parsed = []
    for value in values:
        name, separator, item = value.partition("=")
        if not separator or not name or not item:
            raise StateError(f"{option} must use name=value")
        parsed.append((name, item))
    return tuple(parsed)
