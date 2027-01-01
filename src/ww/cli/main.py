# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point: parse arguments, run one service command, render and log it."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import uuid
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

from ww import rule_conversion, rule_writes, setup_apply, workflow_update
from ww.actions import PlannedAction, actions
from ww.adoption import adopt, plan_adoption
from ww.agents import HOOK_EVENTS, Agent, AgentRegistry, HookPayload
from ww.builtin_workflows import is_builtin
from ww.config import load_configuration
from ww.config.composition import compose_configuration
from ww.config_files import (
    SETTINGS_FILE,
    WORKFLOWS_FILE,
    display_path,
    staged_files,
)
from ww.config_snapshots import GIT_EXTENSION, ConfigSnapshots, ConfigSource
from ww.config_writes import FileWrite
from ww.debug_reports import DebugReport, reports_path
from ww.defaults import PROJECT_LAUNCHER
from ww.design_docs import read_design_document
from ww.direct_work import SHORT_SHA
from ww.errors import (
    UNREADABLE_TASK_ADVICE,
    AlteredTaskError,
    StateError,
    UnreadableTaskError,
    WwError,
)
from ww.executable import printed_executable, project_command, ww_command
from ww.execution_models import ExecutionState
from ww.extensions import ExtensionContext, ExtensionRegistry
from ww.feature_map_steps import falls_back
from ww.headless import LAUNCH_VARIABLE
from ww.hooks import (
    answer_hook,
    hook_snippet,
    hooks_file,
    install_hooks,
    is_project_root,
    registered_elsewhere,
    uninstall_hooks,
)
from ww.inspect import inspect_checkout, render_markdown
from ww.instructions import Instruction
from ww.instructions.handoff import handoff_markdown
from ww.items import WorkItem
from ww.migrations.config.project import project_findings
from ww.onboarding import Onboarding, render_onboarding
from ww.operator_ui import run_operator_page
from ww.operator_ui.server import operator_wait_seconds
from ww.output import (
    render,
    render_initialization,
    render_initialization_welcome,
    render_item_update,
    render_plan,
    render_reset,
    render_status,
)
from ww.output_adapters.branch_pages import render_branch_page, render_branch_recorded
from ww.output_adapters.markdown import render_step_rules
from ww.output_adapters.rule_pages import (
    render_check_preview,
    render_convert_preview,
    render_decline_preview,
    render_orphans,
    render_revoke_preview,
    render_revoked,
    render_rule_candidates,
    render_rule_stats,
    render_rule_view,
    render_rules_listing,
)
from ww.peer_records import (
    PeerRecords,
    notes,
    peer_debug_report,
    peer_debug_reports,
    peer_documents,
    peer_feedback,
    peer_feedback_record,
    read_peer_task_usage,
    read_peer_usage,
    records_json,
)
from ww.peer_tasks import (
    find_peer_task,
    read_peer_task,
    read_peer_tasks,
    render_peer_status,
)
from ww.plan import (
    PlanCompilationOptions,
    WorkflowPlan,
    compile_for_any_agent,
    compile_workflow_plan,
)
from ww.project_config import ProjectConfig, compose_settings, load_project_config
from ww.reviews import KINDS as REVIEW_KINDS
from ww.reviews import SNOOZE_RUNS
from ww.reviews import render_status as render_review_status
from ww.rule_disputes import DisputeLog
from ww.rule_runs import checkout_directory, render_rule_run, run_rules
from ww.rule_stats import RuleStatsStore, never_applied_rules
from ww.rule_store import (
    CheckSpec,
    RuleAutomation,
    RuleStore,
    parse_command,
)
from ww.rule_verification import revoke_check
from ww.rule_views import (
    declared_hashes,
    orphans,
    prune,
    rule_stats_listing,
    rules_listing,
)
from ww.run_reports import FEEDBACK, listing, render_listing, render_record
from ww.service import WorkflowService
from ww.session_work import begin_session, register_session_commits
from ww.sides import (
    Peer,
    configured_peers,
    foreign_refusal,
    peer_reference,
    peer_refusal,
    record_side,
    shared_mode,
    shared_warning,
    split_peer_reference,
    store_refusal,
)
from ww.skill_export import (
    ExportedWorkflow,
    SkillDirectory,
    export_skills,
)
from ww.state_directory import (
    STATE_VARIABLE,
    check_state_directory,
    holds_state,
    left_behind,
    listed_by_git,
    prepare_state_directory,
    state_directory,
)
from ww.storage import Storage
from ww.storage_adapters import FileTaskStorageAdapter
from ww.storage_adapters.base import TaskMetadata
from ww.task_cards import read_card
from ww.task_codenames import resolve_task
from ww.task_ids import EXPLICIT_TASK_FORMAT, bare_request_id
from ww.task_list import (
    peer_notes,
    render_task_rows,
    task_ids_in_order,
    task_rows,
    with_peer_rows,
)
from ww.untrusted_runs import ALLOWED_COMMANDS, clear_marks, untrusted_refusal
from ww.upgrade import upgrade
from ww.usage import (
    UsageStore,
    note_run,
    project_collector,
    render_overview,
    render_task_usage,
    task_usage,
    usage_overview,
)
from ww.visualize import serve_visualizer
from ww.workflow_config import (
    ALL,
    ALL_NAMES,
    NameFilter,
    RuleDefinition,
    WorkflowConfiguration,
    delegation_requests,
    every_step,
)

from .agent_checks import render_agent_checks
from .audit import _log_record
from .catalogs import (
    _catalog_agents,
    _catalog_extensions,
    _catalog_modes,
    _catalog_projects,
    _catalog_runtimes,
    _catalog_workflows,
)
from .discover import render_discover, render_handlers
from .features import FeaturesRequest, features
from .initialization import (
    _finish_initialization,
    _initialization_options,
    _link_agent_instructions,
    install_agent_hooks,
    install_agent_permissions,
    installed_skill_directories,
)
from .lookup import render_lookup
from .migrate import migrate_command
from .parser import _metadata_values, _named_values, _variables, build_parser
from .peers import run_peer_command
from .prompts import (
    _confirm_force_next,
    confirm_interrupted_retry,
    confirm_operator,
)
from .terminal_run import run_terminal
from .updates import announce, render_updates

_MANAGER_ONLY_COMMANDS = frozenset({"start", "next"})
# What an agent ww started headless never runs: it is a worker for one step.
_HEADLESS_REFUSED_COMMANDS = frozenset(
    {"start", "run", "next", "wait", "launch", "start-child", "reset"}
)
# Discovery, linting, and planning are side-effect free: no task state, artifacts,
# commands, or execution-log records are created.
_READ_ONLY_COMMANDS = frozenset(
    {
        "discover",
        "docs",
        "inspect",
        "lookup",
        "lint",
        "plan",
        "documents",
        "interactions",
        "updates",
        "check",
        "rule",
        "requirements",
        "handoff",
        "workflow-feedback",
        "visualize",
        "tasks",
        # It writes only token usage, never task state.
        "usage",
        "features",
    }
)
# Commands that edit ww's configuration, or read none of it, read the
# checkout: an edit is made there and committed, and the rest need no Git.
_CHECKOUT_CONFIG_COMMANDS = frozenset(
    {
        "init",
        "lint",
        "setup",
        "onboarding",
        "inspect",
        "docs",
        "runtimes",
        "agents",
        "updates",
        "upgrade",
        # It edits the checkout's files, never a commit's snapshot.
        "migrate",
        # It follows the configuration as it is edited.
        "visualize",
        # It reads only the task store.
        "tasks",
        "usage",
        # Maps and their setting are the checkout's files.
        "features",
        # It edits ww.local.json, which no commit holds.
        "peer",
    }
)
# Commands after which the agents' logs hold a finished step's tokens.
_USAGE_COMMANDS = frozenset({"complete", "fail", "record"})
# Commands that may open a task run, whose starting facts usage records.
_RUN_COMMANDS = frozenset({"start", "run", "next", "start-child", "adopt"})
# Commands after which a run may have ended or moved to another commit, so a
# configuration snapshot may no longer be read by anyone.
_PRUNING_COMMANDS = frozenset({"run", "next", "complete", "reset", "cleanup", "config"})
# Commands whose stdout is consumed by a program rather than read, whether or
# not ``--json`` was passed. An update notice goes to stderr for these, so it
# never lands in the middle of a document someone is parsing.
_MACHINE_READABLE_COMMANDS = frozenset(
    {
        "add-child",
        "add-item",
        "agents",
        "artifacts",
        "documents",
        "extension",
        "extensions",
        "item",
        "items",
        "metadata",
        "modes",
        "projects",
        "remove-item",
        "runtimes",
        "update-child",
        "workflows",
    }
)


@dataclass(frozen=True)
class _Context:
    args: argparse.Namespace
    storage: Storage
    extensions: ExtensionRegistry
    service: WorkflowService
    # Other sides' stores this checkout reads, never writes (``ww.local.json``).
    peers: tuple[Peer, ...] = ()

    @property
    def task_id(self) -> str:
        return cast(str, self.args.task_id)


@dataclass(frozen=True)
class _Outcome:
    """What one command printed and what its audit record should say."""

    text: str
    workflow: str | None = None
    task_id: str | None = None
    error: str | None = None
    exit_code: int = 0


def _json(value: object) -> str:
    return json.dumps(value, indent=2) + "\n"


def _instruction_outcome(
    instruction: Instruction, json_output: bool, *, completing: bool = False
) -> _Outcome:
    failed = instruction.status in {"failed", "interrupted"}
    repairing = completing and instruction.handler_repair is not None
    # A rejected completion exits non-zero too, so the worker reads the page;
    # showing the fix page again later is no failure of that command.
    rejected = completing and instruction.fix_required is not None and not failed
    return _Outcome(
        render(instruction, json_output) + "\n",
        instruction.workflow,
        instruction.task_id,
        error=(
            instruction.error
            if failed or repairing
            else _rejection(instruction)
            if rejected
            else None
        ),
        exit_code=1 if failed or rejected or repairing else 0,
    )


def _rejection(instruction: Instruction) -> str:
    fix = instruction.fix_required
    assert fix is not None
    return (
        "completion rejected: "
        + ", ".join(failure.id for failure in fix.failures)
        + " failed"
    )


def _init(context: _Context) -> _Outcome:
    welcome = render_initialization_welcome(context.args.json_output)
    if welcome:
        if (
            sys.stdout.isatty()
            and "NO_COLOR" not in os.environ
            and os.environ.get("TERM") != "dumb"
        ):
            welcome = f"\033[36m{welcome}\033[0m"
        sys.stdout.write(welcome)
        sys.stdout.flush()
        print(f"Setting up ww in: {context.storage.root}\n", flush=True)
    workflows, project_config, ignore_runtime, skill_installs = _initialization_options(
        context.storage, context.args
    )
    result = context.service.initialize(
        workflows=workflows,
        project_config=project_config,
        ignore_runtime=ignore_runtime,
        skill_installs=skill_installs,
    )
    if context.args.link_instructions:
        result = _link_agent_instructions(context.storage, result)
    result = install_agent_hooks(context.storage, context.args, result)
    result = install_agent_permissions(context.storage, context.args, result)
    result = _finish_initialization(
        context.storage,
        result,
        shown=not context.args.json_output,
        force=context.args.force,
    )
    return _Outcome(render_initialization(result, context.args.json_output) + "\n")


def _plan(context: _Context) -> _Outcome:
    args = context.args
    plan = compile_workflow_plan(
        load_configuration(context.storage.config_path, context.extensions),
        context.storage.root,
        args.workflow,
        args.agent,
        args.task_id,
        context.extensions,
        PlanCompilationOptions(task_id=args.task_id, project=args.project),
        context.extensions.config,
    )
    rendered = render_plan(plan, args.json_output)
    if not args.json_output:
        rendered += f"\n{_configuration_files(context.storage, context.extensions)}"
    return _Outcome(rendered)


def _agents(context: _Context) -> _Outcome:
    if not context.args.check:
        if context.args.names:
            raise StateError("agent names are taken only with --check")
        return _Outcome(_catalog_agents(context.extensions) + "\n")
    text, ok = render_agent_checks(
        context.storage, context.extensions, context.args.names
    )
    return _Outcome(text, exit_code=0 if ok else 1)


def _export_skills(context: _Context) -> _Outcome:
    """Write one ``ww-start-<workflow>`` skill per workflow ``discover`` lists."""
    storage, extensions = context.storage, context.extensions
    configuration = load_configuration(storage.config_path, extensions)
    known = AgentRegistry.of(extensions).known()
    directories = []
    for directory in installed_skill_directories(storage):
        readers = {
            agent.name
            for agent in known
            if agent.layout is not None and agent.layout.directory == directory
        }
        agent = next(iter(readers)) if len(readers) == 1 else None
        directories.append(SkillDirectory(directory, agent))
    result = export_skills(
        storage.root,
        tuple(directories),
        tuple(
            ExportedWorkflow(
                workflow.name,
                workflow.description,
                auto_runtime=bool(delegation_requests(workflow)),
            )
            for workflow in configuration.workflows
            if not workflow.manual and not is_builtin(workflow)
        ),
        tuple(agent.name for agent in known),
        command=ww_command(),
        explicit_task_id=extensions.task_format() == EXPLICIT_TASK_FORMAT,
    )
    return _Outcome(result.render())


