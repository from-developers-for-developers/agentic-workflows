# SPDX-License-Identifier: GPL-3.0-or-later
"""``ww rules run``: apply rule groups to the code now, outside any workflow.

The rules are planned and resolved as in a step of ww's readonly
``ww-check-rules`` workflow: each rule's own check, and a check the
rule-automation store converted its wording into, runs over the branch's
change set since it forked from its base branch, committed and uncommitted
together, or over the existing files the globs name, each whole. Nothing is
recorded and nothing is changed: the report lists what failed. A rule
without a check, or whose check cannot run here, is left to the agent that
ran the command, which judges it against the files it applies to.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

from ww.builtin_workflows import builtin_workflows
from ww.changes import branch_base, empty_tree, take_mark
from ww.config import load_configuration
from ww.errors import StateError
from ww.execution_models import CheckResult
from ww.extensions import ExtensionRegistry
from ww.feature_map_steps import run_base_branch
from ww.plan import PlannedCheck, PlannedRule, compile_for_any_agent
from ww.rule_checks import CheckScope, RuleSubject, applicable_files, run_check
from ww.rule_store import RuleStore
from ww.rule_verification import resolve_rules
from ww.storage import Storage
from ww.variables import ROOT, TASK_WORKSPACE_DIR
from ww.workflow_config import ALL_GROUPS, RuleGroupRef

# ww's readonly workflow whose step names every group: its shipped plan is
# the one a run that checks rules would use, even where a project switched it
# off or replaced it.
CHECK_RULES_WORKFLOW = "ww-check-rules"
CHECK_STEP = "check"


@dataclass(frozen=True)
class JudgedRule:
    """A rule no command checks here, for the agent to judge.

    ``reason`` says why a rule with a check is judged after all: its check
    could not run here.
    """

    rule: PlannedRule
    files: tuple[str, ...]
    reason: str | None = None


@dataclass(frozen=True)
class RuleRunReport:
    groups: tuple[str, ...]
    # What the rules were applied to: ``branch`` from ``base``, or ``files``.
    subject: str
    base: str | None
    globs: tuple[str, ...]
    files: tuple[str, ...]
    results: tuple[CheckResult, ...]
    judged: tuple[JudgedRule, ...]

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(result for result in self.results if result.status == "failed")

    def to_dict(self) -> dict[str, object]:
        return {
            "groups": list(self.groups),
            "subject": self.subject,
            "base": self.base,
            "globs": list(self.globs),
            "files": list(self.files),
            "checks": [result.to_dict() for result in self.results],
            "judged": [
                {
                    "id": entry.rule.id,
                    "text": entry.rule.text,
                    "files": list(entry.files),
                    "reason": entry.reason,
                }
                for entry in self.judged
            ],
        }


def checkout_directory(root: Path, cwd: Path) -> Path:
    """The checkout to check: the one ``cwd`` is in, when it is a checkout or
    worktree of ``root``'s repository; else ``root``."""

    def git(where: Path, *args: str) -> str | None:
        try:
            completed = subprocess.run(
                ["git", *args],
                cwd=where,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return completed.stdout.strip() if completed.returncode == 0 else None

    top = git(cwd, "rev-parse", "--show-toplevel")
    common = git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    ours = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if top and common and common == ours:
        return Path(top)
    return root


def run_rules(
    storage: Storage,
    extensions: ExtensionRegistry,
    groups: tuple[str, ...],
    globs: tuple[str, ...],
    directory: Path,
) -> RuleRunReport:
    """Apply ``groups`` (every group when empty) to the code in ``directory``."""
    configuration = load_configuration(storage.config_path, extensions)
    known = {group.name for group in configuration.rule_groups}
    if not known:
        raise StateError("this project declares no rule groups to run")
    unknown = [name for name in groups if name not in known]
    if unknown:
        raise StateError(
            f"no rule group {', '.join(map(repr, unknown))}; the groups are: "
            + ", ".join(sorted(known))
        )
    wanted = {
        rule.id
        for name in groups or (ALL_GROUPS,)
        for group in configuration.referenced_groups(RuleGroupRef(name))
        for rule in group.rules
    }
    shipped = next(
        (w for w in builtin_workflows() if w.name == CHECK_RULES_WORKFLOW), None
    )
    if shipped is None:  # pragma: no cover - ww always ships it
        raise StateError(f"ww does not ship {CHECK_RULES_WORKFLOW!r}")
    configuration = replace(
        configuration,
        workflows=(
            *(w for w in configuration.workflows if w.name != CHECK_RULES_WORKFLOW),
            shipped,
        ),
    )
    plan = compile_for_any_agent(
        configuration,
        storage.root,
        CHECK_RULES_WORKFLOW,
        extensions,
        extensions.config,
    )
    step = next(
        item
        for item in plan.items
        if item.phase == "step" and item.name == CHECK_STEP and item.rules
    )
    step = replace(
        step,
        rules=tuple(rule for rule in step.rules if rule.id in wanted),
        checks=tuple(check for check in step.checks if check.id in wanted),
    )
    resolutions, derived = resolve_rules(
        step, RuleStore(storage.config_root).load(), root=storage.config_root
    )
    if globs:
        subject = RuleSubject("files", empty_tree(directory), globs)
        base_branch = None
    else:
        base_branch = run_base_branch(extensions.config, plan)
        subject = RuleSubject("branch", branch_base(directory, base_branch))
    scope = CheckScope(
        directory,
        storage.config_root,
        {ROOT: str(storage.config_root.resolve()), TASK_WORKSPACE_DIR: str(directory)},
        subject,
    )
    mark_b = take_mark(directory) if subject.base else None
    files, marks = scope.change_set(None, mark_b)
    report = RuleRunReport(
        groups=groups,
        subject=subject.kind,
        base=base_branch,
        globs=globs,
        files=files,
        results=(),
        judged=(),
    )
    if not files:
        return report
    checks: tuple[PlannedCheck, ...] = (*step.checks, *derived)
    results = tuple(run_check(check, files, scope, marks) for check in checks)
    # A rule whose check could not run is judged instead, as in a step.
    unavailable = {
        covered: result.output
        for check, result in zip(checks, results, strict=True)
        if result.status == "unavailable"
        for covered in (check.covers or (check.id,))
    }
    judged_ids = {entry.id for entry in resolutions if entry.status == "judged"}
    judged = []
    for rule in step.rules:
        if rule.id not in judged_ids and rule.id not in unavailable:
            continue
        selected = applicable_files(files, rule, directory, marks)
        if selected is None:
            continue
        judged.append(JudgedRule(rule, selected, unavailable.get(rule.id)))
    return replace(report, results=results, judged=tuple(judged))


def render_rule_run(report: RuleRunReport) -> str:
    """The report as Markdown: what was checked, what failed, what to judge."""
    names = ", ".join(f"`{name}`" for name in report.groups) or "every group"
    if report.subject == "files":
        what = "the files matching " + ", ".join(f"`{g}`" for g in report.globs)
    else:
        since = f"forked from `{report.base}`" if report.base else "the last commit"
        what = f"the branch's changes since it {since}, committed and uncommitted"
    lines = [f"# Rules: {names}", "", f"Applied to {what}."]
    if not report.files:
        lines += ["", "Nothing to check: no file is in scope.", ""]
        return "\n".join(lines)
    lines += ["", f"Files ({len(report.files)}):", ""]
    lines += [f"- `{path}`" for path in report.files]
    lines += ["", "## Checks", ""]
    if not report.results:
        lines.append("No rule here has a check.")
    for result in report.results:
        lines.append(f"- `{result.id}` — {result.status.replace('_', ' ')}")
        if result.status in {"failed", "unavailable"} and result.output:
            lines += ["", "  ```text"]
            lines += [f"  {line}" for line in result.output.splitlines()]
            lines += ["  ```", ""]
    if report.judged:
        lines += [
            "",
            "## Rules for you to judge",
            "",
            "No command checks these here. Read each file listed under a rule "
            "and judge it against the rule; report each violation as "
            "`file:line — what`, or that the rule holds. This is your own "
            "reading, not an independent verifier's. Change nothing.",
            "",
        ]
        for entry in report.judged:
            lines.append(f"### `{entry.rule.id}`")
            lines += ["", entry.rule.text.strip(), ""]
            if entry.reason:
                lines += [f"Its check could not run: {entry.reason}", ""]
            lines += [f"- `{path}`" for path in entry.files] or ["- every file above"]
            lines.append("")
    failed = len(report.failed)
    judged = len(report.judged)
    found = [
        *([f"{failed} check{'s' if failed != 1 else ''} failed"] if failed else []),
        *([f"{judged} rule{'s' if judged != 1 else ''} to judge"] if judged else []),
    ]
    lines += [
        "",
        "## Result",
        "",
        (
            "; ".join(found) + ". Nothing was changed: report the violations "
            "to the operator, who decides how to fix them."
            if found
            else "No check failed. Nothing was changed."
        ),
        "",
    ]
    return "\n".join(lines)
