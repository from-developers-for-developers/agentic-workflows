# SPDX-License-Identifier: GPL-3.0-or-later
"""Instruction contract and serialization."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from ww.agents import Agent, TokenCounts, Transport
from ww.amendments import Amendment
from ww.assessments import AssessmentOutcome
from ww.children import ChildTask
from ww.contracts import (
    CallerRole,
    Control,
    InstructionStatus,
    ItemStatus,
    NextRole,
    OperatorReason,
    PlanItemKind,
    RecoveryAction,
    StepRole,
)
from ww.execution_models import WorkflowRunSummary
from ww.plan import PlannedMode
from ww.reviews import ReviewSuggestion

if TYPE_CHECKING:
    from ww.replanning import PlanChange
from ww.workflow_config import (
    ChoiceDefinition,
    ProvidedVariable,
    SavedMetadata,
)


@dataclass(frozen=True)
class FeatureMapsDue:
    """What a step that writes the feature maps answers for, as its page
    shows it: each touched map with its documents, the changed files no map
    covers, the pointers that no longer resolve, and the reading steps' gaps.
    ``measured`` is false without Git, when there is nothing to compare."""

    measured: bool = True
    maps: tuple[tuple[str, tuple[str, ...]], ...] = ()
    unmapped: tuple[str, ...] = ()
    broken: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "measured": self.measured,
            "maps": [{"name": name, "docs": list(docs)} for name, docs in self.maps],
            "unmapped": list(self.unmapped),
            "broken": list(self.broken),
            "gaps": list(self.gaps),
        }


@dataclass(frozen=True)
class RecoveryCommand:
    """One operator choice for an interrupted automatic item."""

    action: RecoveryAction
    command: str

    def to_dict(self) -> dict[str, str]:
        return {"action": self.action, "command": self.command}


@dataclass(frozen=True)
class StepHandover:
    """One completed step's handover, an input to the workflow summary."""

    step: str
    artifact: str
    summary: str | None

    def to_dict(self) -> dict[str, str | None]:
        return {"step": self.step, "artifact": self.artifact, "summary": self.summary}


@dataclass(frozen=True)
class GotoNotice:
    """How a goto brought the flow to this step, for its page.

    ``kind`` is ``target`` for the step a goto sent the flow back to,
    ``path`` for a step after it that runs again on the way back to the step
    that asked, ``source`` for that step itself, and ``ahead`` for the step
    a goto skipped ahead to.
    ``round`` counts the gotos of that edge, and ``text`` is the summary of
    the step that asked followed by any goto detail; ``artifact`` is that
    step's artifact.
    """

    kind: str
    source: str
    target: str
    round: int
    text: str | None
    artifact: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "source": self.source,
            "target": self.target,
            "round": self.round,
            "text": self.text,
            "artifact": self.artifact,
        }


@dataclass(frozen=True)
class DocumentTask:
    """A document the active step must create or update, with its file."""

    name: str
    instruction: str
    path: str
    exists: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "instruction": self.instruction,
            "path": self.path,
            "exists": self.exists,
        }


HeadlessState = Literal["not_started", "queued", "running", "failed", "refused"]


@dataclass(frozen=True)
class HeadlessView:
    """The headless run of the step in hand, as the manager's page shows it.

    ``not_started``: ``next`` will start it; ``queued``: it waits for one of
    the agent's ``max_parallel`` places; ``refused``: its program failed
    the checks (``findings``); ``running``: the manager waits with
    ``wait_command``; ``failed``: it ended without completing the step, for
    ``reason``, and the manager chooses ``resume_command`` (when the agent
    named its session), ``relaunch_command`` or ``session_command``.
    """

    state: HeadlessState
    agent: str
    wait_command: str
    relaunch_command: str
    session_command: str
    launch_id: str | None = None
    status: str | None = None
    reason: str | None = None
    exit_code: int | None = None
    session_id: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    output_log: str | None = None
    error_log: str | None = None
    output_tail: tuple[str, ...] = ()
    error_tail: tuple[str, ...] = ()
    usage: TokenCounts | None = None
    resume_command: str | None = None
    findings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "agent": self.agent,
            "launch_id": self.launch_id,
            "status": self.status,
            "reason": self.reason,
            "exit_code": self.exit_code,
            "session_id": self.session_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "output_log": self.output_log,
            "error_log": self.error_log,
            "output_tail": list(self.output_tail),
            "error_tail": list(self.error_tail),
            "usage": self.usage.to_dict() if self.usage is not None else None,
            "wait_command": self.wait_command,
            "resume_command": self.resume_command,
            "relaunch_command": self.relaunch_command,
            "session_command": self.session_command,
            "findings": list(self.findings),
        }