def _lint(context: _Context) -> _Outcome:
    configuration = load_configuration(context.storage.config_path, context.extensions)
    for project in context.extensions.config.projects:
        context.extensions.validate_configuration(project.name)
    plans = tuple(
        _compile_for_lint(context, configuration, workflow.name)
        for workflow in configuration.workflows
    )
    # Deprecated configuration is listed from the files themselves, with
    # what ``ww migrate`` can fix, rather than from loading's notices.
    deprecations = _deprecations(context, configuration)
    notices = "".join(
        f"Notice: {notice}\n"
        for notice in (
            *compose_configuration(context.storage.config_path).notices,
            # Deprecated API use of the extensions the workflows loaded.
            *context.extensions.notices,
        )
        if not notice.startswith(_DEPRECATED)
    )
    return _Outcome(
        f"{WORKFLOWS_FILE} is valid.\n"
        f"{_configuration_files(context.storage, context.extensions)}"
        f"{notices}"
        f"{deprecations}"
        f"{_launcher_warning(context.storage.root)}"
        f"{_retired_workflow_warning(context.extensions.config)}"
        f"{_unrecorded_namespace_warning(plans, context.extensions)}"
        f"{_feature_maps_lint(plans, context.extensions.config)}"
        f"{_rules_summary(configuration)}"
        f"{_rule_store_summary(RuleStore(context.storage.root), configuration)}"
        f"{_unscriptized_warning(RuleStore(context.storage.root), configuration)}"
        f"{_unscoped_hint(RuleStore(context.storage.root), configuration)}"
        f"{_never_applied_hint(RuleStatsStore(context.storage), configuration)}"
        f"{_disputes_summary(DisputeLog(context.storage.root))}"
    )


def _feature_maps_lint(plans: tuple[WorkflowPlan, ...], config: ProjectConfig) -> str:
    """What the feature maps mean for each workflow, while the project keeps
    them: a setting no agent acts on, and who brings the maps up to date."""
    if not config.feature_maps:
        return ""
    lines = [
        f"Warning: step {item.step!r} of workflow {plan.workflow!r} sets {name}, "
        "but no agent performs it, so it has no effect.\n"
        for plan in plans
        for item in plan.items
        if item.phase == "step" and item.owner != "agent"
        for name in ("read_feature_maps", "write_feature_maps")
        if getattr(item, name)
    ]
    lines += [
        f"Note: workflow {plan.workflow!r} has no write_feature_maps step; each "
        "agent step that changes files brings the feature maps up to date itself.\n"
        for plan in plans
        if falls_back(plan)
        and any(item.phase == "step" and item.owner == "agent" for item in plan.items)
    ]
    return "".join(lines)


def _compile_for_lint(
    context: _Context, configuration: WorkflowConfiguration, workflow: str
) -> WorkflowPlan:
    """Compile ``workflow``'s plan as ``start`` would, so that what only
    compiling finds, such as ``select_rules_for`` targets, fails lint too.
    """
    return compile_for_any_agent(
        configuration,
        context.storage.root,
        workflow,
        context.extensions,
        context.extensions.config,
    )


def _unrecorded_namespace_warning(
    plans: tuple[WorkflowPlan, ...], extensions: ExtensionRegistry
) -> str:
    """Warn about a workflow reading ``{{ww.<namespace>.*}}`` it never records.

    An extension names the handlers that make its namespace's values
    available (``recorded_by``, such as ww/git's ``start-task-branch``).  A
    workflow whose items read the namespace while none of its hooks run one
    of them relies on whatever the extension can derive without a record,
    and may stop for the operator (``value_unavailable``) instead.  A
    warning only, since a value may still be derivable, or recorded by an
    earlier task.
    """
    warnings = []
    for name, (identifier, namespace) in extensions.namespaces().items():
        if not namespace.recorded_by:
            continue
        prefix = f"ww.{name}."
        recorders = {
            f"ext/{identifier}/handlers:{handler}" for handler in namespace.recorded_by
        }
        for plan in plans:
            read = sorted(
                {
                    dependency
                    for item in plan.items
                    for dependency in item.dependencies
                    if dependency.startswith(prefix)
                }
            )
            if not read or recorders & _extension_references(plan):
                continue
            warnings.append(
                f"Warning: workflow {plan.workflow!r} reads "
                + ", ".join(f"{{{{{value}}}}}" for value in read)
                + " but none of its hooks runs "
                + " or ".join(sorted(recorders))
                + f"; without that record {identifier} derives the value"
                " where it can, and the step otherwise stops for the operator.\n"
            )
    return "".join(warnings)


def _extension_references(plan: WorkflowPlan) -> set[str]:
    """The extension handlers ``plan``'s items run, as ``ext/...`` references."""
    references = set()
    for item in plan.items:
        if not isinstance(item.operation, PlannedAction) or not actions.contains(
            item.kind
        ):
            continue
        implementation = actions.get(item.kind)
        binding = implementation.traits(
            item.payload_as(implementation.planned_type)
        ).extension_binding
        if binding is not None:
            references.add(binding.reference)
    return references


def _retired_workflow_warning(config: ProjectConfig) -> str:
    """Warn about ``workflows`` entries for workflows ww no longer provides."""
    return "".join(
        f"Warning: {SETTINGS_FILE} lists the workflow {name!r} under "
        "workflows, which ww no longer provides; the entry is ignored and can "
        "be removed.\n"
        for name in config.retired_workflows
    )


def _launcher_warning(root: Path) -> str:
    """Warn when ./ww is not the launcher this ww writes.

    The launcher is ww-owned; one an older ww wrote can read old
    configuration names and run the wrong binary, and ``init`` rewrites it.
    """
    launcher = root / "ww"
    if not launcher.is_file():
        return ""
    if launcher.read_text(encoding="utf-8") == PROJECT_LAUNCHER:
        return ""
    return (
        "Warning: ./ww differs from the current launcher; run "
        f"`{ww_command()} init` to rewrite it.\n"
    )


def _disputes_summary(log: DisputeLog) -> str:
    """Rules and checks workers have disputed, most disputed first.

    A check disputed again and again is worth the operator's look: its
    wording or its command may be wrong.
    """
    entries = log.load()
    counts: dict[str, int] = {}
    last: dict[str, str] = {}
    for entry in entries:
        counts[entry.check] = counts.get(entry.check, 0) + 1
        last[entry.check] = f"{entry.task_id} {entry.step}"
    return "".join(
        f"Disputed {check}: {count} time{'s' if count != 1 else ''}, last in "
        f"{last[check]}\n"
        for check, count in sorted(counts.items(), key=lambda pair: -pair[1])
    )


def _rule_store_summary(store: RuleStore, configuration: WorkflowConfiguration) -> str:
    """What ``ww-rule-automation.json`` holds that needs the operator's eye.

    An entry is an orphan when no rule of the composed configuration has its
    wording any more (``ww rules prune`` deletes those). Lint removes nothing.
    """
    if not store.exists():
        return ""
    automation = store.load()
    hashes = declared_hashes(configuration)
    lines = [
        f"Rule store: {len(automation.rules)} rule"
        f"{'s' if len(automation.rules) != 1 else ''}, {len(automation.checks)} "
        f"check{'s' if len(automation.checks) != 1 else ''}\n"
    ]
    for text_hash, entry in automation.rules.items():
        if text_hash not in hashes:
            lines.append(f"Orphan rule {text_hash[:12]}: {entry.text}\n")
    return "".join(lines)


def _unscriptized_warning(
    store: RuleStore, configuration: WorkflowConfiguration
) -> str:
    """Name the declared rules no check covers yet; verifiers judge them.

    A warning only: ``ww-scriptize-rules`` builds checks for them, and is
    suggested only while it is switched on.
    """
    rules = rule_conversion.unscriptized_rules(configuration, store.load())
    if not rules:
        return ""
    warning = (
        f"Warning: {len(rules)} rule{'s have' if len(rules) != 1 else ' has'} no "
        "check yet (" + ", ".join(rule.id for rule in rules) + ")"
    )
    if rule_conversion.SCRIPTIZE_WORKFLOW not in configuration.workflows_by_name:
        return f"{warning}.\n"
    return (
        f"{warning}; `{rule_conversion.SCRIPTIZE_WORKFLOW}` builds checks for them.\n"
    )


def _unscoped_hint(store: RuleStore, configuration: WorkflowConfiguration) -> str:
    """Name the judged rules with no ``paths`` or strings to narrow them.

    A hint only: such a rule is verified after every step that changes
    anything, where a scoped one is skipped when none of the changed files
    is in its scope.
    """
    rules = rule_conversion.unscoped_judged_rules(configuration, store.load())
    if not rules:
        return ""
    many = len(rules) != 1
    return (
        f"Hint: {len(rules)} judged rule{'s are' if many else ' is'} verified on "
        "every step (" + ", ".join(rule.id for rule in rules) + "); add paths, "
        "contains_in_file or contains_in_diff to narrow "
        f"{'them' if many else 'it'}.\n"
    )


def _never_applied_hint(
    store: RuleStatsStore, configuration: WorkflowConfiguration
) -> str:
    """Name the rules evaluated often without ever applying.

    A hint only: such a rule was waived or left out by the change set every
    time a completed step carried it, so it may be scoped wrong or no
    longer worth keeping.
    """
    rules = never_applied_rules(configuration, store.load())
    if not rules:
        return ""
    many = len(rules) != 1
    return (
        f"Hint: {len(rules)} rule{'s were' if many else ' was'} never applied ("
        + ", ".join(rule.id for rule in rules)
        + f"); review whether to keep {'them' if many else 'it'}: "
        f"`{ww_command()} rules stats`.\n"
    )


_DEPRECATED = "Deprecated:"


def _deprecations(context: _Context, configuration: WorkflowConfiguration) -> str:
    """One line per deprecated construct the configuration files still hold.

    Each says whether ``ww migrate`` fixes it or the operator must; a
    removed construct never gets here, since loading refuses it.
    """
    found = [
        finding
        for migration in project_findings(
            context.storage.config_path,
            context.storage.project_config_path,
            configuration,
            context.extensions,
        )
        for finding in migration.findings
    ]
    return "".join(
        f"{_DEPRECATED} {finding.render()}"
        + (
            " [auto-fixable by ww migrate]\n"
            if finding.fixed
            else " [choose with ww migrate]\n"
            if finding.kind == "choice"
            else " [manual]\n"
        )
        for finding in found
    )


def _rules_summary(configuration: WorkflowConfiguration) -> str:
    """``Rules: N groups, M rules``, when the configuration declares any.

    A rule counts once however many groups or steps reach it.
    """
    groups = len(configuration.rule_groups)
    rules = {rule.id for group in configuration.rule_groups for rule in group.rules} | {
        entry.id
        for step in every_step(configuration)
        for entry in step.rules
        if isinstance(entry, RuleDefinition)
    }
    if not groups and not rules:
        return ""
    return (
        f"Rules: {groups} group{'s' if groups != 1 else ''}, "
        f"{len(rules)} rule{'s' if len(rules) != 1 else ''}\n"
    )


def _configuration_files(storage: Storage, extensions: ExtensionRegistry) -> str:
    """The configuration files this project reads, from user to local.

    A configured project's own settings files follow on their own line, so an
    extension setting that applies only there is visible where it was read.
    """
    workflows = compose_configuration(storage.config_path).sources
    _, settings = compose_settings(storage.project_config_path)
    files = (
        *workflows,
        *(display_path(path, storage.root) for path in settings),
    )
    rendered = "Configuration files: " + ", ".join(files) + "\n"
    for project in extensions.config.projects:
        sources = extensions.project_settings(project.name).sources
        if sources:
            rendered += (
                f"Project {project.name} extension settings: "
                + ", ".join(display_path(path, storage.root) for path in sources)
                + "\n"
            )
    return rendered


def _visualize(context: _Context) -> _Outcome:
    """Serve the project's page until the operator stops it with Ctrl+C."""
    args = context.args

    def ready(url: str) -> None:
        print(f"ww visualize: {url} (Ctrl+C to stop)", flush=True)

    try:
        serve_visualizer(
            context.storage,
            port=args.port,
            open_browser=webbrowser.open if args.open_browser else None,
            ready=ready,
        )
    except KeyboardInterrupt:
        return _Outcome("ww visualize stopped.\n")
    return _Outcome("")


def _codename(context: _Context) -> _Outcome:
    """Show the task's codename, or set, change or clear it."""
    args = context.args
    if args.clear or args.name is not None:
        codename = context.service.set_task_codename(
            context.task_id, None if args.clear else args.name
        )
        text = (
            f"{context.task_id} is now also called {codename}."
            if codename is not None
            else f"{context.task_id} has no codename now."
        )
    else:
        codename = context.service.task_codename(context.task_id)
        text = (
            f"{context.task_id} is also called {codename}."
            if codename is not None
            else f"{context.task_id} has no codename."
        )
    if args.json_output:
        return _Outcome(_json({"task_id": context.task_id, "codename": codename}))
    return _Outcome(text + "\n")


def _tasks(context: _Context) -> _Outcome:
    _collect_usage(context.storage, context.extensions)
    peers = tuple(read_peer_tasks(peer) for peer in context.peers)
    rows = with_peer_rows(
        task_rows(context.storage), peers, context.extensions.config.task_format
    )
    if context.args.json_output:
        body: dict[str, object] = {"tasks": [row.to_dict() for row in rows]}
        if peers:
            body["peers"] = [
                {
                    "side": peer.peer.side,
                    "slug": peer.peer.slug,
                    "unreadable": peer.unreadable,
                }
                for peer in peers
            ]
        return _Outcome(_json(body))
    notes = peer_notes(peers, rows)
    return _Outcome(render_task_rows(rows) + (f"\n\n{notes}" if notes else "") + "\n")


def _features(context: _Context) -> _Outcome:
    """Feature maps: the index, a lookup, one map, a change's maps, the
    stale ones, a check of them all, or the template."""
    args = context.args
    config = context.extensions.config
    commit_format = config.settings_for(GIT_EXTENSION).get("commit_format")
    task = getattr(args, "task", None)
    text, exit_code = features(
        FeaturesRequest(
            root=context.storage.root,
            enabled=config.feature_maps,
            action=args.features_action,
            json_output=args.json_output,
            run_workspace=context.service.run_workspace,
            name=getattr(args, "feature_name", None),
            query=tuple(getattr(args, "query", ())),
            task=resolve_task(context.storage.task_persistence, task) if task else None,
            commit_format=commit_format if isinstance(commit_format, str) else None,
        )
    )
    return _Outcome(text, exit_code=exit_code)


