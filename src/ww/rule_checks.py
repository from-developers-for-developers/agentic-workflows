# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a step's checks against the files it changed.

A check is a planned command: a rule's own ``check``, a ``before_complete``
hook with ``on_failure: fix``, or a derived check the operator approved into
the rule-automation store, resolved when the step began. ww runs every check
of the completing step in plan order, derived checks last, each seeing the
step's change set in ``WW_STEP_CHANGED_FILES`` (newline-separated, relative
to the step's directory) narrowed to the check's globs. A check whose globs
select no changed file is not applicable and does not run; a judged rule is
narrowed the same way (``applicable_files``), by its verifiers. A check fails
on a non-zero exit or a failed assertion. A check that cannot run here is
unavailable, not failed: a file it declares, or one its command reaches as
``{{ww.root}}/<path>`` or ``$WW_ROOT/<path>``, is missing where ww reads its
configuration, its command could not be launched, or the shell found no
command to run (exit 126 or 127); the result says why, the rules it checks
are judged by a verifier instead, and nothing counts it. A missing script
is looked for before the command runs, since an interpreter given one exits
like a failed check (``python3`` with 2).

A check is defined with ww's configuration and applied in the step's
directory: its declared files are looked up where the configuration is read,
in a Git project the snapshot of the commit the run is pinned to (see
:mod:`ww.config_snapshots`), else the project root, even when the step works
in a Git worktree of an older branch that lacks them; the command runs in the
step's directory against its change set and reaches those files as
``{{ww.root}}/<path>``. Its tools come from ``PATH`` or the step's directory:
a snapshot holds only committed configuration files.

Checks read the working tree and report; they change no workflow state, so
running them again after an interruption is harmless and they keep no
command ledger. Their full output is stored as command-output artifacts.

In a ``readonly`` run the step changes nothing, so its rules are applied to
a :class:`RuleSubject` instead: the branch's change set, measured from the
commit it forked from its base branch, or the existing files a rule
selection named, each whole. An empty subject leaves nothing to check.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from ww.action_execution import STATE_OUTPUT_PREVIEW_LIMIT, bounded
from ww.actions.command import CommandAction
from ww.changes import (
    Scope,
    all_files,
    changed_files,
    is_scoped,
    select_files,
    take_mark,
)
from ww.config_files import snapshot_of
from ww.errors import StateError
from ww.execution_models import CheckReport, CheckResult, ExecutionState
from ww.plan import PlanItem, PlannedCheck
from ww.reached_files import command_references
from ww.rule_store import is_config_path
from ww.storage_adapters import CommandOutputAddress
from ww.variables import ROOT_ENVIRONMENT

CHANGED_FILES_VARIABLE = "WW_STEP_CHANGED_FILES"
# Lines of a check's output kept in state and shown on the fix page.
OUTPUT_TAIL_LINES = 40
# Exit codes a shell reserves for a command it could not run at all.
UNAVAILABLE_EXITS = {126: "the command is not executable", 127: "command not found"}

WriteOutput = Callable[[CommandOutputAddress, str], str]


@dataclass(frozen=True)
class RuleSubject:
    """What a readonly run's rules are applied to, instead of a step's changes.

    ``branch``: the change set from ``base``, the tree of the commit the
    branch forked from its base branch, to the working tree. ``files``: the
    existing files matching ``globs``, each whole, measured from the empty
    tree ``base``. ``base`` is ``None`` without git: every file then counts.
    """

    kind: Literal["branch", "files"]
    base: str | None
    globs: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckScope:
    """Where the checks of one completing item run, and with which values.

    ``root`` is where ww's configuration is read, their declared files with it.
    ``subject`` is what a readonly run's rules apply to; ``None`` applies
    them to the files the step changed.
    """

    directory: Path
    root: Path
    values: dict[str, str]
    subject: RuleSubject | None = None

    def base(self, change_mark: str | None) -> str | None:
        """The tree the rules' change set is measured from."""
        return self.subject.base if self.subject is not None else change_mark

    def change_set(
        self, change_mark: str | None, mark_b: str | None
    ) -> tuple[tuple[str, ...], tuple[str, str] | None]:
        """The files the rules apply to, and the marks they were measured
        between: the step's change set, or the readonly run's subject."""
        files, marks = change_set(self.directory, self.base(change_mark), mark_b)
        if self.subject is not None and self.subject.globs:
            files = select_files(files, self.subject.globs)
        return files, marks

    @property
    def nothing_to_check(self) -> bool:
        """Whether an empty change set leaves the rules nothing to apply to.

        Only for a readonly subject: a step's own empty change still gets its
        unscoped rules, which apply to every change, even none.
        """
        return self.subject is not None