@dataclass(frozen=True)
class BranchView:
    """One branch of the parallel step in progress, as a page shows it.

    ``requested_*`` and ``profile`` are what the branch's subagent runs
    with, ``None`` or ``auto`` leaving the choice to whoever launches it;
    ``instruction_command`` prints the branch's own page, and ``artifact``
    is the absolute path of its recorded artifact, ``None`` until then.
    """

    name: str
    description: str
    instruction_command: str
    requested_agent: str | None = None
    requested_model: str | None = None
    requested_reasoning: str | None = None
    profile: str | None = None
    profile_instruction: str | None = None
    artifact: str | None = None
    # How the branch's agent runs, and its headless run when ww starts it.
    requested_run: Transport = "session"
    headless: HeadlessView | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "description": self.description,
            "instruction_command": self.instruction_command,
            "requested_run": self.requested_run,
            "headless": self.headless.to_dict() if self.headless else None,
            "requested_agent": self.requested_agent,
            "requested_model": self.requested_model,
            "requested_reasoning": self.requested_reasoning,
            "profile": self.profile,
            "profile_instruction": self.profile_instruction,
            "artifact": self.artifact,
        }


@dataclass(frozen=True)
class BranchPage:
    """The page of one branch of a parallel step, for the worker running it.

    It changes nothing: the worker does the branch's work and records its
    artifact with ``completion_command``; the group's performer completes
    the step once every branch has.  ``action_text`` is the branch's prompt
    with the group's ``artifact_from`` inputs; ``siblings`` are the other
    branches, which run at the same time.
    """

    task_id: str
    workflow: str
    step: str
    branch: BranchView
    action_text: str
    completion_command: str
    siblings: tuple[str, ...] = ()
    task_requirements: str | None = None
    requirements_command: str | None = None
    task_amendments: tuple[Amendment, ...] = ()
    working_directory: str | None = None
    modes: tuple[PlannedMode, ...] = ()
    readonly: bool = False
    readonly_except: tuple[str, ...] = ()
    # Lists the earlier steps' artifacts, which ``action_text`` may name.
    artifacts_command: str | None = None
    task_codename: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            **(
                {"task_codename": self.task_codename}
                if self.task_codename is not None
                else {}
            ),
            "workflow": self.workflow,
            "step": self.step,
            "branch": self.branch.to_dict(),
            "siblings": list(self.siblings),
            "action_text": self.action_text,
            "task_requirements": self.task_requirements,
            "requirements_command": self.requirements_command,
            "task_amendments": [entry.to_dict() for entry in self.task_amendments],
            "working_directory": self.working_directory,
            "modes": [mode.to_dict() for mode in self.modes],
            "readonly": self.readonly,
            "readonly_except": list(self.readonly_except),
            "artifacts_command": self.artifacts_command,
            "completion_command": self.completion_command,
        }


@dataclass(frozen=True)
class BranchRecorded:
    """What ``complete --branch`` recorded, and what the group still waits for."""

    task_id: str
    step: str
    branch: str
    artifact: str
    recorded: tuple[str, ...]
    missing: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            "step": self.step,
            "branch": self.branch,
            "artifact": self.artifact,
            "recorded": list(self.recorded),
            "missing": list(self.missing),
        }


@dataclass(frozen=True)
class InteractCommands:
    """The commands of an interactive step, spelled for the role that holds it."""

    # Record the whole conversation and end it: a heredoc transcript, with
    # the pick in the same call on a step with choices.
    transcript: str
    operator: str
    agent: str
    choice: str
    end: str
    # Serve the operator page and wait on it; a ``ui`` stage only.
    wait: str
    # Show the step again after the operator paused and returned.
    resume: str

    def to_dict(self) -> dict[str, str]:
        return {
            "transcript": self.transcript,
            "operator": self.operator,
            "agent": self.agent,
            "choice": self.choice,
            "end": self.end,
            "wait": self.wait,
            "resume": self.resume,
        }


@dataclass(frozen=True)
class ConversationEntry:
    """One recorded entry of the current step's conversation."""

    at: str
    speaker: str
    text: str

    def to_dict(self) -> dict[str, str]:
        return {"at": self.at, "speaker": self.speaker, "text": self.text}