def _usage(context: _Context) -> _Outcome:
    """A task's token usage, every task's total, or a collection."""
    args = context.args
    words = list(args.usage_words)
    collecting = bool(words) and words[0] == "collect"
    if collecting:
        words.pop(0)
    if len(words) > 1:
        raise StateError("usage takes at most one task")
    if args.rescan and not collecting:
        raise StateError("--rescan applies to `usage collect` only")
    config = context.extensions.config
    target = split_peer_reference(words[0], context.peers) if words else None
    if target is not None:
        peer, peer_task = target
        if collecting:
            raise StateError(peer_refusal(words[0], peer))
        found = read_peer_task_usage(peer, peer_task, config.usage.prices)
        return _Outcome(
            _json({"side": peer.side, "read_only": True, **found.to_dict()})
            if args.json_output
            else render_task_usage(found)
        )
    tasks = context.storage.task_persistence
    task_id = resolve_task(tasks, words[0]) if words else None
    store = UsageStore(context.storage)
    if (
        task_id is not None
        and not tasks.task_exists(task_id)
        # Usage outlives its task, so a reset task's is still shown.
        and not store.task_path(task_id).exists()
        and (owner := _peer_owner(task_id, context.peers)) is not None
    ):
        raise StateError(f"{owner}. `ww usage <side>/<task>` shows what it spent")
    collector = project_collector(context.storage, context.extensions)
    if collecting:
        if not config.usage.enabled:
            return _Outcome(
                "Token usage is switched off: `usage` is false in ww.json.\n"
            )
        rescan: set[str] = set()
        if args.rescan and task_id:
            rescan = {
                *collector.task_sessions(task_id),
                *(
                    f"{stretch.agent}:{stretch.session}"
                    for stretch in store.task_records(task_id)
                ),
            }
        result = collector.collect(
            everything=True,
            scan=True,
            rescan=rescan,
            rescan_all=args.rescan and task_id is None,
        )
        if args.json_output:
            return _Outcome(
                _json(
                    {
                        "files": result.files,
                        "stretches": result.stretches,
                        "unreadable": list(result.unreadable),
                    }
                )
            )
        text = (
            f"Read {result.files} log file(s) with new lines and recorded "
            f"{result.stretches} stretch(es) of tokens."
        )
        if result.unreadable:
            text += (
                f" {len(result.unreadable)} session(s) have no logs on this "
                "machine; `ww usage <task>` names them."
            )
        return _Outcome(text + "\n")
    _collect_usage(context.storage, context.extensions)
    prices = config.usage.prices
    if task_id is None:
        overview = usage_overview(
            store,
            task_ids_in_order(context.storage),
            prices,
            tuple(read_peer_usage(peer, prices) for peer in context.peers),
        )
        return _Outcome(
            _json(overview.to_dict()) if args.json_output else render_overview(overview)
        )
    usage = task_usage(store, task_id, prices, collector.task_sessions(task_id))
    return _Outcome(
        _json(usage.to_dict()) if args.json_output else render_task_usage(usage)
    )


def _note_run(service: WorkflowService, storage: Storage, task_id: str) -> None:
    """Record what was true when the task's current run started, once; this
    never fails the command."""
    with contextlib.suppress(Exception):
        state, _ = service.load(task_id)
        note_run(storage, task_id, state.run_id, state.workflow, state.created_at)


def _collect_usage(storage: Storage, extensions: ExtensionRegistry) -> None:
    """Collect recent sessions' new tokens; this never fails the command."""
    with contextlib.suppress(Exception):
        project_collector(storage, extensions).collect()


def _verbose_trace(line: str) -> None:
    """Write one line of ``run --verbose`` to standard error as it happens."""
    sys.stderr.write(f"ww: {line}\n")
    sys.stderr.flush()


def _run_terminal(context: _Context) -> _Outcome:
    args = context.args
    page = run_terminal(
        context.storage,
        context.extensions,
        args.workflow,
        tuple(args.modes),
        args.project,
        args.requirements,
        args.description,
        _verbose_trace if args.verbose else None,
    )
    if page.status == "completed":
        text = (
            _json(page.to_dict())
            if args.json_output
            else f"{page.task_id} · {page.workflow} completed.\n"
        )
        return _Outcome(text, page.workflow, page.task_id)
    error = page.error or "Workflow needs operator input"
    result = _instruction_outcome(page, args.json_output)
    if not args.json_output and page.recovery_commands:
        commands = "\n".join(
            f"{command.action}: {command.command}" for command in page.recovery_commands
        )
        result = replace(
            result,
            text=f"{page.task_id} · {page.workflow} stopped.\n{error}\n\n{commands}\n",
        )
    return replace(result, error=error, exit_code=1)


def _start(context: _Context) -> _Outcome:
    args = context.args
    card = read_card(args.card) if args.card is not None else None
    if card is not None and args.task_id not in {None, card.task_id}:
        raise StateError(
            f"the card is for {card.task_id}, not {args.task_id}; start it as "
            f"{card.task_id}"
        )
    task_id = card.task_id if card is not None else args.task_id
    outcome = _instruction_outcome(
        context.service.start(
            args.workflow,
            task_id,
            tuple(args.modes),
            args.agent,
            args.model,
            args.reasoning,
            args.workflow_runtime,
            args.requirements or (card.requirements if card else None),
            caller_role=args.role,
            branch_naming_strategy=args.branch_naming_strategy,
            project=args.project,
            fresh_items=args.fresh_items,
            description=args.description or (card.description if card else None),
            codename=args.codename or (card.codename if card else None),
            keep_uncommitted=args.keep_uncommitted,
            abandon_open_run=args.abandon_open_run,
        ),
        args.json_output,
    )
    if card is not None and card.sent_by:
        _record_card(context.storage, card.task_id, card.sent_by)
    return outcome


def _record_card(storage: Storage, task_id: str, sent_by: str) -> None:
    """Note in the task's metadata which side handed the task over."""
    tasks = storage.task_persistence
    existing = tasks.read_task_metadata(task_id)
    values = dict(existing.values) if existing else {}
    values["card_from"] = sent_by
    tasks.write_task_metadata(TaskMetadata(task_id, tuple(sorted(values.items()))))


def _confirmation(assume_yes: bool) -> str:
    """How a gated choice was confirmed, for the audit record."""
    return "--yes" if assume_yes else "operator at a terminal"


def _next(context: _Context) -> _Outcome:
    args = context.args
    return _instruction_outcome(
        context.service.next(
            context.task_id,
            args.model,
            args.reasoning,
            args.force,
            retry=args.retry,
            force_reason=args.force_reason,
            outcome=args.outcome,
            selected_agent=args.selected_agent,
            caller_role=args.role,
            reassign=args.reassign,
            replan=args.replan,
            keep_plan=args.keep_plan,
            skip=args.skip,
            artifact=args.artifact,
        ),
        args.json_output,
    )


def _check(context: _Context) -> _Outcome:
    """Run the active step's checks now; exits 1 when any would fail."""
    preview = context.service.check(context.task_id)
    text = (
        _json(preview.to_dict())
        if context.args.json_output
        else render_check_preview(preview)
    )
    failed = bool(preview.failures)
    return _Outcome(
        text,
        None,
        context.task_id,
        error=(
            "checks would fail: " + ", ".join(f.id for f in preview.failures)
            if failed
            else None
        ),
        exit_code=1 if failed else 0,
    )


def _dispute(context: _Context) -> _Outcome:
    args = context.args
    return _instruction_outcome(
        context.service.dispute(
            context.task_id,
            tuple(args.check_ids),
            args.reason,
            caller_role=args.role,
            assignment=args.assignment,
        ),
        args.json_output,
    )


def _rule(context: _Context) -> _Outcome:
    if context.args.rule_id is None:
        page = context.service.step_rules(context.task_id)
        return _Outcome(
            _json(
                {
                    "task_id": page.task_id,
                    "step": page.step if page.item_status == "in_progress" else None,
                    "rules": [rule.to_dict() for rule in page.rules],
                    "rules_left_out": page.rules_left_out,
                }
            )
            if context.args.json_output
            else render_step_rules(page),
            None,
            context.task_id,
        )
    view = context.service.rule(context.task_id, context.args.rule_id)
    return _Outcome(
        _json(view.to_dict()) if context.args.json_output else render_rule_view(view),
        None,
        context.task_id,
    )


def _rules(context: _Context) -> _Outcome:
    """List the declared rules, or prune the store's orphan entries."""
    args = context.args
    configuration = load_configuration(context.storage.config_path, context.extensions)
    if args.rules_action == "prune":
        return _prune(context, configuration)
    if args.rules_action == "revoke":
        return _revoke(context)
    if args.rules_action == "convert":
        return _convert(context, configuration)
    if args.rules_action == "decline":
        return _decline(context, configuration)
    if args.rules_action == "stats":
        return _rule_stats(context, configuration)
    if args.rules_action == "run":
        report = run_rules(
            context.storage,
            context.extensions,
            tuple(args.groups),
            tuple(args.files),
            checkout_directory(context.storage.root, Path.cwd()),
        )
        return _Outcome(
            _json(report.to_dict()) if args.json_output else render_rule_run(report),
            exit_code=1 if report.failed else 0,
        )
    if args.rules_action == "candidates":
        candidates = context.service.rule_candidates(args.task_id)
        return _Outcome(
            _json(candidates.to_dict())
            if args.json_output
            else render_rule_candidates(candidates)
        )
    if args.rules_action is not None:
        return _rule_write(context, configuration)
    settings = context.extensions.config
    listing = replace(
        rules_listing(
            configuration,
            context.storage.config_root,
            DisputeLog(context.storage.root).load(),
            RuleStore(context.storage.config_root).load(),
            RuleStatsStore(context.storage).load(),
        ),
        check_guidance=settings.rule_check_guidance,
    )
    return _Outcome(
        _json(listing.to_dict()) if args.json_output else render_rules_listing(listing)
    )


def _rule_stats(context: _Context, configuration: WorkflowConfiguration) -> _Outcome:
    """Every declared rule with its local counters, the most failing first."""
    listing = rule_stats_listing(configuration, RuleStatsStore(context.storage).load())
    return _Outcome(
        _json(listing.to_dict())
        if context.args.json_output
        else render_rule_stats(listing)
    )


def _rule_write(context: _Context, configuration: WorkflowConfiguration) -> _Outcome:
    """Write a rule file or group, validated; nothing is committed."""
    args = context.args
    root = context.storage.root
    project = rule_writes.RuleProject(
        root,
        context.storage.config_path,
        configuration,
        compose_configuration(context.storage.config_path),
        context.extensions,
    )
    action = args.rules_action
    if action == "add" and args.new_group is not None:
        if args.group_name is not None or args.text is not None:
            raise StateError(
                "rules add takes either GROUP with --text, or --group with --dir"
            )
        if args.directory is None:
            raise StateError("rules add --group needs --dir")
        write = rule_writes.plan_add_group(
            project,
            args.new_group,
            args.directory,
            workflows=_filter_option(args.workflows, "--workflows"),
            steps=_filter_option(args.steps, "--steps"),
        )
    elif action == "add":
        if args.group_name is None or args.text is None:
            raise StateError(
                "rules add takes GROUP with --text, or --group NAME with --dir"
            )
        if args.workflows is not None or args.steps is not None:
            raise StateError("--workflows and --steps go with --group")
        write = rule_writes.plan_add_rule(
            project,
            args.group_name,
            args.text,
            paths=tuple(args.paths or ()),
            contains_in_file=tuple(args.contains_in_file or ()),
            contains_in_diff=tuple(args.contains_in_diff or ()),
            check=rule_writes.check_mapping(
                args.check_shell,
                tuple(args.check_argv) if args.check_argv else None,
                tuple(args.assertion) if args.assertion else None,
            ),
            stem=args.stem,
            directory=args.directory,
        )
    elif action == "edit":
        write = rule_writes.plan_edit(
            project,
            RuleStore(root).load(),
            args.rule_id,
            text=args.text,
            paths=_option(args.paths),
            contains_in_file=_option(args.contains_in_file),
            contains_in_diff=_option(args.contains_in_diff),
        )
    elif action == "move":
        write = rule_writes.plan_move(project, args.rule_id, args.target_group)
    elif action == "filter":
        write = rule_writes.plan_filter(
            project,
            args.group_name,
            workflows=_filter_option(args.workflows, "--workflows"),
            steps=_filter_option(args.steps, "--steps"),
            all_workflows=args.all_workflows,
            all_steps=args.all_steps,
        )
    else:
        write = rule_writes.plan_promote(
            project, RuleStore(root).load(), args.check_name
        )
    return _Outcome(
        rule_writes.apply_write(project, write, dry_run=args.dry_run).render()
    )


def _option(values: list[str] | None) -> tuple[str, ...] | None:
    """A repeatable option's values, or ``None`` when it was not given."""
    return tuple(values) if values is not None else None


def _filter_option(values: list[str] | None, option: str) -> NameFilter | None:
    """``--workflows``/``--steps``: ``'*'`` alone for all, else the names given.

    ``None`` when the option is absent; with no name, an empty filter.
    """
    if values is None:
        return None
    if values == [ALL_NAMES]:
        return ALL
    if ALL_NAMES in values:
        raise StateError(f"{option} takes '*' alone or names, not both")
    return NameFilter.of(values)