class RuleChecker:
    """Run the checks of one agent item and report every outcome.

    Without ``write_output`` the full streams are not kept: ``ww check``
    previews a completion and leaves nothing behind.
    """

    def __init__(
        self, write_output: WriteOutput | None, now: Callable[[], str]
    ) -> None:
        self.write_output = write_output
        self.now = now

    def run(
        self,
        state: ExecutionState,
        item: PlanItem,
        scope: CheckScope,
        *,
        reuse: CheckReport | None = None,
    ) -> CheckReport:
        """Run the item's planned checks, then the derived ones it resolved.

        ``reuse`` is an earlier passing report of the same completion: while
        the working tree is still at the tree that report was measured to,
        the checks it passed are not run again; one that failed or was
        unavailable is. A check the operator waived for this step, or whose
        rule a rule selection left out, does not run and is not in the
        report; neither does any in a readonly run with nothing to check.
        """
        record = state.item_executions[state.cursor]
        waived = dict(record.checks_waived)
        # A rule selection may leave out a rule with a check of its own.
        left_out = {entry.id for entry in record.rule_resolutions if entry.left_out_by}
        attempt = max((report.attempt for report in item_reports(state)), default=0) + 1
        mark_b = take_mark(scope.directory) if scope.base(record.change_mark) else None
        files, marks = scope.change_set(record.change_mark, mark_b)
        kept = (
            {
                result.id: result
                for result in reuse.results
                if result.status not in {"failed", "unavailable"}
            }
            if reuse is not None and mark_b is not None and reuse.mark == mark_b
            else {}
        )
        results = tuple(
            kept.get(check.id)
            or self._run_check(state, item, check, index, attempt, files, scope, marks)
            for index, check in enumerate((*item.checks, *record.resolved_checks), 1)
            if check.id not in waived
            and check.id not in left_out
            and (files or not scope.nothing_to_check)
        )
        return CheckReport(
            attempt=attempt,
            checked_at=self.now(),
            results=results,
            mark=mark_b,
            all_files=marks is None,
        )

    def _run_check(
        self,
        state: ExecutionState,
        item: PlanItem,
        check: PlannedCheck,
        index: int,
        attempt: int,
        files: tuple[str, ...],
        scope: CheckScope,
        marks: tuple[str, str] | None,
    ) -> CheckResult:
        address = CommandOutputAddress(
            state.task_id,
            state.run_id or state.workflow,
            item.id,
            f"{state.item_executions[state.cursor].operation_id}:check:{check.id}",
            attempt,
            1,
            "stdout",
        )
        return run_check(
            check, files, scope, marks, address=address, write_output=self.write_output
        )


def run_check(
    check: PlannedCheck,
    files: tuple[str, ...],
    scope: CheckScope,
    marks: tuple[str, str] | None,
    *,
    address: CommandOutputAddress | None = None,
    write_output: WriteOutput | None = None,
) -> CheckResult:
    """Run one check over the changed ``files`` it applies to, and report it.

    ``address`` names where each command's full streams are kept, segment by
    segment, through ``write_output``; without both they are not kept, as
    when no task runs the check.
    """
    selected = applicable_files(files, check, scope.directory, marks)
    if selected is None:
        return CheckResult(check.id, check.source, "not_applicable")
    missing = missing_file(check.files, scope.root)
    if missing is not None:
        return CheckResult(
            check.id,
            check.source,
            "unavailable",
            output=missing_file_reason(missing),
        )
    reached = missing_file(command_references(check.command), scope.root)
    if reached is not None:
        return CheckResult(
            check.id,
            check.source,
            "unavailable",
            output=reached_file_reason(reached, scope.root),
        )
    action = CommandAction()
    outputs: list[str] = []
    stdout_ref = stderr_ref = None
    exit_code: int | None = 0
    shown: list[str] = []
    for segment, command in enumerate(check.command.commands, 1):
        try:
            argv, environment = action.render_command(command, scope.values)
        except StateError as error:
            return CheckResult(check.id, check.source, "failed", output=str(error))
        shown.append(command.shell if command.shell is not None else shlex.join(argv))
        try:
            completed = subprocess.run(
                argv,
                cwd=scope.directory,
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                env={
                    **os.environ,
                    **environment,
                    CHANGED_FILES_VARIABLE: "\n".join(selected),
                    ROOT_ENVIRONMENT: str(scope.root.resolve()),
                },
            )
        except OSError as error:
            return CheckResult(
                check.id,
                check.source,
                "unavailable",
                command="\n".join(shown),
                output=f"could not launch the command: {error}",
            )
        if address is not None and write_output is not None:
            segment_address = replace(address, command_index=segment)
            if completed.stdout:
                stdout_ref = write_output(segment_address, completed.stdout)
            if completed.stderr:
                stderr_ref = write_output(
                    replace(segment_address, stream="stderr"), completed.stderr
                )
        outputs.append(completed.stdout)
        exit_code = completed.returncode
        if completed.returncode in UNAVAILABLE_EXITS:
            return CheckResult(
                check.id,
                check.source,
                "unavailable",
                command="\n".join(shown),
                output=_unavailable_reason(completed),
                exit_code=completed.returncode,
                stdout_ref=stdout_ref,
                stderr_ref=stderr_ref,
            )
        if completed.returncode != 0:
            return CheckResult(
                check.id,
                check.source,
                "failed",
                command="\n".join(shown),
                output=_tail(completed.stdout + completed.stderr),
                exit_code=completed.returncode,
                stdout_ref=stdout_ref,
                stderr_ref=stderr_ref,
            )
    output = "\n".join(part for part in outputs if part).strip()
    assertion = check.command.assertion
    passed = assertion is None or assertion.holds(output)
    return CheckResult(
        check.id,
        check.source,
        "passed" if passed else "failed",
        command="\n".join(shown),
        output="" if passed else _tail(output),
        exit_code=exit_code,
        stdout_ref=stdout_ref,
        stderr_ref=stderr_ref,
    )