@dataclass(frozen=True)
class RuleLine:
    """One rule the active step is given, as its page lists it.

    ``has_command`` rules are checked by ww when the step completes; the
    others the worker follows and reports on in its artifact.
    """

    id: str
    summary: str
    paths: tuple[str, ...] = ()
    contains_in_file: tuple[str, ...] = ()
    contains_in_diff: tuple[str, ...] = ()
    has_command: bool = False
    hook: bool = False
    interpretation: str | None = None
    # The converted derived check that checks a rule without a command, or,
    # with ``missing``, the converted check that does not apply here.
    check: str | None = None
    # A verifier judges the rule because its converted ``check`` does not
    # apply: this configuration file is missing where ww reads its configuration.
    missing: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "summary": self.summary,
            "paths": list(self.paths),
            "contains_in_file": list(self.contains_in_file),
            "contains_in_diff": list(self.contains_in_diff),
            "has_command": self.has_command,
            "hook": self.hook,
            "interpretation": self.interpretation,
            "check": self.check,
            "missing": self.missing,
        }


@dataclass(frozen=True)
class FixFailure:
    """One check that failed when the worker last completed the step.

    ``failures`` counts the rejected completions this check failed in this
    step, against its own ``max_fixes``: reaching it stops the step for the
    operator.
    """

    id: str
    hook: bool
    text: str | None
    command: str
    output: str
    # A verifier's verdict rather than a command: ``output`` is its evidence.
    judged: bool = False
    # For a derived check: the rules it covers, whose texts are ``text``.
    covers: tuple[str, ...] = ()
    failures: int = 0
    max_fixes: int = 1

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "hook": self.hook,
            "text": self.text,
            "command": self.command,
            "output": self.output,
            "judged": self.judged,
            "covers": list(self.covers),
            "failures": self.failures,
            "max_fixes": self.max_fixes,
        }


@dataclass(frozen=True)
class CheckUnavailable:
    """One check that could not run when the step's checks ran, and why.

    It is neither passed nor failed: a verifier judges the rules it checks.
    """

    id: str
    reason: str
    hook: bool = False

    def to_dict(self) -> dict[str, object]:
        return {"id": self.id, "reason": self.reason, "hook": self.hook}


@dataclass(frozen=True)
class DisputeView:
    """A worker's dispute of a check, as the operator decides it.

    ``failure`` is the disputed check as it last failed, ``reason`` the
    worker's argument, ``attempt`` the rejected completion it answers.
    """

    failure: FixFailure
    reason: str
    attempt: int

    def to_dict(self) -> dict[str, object]:
        return {
            "check": self.failure.to_dict(),
            "reason": self.reason,
            "attempt": self.attempt,
        }


@dataclass(frozen=True)
class CheckPreview:
    """What ``ww check`` found: the step's checks run now, nothing recorded.

    ``failures`` are shown like a fix page; ``passed`` and ``not_applicable``
    name the other checks and ``unavailable`` those that could not run;
    ``judged`` are the rules a verifier judges only when the step completes,
    as far as the change set so far reaches, ``judged_out_of_scope`` the
    scoped ones it does not, and ``judged_left_out`` those a rule selection
    left out; ``waived`` the checks the operator waived.
    """

    task_id: str
    step: str
    checks: int
    failures: tuple[FixFailure, ...] = ()
    passed: tuple[str, ...] = ()
    not_applicable: tuple[str, ...] = ()
    unavailable: tuple[CheckUnavailable, ...] = ()
    judged: tuple[RuleLine, ...] = ()
    judged_out_of_scope: tuple[str, ...] = ()
    judged_left_out: tuple[str, ...] = ()
    waived: tuple[tuple[str, str], ...] = ()
    all_files: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            "step": self.step,
            "checks": self.checks,
            "passed": not self.failures,
            "failures": [failure.to_dict() for failure in self.failures],
            "passed_checks": list(self.passed),
            "not_applicable": list(self.not_applicable),
            "unavailable": [check.to_dict() for check in self.unavailable],
            "judged_at_completion": [rule.to_dict() for rule in self.judged],
            "judged_out_of_scope": list(self.judged_out_of_scope),
            "judged_left_out": list(self.judged_left_out),
            "waived": dict(self.waived),
            "all_files": self.all_files,
        }