def _revoke(context: _Context) -> _Outcome:
    """Reject a store check and its rules after showing it and asking."""
    args = context.args
    store = RuleStore(context.storage.root)
    name = args.check_name
    check = store.load().checks.get(name)
    if check is None:
        raise StateError(f"the rule-automation store has no check {name!r}")
    if check.status == "rejected":
        raise StateError(f"check {name!r} is already rejected")
    reason = (args.reason or "").strip()
    recorded = "revoked by the operator" + (f": {reason}" if reason else "")
    sys.stderr.write(render_revoke_preview(name, check))
    if not confirm_operator(
        "ww rules revoke",
        f"reject check {name} ({check.status}) and the rules it covers, which "
        "a verifier judges from then on",
        "Revoke it?",
        "Revoke",
        assume_yes=args.yes,
    ):
        return _Outcome("", error="revoke cancelled", exit_code=1)
    outcome: list[tuple[str, ...]] = []

    def change(automation: RuleAutomation) -> RuleAutomation:
        updated, rules = revoke_check(automation, name, recorded)
        outcome.append(rules)
        return updated

    store.modify(change)
    rules = outcome[-1]
    if args.json_output:
        return _Outcome(
            _json(
                {
                    "revoked": {
                        "check": name,
                        "rules": list(rules),
                        "reason": recorded,
                        "config": list(check.spec.config),
                    }
                }
            )
        )
    return _Outcome(render_revoked(name, rules, check.spec.config))


def _convert(context: _Context, configuration: WorkflowConfiguration) -> _Outcome:
    """Record an approved check covering the named rules, after asking."""
    args = context.args
    rules = rule_conversion.declared_rules(configuration, tuple(args.covers))
    mapping = rule_writes.check_mapping(
        args.check_shell,
        tuple(args.check_argv) if args.check_argv else None,
        tuple(args.assertion) if args.assertion else None,
    )
    assert mapping is not None  # argparse requires one of the commands
    spec = CheckSpec(
        command=parse_command(mapping, "--check"),
        config=tuple(args.config),
        proven=args.proven,
    )
    rule_conversion.require_committable(
        rule_conversion.config_paths(spec.config), context.storage.root
    )
    store = RuleStore(context.storage.root)
    name = args.check_name
    now = _store_time()

    def change(automation: RuleAutomation) -> rule_conversion.StoreChange:
        return rule_conversion.convert(automation, name, spec, rules, now)

    current = store.load()
    preview = render_convert_preview(name, rules, current, change(current))
    if args.dry_run:
        return _Outcome(preview + "Dry run: nothing was recorded.\n")
    sys.stderr.write(preview)
    if not confirm_operator(
        "ww rules convert",
        f"record check {name} as converted, run for the {len(rules)} rule(s) "
        "it covers once its config files are in the configuration tasks read",
        "Record it?",
        "Convert",
        assume_yes=args.yes,
    ):
        return _Outcome("", error="convert cancelled", exit_code=1)
    result = _modify_store(store, change)
    if args.json_output:
        return _Outcome(
            _json(
                {
                    "converted": {
                        "check": name,
                        "rules": [rule.id for rule in rules],
                        **_change_json(result),
                    }
                }
            )
        )
    text = f"Recorded check {name}, covering {', '.join(rule.id for rule in rules)}.\n"
    if result.unscriptized:
        text += (
            f"No longer covered, so not scriptized: {len(result.unscriptized)} "
            "rule wording(s) ("
            + ", ".join(key[:12] for key in result.unscriptized)
            + ").\n"
        )
    return _Outcome(text + _dropped_text(result))


def _decline(context: _Context, configuration: WorkflowConfiguration) -> _Outcome:
    """Record rules as not convertible, after asking."""
    args = context.args
    rules = rule_conversion.declared_rules(configuration, tuple(args.rule_ids))
    reason = args.reason.strip()
    if not reason:
        raise StateError("rules decline needs --reason")
    store = RuleStore(context.storage.root)

    def change(automation: RuleAutomation) -> rule_conversion.StoreChange:
        return rule_conversion.decline(automation, rules, reason)

    current = store.load()
    preview = render_decline_preview(rules, reason, current, change(current))
    if args.dry_run:
        return _Outcome(preview + "Dry run: nothing was recorded.\n")
    sys.stderr.write(preview)
    if not confirm_operator(
        "ww rules decline",
        f"record {len(rules)} rule(s) as not convertible, judged by a verifier "
        "from then on",
        "Record it?",
        "Decline",
        assume_yes=args.yes,
    ):
        return _Outcome("", error="decline cancelled", exit_code=1)
    result = _modify_store(store, change)
    if args.json_output:
        return _Outcome(
            _json(
                {
                    "declined": {
                        "rules": [rule.id for rule in rules],
                        **_change_json(result),
                    }
                }
            )
        )
    return _Outcome(
        f"Recorded {len(rules)} rule(s) as not convertible: "
        + ", ".join(rule.id for rule in rules)
        + ".\n"
        + _dropped_text(result)
    )


def _store_time() -> str:
    """Now, as the rule-automation store records its times."""
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _modify_store(
    store: RuleStore,
    change: Callable[[RuleAutomation], rule_conversion.StoreChange],
) -> rule_conversion.StoreChange:
    """Apply ``change`` under the store's lock and return what it did."""
    outcome: list[rule_conversion.StoreChange] = []

    def apply(automation: RuleAutomation) -> RuleAutomation:
        outcome.append(change(automation))
        return outcome[-1].automation

    store.modify(apply)
    return outcome[-1]


def _change_json(change: rule_conversion.StoreChange) -> dict[str, object]:
    return {
        "unscriptized": list(change.unscriptized),
        "moved": [{"rule": key, "from": check} for key, check in change.moved],
        "dropped_checks": list(change.dropped_checks),
        "dropped_revisions": list(change.dropped_revisions),
    }


def _dropped_text(change: rule_conversion.StoreChange) -> str:
    text = ""
    if change.dropped_checks:
        text += (
            "Removed, covering nothing more: check(s) "
            + ", ".join(change.dropped_checks)
            + ".\n"
        )
    if change.dropped_revisions:
        text += (
            "Dropped the pending revision of check(s) "
            + ", ".join(change.dropped_revisions)
            + ".\n"
        )
    return text


def _prune(context: _Context, configuration: WorkflowConfiguration) -> _Outcome:
    """Delete orphan store entries after listing them and asking the operator."""
    store = RuleStore(context.storage.root)
    automation = store.load()
    declared = declared_hashes(configuration)
    listed = orphans(automation, declared)
    if not listed:
        return _Outcome(
            _json({"pruned": {"rules": [], "checks": []}})
            if context.args.json_output
            else render_orphans(listed, automation)
        )
    sys.stderr.write(render_orphans(listed, automation))
    effect = (
        f"delete these {len(listed.rules)} rule and {len(listed.checks)} check "
        "entries from the rule-automation store"
    )
    if not confirm_operator(
        "ww rules prune",
        effect,
        "Delete them?",
        "Prune",
        assume_yes=context.args.yes,
    ):
        return _Outcome("", error="prune cancelled", exit_code=1)
    store.modify(lambda current: prune(current, listed, declared))
    if context.args.json_output:
        return _Outcome(
            _json(
                {"pruned": {"rules": list(listed.rules), "checks": list(listed.checks)}}
            )
        )
    return _Outcome(
        f"Pruned {len(listed.rules)} rule and {len(listed.checks)} check entries "
        "from the rule-automation store.\n"
    )


def _complete(context: _Context) -> _Outcome:
    args = context.args
    if args.branch is not None:
        return _complete_branch(context)
    instruction = context.service.complete(
        context.task_id,
        _variables(args.variable),
        args.artifact,
        _metadata_values(args.metadata),
        selected_agent=args.selected_agent,
        selected_model=args.selected_model,
        selected_reasoning=args.selected_reasoning,
        summary_for_next=args.summary,
        adjustments=args.adjustments,
        caller_role=args.role,
        rule_results=(
            *args.rule_result,
            *_rule_results_file(args.rule_results_file),
        ),
        rule_selection=tuple(args.select_rules),
        rule_files=tuple(args.select_files),
        assignment=args.assignment,
        goto=args.goto,
    )
    if args.role == "manager" and not args.no_dispatch:
        # The manager's own next step is dispatched here, as ``next`` would,
        # so the separate call is unnecessary.
        followed = context.service.dispatch_own_step(context.task_id, instruction)
        if followed is not None:
            return _instruction_outcome(followed, args.json_output)
    return _instruction_outcome(instruction, args.json_output, completing=True)


def _rule_results_file(path: str | None) -> tuple[str, ...]:
    """The verdicts of ``--rule-results-file`` (``-``: standard input), one
    JSON object string each, as ``--rule-result`` would have given them."""
    if path is None:
        return ()
    try:
        text = (
            sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        )
        data = json.loads(text)
    except OSError as error:
        raise StateError(f"--rule-results-file could not be read: {error}") from None
    except ValueError as error:
        raise StateError(f"--rule-results-file is not JSON: {error}") from None
    if not isinstance(data, list) or not all(isinstance(each, dict) for each in data):
        raise StateError(
            "--rule-results-file must hold a JSON array of objects, one per rule"
        )
    return tuple(json.dumps(each, ensure_ascii=False) for each in data)


def _complete_branch(context: _Context) -> _Outcome:
    """Record one branch's artifact; it takes nothing a step's completion does."""
    args = context.args
    others = {
        "--summary": args.summary,
        "--adjustments": args.adjustments,
        "--goto": args.goto,
        "--variable": args.variable,
        "--metadata": args.metadata,
        "--rule-result": args.rule_result,
        "--rule-results-file": args.rule_results_file,
        "--select-rules": args.select_rules,
        "--select-files": args.select_files,
        "--selected-agent": args.selected_agent,
        "--selected-model": args.selected_model,
        "--selected-reasoning": args.selected_reasoning,
    }
    given = [flag for flag, value in others.items() if value]
    if given:
        raise StateError(
            "complete --branch records only the branch's --artifact; drop "
            + ", ".join(given)
        )
    result = context.service.complete_branch(
        context.task_id, args.branch, args.artifact, caller_role=args.role
    )
    text = (
        _json(result.to_dict()) if args.json_output else render_branch_recorded(result)
    )
    return _Outcome(text, task_id=context.task_id)


def _interact(context: _Context) -> _Outcome:
    args = context.args
    if args.await_operator:
        others = (
            args.operator,
            args.agent,
            args.transcript,
            args.choice,
            args.end_interaction,
        )
        if any(others) or args.pause:
            raise StateError(
                "interact --await works the operator page on its own; record "
                "entries with a separate interact call"
            )
        result = run_operator_page(
            context.service,
            context.task_id,
            timeout=operator_wait_seconds(),
            open_browser=webbrowser.open,
            caller_role=args.role,
        )
        instruction = context.service.instruction(
            context.task_id, caller_role=args.role, assignment=args.assignment
        )
        outcome = _instruction_outcome(instruction, args.json_output)
        if args.json_output:
            text = _json({**instruction.to_dict(), "operator_page": result.to_dict()})
        else:
            text = outcome.text.rstrip("\n") + "\n\n" + result.render()
        return replace(outcome, text=text)
    return _instruction_outcome(
        context.service.interact(
            context.task_id,
            operator=args.operator,
            agent=args.agent,
            transcript=_transcript(args.transcript),
            choice=args.choice,
            end=args.end_interaction,
            pause=args.pause,
            caller_role=args.role,
            assignment=args.assignment,
        ),
        args.json_output,
    )


def _transcript(source: str | None) -> str | None:
    """The transcript text from a file, or from stdin for ``-``."""
    if source is None:
        return None
    if source == "-":
        return sys.stdin.read()
    try:
        return Path(source).read_text(encoding="utf-8")
    except OSError as error:
        raise StateError(f"cannot read the transcript {source}: {error}") from error


def _feedback(context: _Context) -> _Outcome:
    args = context.args
    store = context.service.feedback
    if args.feedback_action == "list":
        result = store.listing()
        result["enabled"] = load_project_config(
            context.storage.project_config_path
        ).feedback_learning
    elif args.feedback_action == "get":
        if not args.task_id:
            raise StateError("feedback get needs a point ID")
        result = store.get(args.task_id)
    elif args.feedback_action in {"sources", "show"}:
        if not args.task_id:
            raise StateError("feedback sources needs a task ID")
        result = context.service.feedback_sources(args.task_id, args.run_id)
    elif args.feedback_action == "prune":
        result = store.prune(dry_run=args.dry_run, keep=tuple(args.keep))
    else:
        if not args.task_id or not args.analysis:
            raise StateError("feedback record needs a task ID and --analysis PATH")
        try:
            analysis = json.loads(_transcript(args.analysis) or "")
        except json.JSONDecodeError as error:
            raise StateError(f"invalid feedback analysis: {error}") from error
        result = context.service.record_feedback(
            args.task_id,
            analysis,
            run_id=args.run_id,
            caller_role=args.role,
            assignment=args.assignment,
        )
    if args.json_output:
        return _Outcome(_json(result))
    return _Outcome("# Operator feedback candidates\n\n" + _json(result))