def applicable_files(
    files: tuple[str, ...],
    scope: Scope,
    directory: Path,
    marks: tuple[str, str] | None,
) -> tuple[str, ...] | None:
    """The changed files a check or rule applies to, or ``None`` when none.

    A scoped check or rule, one with globs or strings, applies to the changed
    files they select and is not applicable when they select none. An
    unscoped one applies to the whole change set, even an empty one.
    ``marks`` are the trees the change set was measured between, which
    ``contains_in_diff`` reads the changed lines from; ``None`` without git.
    """
    selected = select_files(
        files,
        scope.paths,
        scope.contains_in_file,
        scope.contains_in_diff,
        directory=directory,
        marks=marks,
    )
    if is_scoped(scope) and not selected:
        return None
    return selected


def missing_file(files: tuple[str, ...], root: Path | None) -> str | None:
    """The first of a check's declared files the project ``root`` lacks.

    A path that would reach outside ``root`` (absolute, or with a ``..``
    part, as only a hand-edited file holds) counts as missing.
    """
    if root is None:
        return None
    return next(
        (
            path
            for path in files
            if not is_config_path(path) or not (root / path).exists()
        ),
        None,
    )


def missing_file_reason(path: str) -> str:
    """Why a check whose declared ``path`` is missing does not run."""
    return (
        f"`{path}` is missing where ww reads its configuration, so the check is "
        "skipped until it is committed there"
    )


def reached_file_reason(path: str, root: Path) -> str:
    """Why a check whose command reaches a missing ``path`` does not run."""
    snapshot = snapshot_of(root.resolve())
    where = (
        f"the configuration snapshot of commit {snapshot.name[:12]} ({snapshot})"
        if snapshot is not None
        else f"the project root ({root})"
    )
    return (
        f"the command reaches `{path}`, which is missing from {where}, so the "
        "check is skipped until it is committed there; list every file the "
        "command needs, a script its script calls included, in the check's "
        "`files`"
    )


def change_set(
    directory: Path, mark_a: str | None, mark_b: str | None
) -> tuple[tuple[str, ...], tuple[str, str] | None]:
    """The files changed between two marks, or every file when unmarked.

    The marks come back as the pair the files were measured between, or
    ``None`` without a change set: no git, or state written before the step
    took its mark.
    """
    if mark_a and mark_b:
        return changed_files(directory, mark_a, mark_b), (mark_a, mark_b)
    return all_files(directory), None


def item_reports(
    state: ExecutionState, index: int | None = None
) -> tuple[CheckReport, ...]:
    """Every check report of an item's operation, retries included.

    The item is the current one unless ``index`` names another.  An operator
    retry moves a copy of the record into the history, so a report may
    appear twice; attempts number the reports of one operation, and each
    attempt is one report.
    """
    record = state.item_executions[state.cursor if index is None else index]
    kept = [
        entry
        for entry in state.execution_history
        if entry.operation_id is not None and entry.operation_id == record.operation_id
    ]
    unique: dict[int, CheckReport] = {}
    for entry in (*kept, record):
        for report in entry.check_reports:
            unique.setdefault(report.attempt, report)
    return tuple(unique[attempt] for attempt in sorted(unique))


def _unavailable_reason(completed: subprocess.CompletedProcess[str]) -> str:
    """Why the shell could not run the command, with its last printed line."""
    reason = f"{UNAVAILABLE_EXITS[completed.returncode]} (exit {completed.returncode})"
    lines = (completed.stderr + completed.stdout).strip().splitlines()
    return f"{reason}: {lines[-1].strip()}" if lines else reason


def _tail(output: str) -> str:
    """The last lines of a check's output, bounded for state and the page."""
    lines = output.strip().splitlines()
    kept = "\n".join(lines[-OUTPUT_TAIL_LINES:])
    return bounded(kept, STATE_OUTPUT_PREVIEW_LIMIT * 4)
