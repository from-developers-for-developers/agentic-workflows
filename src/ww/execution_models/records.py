# SPDX-License-Identifier: GPL-3.0-or-later
"""Persisted, plan-driven workflow execution models.

These models deliberately contain no YAML or handler-resolution concepts.  A
task starts with a compiled :class:`WorkflowPlan` snapshot and progresses only
through the normalized plan items in that snapshot.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ww.contracts import (
    CheckSource,
    CheckStatus,
    CommandStatus,
    ExecutionStatus,
    FailureKind,
    GotoDirection,
    ItemStatus,
    RuleResolutionStatus,
    StepStatus,
    Verdict,
)
from ww.migrations.data import current_version, upgrade
from ww.plan import PlannedCheck
from ww.validation import (
    expect_bool,
    expect_literal,
    expect_nonnegative_int,
    expect_optional_int,
    expect_optional_string,
    expect_positive_int,
    expect_string,
    require_keys,
)
from ww.workflow_config import ProvidedVariable

from .decoding import _assignment_log, _variables
from .plan_codec import _planned_checks_from_list

EXECUTION_SCHEMA_VERSION = current_version("execution state")

PAIR_SIZE = 2


@dataclass(frozen=True)
class CheckResult:
    """The outcome of one check ww ran when a step's worker completed it.

    ``output`` is the tail of what the command printed; the full streams are
    command-output artifacts at ``stdout_ref`` and ``stderr_ref``.
    """

    id: str
    source: CheckSource
    status: CheckStatus
    command: str = ""
    output: str = ""
    exit_code: int | None = None
    stdout_ref: str | None = None
    stderr_ref: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "status": self.status,
            "command": self.command,
            "output": self.output,
            "exit_code": self.exit_code,
            "stdout_ref": self.stdout_ref,
            "stderr_ref": self.stderr_ref,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CheckResult:
        if not isinstance(data, dict):
            raise ValueError("check result must be a mapping")
        require_keys(data, {"id", "source", "status"}, "check result")
        return cls(
            id=expect_string(data["id"], "check result.id"),
            source=expect_literal(data["source"], CheckSource, "check result.source"),
            status=expect_literal(data["status"], CheckStatus, "check result.status"),
            command=expect_string(data.get("command", ""), "check result.command"),
            output=expect_string(data.get("output", ""), "check result.output"),
            exit_code=expect_optional_int(
                data.get("exit_code"), "check result.exit_code"
            ),
            stdout_ref=expect_optional_string(
                data.get("stdout_ref"), "check result.stdout_ref"
            ),
            stderr_ref=expect_optional_string(
                data.get("stderr_ref"), "check result.stderr_ref"
            ),
        )


@dataclass(frozen=True)
class CheckReport:
    """Every check of one completion attempt, in plan order.

    ``mark`` is the tree the change set was measured to; ``all_files`` says
    there was no change set (no git) and globs selected every project file.
    """

    attempt: int
    checked_at: str
    results: tuple[CheckResult, ...] = ()
    mark: str | None = None
    all_files: bool = False

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(result for result in self.results if result.status == "failed")

    @property
    def unavailable(self) -> tuple[CheckResult, ...]:
        """The checks that could not run here; ``output`` says why."""
        return tuple(
            result for result in self.results if result.status == "unavailable"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt,
            "checked_at": self.checked_at,
            "results": [result.to_dict() for result in self.results],
            "mark": self.mark,
            "all_files": self.all_files,
        }

    @classmethod
    def from_dict(cls, data: Any) -> CheckReport:
        if not isinstance(data, dict):
            raise ValueError("check report must be a mapping")
        require_keys(data, {"attempt", "checked_at"}, "check report")
        results = data.get("results", [])
        if not isinstance(results, list):
            raise ValueError("check report results must be a list")
        return cls(
            attempt=expect_positive_int(data["attempt"], "check report.attempt"),
            checked_at=expect_string(data["checked_at"], "check report.checked_at"),
            results=tuple(CheckResult.from_dict(item) for item in results),
            mark=expect_optional_string(data.get("mark"), "check report.mark"),
            all_files=expect_bool(
                data.get("all_files", False), "check report.all_files"
            ),
        )


@dataclass(frozen=True)
class RuleResolution:
    """How one rule is enforced in this step.

    Decided from the rule-automation store when the step begins, so a run
    never re-reads the store to decide it again: ``checked`` rules run their
    own command; ``converted`` rules are checked by the derived check
    ``check``; ``judged`` ones get a verifier's verdict. ``interpretation``
    is the store's one-sentence reading, shown under the rule on the page.
    ``missing`` is set on a judged rule whose converted ``check`` does not
    apply: the first of its configuration files the configuration read
    lacks.
    """

    id: str
    status: RuleResolutionStatus
    check: str | None = None
    interpretation: str | None = None
    missing: str | None = None
    # A rule an earlier step's rule selection left out: the step it names
    # does not list it on the page. A checked or converted one is not
    # checked; a judged one is not judged, unless the change set reaches the
    # rule's scope outside a readonly run.
    left_out_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "status": self.status,
            "check": self.check,
            "interpretation": self.interpretation,
        }
        if self.missing is not None:
            data["missing"] = self.missing
        if self.left_out_by is not None:
            data["left_out_by"] = self.left_out_by
        return data

    @classmethod
    def from_dict(cls, data: Any) -> RuleResolution:
        if not isinstance(data, dict):
            raise ValueError("rule resolution must be a mapping")
        require_keys(data, {"id", "status"}, "rule resolution")
        status = data["status"]
        # The previous format also recorded rules a verifier would propose a
        # check for (``unresolved``) or waiting on the operator
        # (``pending_operator``); both are judged now.
        if status in {"unresolved", "pending_operator"}:
            status = "judged"
        return cls(
            id=expect_string(data["id"], "rule resolution.id"),
            status=expect_literal(
                status, RuleResolutionStatus, "rule resolution.status"
            ),
            check=expect_optional_string(data.get("check"), "rule resolution.check"),
            interpretation=expect_optional_string(
                data.get("interpretation"), "rule resolution.interpretation"
            ),
            missing=expect_optional_string(
                data.get("missing"), "rule resolution.missing"
            ),
            left_out_by=expect_optional_string(
                data.get("left_out_by"), "rule resolution.left_out_by"
            ),
        )


@dataclass(frozen=True)
class RuleSelection:
    """The rules a rule-selection item chose for one later step.

    ``step`` is that step's plan item ID; ``candidates`` are the rules it
    chose among and ``rules`` those it kept, so a rule that only became
    a candidate later is never counted as left out. In a readonly run,
    ``files`` are the globs of the existing files the step's rules are
    applied to, each whole, instead of the branch's change set.
    """

    step: str
    rules: tuple[str, ...]
    candidates: tuple[str, ...]
    files: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "rules": list(self.rules),
            "candidates": list(self.candidates),
            **({"files": list(self.files)} if self.files else {}),
        }

    @classmethod
    def from_dict(cls, data: Any) -> RuleSelection:
        if (
            not isinstance(data, dict)
            or not {"step", "rules", "candidates"} <= set(data)
            or not set(data) <= {"step", "rules", "candidates", "files"}
        ):
            raise ValueError(
                "rule selection must be an object of step, rules, candidates "
                "and optional files"
            )
        return cls(
            step=expect_string(data["step"], "rule selection.step"),
            rules=_strings(data["rules"], "rule selection.rules"),
            candidates=_strings(data["candidates"], "rule selection.candidates"),
            files=_strings(data.get("files", []), "rule selection.files"),
        )


@dataclass(frozen=True)
class RuleVerdict:
    """A verifier's verdict on one rule of the held completion.

    ``by`` is the verification item that gave it; ``failures`` are its
    evidence, one ``file:line — what`` each, and ``checked`` a pass's: what
    the verifier checked to pass it.
    """

    id: str
    verdict: Verdict
    by: str
    failures: tuple[str, ...] = ()
    checked: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "verdict": self.verdict,
            "by": self.by,
            "failures": list(self.failures),
        }
        if self.checked is not None:
            data["checked"] = self.checked
        return data

    @classmethod
    def from_dict(cls, data: Any) -> RuleVerdict:
        if not isinstance(data, dict):
            raise ValueError("rule verdict must be a mapping")
        require_keys(data, {"id", "verdict", "by"}, "rule verdict")
        return cls(
            id=expect_string(data["id"], "rule verdict.id"),
            verdict=expect_literal(data["verdict"], Verdict, "rule verdict.verdict"),
            by=expect_string(data["by"], "rule verdict.by"),
            failures=_strings(data.get("failures", []), "rule verdict.failures"),
            checked=expect_optional_string(data.get("checked"), "rule verdict.checked"),
        )


@dataclass(frozen=True)
class HeldCompletion:
    """A completion whose checks passed, held while verifiers judge its rules.

    Everything the worker supplied except the artifact, which stays in
    ``draft_artifact`` beside it, so ww can record the completion exactly as
    submitted once nothing is pending. ``mark``, ``files`` and ``all_files``
    are the change set the verifiers look at; ``draft_ref`` is where the
    draft artifact was written for them. ``verdicts`` collect across the
    verification rounds of this hold; ``report`` is the passing check report,
    reused while the working tree has not changed. ``previous_artifact`` is
    the rejected draft this completion displaced, kept for the artifact's
    history.
    """

    variables: tuple[tuple[str, str], ...] = ()
    metadata_values: tuple[tuple[str, str], ...] = ()
    selected_agent: str | None = None
    selected_model: str | None = None
    selected_reasoning: str | None = None
    summary_for_next: str | None = None
    adjustments: str | None = None
    mark: str | None = None
    files: tuple[str, ...] = ()
    all_files: bool = False
    draft_ref: str | None = None
    verdicts: tuple[RuleVerdict, ...] = ()
    report: CheckReport | None = None
    previous_artifact: str | None = None
    # The step ``complete --goto`` named, taken once the completion is recorded.
    goto: str | None = None
    # A readonly run's subject: ``branch`` or ``files``, with ``base`` the
    # tree its change set was measured from; ``None`` for the step's change.
    subject: str | None = None
    base: str | None = None

    def verdict(self, rule_id: str) -> RuleVerdict | None:
        return next((entry for entry in self.verdicts if entry.id == rule_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "variables": [list(pair) for pair in self.variables],
            "metadata_values": [list(pair) for pair in self.metadata_values],
            "selected_agent": self.selected_agent,
            "selected_model": self.selected_model,
            "selected_reasoning": self.selected_reasoning,
            "summary_for_next": self.summary_for_next,
            "adjustments": self.adjustments,
            "mark": self.mark,
            "files": list(self.files),
            "all_files": self.all_files,
            "draft_ref": self.draft_ref,
            "verdicts": [verdict.to_dict() for verdict in self.verdicts],
            "report": self.report.to_dict() if self.report else None,
            "previous_artifact": self.previous_artifact,
            **({"goto": self.goto} if self.goto is not None else {}),
            **({"subject": self.subject} if self.subject is not None else {}),
            **({"base": self.base} if self.base is not None else {}),
        }

    @classmethod
    def from_dict(cls, data: Any) -> HeldCompletion:
        if not isinstance(data, dict):
            raise ValueError("held completion must be a mapping")
        verdicts = data.get("verdicts", [])
        if not isinstance(verdicts, list):
            raise ValueError("held completion verdicts must be a list")
        return cls(
            variables=_pairs(data.get("variables", []), "held completion.variables"),
            metadata_values=_pairs(
                data.get("metadata_values", []), "held completion.metadata_values"
            ),
            selected_agent=expect_optional_string(
                data.get("selected_agent"), "held completion.selected_agent"
            ),
            selected_model=expect_optional_string(
                data.get("selected_model"), "held completion.selected_model"
            ),
            selected_reasoning=expect_optional_string(
                data.get("selected_reasoning"), "held completion.selected_reasoning"
            ),
            summary_for_next=expect_optional_string(
                data.get("summary_for_next"), "held completion.summary_for_next"
            ),
            adjustments=expect_optional_string(
                data.get("adjustments"), "held completion.adjustments"
            ),
            mark=expect_optional_string(data.get("mark"), "held completion.mark"),
            files=_strings(data.get("files", []), "held completion.files"),
            all_files=expect_bool(
                data.get("all_files", False), "held completion.all_files"
            ),
            draft_ref=expect_optional_string(
                data.get("draft_ref"), "held completion.draft_ref"
            ),
            verdicts=tuple(RuleVerdict.from_dict(item) for item in verdicts),
            report=(
                CheckReport.from_dict(data["report"])
                if data.get("report") is not None
                else None
            ),
            previous_artifact=expect_optional_string(
                data.get("previous_artifact"), "held completion.previous_artifact"
            ),
            goto=expect_optional_string(data.get("goto"), "held completion.goto"),
            subject=expect_optional_string(
                data.get("subject"), "held completion.subject"
            ),
            base=expect_optional_string(data.get("base"), "held completion.base"),
        )


@dataclass(frozen=True)
class Dispute:
    """A worker's objection to a check that rejected its completion.

    ``check`` is the ID the fix page named: a rule, a ``fix`` hook, a derived
    check, or a rule a verifier judged. ``output`` and ``command`` are what
    that check reported when it last failed, on rejected completion
    ``attempt``; ``reason`` is the worker's argument for the operator.
    """

    check: str
    reason: str
    attempt: int
    disputed_at: str
    command: str = ""
    output: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "reason": self.reason,
            "attempt": self.attempt,
            "disputed_at": self.disputed_at,
            "command": self.command,
            "output": self.output,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Dispute:
        if not isinstance(data, dict):
            raise ValueError("dispute must be a mapping")
        required = {"check", "reason", "attempt", "disputed_at"}
        require_keys(data, required, "dispute")
        unknown = set(data) - required - {"command", "output"}
        if unknown:
            raise ValueError("dispute has unknown keys: " + ", ".join(sorted(unknown)))
        return cls(
            check=expect_string(data["check"], "dispute.check"),
            reason=expect_string(data["reason"], "dispute.reason"),
            attempt=expect_positive_int(data["attempt"], "dispute.attempt"),
            disputed_at=expect_string(data["disputed_at"], "dispute.disputed_at"),
            command=expect_string(data.get("command", ""), "dispute.command"),
            output=expect_string(data.get("output", ""), "dispute.output"),
        )


@dataclass(frozen=True)
class VerificationRule:
    """One rule a verification item judges, as the step began with it.

    ``interpretation`` is the store's reading of the rule, when it has one.
    ``paths``, ``contains_in_file`` and ``contains_in_diff`` are the rule's
    scope, and ``files`` the changed files that scope selects; all are empty
    for an unscoped rule, which applies to the whole change set.
    """

    id: str
    text: str
    text_hash: str
    interpretation: str | None = None
    # A rule judged because its ``check`` does not run in this step: a
    # converted check whose configuration file ``missing`` names the step's
    # directory lacks, or the rule's own or derived check found
    # ``unavailable`` for the reason given.
    check: str | None = None
    missing: str | None = None
    unavailable: str | None = None
    paths: tuple[str, ...] = ()
    contains_in_file: tuple[str, ...] = ()
    contains_in_diff: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    # The rule failed the step's previous verification round, with these
    # failures, one ``file:line — what`` each; empty when it did not.
    previous_failures: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "text": self.text,
            "text_hash": self.text_hash,
            "interpretation": self.interpretation,
            "check": self.check,
            "paths": list(self.paths),
            "contains_in_file": list(self.contains_in_file),
            "contains_in_diff": list(self.contains_in_diff),
            "files": list(self.files),
        }
        if self.missing is not None:
            data["missing"] = self.missing
        if self.unavailable is not None:
            data["unavailable"] = self.unavailable
        if self.previous_failures:
            data["previous_failures"] = list(self.previous_failures)
        return data

    @classmethod
    def from_dict(cls, data: Any) -> VerificationRule:
        if not isinstance(data, dict):
            raise ValueError("verification rule must be a mapping")
        # The previous format also stored what was asked (``state``: an
        # approach, a prepared check or a verdict) with ``approach`` and
        # ``pending_operator``; a verifier now only judges, so they are ignored.
        require_keys(data, {"id", "text", "text_hash"}, "verification rule")
        return cls(
            id=expect_string(data["id"], "verification rule.id"),
            text=expect_string(data["text"], "verification rule.text"),
            text_hash=expect_string(data["text_hash"], "verification rule.text_hash"),
            interpretation=expect_optional_string(
                data.get("interpretation"), "verification rule.interpretation"
            ),
            check=expect_optional_string(data.get("check"), "verification rule.check"),
            missing=expect_optional_string(
                data.get("missing"), "verification rule.missing"
            ),
            unavailable=expect_optional_string(
                data.get("unavailable"), "verification rule.unavailable"
            ),
            paths=_strings(data.get("paths", []), "verification rule.paths"),
            contains_in_file=_strings(
                data.get("contains_in_file", []), "verification rule.contains_in_file"
            ),
            contains_in_diff=_strings(
                data.get("contains_in_diff", []), "verification rule.contains_in_diff"
            ),
            files=_strings(data.get("files", []), "verification rule.files"),
            previous_failures=_strings(
                data.get("previous_failures", []),
                "verification rule.previous_failures",
            ),
        )


def _strings(value: Any, context: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{context} must be a list of strings")
    return tuple(value)


def _pairs(value: Any, context: str) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, list) or not all(
        isinstance(pair, list)
        and len(pair) == PAIR_SIZE
        and all(isinstance(part, str) for part in pair)
        for pair in value
    ):
        raise ValueError(f"{context} must be a list of name and value pairs")
    return tuple((pair[0], pair[1]) for pair in value)


@dataclass(frozen=True)
class GotoRequest:
    """A goto asked for and not yet taken.

    The step that asked still finishes first, its completion hooks included;
    then ww takes it. ``detail`` is the declared text, ``None`` for the
    asking step's summary.
    """

    source: str
    target: str
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "target": self.target, "detail": self.detail}

    @classmethod
    def from_dict(cls, data: Any) -> GotoRequest:
        if not isinstance(data, dict):
            raise ValueError("goto request must be a mapping")
        require_keys(data, {"source", "target"}, "goto request")
        return cls(
            source=expect_string(data["source"], "goto request.source"),
            target=expect_string(data["target"], "goto request.target"),
            detail=expect_optional_string(data.get("detail"), "goto request.detail"),
        )


@dataclass(frozen=True)
class Goto:
    """One goto ww took: the step that asked, where the flow went, and why.

    ``round`` counts the gotos of this edge, this one included. ``text`` is
    the asking step's summary followed by any declared detail, and
    ``artifact`` that step's artifact reference.
    """

    source: str
    target: str
    direction: GotoDirection
    round: int
    text: str | None
    artifact: str | None
    at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "direction": self.direction,
            "round": self.round,
            "text": self.text,
            "artifact": self.artifact,
            "at": self.at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Goto:
        if not isinstance(data, dict):
            raise ValueError("goto must be a mapping")
        require_keys(
            data,
            {"source", "target", "direction", "round", "text", "artifact", "at"},
            "goto",
        )
        return cls(
            source=expect_string(data["source"], "goto.source"),
            target=expect_string(data["target"], "goto.target"),
            direction=expect_literal(
                data["direction"], GotoDirection, "goto.direction"
            ),
            round=expect_positive_int(data["round"], "goto.round"),
            text=expect_optional_string(data["text"], "goto.text"),
            artifact=expect_optional_string(data["artifact"], "goto.artifact"),
            at=expect_string(data["at"], "goto.at"),
        )


@dataclass(frozen=True)
class CommandExecution:
    index: int
    status: CommandStatus = "pending"
    started_at: str | None = None
    completed_at: str | None = None
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_ref: str | None = None
    stderr_ref: str | None = None
    attempts: int = 0
    # Commands without an external operation do not need an operation ID.
    operation_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()

    @classmethod
    def from_dict(cls, data: Any) -> CommandExecution:
        if not isinstance(data, dict):
            raise ValueError("command execution must be a mapping")
        require_keys(data, {"index"}, "command execution")
        return cls(
            index=expect_positive_int(data["index"], "command execution.index"),
            status=expect_literal(
                data.get("status", "pending"),
                CommandStatus,
                "command execution.status",
            ),
            started_at=expect_optional_string(
                data.get("started_at"), "command execution.started_at"
            ),
            completed_at=expect_optional_string(
                data.get("completed_at"), "command execution.completed_at"
            ),
            exit_code=expect_optional_int(
                data.get("exit_code"), "command execution.exit_code"
            ),
            stdout=expect_string(data.get("stdout", ""), "command execution.stdout"),
            stderr=expect_string(data.get("stderr", ""), "command execution.stderr"),
            stdout_ref=expect_optional_string(
                data.get("stdout_ref"), "command execution.stdout_ref"
            ),
            stderr_ref=expect_optional_string(
                data.get("stderr_ref"), "command execution.stderr_ref"
            ),
            operation_id=expect_optional_string(
                data.get("operation_id"), "command execution.operation_id"
            ),
            attempts=expect_nonnegative_int(
                data.get("attempts", 0), "command execution.attempts"
            ),
        )


@dataclass(frozen=True)
class PlanItemExecution:
    plan_item_id: str
    position: int
    status: ItemStatus = "pending"
    started_at: str | None = None
    completed_at: str | None = None
    attempts: int = 0
    supplied_values: tuple[tuple[str, str], ...] = ()
    output_values: tuple[tuple[str, str], ...] = ()
    result: str | None = None
    error: str | None = None
    commands: tuple[CommandExecution, ...] = ()
    artifact: str | None = None
    # Repairs belong to this execution, without inserting items into the plan.
    repair_pending: bool = False
    repair_failures: int = 0
    repair_artifacts: tuple[str, ...] = ()
    # The failures ww retried by itself (``limits.auto_retries``), oldest
    # first; an operator retry starts the list over.
    retry_errors: tuple[str, ...] = ()
    # The short handover a step's worker wrote for the next step.
    summary_for_next: str | None = None
    # What the operator asked to change during the step, as its worker
    # reported it with ``complete --adjustments``.
    adjustments: str | None = None
    # An interactive step's conversation with the operator, as recorded by
    # ``interact``: how many entries, and whether the operator ended it.
    interaction_entries: int = 0
    interaction_ended: bool = False
    # The option the operator chose, when the step offered choices.
    chosen: str | None = None
    # On an assessment's record: the outcome ``next --outcome`` chose, once
    # chosen.  Until then the assessment is waiting for its answer.
    assessment_outcome: str | None = None
    # Repeat rounds keep their original assessment session and exact messages.
    repeat_round: int = 0
    repeat_session: str | None = None
    repeat_waived: str | None = None
    result_text: str | None = None
    worker_assignment: str | None = None
    verification_results: tuple[str, ...] = ()
    verification_decided: bool = False
    verification_failed_by: str | None = None
    verification_repair_pending: bool = False
    # Stable across retries of this plan item.  It identifies the external
    # operation whose outcome may be checked after an interrupted process.
    operation_id: str | None = None
    model: str | None = None
    reasoning: str | None = None
    selected_agent: str | None = None
    selected_model: str | None = None
    selected_reasoning: str | None = None
    # The worktree's tree when the step began, the base of its change set;
    # ``None`` without git, or for a step without rules or checks.
    change_mark: str | None = None
    # Every completion attempt ww checked, rejected ones first; the number of
    # failed reports is the number of fixes the worker was sent back for.
    check_reports: tuple[CheckReport, ...] = ()
    # The artifact of the last rejected completion, kept for its revision.
    draft_artifact: str | None = None
    # The checks the operator let the step complete without, by check or
    # rule ID, each with the operator's reason: every one of the step's at
    # its fix limit, or the one a dispute named.
    checks_waived: tuple[tuple[str, str], ...] = ()
    # The worker's open objections, one per disputed check, raised together
    # and decided together by the operator.
    disputes: tuple[Dispute, ...] = ()
    # How each rule without a command is enforced, and the converted derived
    # checks that enforce the converted ones; both settled when the step
    # first begins.
    rule_resolutions: tuple[RuleResolution, ...] = ()
    resolved_checks: tuple[PlannedCheck, ...] = ()
    # A completion accepted by the checks and held while verifiers judge the
    # step's rules; its artifact is ``draft_artifact``.
    held_completion: HeldCompletion | None = None
    # The judged rules whose scope selects none of the files the step changed,
    # settled against the change set each time a completion is evaluated: no
    # verifier judges them, and the artifact reports them as not applicable.
    rules_not_applicable: tuple[str, ...] = ()
    # The judged rules a rule selection left out that this completion did not
    # bring back by reaching their scope: no verifier judges them.
    rules_left_out: tuple[str, ...] = ()
    # On a verification item's record: the rules it is asked about.
    verification: tuple[VerificationRule, ...] = ()
    # On a rule-selection item's record: what it chose for each step.
    rule_selection: tuple[RuleSelection, ...] = ()
    # How often a goto or assessment repeat reset this item: its artifact of a
    # later round is kept apart with the round as a ``-N`` suffix.
    goto_round: int = 0
    # The goto, numbered from 1 in the run's ``gotos``, that brought the flow
    # to this item: back over it, or ahead to it.
    goto: int | None = None
    # On a ``parallel`` group's record: each branch that recorded its
    # artifact, by branch name, with the artifact's reference.
    branch_artifacts: tuple[tuple[str, str], ...] = ()

    def check_failures(self, check_id: str) -> int:
        """How many rejected completions this check failed.

        An unavailable result is not a failure and counts nowhere.
        """
        return sum(
            1
            for report in self.check_reports
            for result in report.failed
            if result.id == check_id
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_item_id": self.plan_item_id,
            "position": self.position,
            "status": self.status,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "attempts": self.attempts,
            "supplied_values": dict(self.supplied_values),
            "output_values": dict(self.output_values),
            "result": self.result,
            "error": self.error,
            "commands": [item.to_dict() for item in self.commands],
            "artifact": self.artifact,
            "repair_pending": self.repair_pending,
            "repair_failures": self.repair_failures,
            "repair_artifacts": list(self.repair_artifacts),
            "summary_for_next": self.summary_for_next,
            "adjustments": self.adjustments,
            "interaction_entries": self.interaction_entries,
            **({"repeat_round": self.repeat_round} if self.repeat_round else {}),
            **({"repeat_session": self.repeat_session} if self.repeat_session else {}),
            **({"repeat_waived": self.repeat_waived} if self.repeat_waived else {}),
            **(
                {"result_text": self.result_text}
                if self.result_text is not None
                else {}
            ),
            **(
                {"worker_assignment": self.worker_assignment}
                if self.worker_assignment
                else {}
            ),
            "interaction_ended": self.interaction_ended,
            **(
                {"verification_results": list(self.verification_results)}
                if self.verification_results
                else {}
            ),
            **({"verification_decided": True} if self.verification_decided else {}),
            **(
                {"verification_failed_by": self.verification_failed_by}
                if self.verification_failed_by
                else {}
            ),
            **(
                {"verification_repair_pending": True}
                if self.verification_repair_pending
                else {}
            ),
            "chosen": self.chosen,
            "operation_id": self.operation_id,
            "model": self.model,
            "reasoning": self.reasoning,
            "selected_agent": self.selected_agent,
            "selected_model": self.selected_model,
            "selected_reasoning": self.selected_reasoning,
            "change_mark": self.change_mark,
            "check_reports": [report.to_dict() for report in self.check_reports],
            "draft_artifact": self.draft_artifact,
            "checks_waived": dict(self.checks_waived),
            "disputes": [dispute.to_dict() for dispute in self.disputes],
            "rule_resolutions": [entry.to_dict() for entry in self.rule_resolutions],
            "resolved_checks": [check.to_dict() for check in self.resolved_checks],
            "held_completion": (
                self.held_completion.to_dict() if self.held_completion else None
            ),
            "rules_not_applicable": list(self.rules_not_applicable),
            "verification": [rule.to_dict() for rule in self.verification],
            **(
                {"rules_left_out": list(self.rules_left_out)}
                if self.rules_left_out
                else {}
            ),
            **(
                {"rule_selection": [entry.to_dict() for entry in self.rule_selection]}
                if self.rule_selection
                else {}
            ),
            **(
                {"assessment_outcome": self.assessment_outcome}
                if self.assessment_outcome is not None
                else {}
            ),
            **({"retry_errors": list(self.retry_errors)} if self.retry_errors else {}),
            **({"goto_round": self.goto_round} if self.goto_round else {}),
            **({"goto": self.goto} if self.goto is not None else {}),
            **(
                {"branch_artifacts": dict(self.branch_artifacts)}
                if self.branch_artifacts
                else {}
            ),
        }

    @classmethod
    def from_dict(cls, data: Any) -> PlanItemExecution:
        if not isinstance(data, dict):
            raise ValueError("plan item execution must be a mapping")
        require_keys(data, {"plan_item_id", "position"}, "plan item execution")
        values = _variables(data.get("supplied_values", {}), "supplied values")
        commands = data.get("commands", [])
        if not isinstance(commands, list):
            raise ValueError("command executions must be a list")
        return cls(
            plan_item_id=expect_string(data["plan_item_id"], "plan item ID"),
            position=expect_positive_int(data["position"], "plan item position"),
            status=expect_literal(
                data.get("status", "pending"),
                ItemStatus,
                "plan item execution.status",
            ),
            started_at=expect_optional_string(data.get("started_at"), "started_at"),
            completed_at=expect_optional_string(
                data.get("completed_at"), "completed_at"
            ),
            attempts=expect_nonnegative_int(data.get("attempts", 0), "attempts"),
            supplied_values=values,
            output_values=_variables(data.get("output_values", {}), "output values"),
            result=expect_optional_string(data.get("result"), "result"),
            error=expect_optional_string(data.get("error"), "error"),
            commands=tuple(CommandExecution.from_dict(item) for item in commands),
            artifact=expect_optional_string(data.get("artifact"), "artifact"),
            repair_pending=expect_bool(
                data.get("repair_pending", False), "repair pending"
            ),
            repair_failures=expect_nonnegative_int(
                data.get("repair_failures", 0), "repair failures"
            ),
            repair_artifacts=tuple(
                expect_string(value, "repair artifact")
                for value in _list(data.get("repair_artifacts", []), "repair artifacts")
            ),
            retry_errors=tuple(
                expect_string(value, "retry error")
                for value in _list(data.get("retry_errors", []), "retry errors")
            ),
            summary_for_next=expect_optional_string(
                data.get("summary_for_next"), "summary for next step"
            ),
            adjustments=expect_optional_string(data.get("adjustments"), "adjustments"),
            interaction_entries=expect_nonnegative_int(
                data.get("interaction_entries", 0), "interaction entries"
            ),
            interaction_ended=expect_bool(
                data.get("interaction_ended", False), "interaction ended"
            ),
            chosen=expect_optional_string(data.get("chosen"), "chosen option"),
            assessment_outcome=expect_optional_string(
                data.get("assessment_outcome"), "assessment outcome"
            ),
            repeat_round=expect_nonnegative_int(
                data.get("repeat_round", 0), "repeat round"
            ),
            repeat_session=expect_optional_string(
                data.get("repeat_session"), "repeat session"
            ),
            repeat_waived=expect_optional_string(
                data.get("repeat_waived"), "repeat waiver"
            ),
            result_text=expect_optional_string(data.get("result_text"), "result text"),
            worker_assignment=expect_optional_string(
                data.get("worker_assignment"), "worker assignment"
            ),
            verification_results=tuple(
                expect_string(value, "verification result")
                for value in _list(
                    data.get("verification_results", []), "verification results"
                )
            ),
            verification_decided=expect_bool(
                data.get("verification_decided", False), "verification decided"
            ),
            verification_failed_by=expect_optional_string(
                data.get("verification_failed_by"), "failed verifier"
            ),
            verification_repair_pending=expect_bool(
                data.get("verification_repair_pending", False),
                "verification repair pending",
            ),
            operation_id=expect_optional_string(
                data.get("operation_id"), "operation_id"
            ),
            model=expect_optional_string(data.get("model"), "execution model"),
            reasoning=expect_optional_string(
                data.get("reasoning"), "execution reasoning"
            ),
            selected_agent=expect_optional_string(
                data.get("selected_agent"), "selected agent"
            ),
            selected_model=expect_optional_string(
                data.get("selected_model"), "selected model"
            ),
            selected_reasoning=expect_optional_string(
                data.get("selected_reasoning"), "selected reasoning"
            ),
            change_mark=expect_optional_string(data.get("change_mark"), "change mark"),
            check_reports=_check_reports(data.get("check_reports", [])),
            draft_artifact=expect_optional_string(
                data.get("draft_artifact"), "draft artifact"
            ),
            checks_waived=_waivers(data.get("checks_waived", {})),
            disputes=_disputes(data),
            rule_resolutions=tuple(
                RuleResolution.from_dict(entry)
                for entry in _list(data.get("rule_resolutions", []), "rule resolutions")
            ),
            resolved_checks=_planned_checks_from_list(
                data.get("resolved_checks", []), "plan item execution"
            ),
            held_completion=(
                HeldCompletion.from_dict(data["held_completion"])
                if data.get("held_completion") is not None
                else None
            ),
            rules_not_applicable=_strings(
                data.get("rules_not_applicable", []), "rules not applicable"
            ),
            verification=tuple(
                VerificationRule.from_dict(entry)
                for entry in _list(data.get("verification", []), "verification")
            ),
            rules_left_out=_strings(data.get("rules_left_out", []), "rules left out"),
            rule_selection=tuple(
                RuleSelection.from_dict(entry)
                for entry in _list(data.get("rule_selection", []), "rule selection")
            ),
            goto_round=expect_nonnegative_int(data.get("goto_round", 0), "goto round"),
            branch_artifacts=_variables(
                data.get("branch_artifacts", {}), "branch artifacts"
            ),
            goto=(
                None
                if data.get("goto") is None
                else expect_positive_int(data["goto"], "goto")
            ),
        )


def _list(value: Any, context: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{context} must be a list")
    return value


def _waivers(value: Any) -> tuple[tuple[str, str], ...]:
    """Waived check IDs and the operator's reasons, as an ordered mapping."""
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and key and isinstance(reason, str) and reason
        for key, reason in value.items()
    ):
        raise ValueError("checks waived must map check IDs to non-empty reasons")
    return tuple(value.items())