def _debug(context: _Context) -> _Outcome:
    """The local debug reports about ww itself: list, show, note or flag."""
    args = context.args
    store = context.service.debug_reports
    target = (
        split_peer_reference(args.record_id, context.peers) if args.record_id else None
    )
    if target is not None:
        peer, identifier = target
        if args.debug_action != "show":
            raise StateError(
                f"{args.record_id} belongs to {peer.side}, which alone changes it; "
                f"here it is view-only: `ww debug show {args.record_id}`"
            )
        report = peer_debug_report(peer, identifier)
        if args.json_output:
            return _Outcome(_json({"side": peer.side, **report.to_dict()}))
        return _Outcome(f"{report.path}\n" if args.path else report.markdown())
    if args.debug_action == "list":
        reports = store.reports()
        others = [peer_debug_reports(peer) for peer in context.peers]
        if args.json_output:
            return _Outcome(
                _json(
                    {
                        "path": reports_path(),
                        "total": len(reports),
                        "reports": [report.to_dict(body=False) for report in reports],
                        **_peers_json(
                            others, lambda report: report.to_dict(body=False)
                        ),
                    }
                )
            )
        return _Outcome(
            _render_debug_list(reports)
            + _peers_text(
                others,
                lambda side, report: (
                    f"- `{side}/{report.id}` — "
                    f"{report.recorded_at[:10] or 'unknown date'} — {report.title} "
                    f"({report.check_label()})"
                ),
            )
        )
    if args.debug_action in {"show", "flag"} and not args.record_id:
        raise StateError(
            f"debug {args.debug_action} needs a report ID; debug list names them"
        )
    if args.debug_action == "show":
        report = store.get(args.record_id)
        if args.json_output:
            return _Outcome(_json(report.to_dict()))
        return _Outcome(f"{report.path}\n" if args.path else report.markdown())
    if args.debug_action == "flag":
        if (args.warning is None) == (not args.clean):
            raise StateError('debug flag needs either --warning "<text>" or --clean')
        report = store.flag(args.record_id, args.warning)
        text = (
            f"Flagged debug report `{report.id}`: {report.warning}\n"
            if report.warning
            else f"Debug report `{report.id}` passed its sensitivity check.\n"
        )
        return _Outcome(_json(report.to_dict(body=False)) if args.json_output else text)
    if not args.record_id:
        raise StateError("debug note needs a report, task or request ID")
    if not (args.summary or "").strip():
        raise StateError("debug note needs --summary")
    noted = context.service.debug_note(
        args.record_id, summary=args.summary, detail=args.detail
    )
    where = (
        f"kept with the pending events of `{noted['target']}`; the page that asks "
        "whether to write its run's debug report lists it"
        if noted["pending"]
        else f"added to debug report `{noted['report']}`"
    )
    return _Outcome(_json(noted) if args.json_output else f"Note {where}.\n")


def _peers_json(
    found: list[PeerRecords], show: Callable[[Any], object]
) -> dict[str, object]:
    """Other sides' records for ``--json``, apart from this side's; none
    without peers."""
    return {"peers": records_json(found, show)} if found else {}


def _peers_text(found: list[PeerRecords], line: Callable[[str, Any], str]) -> str:
    """Other sides' records under this side's listing, labelled as theirs."""
    if not found:
        return ""
    lines = [
        "",
        "## Other sides, read-only",
        "",
        "Written by another side and shown as it recorded them; they are not "
        "this side's to review, change or learn from.",
        "",
    ]
    listed = [line(each.side, record) for each in found for record in each.records]
    lines.extend(listed or ["None."])
    if note := notes(found):
        lines.extend(["", note])
    return "\n".join(lines) + "\n"


def _render_debug_list(reports: list[DebugReport]) -> str:
    lines = ["# Debug reports", ""]
    if not reports:
        lines.append(f"No reports under `{reports_path()}`.")
        return "\n".join(lines) + "\n"
    lines.extend(
        [
            f"Kept under `{reports_path()}`, oldest first; `debug show <id>` "
            "prints one as Markdown to hand to ww's developers yourself.",
            "",
        ]
    )
    for report in reports:
        date = report.recorded_at[:10] or "unknown date"
        lines.append(
            f"- `{report.id}` — {date} — {report.title} ({report.check_label()})"
        )
    return "\n".join(lines) + "\n"


def _workflow_feedback(context: _Context) -> _Outcome:
    """The feedback records collected about the workflows: list or show."""
    args = context.args
    store = context.service.workflow_feedback
    if args.workflow_feedback_action == "list":
        others = [peer_feedback(peer, FEEDBACK) for peer in context.peers]
        if args.json_output:
            return _Outcome(
                _json({**listing(store), **_peers_json(others, lambda record: record)})
            )
        return _Outcome(
            render_listing(store)
            + _peers_text(
                others,
                lambda side, record: (
                    f"- `{side}/{record['id']}` — "
                    f"`{record['workflow']}` at {record['recorded_at']}: "
                    + ", ".join(
                        f"{array.field}: {len(record[array.field])}"
                        for array in FEEDBACK.arrays
                    )
                ),
            )
        )
    if not args.record_id:
        raise StateError(
            "workflow-feedback show needs a record ID; "
            "workflow-feedback list names them"
        )
    target = split_peer_reference(args.record_id, context.peers)
    record = (
        store.get(args.record_id)
        if target is None
        else peer_feedback_record(target[0], FEEDBACK, target[1])
    )
    return _Outcome(
        _json(record) if args.json_output else render_record(record, FEEDBACK)
    )


def _review(context: _Context) -> _Outcome:
    """The gathered feedback awaiting review: status, done or decline."""
    args = context.args
    store = context.service.reviews
    if args.review_action == "status":
        status = store.status(args.review_kind)
        return _Outcome(
            _json(status) if args.json_output else render_review_status(status)
        )
    if not args.review_kind:
        raise StateError(
            f"review {args.review_action} needs a kind: " + ", ".join(REVIEW_KINDS)
        )
    if args.review_action == "done":
        status = store.mark_reviewed(args.review_kind)
        text = (
            f"Marked `{args.review_kind}` reviewed; its count starts again from zero.\n"
        )
    else:
        status = store.decline(args.review_kind)
        text = (
            f"Recorded that the operator declined the `{args.review_kind}` review; "
            f"its suggestion is snoozed for the next {SNOOZE_RUNS} completed runs.\n"
        )
    return _Outcome(_json(status) if args.json_output else text)


def _interactions(context: _Context) -> _Outcome:
    text = context.service.interactions_text(context.task_id)
    return _Outcome(text if text.endswith("\n") or not text else text + "\n")


def _fail(context: _Context) -> _Outcome:
    args = context.args
    return _instruction_outcome(
        context.service.fail(
            context.task_id,
            args.error,
            caller_role=args.role,
            assignment=args.assignment,
        ),
        args.json_output,
    )


def _status(context: _Context) -> _Outcome:
    args = context.args
    target = split_peer_reference(context.task_id, context.peers)
    if target is not None:
        peer, task_id = target
        return _Outcome(
            render_peer_status(
                read_peer_task(peer, task_id), args.run_id, args.json_output
            )
        )
    status = context.service.task_status(
        context.task_id, args.run_id, caller_role=args.role
    )
    return _Outcome(
        render_status(status, args.json_output) + "\n",
        status.workflow,
        status.task_id,
    )


def _requirements(context: _Context) -> _Outcome:
    args = context.args
    recorded = context.service.requirements(context.task_id, args.run_id)
    if args.json_output:
        return _Outcome(_json(recorded.to_dict()))
    lines = [f"# {recorded.task_id} · requirements", ""]
    lines.append(recorded.text or "No requirements were recorded.")
    if recorded.amendments:
        lines.extend(["", "## Amendments, oldest first", ""])
        lines.extend(
            f"- {entry.at} · {entry.role}: {entry.text}"
            for entry in recorded.amendments
        )
    return _Outcome("\n".join(lines) + "\n")


def _handoff(context: _Context) -> _Outcome:
    args = context.args
    block = context.service.handoff(context.task_id, args.run_id, args.assignment)
    if args.json_output:
        return _Outcome(_json(block.to_dict()))
    return _Outcome(handoff_markdown(block) + "\n")


def _amend(context: _Context) -> _Outcome:
    args = context.args
    amendment = context.service.amend(
        context.task_id,
        args.amendment,
        caller_role=args.role,
        assignment=args.assignment,
    )
    if args.json_output:
        return _Outcome(_json(amendment.to_dict()))
    held = ", ".join(f"`{step}`" for step in amendment.not_reflected_in)
    return _Outcome(
        f"Recorded an amendment to the requirements of {context.task_id} "
        f"({amendment.role}, {amendment.at}). Later pages list it under the "
        "task requirements."
        + (
            f" ww had already accepted the completion of {held}, so it is not "
            "reflected there; later pages say so, for the next steps to "
            "account for it."
            if held
            else ""
        )
        + "\n"
    )


def _record(context: _Context) -> _Outcome:
    args = context.args
    entry = context.service.record_direct_work(context.task_id, args.summary)
    if args.json_output:
        return _Outcome(_json({"task_id": context.task_id, **entry.to_dict()}))
    commits = len(entry.commits)
    return _Outcome(
        f"Recorded direct work on {context.task_id} with {commits} "
        f"commit{'' if commits == 1 else 's'}. `{ww_command()} status "
        f"{context.task_id}` lists it.\n"
    )


def _instruction(context: _Context) -> _Outcome:
    args = context.args
    reconciled = (
        context.service.reconcile_direct_work(context.task_id)
        if args.role == "manager"
        else 0
    )
    return _with_direct_work_notice(_instruction_page(context), context, reconciled)


def _with_direct_work_notice(
    outcome: _Outcome, context: _Context, reconciled: int
) -> _Outcome:
    """Lead with one line when ww just recorded commits it had not seen."""
    if not reconciled or context.args.json_output:
        return outcome
    notice = (
        f"ww recorded {reconciled} direct-work commit"
        f"{'' if reconciled == 1 else 's'} it had not seen "
        f"(see `{ww_command()} status {context.task_id}`)."
    )
    return replace(outcome, text=f"{notice}\n\n{outcome.text}")


def _instruction_page(context: _Context) -> _Outcome:
    args = context.args
    if args.branch is not None:
        if args.run_id is not None:
            raise StateError("--branch shows the run in progress; drop --run")
        page = context.service.branch_instruction(
            context.task_id, args.branch, caller_role=args.role
        )
        return _Outcome(
            _json(page.to_dict()) if args.json_output else render_branch_page(page),
            page.workflow,
            context.task_id,
        )
    return _instruction_outcome(
        context.service.instruction(
            context.task_id,
            args.run_id,
            caller_role=args.role,
            assignment=args.assignment,
        ),
        args.json_output,
    )


def _wait(context: _Context) -> _Outcome:
    """Wait for the current step's headless run, within the host's bound."""
    return _instruction_outcome(
        context.service.wait(context.task_id, operator_wait_seconds()),
        context.args.json_output,
    )


def _launch(context: _Context) -> _Outcome:
    args = context.args
    return _instruction_outcome(
        context.service.launch(
            context.task_id,
            resume=args.resume,
            session=args.session,
            branch=args.branch,
        ),
        args.json_output,
    )


def _hook(context: _Context) -> _Outcome:
    """Install, remove, or show ww's hooks for one agent."""
    args = context.args
    agent = AgentRegistry.of(context.extensions).resolve(args.agent)
    local = bool(args.local)
    target = hooks_file(agent, local)
    if args.hook_action == "show":
        return _Outcome(
            f"ww's hooks for {agent.name} belong in {target}:\n\n"
            + hook_snippet(agent)
            + _duplicate_notice(context, agent, local)
        )
    if args.hook_action == "install":
        installation = install_hooks(context.storage, agent, local=local)
        verb = {
            "installed": "Installed ww's hooks for",
            "unchanged": "ww's hooks are already installed for",
        }[installation.action]
        notice = _duplicate_notice(context, agent, local)
    else:
        installation = uninstall_hooks(context.storage, agent, local=local)
        verb = {
            "removed": "Removed ww's hooks for",
            "absent": "No ww hooks were installed for",
        }[installation.action]
        notice = ""
    return _Outcome(f"{verb} {agent.name} in {installation.path}.\n{notice}")


def _duplicate_notice(context: _Context, agent: Agent, local: bool) -> str:
    """Warn that ww's hooks also sit in the agent's other project file."""
    other = registered_elsewhere(context.storage, agent, local=local)
    if other is None:
        return ""
    flag = "" if local else " --local"
    return (
        f"Notice: {other} also registers ww's hooks, so every hook runs twice. "
        f"Remove one copy with `{ww_command()} hook uninstall --agent "
        f"{shlex.quote(agent.name)}{flag}`.\n"
    )


def _metadata(context: _Context) -> _Outcome:
    args = context.args
    if args.project:
        if args.task_id is not None:
            raise StateError("metadata --project does not accept a task ID")
        return _Outcome(_json(context.service.project_metadata()))
    if args.task_id is None:
        raise StateError("metadata requires a task ID or --project")
    return _Outcome(_json(context.service.metadata(args.task_id)), None, args.task_id)


def _onboarding(context: _Context) -> _Outcome:
    """Show the onboarding keys, after recording any ``--set`` ones."""
    onboarding = Onboarding(context.storage.root, context.storage.project_metadata)
    args = context.args
    state = onboarding.set(args.assignments) if args.assignments else onboarding.read()
    if args.json_output:
        return _Outcome(_json(state.to_dict()))
    return _Outcome(render_onboarding(state, context.storage.root))


def _setup(context: _Context) -> _Outcome:
    """Show a setup fragment's placement, ask, and write it validated."""
    args = context.args
    root = context.storage.root
    config_path = context.storage.config_path
    if args.setup_action == "update":
        return _setup_update(context)
    plan = setup_apply.plan_setup(root, config_path, args.fragment, args.audience)
    # Only a change that would load is shown to the operator.
    setup_apply.validate_setup(root, config_path, plan)
    summary = setup_apply.render_plan(plan, root)
    if args.dry_run:
        if args.json_output:
            return _Outcome(_json(setup_apply.plan_to_dict(plan, root, applied=False)))
        return _Outcome(
            summary
            + "Dry run: the configuration would be valid; nothing was written.\n"
            + _inspected_plan(context, plan.writes)
        )
    sys.stderr.write(summary)
    if not confirm_operator(
        "ww setup apply",
        f"write these {len(plan.writes)} file(s) for "
        + ("the team" if plan.audience == "team" else "you only"),
        "Apply it?",
        "Setup",
        assume_yes=args.yes,
    ):
        return _Outcome("", error="setup apply cancelled", exit_code=1)
    setup_apply.apply_setup(plan)
    if args.json_output:
        return _Outcome(_json(setup_apply.plan_to_dict(plan, root, applied=True)))
    shared = _commit_first(root) if args.audience == "team" else ""
    return _Outcome("Applied.\n" + summary + shared)