@dataclass(frozen=True)
class VerificationRuleLine:
    """One rule on a verification page, which the verifier judges.

    ``paths``, ``contains_in_file`` and ``contains_in_diff`` are its scope,
    and ``files`` the changed files in that scope; all empty for an unscoped
    rule, which the whole change set is in scope of.
    """

    id: str
    text: str
    interpretation: str | None = None
    # Its ``check`` does not run here: a converted check whose configuration
    # file ``missing`` names is not in the configuration read, or the rule's
    # own or derived check was found ``unavailable`` for the reason given.
    check: str | None = None
    missing: str | None = None
    unavailable: str | None = None
    paths: tuple[str, ...] = ()
    contains_in_file: tuple[str, ...] = ()
    contains_in_diff: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    # The failures the step's previous verification round found for it.
    previous_failures: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "text": self.text,
            "interpretation": self.interpretation,
            "check": self.check,
            "missing": self.missing,
            "unavailable": self.unavailable,
            "paths": list(self.paths),
            "contains_in_file": list(self.contains_in_file),
            "contains_in_diff": list(self.contains_in_diff),
            "files": list(self.files),
            "previous_failures": list(self.previous_failures),
        }


@dataclass(frozen=True)
class VerificationPage:
    """What a verification item's worker needs: the rules and the evidence.

    ``files`` is the verified step's change set, or every file when
    ``all_files`` (no git); ``diff_command`` shows the change itself;
    ``draft_artifact`` is the path of the step worker's held artifact.
    ``subject`` is a readonly run's: ``branch`` when ``files`` are the
    branch's change set, ``files`` when they are existing files judged
    whole; ``None`` when they are what the step changed.
    """

    step: str
    rules: tuple[VerificationRuleLine, ...]
    files: tuple[str, ...] = ()
    all_files: bool = False
    diff_command: str | None = None
    draft_artifact: str | None = None
    adjustments: str | None = None
    subject: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "step": self.step,
            "rules": [rule.to_dict() for rule in self.rules],
            "files": list(self.files),
            "all_files": self.all_files,
            "diff_command": self.diff_command,
            "draft_artifact": self.draft_artifact,
            "adjustments": self.adjustments,
            "subject": self.subject,
        }


@dataclass(frozen=True)
class FixRequired:
    """ww refused the step's completion: the failed checks and the count.

    Each failure carries its own count; ``limiting`` is the failed check
    nearest its limit, ``attempt`` that check's failures so far and
    ``max_fixes`` its limit, since the step stops when any one check reaches
    its own. ``unavailable`` are the checks that could not run, which count
    nowhere. ``draft_artifact`` is the text of the rejected artifact, shown
    for the worker to revise; the next completion's artifact replaces it
    entirely.
    """

    attempt: int
    max_fixes: int
    limiting: str
    checks: int
    failures: tuple[FixFailure, ...]
    unavailable: tuple[CheckUnavailable, ...] = ()
    draft_artifact: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "attempt": self.attempt,
            "max_fixes": self.max_fixes,
            "limiting": self.limiting,
            "checks": self.checks,
            "failures": [failure.to_dict() for failure in self.failures],
            "unavailable": [check.to_dict() for check in self.unavailable],
            "draft_artifact": self.draft_artifact,
        }


@dataclass(frozen=True)
class HandoffStep:
    """One item a worker performed in an assignment, as the handoff reports it.

    ``outcome`` is ``completed``,
    ``held for verification``, ``failed``, or ``not completed``; ``checks``
    pairs each check of the last attempt with its status, ``checks_note``
    says which attempt that was when it is not the one that settled the
    step, and ``fix_rounds`` counts the completions ww rejected.
    """

    name: str
    outcome: str
    artifact: str | None = None
    checks: tuple[tuple[str, str], ...] = ()
    checks_note: str | None = None
    checks_waived: tuple[str, ...] = ()
    fix_rounds: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "outcome": self.outcome,
            "artifact": self.artifact,
            "checks": dict(self.checks),
            "checks_note": self.checks_note,
            "checks_waived": list(self.checks_waived),
            "fix_rounds": self.fix_rounds,
            "error": self.error,
        }