def _check_reports(value: Any) -> tuple[CheckReport, ...]:
    if not isinstance(value, list):
        raise ValueError("check reports must be a list")
    return tuple(CheckReport.from_dict(item) for item in value)


def _disputes(data: dict[str, Any]) -> tuple[Dispute, ...]:
    """The record's open disputes; the previous format held one ``dispute``."""
    if "disputes" not in data:
        single = data.get("dispute")
        return (Dispute.from_dict(single),) if single is not None else ()
    return tuple(
        Dispute.from_dict(item) for item in _list(data["disputes"], "disputes")
    )


@dataclass(frozen=True)
class StepProgress:
    """Recursive human-facing state projection; item records stay authoritative."""

    name: str
    path: str
    status: StepStatus = "pending"
    started_at: str | None = None
    completed_at: str | None = None
    children: tuple[StepProgress, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "status": self.status,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "children": [child.to_dict() for child in self.children],
        }

    @classmethod
    def from_dict(cls, data: Any) -> StepProgress:
        if not isinstance(data, dict):
            raise ValueError("step progress must be a mapping")
        require_keys(data, {"name", "path"}, "step progress")
        children = data.get("children", [])
        if not isinstance(children, list):
            raise ValueError("step progress children must be a list")
        return cls(
            name=expect_string(data["name"], "step name"),
            path=expect_string(data["path"], "step path"),
            status=expect_literal(
                data.get("status", "pending"), StepStatus, "step progress.status"
            ),
            started_at=expect_optional_string(data.get("started_at"), "started_at"),
            completed_at=expect_optional_string(
                data.get("completed_at"), "completed_at"
            ),
            children=tuple(cls.from_dict(item) for item in children),
        )