def _commit_first(root: Path) -> str:
    """The reminder that a written configuration counts once it is committed.

    Tasks read the configuration of the ref ``config_ref`` names, so ``plan``
    and ``start`` see a change only once it is committed there; nothing when
    they read the checkout.
    """
    ref = ConfigSnapshots(root).ref()
    if ref is None:
        return ""
    return (
        f"\nww reads workflows from the configuration committed to `{ref}`: "
        f"commit these files to `{ref}` before `plan` or `start` can see them.\n"
    )


def _inspected_plan(context: _Context, writes: tuple[FileWrite, ...]) -> str:
    """The compiled plan of ``--inspect``'s workflow, as the writes would leave it."""
    args = context.args
    if args.inspect is None:
        return ""
    if args.agent is None:
        raise StateError("--inspect needs --agent")
    with staged_files({write.path: write.content for write in writes}):
        configuration = load_configuration(
            context.storage.config_path, context.extensions
        )
        plan = compile_workflow_plan(
            configuration,
            context.storage.root,
            args.inspect,
            args.agent,
            None,
            context.extensions,
            PlanCompilationOptions(),
            context.extensions.config,
        )
    return f"\nCompiled plan of {args.inspect} after this change:\n" + render_plan(
        plan, False
    )


def _setup_update(context: _Context) -> _Outcome:
    """Show a one-workflow replacement as a diff, ask, and write it validated."""
    args = context.args
    root = context.storage.root
    config_path = context.storage.config_path
    plan = workflow_update.plan_update(
        root, config_path, args.workflow, args.fragment, args.level
    )
    workflow_update.validate_update(root, config_path, plan)
    summary = workflow_update.render_plan(plan)
    if args.dry_run:
        if args.json_output:
            return _Outcome(_json(workflow_update.plan_to_dict(plan, applied=False)))
        return _Outcome(
            summary
            + "Dry run: the configuration would be valid; nothing was written.\n"
            + _inspected_plan(context, (plan.write,))
        )
    sys.stderr.write(summary)
    if not confirm_operator(
        "ww setup update",
        f"replace workflow {plan.name} in {plan.label}",
        "Apply it?",
        "Update",
        assume_yes=args.yes,
    ):
        return _Outcome("", error="setup update cancelled", exit_code=1)
    workflow_update.apply_update(plan)
    if args.json_output:
        return _Outcome(_json(workflow_update.plan_to_dict(plan, applied=True)))
    return _Outcome("Applied.\n" + summary)


def _documents(context: _Context) -> _Outcome:
    task_id = context.args.task_id
    target = split_peer_reference(task_id, context.peers) if task_id else None
    if target is not None:
        return _Outcome(_json(peer_documents(*target)))
    found = context.service.documents_listing(task_id)
    if task_id is None:
        for peer in context.peers:
            found.extend(peer_documents(peer))
    return _Outcome(_json(found), None, task_id)


def _items(context: _Context) -> _Outcome:
    items = context.service.items(
        context.task_id, context.args.run_id, context.args.context
    )
    return _Outcome(_json([item.to_dict() for item in items]))


def _item(context: _Context) -> _Outcome:
    args = context.args
    if (args.item_id is None) == (args.by is None):
        raise StateError("item takes --id or --by NAME=VALUE")
    if args.by is not None:
        ((name, value),) = _named_values([args.by], "--by")
        item = context.service.find_item(
            context.task_id, name, value, args.run_id, args.context
        )
    else:
        item = context.service.item(
            context.task_id, args.item_id, args.run_id, args.context
        )
    if args.get_field is not None:
        return _Outcome(_json(item.get(args.get_field)))
    return _Outcome(_json(item.to_dict()))


def _artifacts(context: _Context) -> _Outcome:
    artifacts = context.service.artifacts(context.task_id, context.args.run_id)
    return _Outcome(_json(list(artifacts)))


def _add_item(context: _Context) -> _Outcome:
    args = context.args
    item = context.service.add_item(
        context.task_id,
        WorkItem(
            args.id,
            args.text,
            reference_to_id=args.refers_to,
            fields=_named_values(args.field, "--field"),
        ),
        context=args.context,
        run_id=args.run_id,
        caller_role=args.role,
        assignment=args.assignment,
    )
    return _Outcome(_json(item.to_dict()))


def _update_item(context: _Context) -> _Outcome:
    args = context.args
    changes = {
        name: value
        for name, value in (
            ("item", args.text),
            ("notes", args.notes),
            ("reference_to_id", args.reference_to_id),
            ("actual_solution", args.actual_solution),
        )
        if value is not None
    }
    if args.field:
        changes["fields"] = dict(_named_values(args.field, "--field"))
    result = context.service.update_item(
        context.task_id,
        args.item_id,
        caller_role=args.role,
        context=args.context,
        run_id=args.run_id,
        assignment=args.assignment,
        **changes,
    )
    return _Outcome(
        render_item_update(result, args.json_output) + "\n", None, context.task_id
    )


def _resolve_item(context: _Context) -> _Outcome:
    args = context.args
    result = context.service.resolve_item(
        context.task_id,
        args.item_id,
        context=args.context,
        run_id=args.run_id,
        caller_role=args.role,
        assignment=args.assignment,
        reopen=args.reopen,
        actual_solution=args.actual_solution,
    )
    return _Outcome(_json(result.item.to_dict()))


def _report_item(context: _Context) -> _Outcome:
    args = context.args
    result = context.service.report_item(
        context.task_id,
        args.item_id,
        context=args.context,
        run_id=args.run_id,
        caller_role=args.role,
        assignment=args.assignment,
        reopen=args.reopen,
    )
    return _Outcome(_json(result.item.to_dict()))


def _remove_item(context: _Context) -> _Outcome:
    args = context.args
    item = context.service.remove_item(
        context.task_id,
        args.item_id,
        context=args.context,
        run_id=args.run_id,
        caller_role=args.role,
        assignment=args.assignment,
    )
    return _Outcome(_json(item.to_dict()), None, context.task_id)


def _add_child(context: _Context) -> _Outcome:
    args = context.args
    child = context.service.add_child(
        context.task_id,
        args.id,
        args.text,
        project=args.project,
        fields=_named_values(args.field, "--field"),
    )
    return _Outcome(_json(child.to_dict()))


def _update_child(context: _Context) -> _Outcome:
    args = context.args
    child = context.service.update_child(
        context.task_id,
        args.child_id,
        text=args.text,
        project=args.project,
        fields=_named_values(args.field, "--field"),
    )
    return _Outcome(_json(child.to_dict()))


def _start_child(context: _Context) -> _Outcome:
    args = context.args
    return _instruction_outcome(
        context.service.start_child(
            args.parent_task_id,
            args.child_id,
            workflow_name=args.workflow_name,
            workflow_runtime=args.workflow_runtime,
            model=args.model,
            reasoning=args.reasoning,
            agent=args.agent,
        ),
        args.json_output,
    )


def _reset(context: _Context) -> _Outcome:
    args = context.args
    if not args.yes:
        raise WwError("reset requires --yes because it deletes task artifacts")
    result = context.service.reset(context.task_id)
    clear_marks(context.storage, context.task_id)
    return _Outcome(
        render_reset(result, args.json_output) + "\n", None, context.task_id
    )


def _inspect(context: _Context) -> _Outcome:
    profile = inspect_checkout(context.storage.root, context.args.commits)
    if context.args.json_output:
        return _Outcome(json.dumps(profile.to_dict(), indent=2) + "\n")
    return _Outcome(render_markdown(profile))


def _cleanup(context: _Context) -> _Outcome:
    result = context.service.cleanup()
    if context.args.json_output:
        return _Outcome(json.dumps({"removed_locks": result.removed_locks}) + "\n")
    return _Outcome(f"Removed {result.removed_locks} inactive lock file(s).\n")


def _config(context: _Context) -> _Outcome:
    """Move a task to its ref's current configuration, or prune snapshots."""
    args = context.args
    if args.config_action == "refresh":
        refreshed = context.service.refresh_configuration(context.task_id)
        if args.json_output:
            return _Outcome(_json(refreshed.to_dict()), None, refreshed.task_id)
        if refreshed.previous == refreshed.commit:
            text = (
                f"{refreshed.task_id} already reads the configuration of "
                f"{refreshed.commit[:SHORT_SHA]}, the current commit of "
                f"{refreshed.ref}.\n"
            )
        else:
            text = (
                f"{refreshed.task_id} now reads the configuration of "
                f"{refreshed.commit[:SHORT_SHA]}, the current commit of "
                f"{refreshed.ref}. Its next `next` compares the run's plan with "
                "it.\n"
            )
        return _Outcome(text, None, refreshed.task_id)
    snapshots = ConfigSnapshots(context.storage.root)
    removed = snapshots.prune(_read_snapshots(context.service, snapshots))
    if args.json_output:
        return _Outcome(_json({"removed": list(removed)}))
    return _Outcome(f"Removed {len(removed)} configuration snapshot(s).\n")


def _peer(context: _Context) -> _Outcome:
    """Add, list or remove the other sides' stores this checkout may read."""
    return _Outcome(run_peer_command(context.storage, context.service, context.args))


def _adopt(context: _Context) -> _Outcome:
    """Start a run here of another side's run, at the commit reviewed."""
    args = context.args
    adoption = plan_adoption(
        context.storage,
        context.extensions,
        context.peers,
        args.task_id,
        args.commit,
        branch=args.branch,
        remote=args.remote,
        workflow=args.workflow,
    )
    if not confirm_operator(
        "ww adopt",
        adoption.effect,
        "Adopt it?",
        "Not adopted.",
        assume_yes=args.yes,
    ):
        return _Outcome("", None, None, "adoption not confirmed", 1)

    def start(
        workflow: str, task_id: str, requirements: str, description: str
    ) -> Instruction:
        return context.service.start(
            workflow,
            task_id,
            (),
            args.agent,
            init_artifact=requirements,
            caller_role="manager",
            description=description,
        )

    preface, page = adopt(context.storage, context.extensions, adoption, start)
    outcome = _instruction_outcome(page, args.json_output)
    text = outcome.text if args.json_output else preface + outcome.text
    return replace(outcome, text=text)


def _extension(context: _Context) -> _Outcome:
    """Run one extension command against that extension's own store."""
    args = context.args
    command = context.extensions.command(args.extension_id, args.extension_command)
    try:
        result = command.run(
            ExtensionContext(
                root=context.storage.root,
                store=context.extensions.store(args.extension_id),
                config=context.extensions.settings(args.extension_id, args.project),
                arguments=tuple(args.extension_arguments),
            )
        )
    except Exception as error:  # noqa: BLE001 - contain trusted extension failures
        raise StateError(
            f"extension command {args.extension_id}/{args.extension_command} failed: "
            f"{type(error).__name__}: {error}"
        ) from error
    if not isinstance(result, str):
        raise StateError("extension command returned a non-string result")
    return _Outcome(result + "\n")