@dataclass(frozen=True)
class HandoffBlock:
    """What ww tells the manager when a worker's assignment ends.

    Built from the saved state, so the manager never depends on free text
    from the worker; the worker's own words are only its short ``summary``.
    ``files`` is ``None`` when no change set was taken: no step of the
    assignment has rules or checks, or the directory has no git.
    ``files_reproducible`` is false in a block printed again after the
    assignment ended, when the change set can no longer be told.
    ``outcomes`` are the answers still to be chosen when the assignment ended
    with an assessment: the manager continues with one of them.
    ``run_completed`` is true when the run the manager would continue, the
    task's own or its parent's, has nothing left to run.
    """

    task_id: str
    token: str
    steps: tuple[HandoffStep, ...] = ()
    files: tuple[str, ...] | None = None
    summary: str | None = None
    error: str | None = None
    continuation_task_id: str | None = None
    run_completed: bool = False
    files_reproducible: bool = True
    choosing_outcome_of: str | None = None
    outcomes: tuple[str, ...] = ()
    repeat_communication: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            "continuation_task_id": self.continuation_task_id,
            "run_completed": self.run_completed,
            "assignment": self.token,
            "steps": [step.to_dict() for step in self.steps],
            "files": None if self.files is None else list(self.files),
            "files_reproducible": self.files_reproducible,
            "summary": self.summary,
            "error": self.error,
            "choosing_outcome_of": self.choosing_outcome_of,
            "outcomes": list(self.outcomes),
            **(
                {"repeat_communication": self.repeat_communication}
                if self.repeat_communication is not None
                else {}
            ),
        }