@dataclass(frozen=True)
class InputRequest:
    item_id: str
    values: tuple[ProvidedVariable, ...]
    continuation: str = "complete"

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "values": [value.to_dict() for value in self.values],
            "continuation": self.continuation,
        }

    @classmethod
    def from_dict(cls, data: Any) -> InputRequest:
        if not isinstance(data, dict):
            raise ValueError("input request must be a mapping")
        require_keys(data, {"item_id", "values"}, "input request")
        values = data["values"]
        if not isinstance(values, list):
            raise ValueError("input request values must be a list")
        if not all(isinstance(item, dict) for item in values):
            raise ValueError("input request values must contain only objects")
        return cls(
            item_id=expect_string(data["item_id"], "input request item ID"),
            values=tuple(
                ProvidedVariable(
                    expect_string(item.get("name"), "provided name"),
                    expect_optional_string(
                        item.get("description", ""), "provided description"
                    )
                    or "",
                    expect_bool(item.get("conditional", False), "provided conditional"),
                )
                for item in values
            ),
            continuation=expect_string(
                data.get("continuation", "complete"), "input continuation"
            ),
        )


def _is_metadata_leaf(value: object) -> bool:
    return isinstance(value, str) or (
        isinstance(value, tuple) and all(isinstance(item, str) for item in value)
    )