_HANDLERS: dict[str, Callable[[_Context], _Outcome]] = {
    "init": _init,
    "discover": lambda c: _Outcome(
        (
            render_discover(c.storage, c.extensions, c.args.json_output)
            if c.args.handlers is None
            else render_handlers(
                c.storage, c.extensions, c.args.handlers or None, c.args.json_output
            )
        )
        + "\n"
    ),
    "docs": lambda c: _Outcome(read_design_document(c.args.document)),
    "inspect": _inspect,
    "visualize": _visualize,
    "tasks": _tasks,
    "usage": _usage,
    "features": _features,
    "codename": _codename,
    "lookup": lambda c: _Outcome(
        render_lookup(
            c.storage,
            c.extensions,
            c.service.tasks,
            c.args.reference,
            c.args.agent,
            c.args.json_output,
        )
        + "\n"
    ),
    "modes": lambda c: _Outcome(_catalog_modes(c.storage, c.extensions) + "\n"),
    "workflows": lambda c: _Outcome(_catalog_workflows(c.storage, c.extensions) + "\n"),
    "runtimes": lambda c: _Outcome(_catalog_runtimes() + "\n"),
    "agents": _agents,
    "projects": lambda c: _Outcome(_catalog_projects(c.extensions) + "\n"),
    "extensions": lambda c: _Outcome(_catalog_extensions(c.extensions) + "\n"),
    "extension": _extension,
    "plan": _plan,
    "lint": _lint,
    "export-skills": _export_skills,
    "start": _start,
    "run": _run_terminal,
    "next": _next,
    "complete": _complete,
    "check": _check,
    "dispute": _dispute,
    "rule": _rule,
    "rules": _rules,
    "interact": _interact,
    "interactions": _interactions,
    "feedback": _feedback,
    "debug": _debug,
    "workflow-feedback": _workflow_feedback,
    "review": _review,
    "fail": _fail,
    "status": _status,
    "wait": _wait,
    "launch": _launch,
    "instruction": _instruction,
    "requirements": _requirements,
    "handoff": _handoff,
    "amend": _amend,
    "record": _record,
    "metadata": _metadata,
    "documents": _documents,
    "onboarding": _onboarding,
    "setup": _setup,
    "items": _items,
    "item": _item,
    "artifacts": _artifacts,
    "add-item": _add_item,
    "update-item": _update_item,
    "resolve-item": _resolve_item,
    "report-item": _report_item,
    "remove-item": _remove_item,
    "add-child": _add_child,
    "update-child": _update_child,
    "start-child": _start_child,
    "reset": _reset,
    "cleanup": _cleanup,
    "config": _config,
    "peer": _peer,
    "adopt": _adopt,
    "updates": lambda c: _Outcome(render_updates(c.storage, c.args)),
    "hook": _hook,
}


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if _runtime_hook_call(arguments):
        return _answer_hook(arguments)
    args = build_parser().parse_args(arguments)
    args.invocation_id = str(uuid.uuid4())
    if (
        getattr(args, "role", None) == "worker"
        and args.command in _MANAGER_ONLY_COMMANDS
    ):
        print(f"ww error: {args.command} is a manager-role command", file=sys.stderr)
        return 1
    if os.environ.get(LAUNCH_VARIABLE) and (
        getattr(args, "role", None) == "manager"
        or args.command in _HEADLESS_REFUSED_COMMANDS
    ):
        print(
            f"ww error: this agent was started headless by ww for one step "
            f"(launch {os.environ[LAUNCH_VARIABLE]}); it performs that step as a "
            f"worker and runs no {args.command} as the manager",
            file=sys.stderr,
        )
        return 1
    if args.command == "next":
        if args.force and not args.force_reason:
            print("ww error: next --force requires --reason", file=sys.stderr)
            return 1
        if args.skip and not (args.force_reason or "").strip():
            print("ww error: next --skip requires --reason", file=sys.stderr)
            return 1
        if args.artifact is not None and not args.skip:
            print("ww error: --artifact on next requires --skip", file=sys.stderr)
            return 1
        if args.yes and not (args.retry or args.force or args.skip or args.replan):
            print(
                "ww error: --yes confirms next --retry, --force, --skip or --replan",
                file=sys.stderr,
            )
            return 1
    if args.command == "start" and args.card is None:
        missing = [
            flag
            for flag, value in (
                ("--requirements", args.requirements),
                ("--description", args.description),
            )
            if value is None
        ]
        if missing:
            print(
                "ww error: start requires "
                + " and ".join(missing)
                + ", or --card with a task card another side sent",
                file=sys.stderr,
            )
            raise SystemExit(2)
    root = (
        (args.root or Path.cwd()).resolve()
        if args.command == "init"
        else _resolve_project_root(args.root)
    )
    try:
        check_state_directory(root)
    except WwError as error:
        print(f"ww error: {error}", file=sys.stderr)
        return 1
    if args.command != "init":
        split_store = _split_store_primary(args, root)
        if args.command in {"run", "start"} and split_store is not None:
            if not args.separate_store:
                print(
                    f"ww error: --root {root} is a git worktree of the ww project "
                    f"at {split_store}; a task started here would live in a "
                    "separate store that ww without --root never reads. Omit "
                    "--root: ww finds the primary checkout's store from any of "
                    "its worktrees. Pass --separate-store to start it there "
                    "anyway.",
                    file=sys.stderr,
                )
                return 1
        else:
            print(_split_store_warning(args, root), end="", file=sys.stderr)
    # Another side's task is never acted on here, nor read from its store to
    # pick the configuration: refuse it before anything reads a task.
    try:
        peers = configured_peers(root)
    except WwError as error:
        print(f"ww error: {error}", file=sys.stderr)
        return 1
    refusal = _peer_reference_refusal(args, peers)
    if refusal is not None:
        print(f"ww error: {refusal}", file=sys.stderr)
        return 1
    try:
        shared = shared_mode(root)
    except WwError as error:
        print(f"ww error: {error}", file=sys.stderr)
        return 1
    if shared is not None:
        print(f"ww warning: {shared_warning(shared)}", file=sys.stderr)
        if shared.refuse_actions and _runs_actions(args):
            print(
                f"ww error: {args.command} would run handlers, hooks, checks or "
                "extension code from files the sandbox can write, and this "
                "checkout sets sandbox.refuse_actions",
                file=sys.stderr,
            )
            return 1
    try:
        # Before the configuration and its extensions load: whose store this is
        # decides whether anything in it may say what runs.
        if _runs_actions(args) and (foreign := store_refusal(state_directory(root))):
            raise StateError(foreign)
        _prepare_state(root, required=_runs_actions(args))
        storage = Storage(root, config=_config_source(args, root))
    except WwError as error:
        print(f"ww error: {error}", file=sys.stderr)
        return 1
    storage.task_persistence.refuse_altered = not _views_altered(args)
    if args.command == "upgrade":
        try:
            sys.stdout.write(upgrade(pre=args.pre, force=args.force, storage=storage))
        except WwError as error:
            print(f"ww error: {error}", file=sys.stderr)
            return 1
        return 0
    # An available update is reported before the command's own output, so an
    # agent relaying that output shows it to the operator first. ``updates``
    # is exempt: it is the command that reports one.
    if args.command != "updates":
        announce(storage, to_stderr=_machine_readable(args))
    # A codename stands for its task's ID in every command that addresses an
    # existing task; ``start`` and ``plan`` name the ID itself.
    if (
        args.command not in {"start", "plan"}
        and getattr(args, "task_id", None)
        and peer_reference(args.task_id, peers) is None
    ):
        args.task_id = resolve_task(storage.task_persistence, args.task_id)
        owned = _peer_owned_refusal(args, storage, peers)
        if owned is not None:
            print(f"ww error: {owned}", file=sys.stderr)
            return 1
        try:
            untrusted = untrusted_refusal(
                storage, args.command, args.task_id
            ) or _altered_refusal(args, storage)
        except WwError as error:
            untrusted = str(error)
        if untrusted is not None:
            print(f"ww error: {untrusted}", file=sys.stderr)
            return 1
    workflow = cast(str | None, getattr(args, "workflow", None))
    task_id = cast(str | None, getattr(args, "task_id", None))
    logged = args.command not in _READ_ONLY_COMMANDS and not (
        (
            args.command == "rules"
            and args.rules_action in {None, "stats", "candidates", "run"}
        )
        or (
            args.command == "feedback"
            and (args.feedback_action not in {"record", "prune"} or args.dry_run)
        )
        or (args.command == "onboarding" and not args.assignments)
        or (args.command == "debug" and args.debug_action not in {"note", "flag"})
        or (args.command == "review" and args.review_action == "status")
        or (args.command == "migrate" and not args.apply)
    )

    # A store records the side that writes it, once; a store another side
    # created means two sides share it, which is worth a warning.
    if logged:
        try:
            mismatch = record_side(storage.runtime_path)
        except WwError as error:
            print(f"ww error: {error}", file=sys.stderr)
            return 1
        except OSError:
            mismatch = None
        if mismatch is not None:
            print(f"ww warning: {mismatch}", file=sys.stderr)

    # The project's agents, once its settings are read; the built-ins before.
    agents: tuple[Agent, ...] | None = None

    def log(outcome: str, error: str | None, *scope: str | None) -> None:
        record_workflow, record_task = scope if scope else (workflow, task_id)
        storage.append_log(
            _log_record(
                args.command,
                record_workflow,
                record_task,
                outcome,
                error,
                args,
                agents,
            )
        )

    # ``migrate`` runs before anything loads the configuration or the
    # extensions' settings: a removed construct it fixes stops them loading.
    if args.command == "migrate":
        if logged:
            log("started", None)
        code = migrate_command(storage, args)
        if logged:
            log("ok" if code == 0 else "error", None if code == 0 else "migrate failed")
        return code

    extensions: ExtensionRegistry | None = None
    try:
        extensions = ExtensionRegistry.discover(
            storage.root, storage.project_config_path
        )
        agents = AgentRegistry.of(extensions).known()
        service = WorkflowService(storage, extensions=extensions)
        if args.command != "lint":
            notices = _configuration_deprecations(storage, extensions)
            shown = _unshown_deprecations(
                storage, getattr(args, "task_id", None), notices
            )
            for notice in shown:
                print(f"ww warning: {notice}", file=sys.stderr)
            if shown and getattr(args, "task_id", None):
                print(
                    "ww: deprecation warnings are shown once per task; "
                    f"`{ww_command()} lint` lists them all.",
                    file=sys.stderr,
                )
        _warn_reached_files(storage)
        # Check what the force would do before asking the operator to approve
        # it, so a refused force is reported instead of confirmed and refused.
        if args.command == "next" and args.force:
            effect = service.force_target(args.task_id)
            if not _confirm_force_next(effect, assume_yes=args.yes):
                return 1
            args.confirmation = _confirmation(args.yes)
        # Check that something can be retried before asking the operator to
        # accept a duplicate effect, so a refused retry is reported, not
        # confirmed and then refused.
        if args.command == "next" and args.retry:
            service.check_retry(args.task_id)
            if not confirm_interrupted_retry(assume_yes=args.yes):
                return 1
            args.confirmation = _confirmation(args.yes)
        # Every skip is the operator's: ww says what it passes over first.
        if args.command == "next" and args.skip:
            effect = service.skip_target(
                args.task_id, artifact=args.artifact is not None
            )
            if not confirm_operator(
                "ww next --skip",
                effect,
                "Skip it?",
                "Skip",
                assume_yes=args.yes,
            ):
                return 1
            args.confirmation = _confirmation(args.yes)
        # A replan that rewinds runs finished steps again: the operator agrees
        # to that, knowing which ones, before anything changes.
        if args.command == "next" and args.replan:
            change = service.plan_change(args.task_id)
            if change is not None and change.refusal is None and change.reruns:
                if not confirm_operator(
                    "ww next --replan",
                    "run these finished steps again under the new definition: "
                    + ", ".join(change.reruns),
                    "Replan and rerun them?",
                    "Replan",
                    assume_yes=args.yes,
                ):
                    return 1
                args.confirmation = _confirmation(args.yes)
        if logged:
            log("started", None)
        # Every command this invocation prints starts with the project's ww.
        with printed_executable(
            project_command(
                extensions.config.executable, storage.root, installed=bool(peers)
            ),
            installed=bool(peers),
        ):
            result = _HANDLERS[args.command](
                _Context(args, storage, extensions, service, peers)
            )
    except WwError as error:
        if logged:
            with contextlib.suppress(OSError, WwError):
                log("error", str(error))
        _warn_extension_notices(args, extensions)
        _warn_altered(args, storage)
        advice = (
            f"\n{UNREADABLE_TASK_ADVICE}"
            if isinstance(error, UnreadableTaskError)
            and not isinstance(error, AlteredTaskError)
            else ""
        )
        print(
            f"ww error: {error}{_worktree_root_hint(args, root)}{advice}",
            file=sys.stderr,
        )
        return 1
    _warn_extension_notices(args, extensions)
    _warn_altered(args, storage)
    if logged:
        log(
            "error" if result.error is not None else "ok",
            result.error,
            result.workflow,
            result.task_id,
        )
    if result.exit_code == 0 and args.command in _PRUNING_COMMANDS:
        _prune_snapshots(service)
    if (
        result.exit_code == 0
        and args.command in _USAGE_COMMANDS
        and extensions is not None
    ):
        _collect_usage(storage, extensions)
    if result.exit_code == 0 and args.command in _RUN_COMMANDS and result.task_id:
        _note_run(service, storage, result.task_id)
    sys.stdout.write(result.text)
    return result.exit_code


def _configuration_deprecations(
    storage: Storage, extensions: ExtensionRegistry
) -> tuple[str, ...]:
    """The deprecated constructs the configuration files hold.

    Loading migrates them in memory; these are its notices for the workflow
    files and the settings files, the root's and each configured project's.
    A file that does not load is left for the command to report.
    """
    notices: list[str] = []
    with contextlib.suppress(OSError, WwError):
        notices.extend(
            notice
            for notice in compose_configuration(storage.config_path).notices
            if notice.startswith(_DEPRECATED)
        )
    with contextlib.suppress(OSError, WwError):
        notices.extend(extensions.config.notices)
        for project in extensions.config.projects:
            notices.extend(extensions.project_settings(project.name).notices)
    return tuple(notices)


# The deprecation warnings already shown for each task, by digest, so a task's
# commands repeat none of them.
DEPRECATIONS_SHOWN_FILE = "deprecations-shown.json"


def _unshown_deprecations(
    storage: Storage, task_id: object, notices: tuple[str, ...]
) -> tuple[str, ...]:
    """The ``notices`` not yet shown for ``task_id``, now marked shown.

    A command that names no task shows them all. A store that cannot be read
    or written only means a warning is shown again.
    """
    if not notices or not isinstance(task_id, str) or not task_id:
        return notices
    path = storage.runtime_path / DEPRECATIONS_SHOWN_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    earlier = data.get(task_id)
    shown = (
        {each for each in earlier if isinstance(each, str)}
        if isinstance(earlier, list)
        else set()
    )
    digests = {
        notice: hashlib.sha256(notice.encode("utf-8")).hexdigest()[:16]
        for notice in notices
    }
    unshown = tuple(notice for notice in notices if digests[notice] not in shown)
    if unshown:
        data[task_id] = sorted(shown | {digests[notice] for notice in unshown})
        with contextlib.suppress(OSError):
            storage.runtime_path.mkdir(parents=True, exist_ok=True)
            storage.locks.atomic_write(path, json.dumps(data, sort_keys=True) + "\n")
    return unshown


def _warn_reached_files(storage: Storage) -> None:
    """Warn about each file a configured command reaches that is missing
    where ww reads its configuration.

    The snapshot keeps what it lacks; the checkout's scan is kept until a
    file it looked at changes. A warning only: nothing here fails a command.
    """
    snapshots = ConfigSnapshots(storage.root)
    try:
        missing = snapshots.missing(storage.config)
    except Exception:  # noqa: BLE001 - an early warning never breaks a command
        return
    for reach in missing:
        print(
            f"ww warning: {snapshots.missing_notice(reach, storage.config)}",
            file=sys.stderr,
        )


def _warn_extension_notices(
    args: argparse.Namespace, extensions: ExtensionRegistry | None
) -> None:
    """Warn about the extensions this command loaded, as for the configuration.

    ``lint`` lists them with its own notices instead.
    """
    if extensions is None or args.command == "lint":
        return
    for notice in extensions.notices:
        print(f"ww warning: {notice}", file=sys.stderr)