@dataclass(frozen=True)
class Instruction:
    """A presentation-ready view derived only from persisted execution state."""

    task_id: str
    workflow: str
    status: InstructionStatus
    item_id: str | None
    item_name: str | None
    stage: str | None
    step: str | None
    parent: str | None
    item_status: ItemStatus | None
    action_kind: PlanItemKind | None
    action_text: str | None
    # The break ends the per-child stages, skipping the remaining children.
    # The task requirements saved by ``init``, repeated to every worker.
    task_requirements: str | None = None
    # The full requirements are printed on the task's first work page; later
    # pages point at ``requirements_command`` instead.
    requirements_in_full: bool = True
    requirements_command: str | None = None
    # Amendments appended to the requirements, oldest first; every page lists
    # them in full.
    task_amendments: tuple[Amendment, ...] = ()
    # The most recently completed step's handover and artifact reference, so a
    # worker knows what was just done.  Hooks and the summary never qualify.
    previous_step: str | None = None
    previous_step_artifact: str | None = None
    previous_step_summary: str | None = None
    # What the operator asked that step's worker to change, as it reported them.
    previous_step_adjustments: str | None = None
    # The completion of this step must include a summary for the next step.
    summary_required: bool = False
    # The steps ``complete --goto`` may send the flow to from this one.
    goto_targets: tuple[str, ...] = ()
    # How a goto brought the flow to this step, when one did.
    goto_notice: GotoNotice | None = None
    # For the built-in workflow summary: every step's handover in this run.
    run_handovers: tuple[StepHandover, ...] = ()
    # For pending input: the steps completed since the waiting handler last
    # ran in this run, so the values describe current work.
    input_context: tuple[StepHandover, ...] = ()
    # Documents the active step promised to create or update in place.
    documents: tuple[DocumentTask, ...] = ()
    # A parallel step's branches, which its performer runs at once.
    parallel_branches: tuple[BranchView, ...] = ()
    # An interactive step: its conversation state and the recording commands.
    interactive: bool = False
    # This agent-owned step requests concrete pre/post operation visibility.
    explicit: bool = False
    # This agent-owned step looks code up in the feature maps first, the
    # project keeping them, and reports the maps it used in its artifact.
    read_feature_maps: bool = False
    # A step that writes the feature maps: what it answers for.
    feature_maps_due: FeatureMapsDue | None = None
    # Optional suggestion after completion; never a plan item or assignment.
    feedback_deduction_command: str | None = None
    # Optional reviews of gathered feedback data due after completion.
    review_suggestions: tuple[ReviewSuggestion, ...] = ()
    # The run's debug report awaiting its sensitivity check: its ID and the
    # command that starts the check (``auto`` runs only).
    debug_report_check: tuple[str, str] | None = None
    interaction_entries: int = 0
    interaction_ended: bool = False
    interact_commands: InteractCommands | None = None
    # Operator choices of an interactive step, the agent's way to offer them,
    # and what was chosen so far.
    choices: tuple[ChoiceDefinition, ...] = ()
    choice_mechanism: str | None = None
    chosen: str | None = None
    # The operator said they are done for now; the agent stops until they
    # return.
    operator_paused: bool = False
    # The conversation of this step so far, as recorded.
    conversation: tuple[ConversationEntry, ...] = ()
    # A step answered on the operator page rather than in a conversation; the
    # page is an extra the core knows only by this flag.
    ui: bool = False
    # Pending input on an input-only assignment: the manager supplies it.
    manager_input: bool = False
    required_values: tuple[ProvidedVariable, ...] = ()
    # What a retried handler was given last time, per requested value.
    previous_values: tuple[tuple[str, str], ...] = ()
    required_metadata: tuple[SavedMetadata, ...] = ()
    automatic_context: tuple[str, ...] = ()
    has_previous_artifacts: bool = False
    next_steps: tuple[str, ...] = ()
    artifact: str | None = None
    continuation_command: str | None = None
    error: str | None = None
    handoff: str | None = None
    # The workflow a completed run offers the operator next.
    recommended_workflow: str | None = None
    # A completed child task's parent, which the manager continues next.
    parent_task_id: str | None = None
    # An assessment's answers and what each does: on the assessment's own
    # page, and on the page that asks ``next`` for the chosen one.
    assessment_outcomes: tuple[AssessmentOutcome, ...] = ()
    assessment_prompt: str | None = None
    # This page asks for the outcome of the named, completed assessment.
    choosing_outcome_of: str | None = None
    profile_instruction: str | None = None
    run_id: str | None = None
    task_runs: tuple[WorkflowRunSummary, ...] = ()
    working_directory: str | None = None
    # Where ww's configuration is read, on a page whose working directory is
    # elsewhere, such as a task's Git worktree, or that reads a commit's
    # snapshot; with ``config_commit`` and ``config_ref`` for a snapshot.
    config_root: str | None = None
    config_commit: str | None = None
    config_ref: str | None = None
    child_tasks: tuple[ChildTask, ...] = ()
    operation_id: str | None = None
    recovery_commands: tuple[RecoveryCommand, ...] = ()
    workflow_runtime: str = "single"
    # The agent the task was started for, as ``start --agent`` named it, and
    # its adapter, which says how this agent offers choices and waits.
    agent: str = ""
    host: Agent | None = field(default=None, compare=False, repr=False)
    workflow_runtime_instruction: tuple[str, ...] = ()
    model: str = "auto"
    reasoning: str = "auto"
    requested_agent: str | None = None
    requested_model: str | None = None
    requested_reasoning: str | None = None
    requested_profile: str | None = None
    # How the requested agent runs, and its headless run when ww starts it.
    requested_run: Transport = "session"
    headless: HeadlessView | None = None
    role: StepRole = "worker"
    # ``False``: whoever performs the item spawns no subagents.
    subagents: bool = True
    selected_agent: str | None = None
    selected_model: str | None = None
    selected_reasoning: str | None = None
    assignment_preview: dict[str, object] | None = None
    # Agent-owned explicit steps covered by this worker assignment.
    assignment_explicit_steps: tuple[str, ...] = ()
    # The assignment the current item belongs to, in the ``auto`` runtime: the
    # step that drives worker selection, every item it covers in plan order,
    # and whether the current item is a later one the worker already holds.
    assignment_step: str | None = None
    assignment_items: tuple[str, ...] = ()
    # The ``assignment_items`` ww runs itself: no performer, no agent input.
    assignment_automatic_items: tuple[str, ...] = ()
    # The ``assignment_items`` already completed, in plan order.
    completed_assignment_items: tuple[str, ...] = ()
    # The automatic item of the assignment ww runs now, when the cursor is
    # on one.
    running_assignment_item: str | None = None
    assignment_continues: bool = False
    manager_intro: bool = False
    # On the first page of ``start``: the declared rules no check covers yet.
    rules_notice: str | None = None
    # One-line notes ww shows under the page header: what it did on the
    # caller's behalf (started a child, dispatched the next step).
    notices: tuple[str, ...] = ()
    completion_registered: bool = False
    # The completion was accepted but held: verifiers judge its rules first.
    completion_held: bool = False
    # In the single runtime, the page is the direct reply to the session's own
    # ``complete`` or ``next --outcome``: the session has just read the full
    # page before it, so the Markdown page leaves out what it would repeat.
    session_continues: bool = False
    caller_role: CallerRole | None = None
    next_role: NextRole | None = None
    control: Control | None = None
    # Set exactly when ``control`` is ``awaiting_operator``.
    operator_reason: OperatorReason | None = None
    result_saved: bool | None = None
    # The rules the active step is given, and, after a rejected completion,
    # what failed; ``checks_waived`` are the checks the operator waived for
    # the step, each with the reason; ``dispute`` is the worker's objection
    # to one at a ``check_disputed`` stop.
    rules: tuple[RuleLine, ...] = ()
    # How many judged rules the rule selection of step ``rules_left_out_by``
    # left out of ``rules``.
    rules_left_out: int = 0
    rules_left_out_by: str | None = None
    # The modes the active step works in: the run's selected modes, then the
    # automatic ones whose filters admit the step.
    modes: tuple[PlannedMode, ...] = ()
    fix_required: FixRequired | None = None
    handler_repair: dict[str, object] | None = None
    checks_waived: tuple[tuple[str, str], ...] = ()
    # The worker's open disputes, one per check, while the operator decides.
    disputes: tuple[DisputeView, ...] = ()
    # A worker asked for an item the manager performs itself (``role:
    # manager`` or ``interactive`` in the ``auto`` runtime): the page names it
    # and offers no completion command.
    manager_only: bool = False
    # The open assignment's token in the ``auto`` runtime, carried by every
    # worker command the page prints.
    assignment_token: str | None = None
    # A repair assignment's earlier work: the step it repairs and the
    # assignment that last performed it, whose worker may take the repair.
    repaired_step: str | None = None
    repaired_assignment: str | None = None
    # The worker's assignment ended with this command: ww's report of it,
    # which the worker returns to the manager verbatim.
    handoff_block: HandoffBlock | None = None
    repeat_communication: dict[str, object] | None = None
    # A verification item's rules and evidence.
    verification: VerificationPage | None = None
    # At a ``plan_changed`` stop: how the workflow's current definition
    # differs from the run's saved plan, which the operator takes or declines.
    plan_change: PlanChange | None = None
    # Internal capability markers let presentation and service refresh paths
    # avoid rediscovering a saved plan or matching built-in action names.
    is_child_workflow_control: bool = False
    # The operator's alias for the task, shown beside its ID.
    task_codename: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            **(
                {"task_codename": self.task_codename}
                if self.task_codename is not None
                else {}
            ),
            "workflow": self.workflow,
            **(
                {"repeat_communication": self.repeat_communication}
                if self.repeat_communication is not None
                else {}
            ),
            "status": self.status,
            "item_id": self.item_id,
            "item_name": self.item_name,
            "stage": self.stage,
            "step": self.step,
            "parent": self.parent,
            "item_status": self.item_status,
            "action_kind": self.action_kind,
            "action_text": self.action_text,
            "task_requirements": self.task_requirements,
            "requirements_in_full": self.requirements_in_full,
            "requirements_command": self.requirements_command,
            "task_amendments": [entry.to_dict() for entry in self.task_amendments],
            "previous_step": self.previous_step,
            "previous_step_artifact": self.previous_step_artifact,
            "previous_step_summary": self.previous_step_summary,
            "previous_step_adjustments": self.previous_step_adjustments,
            "summary_required": self.summary_required,
            **({"goto_targets": list(self.goto_targets)} if self.goto_targets else {}),
            **(
                {"goto_notice": self.goto_notice.to_dict()}
                if self.goto_notice is not None
                else {}
            ),
            "run_handovers": [item.to_dict() for item in self.run_handovers],
            "input_context": [item.to_dict() for item in self.input_context],
            "documents": [item.to_dict() for item in self.documents],
            **(
                {
                    "parallel_branches": [
                        branch.to_dict() for branch in self.parallel_branches
                    ]
                }
                if self.parallel_branches
                else {}
            ),
            "interactive": self.interactive,
            "explicit": self.explicit,
            "read_feature_maps": self.read_feature_maps,
            "feature_maps_due": (
                self.feature_maps_due.to_dict() if self.feature_maps_due else None
            ),
            "feedback_deduction_command": self.feedback_deduction_command,
            "review_suggestions": [
                suggestion.to_dict() for suggestion in self.review_suggestions
            ],
            "debug_report_check": (
                {
                    "report": self.debug_report_check[0],
                    "command": self.debug_report_check[1],
                }
                if self.debug_report_check
                else None
            ),
            "interaction_entries": self.interaction_entries,
            "interaction_ended": self.interaction_ended,
            "interact_commands": (
                self.interact_commands.to_dict() if self.interact_commands else None
            ),
            "choices": [choice.to_dict() for choice in self.choices],
            "choice_mechanism": self.choice_mechanism,
            "chosen": self.chosen,
            "operator_paused": self.operator_paused,
            "conversation": [entry.to_dict() for entry in self.conversation],
            "ui": self.ui,
            "manager_input": self.manager_input,
            "required_values": [value.to_dict() for value in self.required_values],
            "previous_values": dict(self.previous_values),
            "required_metadata": [value.to_dict() for value in self.required_metadata],
            "automatic_context": list(self.automatic_context),
            "has_previous_artifacts": self.has_previous_artifacts,
            "next_steps": list(self.next_steps),
            "artifact": self.artifact,
            "continuation_command": self.continuation_command,
            "error": self.error,
            "handoff": self.handoff,
            "recommended_workflow": self.recommended_workflow,
            "parent_task_id": self.parent_task_id,
            "assessment_outcomes": [
                {
                    "label": outcome.label,
                    "stops": outcome.stops,
                    "first_step": outcome.first_step,
                    **({"goto": outcome.goto} if outcome.goto is not None else {}),
                }
                for outcome in self.assessment_outcomes
            ],
            "assessment_prompt": self.assessment_prompt,
            "choosing_outcome_of": self.choosing_outcome_of,
            "profile_instruction": self.profile_instruction,
            "run_id": self.run_id,
            "task_runs": [item.to_dict() for item in self.task_runs],
            "working_directory": self.working_directory,
            "config_root": self.config_root,
            "config_commit": self.config_commit,
            "config_ref": self.config_ref,
            "child_tasks": [child.to_dict() for child in self.child_tasks],
            "operation_id": self.operation_id,
            "recovery_commands": [item.to_dict() for item in self.recovery_commands],
            "workflow_runtime": self.workflow_runtime,
            "agent": self.agent,
            "workflow_runtime_instruction": list(self.workflow_runtime_instruction),
            "model": self.model,
            "reasoning": self.reasoning,
            "requested_agent": self.requested_agent,
            "requested_model": self.requested_model,
            "requested_reasoning": self.requested_reasoning,
            "requested_profile": self.requested_profile,
            "requested_run": self.requested_run,
            "headless": self.headless.to_dict() if self.headless else None,
            "role": self.role,
            "subagents": self.subagents,
            "selected_agent": self.selected_agent,
            "selected_model": self.selected_model,
            "selected_reasoning": self.selected_reasoning,
            "assignment_preview": self.assignment_preview,
            "assignment_step": self.assignment_step,
            "assignment_items": list(self.assignment_items),
            "assignment_automatic_items": list(self.assignment_automatic_items),
            "completed_assignment_items": list(self.completed_assignment_items),
            "running_assignment_item": self.running_assignment_item,
            "assignment_explicit_steps": list(self.assignment_explicit_steps),
            "assignment_continues": self.assignment_continues,
            "manager_intro": self.manager_intro,
            "rules_notice": self.rules_notice,
            "notices": list(self.notices),
            "completion_registered": self.completion_registered,
            "completion_held": self.completion_held,
            "session_continues": self.session_continues,
            "caller_role": self.caller_role,
            "next_role": self.next_role,
            "control": self.control,
            "operator_reason": self.operator_reason,
            "result_saved": self.result_saved,
            "rules": [rule.to_dict() for rule in self.rules],
            **(
                {
                    "rules_left_out": self.rules_left_out,
                    "rules_left_out_by": self.rules_left_out_by,
                }
                if self.rules_left_out
                else {}
            ),
            "modes": [mode.to_dict() for mode in self.modes],
            **(
                {"handler_repair": self.handler_repair}
                if self.handler_repair is not None
                else {}
            ),
            "fix_required": (
                self.fix_required.to_dict() if self.fix_required else None
            ),
            "checks_waived": dict(self.checks_waived),
            "disputes": [dispute.to_dict() for dispute in self.disputes],
            "manager_only": self.manager_only,
            "assignment_token": self.assignment_token,
            "repaired_step": self.repaired_step,
            "repaired_assignment": self.repaired_assignment,
            "handoff_block": (
                self.handoff_block.to_dict() if self.handoff_block else None
            ),
            "verification": (
                self.verification.to_dict() if self.verification else None
            ),
            "plan_change": (
                self.plan_change.to_dict() if self.plan_change is not None else None
            ),
        }