def _metadata_leaves_to_dict(
    values: tuple[tuple[str, str | tuple[str, ...]], ...],
) -> dict[str, str | list[str]]:
    return {
        key: list(value) if isinstance(value, tuple) else value for key, value in values
    }


def _metadata_leaves(
    data: Any, label: str
) -> tuple[tuple[str, str | tuple[str, ...]], ...]:
    """Decode metadata leaves: strings, or lists of strings for append keys."""
    if not isinstance(data, dict):
        raise ValueError(f"{label} must be a mapping")
    result: list[tuple[str, str | tuple[str, ...]]] = []
    for key, value in data.items():
        if not isinstance(key, str):
            raise ValueError(f"{label} keys must be strings")
        if isinstance(value, str):
            result.append((key, value))
        elif isinstance(value, list) and all(isinstance(item, str) for item in value):
            result.append((key, tuple(value)))
        else:
            raise ValueError(f"{label} values must be strings or lists of strings")
    return tuple(result)


@dataclass(frozen=True)
class ProjectMetadataPublication:
    """A project-metadata update durably tied to one completed operation.

    ``expected_values`` records the values observed before the source operation
    committed.  Reconciliation may apply the update only when that snapshot is
    still current, or when the desired values are already present from an
    earlier attempt.
    """

    operation_id: str
    values: tuple[tuple[str, str | tuple[str, ...]], ...]
    expected_values: tuple[tuple[str, str | None], ...]

    def __post_init__(self) -> None:
        if not self.operation_id:
            raise ValueError("project metadata publication requires an operation ID")
        if not self.values or any(
            not isinstance(key, str) or not key or not _is_metadata_leaf(value)
            for key, value in self.values
        ):
            raise ValueError("project metadata publication has invalid values")
        if tuple(key for key, _ in self.values) != tuple(
            key for key, _ in self.expected_values
        ):
            raise ValueError("project metadata publication has mismatched keys")

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "values": _metadata_leaves_to_dict(self.values),
            "expected_values": dict(self.expected_values),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ProjectMetadataPublication:
        if not isinstance(data, dict):
            raise ValueError("project metadata publication must be a mapping")
        values = _metadata_leaves(data.get("values", {}), "project metadata values")
        expected = data.get("expected_values", {})
        if not isinstance(expected, dict) or not all(
            isinstance(key, str) and (value is None or isinstance(value, str))
            for key, value in expected.items()
        ):
            raise ValueError("project metadata expected values must be string values")
        return cls(
            expect_string(data.get("operation_id"), "project metadata operation ID"),
            values,
            tuple(expected.items()),
        )