def _config_source(args: argparse.Namespace, root: Path) -> ConfigSource:
    """Where this invocation reads ww's configuration.

    A command that edits the configuration reads the checkout, where the
    edit is made; one addressing a task whose run pinned a commit reads that
    commit's snapshot; any other, ``start`` included, which pins anew, the
    ref's current commit.
    """
    snapshots = ConfigSnapshots(root)
    if args.command in _CHECKOUT_CONFIG_COMMANDS or (
        args.command == "rules"
        and args.rules_action not in {None, "stats", "candidates"}
    ):
        return snapshots.checkout()
    task_id = getattr(args, "task_id", None)
    if args.command not in {"start", "config"} and isinstance(task_id, str) and task_id:
        state = _pinned_state(root, task_id)
        if state is not None and state.config_commit is not None:
            return snapshots.pinned(state.config_commit, state.config_ref)
    return snapshots.current()


# The arguments through which a command names a task.
_TASK_ARGUMENTS = ("task_id", "reference", "task")


# What ``sandbox.refuse_actions`` refuses: commands that run handlers, hooks,
# checks, agents or extension commands, besides ``rules run`` and
# ``agents --check``.
_SHARED_REFUSED_COMMANDS = frozenset(
    {
        "start",
        "run",
        "next",
        "wait",
        "complete",
        "check",
        "fail",
        "start-child",
        "launch",
        "adopt",
        "extension",
    }
)
# The commands that accept another side's task: ``status`` and ``documents``
# show it read-only, ``adopt`` starts a run of it here. ``usage`` and the
# reports take their references apart from a task argument.
_PEER_REFERENCE_COMMANDS = frozenset({"status", "adopt", "documents"})


def _runs_actions(args: argparse.Namespace) -> bool:
    """Whether the command runs handlers, hooks, checks, agents or extensions."""
    if args.command == "rules":
        return getattr(args, "rules_action", None) == "run"
    if args.command == "agents":
        return bool(getattr(args, "check", False))
    return args.command in _SHARED_REFUSED_COMMANDS


def _peer_reference_refusal(
    args: argparse.Namespace, peers: tuple[Peer, ...]
) -> str | None:
    """Why the command is refused, when it names another side's task.

    A peer's task runs in its own store; nothing here reads its state to act
    on it, and only ``ww adopt`` takes it over. ``status`` shows it read-only.
    """
    if not peers or args.command in _PEER_REFERENCE_COMMANDS:
        return None
    for name in _TASK_ARGUMENTS:
        value = getattr(args, name, None)
        if isinstance(value, str) and (peer := peer_reference(value, peers)):
            return peer_refusal(value, peer)
    return None


# Commands whose task argument may name what is no task here yet, or is not a
# task at all, so another side's task of that name is no mistake.
_OPEN_TASK_ARGUMENTS = frozenset({"start", "plan", "record", "lookup", "feedback"})


def _peer_owned_refusal(
    args: argparse.Namespace, storage: Storage, peers: tuple[Peer, ...]
) -> str | None:
    """Why the command is refused, when only another side has the task named.

    ``TASK-3`` typed without its side names no task here; saying whose it is
    helps more than saying it is unknown.
    """
    if args.command in _OPEN_TASK_ARGUMENTS or storage.task_persistence.task_exists(
        args.task_id
    ):
        return None
    return _peer_owner(args.task_id, peers)


def _peer_owner(reference: str, peers: tuple[Peer, ...]) -> str | None:
    found = find_peer_task(peers, reference)
    return foreign_refusal(found.reference, found.peer) if found else None


# Commands that only show a task, or discard or accept it: on a task whose
# state is not as ww left it they warn, and every other command stops.
# ``instruction`` is not one: its page has an agent act on the plan.
_VIEWING_COMMANDS = (ALLOWED_COMMANDS - {"instruction"}) | {
    "debug",
    "discover",
    "features",
    "interactions",
    "lint",
    "plan",
    "tasks",
    "usage",
    "visualize",
    "workflow-feedback",
}


def _views_altered(args: argparse.Namespace) -> bool:
    return args.command in _VIEWING_COMMANDS


def _altered_refusal(args: argparse.Namespace, storage: Storage) -> str | None:
    """Why the command may not act on its task: its state was changed."""
    if _views_altered(args):
        return None
    return storage.task_persistence.altered_state(args.task_id)


def _warn_altered(args: argparse.Namespace, storage: Storage) -> None:
    """Warn about each task shown whose state is not as ww left it."""
    if args.command in {"reset", "peer"}:
        return
    for task_id, problem in storage.task_persistence.altered.items():
        print(
            f"ww warning: {task_id} is not as ww left it: {problem}. It is shown "
            "as found, and ww acts on none of it until you accept it with `ww "
            f"peer trust {task_id} --yes`",
            file=sys.stderr,
        )


def _pinned_state(root: Path, task_id: str) -> ExecutionState | None:
    """The run a task command addresses, when its state can be read.

    Anything unreadable is left to the command, which reports it. So is a
    state ww did not write: it would choose the configuration, and with it the
    extensions, this process loads.
    """
    tasks = FileTaskStorageAdapter(root)
    tasks.refuse_altered = True
    try:
        return tasks.read_execution_state(bare_request_id(task_id))
    except (WwError, ValueError, OSError):
        return None


def _prune_snapshots(service: WorkflowService) -> None:
    """Remove the snapshots no open run reads once a run may have ended.

    The ref's current commit is kept for the next command. A failure here
    never fails the command that ran.
    """
    snapshots = ConfigSnapshots(service.storage.root)
    if len(snapshots.snapshots()) <= 1:
        return
    with contextlib.suppress(Exception):
        snapshots.prune(_read_snapshots(service, snapshots))


def _read_snapshots(service: WorkflowService, snapshots: ConfigSnapshots) -> set[str]:
    """The commits whose snapshot is still read: open runs' and the ref's."""
    current = snapshots.current().commit
    return {*service.configuration_pins(), *((current,) if current else ())}


def _runtime_hook_call(arguments: list[str]) -> bool:
    """Whether an agent is calling one of ww's hooks, not setting them up."""
    return any(
        value == "hook"
        and index + 1 < len(arguments)
        and arguments[index + 1] in HOOK_EVENTS
        for index, value in enumerate(arguments)
    )


def _answer_hook(arguments: list[str]) -> int:
    """Answer an agent's hook call; this never breaks the agent.

    Any failure, a bad argument included, exits 0 with no output: exit code
    2 means "continue" to some agents' stop hooks, and an unexpected message
    would become part of the agent's context. Every call is still written to
    the audit log, with ww's decision, so a session can be followed there.
    """
    storage: Storage | None = None
    args: argparse.Namespace | None = None
    agents: tuple[Agent, ...] | None = None
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            args = build_parser().parse_args(arguments)
        args.invocation_id = str(uuid.uuid4())
        root = _resolve_project_root(args.root)
        if not is_project_root(root):
            return 0
        storage = Storage(root)
        if shared_mode(root) is not None:
            # Nobody chose to run anything: a hook in a checkout the sandbox
            # can write loads no extension and runs no git there.
            _log_hook(storage, args, "ok", "shared", None)
            return 0
        payload = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
        extensions = ExtensionRegistry.discover(root, root / SETTINGS_FILE)
        config = extensions.config
        registry = AgentRegistry.of(extensions)
        agents = registry.known()
        agent = registry.resolve(args.agent)
        collector = project_collector(storage, extensions)
        peers = bool(configured_peers(root))
        with printed_executable(
            project_command(config.executable, root, installed=peers),
            installed=peers,
        ):
            answer = answer_hook(
                storage,
                agent,
                args.hook_action,
                payload,
                on_request=config.on_request,
                on_turn=lambda turn: collector.record_turn(agent, turn),
                **_session_work(storage, extensions, args.agent),
            )
    except BaseException as error:  # noqa: BLE001 - a hook must never break the agent
        if isinstance(error, KeyboardInterrupt):
            return 0
        _log_hook(storage, args, "error", type(error).__name__, agents)
        return 0
    _log_hook(storage, args, "ok", answer.decision, agents)
    sys.stdout.write(answer.text)
    return 0


def _session_work(
    storage: Storage, extensions: ExtensionRegistry, agent: str
) -> dict[str, Callable[[HookPayload], str]]:
    """The hooks' session callbacks; none where ww is off or only on request."""
    config = extensions.config
    if config.disabled or config.on_request:
        return {}
    return {
        "on_session_start": lambda payload: begin_session(
            storage, extensions, agent, payload.session, payload.directory
        ),
        "on_stop": lambda payload: register_session_commits(
            storage, extensions, agent, payload.session, payload.directory
        ),
    }


def _log_hook(
    storage: Storage | None,
    args: argparse.Namespace | None,
    outcome: str,
    decision: str,
    agents: tuple[Agent, ...] | None = None,
) -> None:
    """Record one hook call and what ww decided, never the agent's payload."""
    if storage is None or args is None:
        return
    record: dict[str, object] = {
        **_log_record("hook", None, None, outcome, None, args, agents),
        "hook_event": args.hook_action,
        "hook_agent": args.agent,
        "hook_decision": decision,
    }
    with contextlib.suppress(Exception):
        storage.append_log(record)


def _machine_readable(args: argparse.Namespace) -> bool:
    """Whether this invocation's stdout is meant for a program."""
    return bool(getattr(args, "json_output", False)) or (
        args.command in _MACHINE_READABLE_COMMANDS
    )


def _primary_checkout(directory: Path) -> Path | None:
    """The checkout owning the git directory ``directory`` shares, if any."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=directory,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    common_dir = Path(result.stdout.strip())
    if not common_dir.is_absolute():
        common_dir = directory / common_dir
    resolved = common_dir.resolve()
    return resolved.parent if resolved.name == ".git" else None


def _checkout_of(directory: Path) -> Path | None:
    """The top of the git checkout, primary or linked, holding ``directory``."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=directory,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return Path(result.stdout.strip()).resolve()


def _prepare_state(root: Path, *, required: bool) -> None:
    """Make a moved state folder ready, and say what the operator should know.

    A command that only reads goes on without one it cannot create.
    """
    try:
        prepare_state_directory(root)
    except StateError:
        if required:
            raise
        return
    if listed_by_git(root):
        print(
            f"ww warning: git does not ignore every file in the state folder "
            f"{state_directory(root)} ({STATE_VARIABLE}), so ww's state can count "
            "as a change of the project and be committed; stop tracking it "
            "(`git rm -r --cached`) and ignore it in .gitignore",
            file=sys.stderr,
        )
    if (earlier := left_behind(root)) is not None:
        print(
            f"ww warning: ww now keeps its state in {state_directory(root)} "
            f"({STATE_VARIABLE}); the tasks in {earlier} stay there unread. "
            f"Unset {STATE_VARIABLE} to use them. This is said once.",
            file=sys.stderr,
        )


def _worktree_root_hint(args: argparse.Namespace, root: Path) -> str:
    """Why a task command failed when its state is in another checkout's store.

    ww's task state lives in the primary checkout: an explicit ``--root`` at
    one of its worktrees reads an empty store there. The other way round, a
    worktree whose own store holds the task, written there under ``--root``,
    is not read when ``--root`` is omitted. Empty when neither is the case.
    """
    task_id = getattr(args, "task_id", None)
    if not isinstance(task_id, str) or not task_id:
        return ""
    task = Path("tasks") / bare_request_id(task_id)
    state = state_directory(root)
    if (state / task).exists():
        return ""
    if args.root is None:
        checkout = _checkout_of(Path.cwd())
        if checkout is None or checkout == root:
            return ""
        separate = state_directory(checkout)
        if not (separate / task).exists():
            return ""
        return (
            f"\nThe task's state is in {separate}, a separate store that "
            f"this git worktree got under --root; ww reads {state} without "
            f"it. Pass --root {checkout} to reach the task there."
        )
    primary = _primary_checkout(root)
    if (
        primary is None
        or primary == root
        or not (state_directory(primary) / task).exists()
    ):
        return ""
    return (
        f"\n--root {root} is a git worktree; the task's state lives in the "
        f"primary checkout, {primary}. Omit --root: ww finds it from any of "
        "its worktrees."
    )


def _split_store_primary(args: argparse.Namespace, root: Path) -> Path | None:
    """The ww project's primary checkout when ``--root`` names its worktree.

    ``None`` when ``--root`` is omitted, or names no linked worktree of a
    ww project.
    """
    if args.root is None:
        return None
    primary = _primary_checkout(root)
    if primary is None or primary == root or not is_project_root(primary):
        return None
    return primary


def _split_store_warning(args: argparse.Namespace, root: Path) -> str:
    """A warning when ``--root`` names a linked worktree of a ww project.

    ww's state belongs to the primary checkout; a store in one of its
    worktrees holds tasks the primary checkout, and ww run without
    ``--root``, never see. Empty when ``--root`` is not such a worktree.
    ``start`` refuses such a root instead, unless ``--separate-store``
    asks for that store deliberately.
    """
    primary = _split_store_primary(args, root)
    if primary is None:
        return ""
    return (
        f"ww warning: --root {root} is a git worktree of the ww project at "
        f"{primary}; its tasks go to a separate store in {state_directory(root)}, "
        "which ww without --root does not read. Omit --root to use the primary "
        "checkout's store.\n"
    )


def _resolve_project_root(explicit_root: Path | None) -> Path:
    """Find the durable project root when invoked from a linked worktree.

    A linked Git worktree has its own checkout but shares the primary
    repository's git directory. ww's task state, configuration, and runtime
    files belong to that primary project, so an omitted ``--root`` follows the
    shared git directory back to its checkout. An explicit ``--root`` is always
    honored for embedded and non-Git projects.
    """
    if explicit_root is not None:
        return explicit_root.resolve()
    current = Path.cwd().resolve()
    primary = _primary_checkout(current)
    if primary is not None:
        return primary
    for candidate in (current, *current.parents):
        if (candidate / WORKFLOWS_FILE).is_file() or holds_state(candidate):
            return candidate
    return current