@dataclass(frozen=True)
class ExecutionState:
    task_id: str
    run_id: str
    workflow: str
    agent: str
    modes: tuple[str, ...]
    status: ExecutionStatus
    created_at: str
    updated_at: str
    snapshot_digest: str
    cursor: int
    active_item_id: str | None
    item_executions: tuple[PlanItemExecution, ...]
    steps: tuple[StepProgress, ...]
    # Prior attempts retained for recovery, checks, and immutable command streams.
    execution_history: tuple[PlanItemExecution, ...] = ()
    workflow_values: tuple[tuple[str, str], ...] = ()
    pending_input_request: InputRequest | None = None
    last_error: str | None = None
    execution_instance_id: str | None = None
    working_directory: str | None = None
    plan_revision: int = 1
    plan_digest: str | None = None
    parent_task_id: str | None = None
    start_operation_id: str | None = None
    workflow_runtime: str = "single"
    model: str = "auto"
    reasoning: str = "auto"
    assignment_item_id: str | None = None
    # The open assignment's token: every worker command of the ``auto``
    # runtime must carry it, so a worker whose assignment ended cannot act.
    assignment_token: str | None = None
    # Every assignment token the auto runtime issued, with the id of the
    # assignment's first item, oldest first; ``ww handoff`` finds an ended
    # assignment's items from it.
    assignment_log: tuple[tuple[str, str], ...] = ()
    # The change mark taken when an ended assignment's handoff block was
    # built, by token; a reprint reproduces the change set from it.
    assignment_end_marks: tuple[tuple[str, str], ...] = ()
    assignment_model: str | None = None
    assignment_reasoning: str | None = None
    assignment_selected_agent: str | None = None
    assignment_selected_model: str | None = None
    assignment_selected_reasoning: str | None = None
    # The requirements submitted with start survive preparation hooks and are
    # consumed only by the compiler-owned init item.
    pending_init_artifact: str | None = None
    # Metadata is projected after the source completion has committed.  These
    # intents make a failed projection retryable without early visibility.
    pending_task_metadata: tuple[tuple[str, str | tuple[str, ...]], ...] = ()
    pending_project_metadata: ProjectMetadataPublication | None = None
    # The operator said they are done for now.  The agent stops until they
    # return; any further word or answer of theirs lifts it.
    operator_paused: bool = False
    # Why a ``failed`` run failed when that is not the item's own error.
    failure_kind: FailureKind | None = None
    # The commit whose configuration the run reads, and the ref it was taken
    # from; ``None`` when the run reads the checkout's (see
    # ``ww.config_snapshots``).
    config_commit: str | None = None
    config_ref: str | None = None
    # A readonly run with a repository baseline (see ``ww.readonly``); a run
    # started before there was one keeps the older files-only check.
    readonly_guarded: bool = False
    # The one-line description of the task the agent gave at start; ``ww
    # tasks`` lists it.
    description: str | None = None
    # Every goto the run took, oldest first, and the one asked for that waits
    # for its step to finish.
    gotos: tuple[Goto, ...] = ()
    pending_goto: GotoRequest | None = None
    # The workflow whose start is abandoning this run: set while the run's
    # ``before_abandon_workflow`` hooks run, so reaching the end abandons it.
    abandoned_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": EXECUTION_SCHEMA_VERSION,
            "task_id": self.task_id,
            "workflow": self.workflow,
            "agent": self.agent,
            "modes": list(self.modes),
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "snapshot_digest": self.snapshot_digest,
            "cursor": self.cursor,
            "active_item_id": self.active_item_id,
            "item_executions": [item.to_dict() for item in self.item_executions],
            "execution_history": [item.to_dict() for item in self.execution_history],
            "steps": [item.to_dict() for item in self.steps],
            "workflow_values": dict(self.workflow_values),
            "pending_input_request": self.pending_input_request.to_dict()
            if self.pending_input_request
            else None,
            "last_error": self.last_error,
            "run_id": self.run_id,
            "execution_instance_id": self.execution_instance_id,
            "working_directory": self.working_directory,
            "plan_revision": self.plan_revision,
            "plan_digest": self.plan_digest,
            "parent_task_id": self.parent_task_id,
            "start_operation_id": self.start_operation_id,
            "workflow_runtime": self.workflow_runtime,
            "model": self.model,
            "reasoning": self.reasoning,
            "assignment_item_id": self.assignment_item_id,
            "assignment_token": self.assignment_token,
            "assignment_log": [list(entry) for entry in self.assignment_log],
            "assignment_end_marks": [
                list(entry) for entry in self.assignment_end_marks
            ],
            "assignment_model": self.assignment_model,
            "assignment_reasoning": self.assignment_reasoning,
            "assignment_selected_agent": self.assignment_selected_agent,
            "assignment_selected_model": self.assignment_selected_model,
            "assignment_selected_reasoning": self.assignment_selected_reasoning,
            "pending_init_artifact": self.pending_init_artifact,
            "pending_task_metadata": _metadata_leaves_to_dict(
                self.pending_task_metadata
            ),
            "pending_project_metadata": self.pending_project_metadata.to_dict()
            if self.pending_project_metadata
            else None,
            "operator_paused": self.operator_paused,
            "failure_kind": self.failure_kind,
            "config_commit": self.config_commit,
            "config_ref": self.config_ref,
            "readonly_guarded": self.readonly_guarded,
            "description": self.description,
            **(
                {"gotos": [entry.to_dict() for entry in self.gotos]}
                if self.gotos
                else {}
            ),
            **(
                {"pending_goto": self.pending_goto.to_dict()}
                if self.pending_goto is not None
                else {}
            ),
            **(
                {"abandoned_by": self.abandoned_by}
                if self.abandoned_by is not None
                else {}
            ),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ExecutionState:
        if not isinstance(data, dict):
            raise ValueError("execution state must be a mapping")
        data = upgrade("execution state", data)
        required = {
            "task_id",
            "run_id",
            "workflow",
            "agent",
            "modes",
            "status",
            "created_at",
            "updated_at",
            "snapshot_digest",
            "cursor",
            "active_item_id",
            "item_executions",
            "steps",
        }
        require_keys(data, required, "execution state")
        if not isinstance(data["modes"], list) or not all(
            isinstance(item, str) for item in data["modes"]
        ):
            raise ValueError("modes must be a list of strings")
        if not isinstance(data["item_executions"], list) or not isinstance(
            data["steps"], list
        ):
            raise ValueError("execution records and steps must be lists")
        task_id = expect_string(data["task_id"], "task ID")
        run_id = expect_string(data["run_id"], "run ID")
        raw_items = data["item_executions"]
        item_executions = tuple(PlanItemExecution.from_dict(item) for item in raw_items)
        raw_history = data.get("execution_history", [])
        if not isinstance(raw_history, list):
            raise ValueError("execution history must be a list")
        execution_history = tuple(
            PlanItemExecution.from_dict(item) for item in raw_history
        )
        return cls(
            task_id=task_id,
            workflow=expect_string(data["workflow"], "workflow"),
            agent=expect_string(data["agent"], "agent"),
            modes=tuple(data["modes"]),
            status=expect_literal(
                data["status"], ExecutionStatus, "execution state.status"
            ),
            created_at=expect_string(data["created_at"], "created_at"),
            updated_at=expect_string(data["updated_at"], "updated_at"),
            snapshot_digest=expect_string(data["snapshot_digest"], "snapshot digest"),
            cursor=expect_nonnegative_int(data["cursor"], "cursor"),
            active_item_id=expect_optional_string(
                data["active_item_id"], "active item ID"
            ),
            item_executions=item_executions,
            execution_history=execution_history,
            steps=tuple(StepProgress.from_dict(item) for item in data["steps"]),
            workflow_values=_variables(
                data.get("workflow_values", {}), "workflow values"
            ),
            pending_input_request=InputRequest.from_dict(data["pending_input_request"])
            if data.get("pending_input_request") is not None
            else None,
            last_error=expect_optional_string(data.get("last_error"), "last error"),
            run_id=run_id,
            execution_instance_id=expect_optional_string(
                data.get("execution_instance_id"), "execution instance ID"
            ),
            working_directory=expect_optional_string(
                data.get("working_directory"), "working directory"
            ),
            plan_revision=expect_positive_int(
                data.get("plan_revision", 1), "plan revision"
            ),
            plan_digest=expect_optional_string(data.get("plan_digest"), "plan digest"),
            parent_task_id=expect_optional_string(
                data.get("parent_task_id"), "parent task ID"
            ),
            start_operation_id=expect_optional_string(
                data.get("start_operation_id"), "start operation ID"
            ),
            workflow_runtime=expect_string(
                data.get("workflow_runtime", "single"), "workflow runtime"
            ),
            model=expect_string(data.get("model", "auto"), "model"),
            reasoning=expect_string(data.get("reasoning", "auto"), "reasoning"),
            assignment_item_id=expect_optional_string(
                data.get("assignment_item_id"), "assignment item ID"
            ),
            assignment_token=expect_optional_string(
                data.get("assignment_token"), "assignment token"
            ),
            assignment_log=_assignment_log(
                data.get("assignment_log", []), "assignment_log"
            ),
            assignment_end_marks=_assignment_log(
                data.get("assignment_end_marks", []), "assignment_end_marks"
            ),
            assignment_model=expect_optional_string(
                data.get("assignment_model"), "assignment model"
            ),
            assignment_reasoning=expect_optional_string(
                data.get("assignment_reasoning"), "assignment reasoning"
            ),
            assignment_selected_agent=expect_optional_string(
                data.get("assignment_selected_agent"), "assignment selected agent"
            ),
            assignment_selected_model=expect_optional_string(
                data.get("assignment_selected_model"), "assignment selected model"
            ),
            assignment_selected_reasoning=expect_optional_string(
                data.get("assignment_selected_reasoning"),
                "assignment selected reasoning",
            ),
            pending_init_artifact=expect_optional_string(
                data.get("pending_init_artifact"),
                "execution state.pending_init_artifact",
            ),
            pending_task_metadata=_metadata_leaves(
                data.get("pending_task_metadata", {}), "pending task metadata"
            ),
            pending_project_metadata=ProjectMetadataPublication.from_dict(
                data["pending_project_metadata"]
            )
            if data.get("pending_project_metadata") is not None
            else None,
            operator_paused=expect_bool(
                data.get("operator_paused", False), "operator paused"
            ),
            failure_kind=(
                None
                if data.get("failure_kind") is None
                else expect_literal(
                    data["failure_kind"], FailureKind, "execution state.failure_kind"
                )
            ),
            config_commit=expect_optional_string(
                data.get("config_commit"), "execution state.config_commit"
            ),
            readonly_guarded=data.get("readonly_guarded") is True,
            config_ref=expect_optional_string(
                data.get("config_ref"), "execution state.config_ref"
            ),
            description=expect_optional_string(
                data.get("description"), "execution state.description"
            ),
            gotos=tuple(
                Goto.from_dict(entry) for entry in _list(data.get("gotos", []), "gotos")
            ),
            pending_goto=(
                GotoRequest.from_dict(data["pending_goto"])
                if data.get("pending_goto") is not None
                else None
            ),
            abandoned_by=expect_optional_string(
                data.get("abandoned_by"), "execution state.abandoned_by"
            ),
        )
