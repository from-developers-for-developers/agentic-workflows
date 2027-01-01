# SPDX-License-Identifier: GPL-3.0-or-later
"""Markdown for the rule commands: ``check``, ``rule`` and ``rules``.

``ww check`` reads like the fix page a completion would produce, so a worker
sees the same failures in the same shape before it completes.
"""

from __future__ import annotations

from ww.instructions.commands import dispute_command
from ww.instructions.models import CheckPreview
from ww.output_adapters.markdown import (
    Lines,
    _append_section,
    _checks_unavailable,
    _document,
    _fix_failures,
    _waivers,
    rule_scope,
)
from ww.rule_conversion import StoreChange, scriptize_state
from ww.rule_stats import STATS_FILE, RuleStats
from ww.rule_store import (
    CheckEntry,
    RuleAutomation,
    describe_command,
)
from ww.rule_views import (
    ListedRule,
    Orphans,
    RuleCandidates,
    RulesListing,
    RuleStatsListing,
    RuleView,
)
from ww.state_directory import reference_label
from ww.workflow_config import RuleDefinition


def _ids(ids: tuple[str, ...]) -> str:
    return ", ".join(f"`{item}`" for item in ids)


def render_rule_candidates(candidates: RuleCandidates) -> str:
    lines: Lines = [f"# {candidates.task_id} · rule candidates", ""]
    for step, rules in candidates.steps:
        lines.extend([f"## `{step}`", ""])
        lines.extend(
            f"- `{rule.id}`{rule_scope(rule)}{' (checked)' if rule.has_command else ''}"
            f" — {rule.summary}"
            for rule in rules
        )
        if not rules:
            lines.append("No rules: select none.")
        lines.append("")
    return _document(lines)


def render_check_preview(preview: CheckPreview) -> str:
    lines: Lines = [f"# {preview.task_id} · check `{preview.step}`", ""]
    if not (
        preview.checks
        or preview.judged
        or preview.judged_out_of_scope
        or preview.judged_left_out
    ):
        lines.append(
            "This step has no checks to run and no rules for a verifier to judge."
        )
        return _document(lines)
    if preview.failures:
        lines.extend(
            [
                f"## {len(preview.failures)} of {preview.checks} checks failed",
                "",
                "Completing now would be rejected for these checks, on the files "
                "this step changed so far:",
            ]
        )
        _fix_failures(lines, preview.failures)
        lines.extend(
            [
                "",
                "Fix the causes, or, when a check that already rejected a "
                "completion is wrong for this change, dispute it:",
                "",
                "```console",
                dispute_command(preview.task_id, assignment="<your-assignment-token>"),
                "```",
            ]
        )
    elif preview.checks:
        lines.append(f"All checks pass ({preview.checks} run).")
    others = [
        (label, ids)
        for label, ids in (
            ("Passed", preview.passed),
            (
                "Not applicable (their globs match no changed file)",
                preview.not_applicable,
            ),
        )
        if ids
    ]
    if others:
        lines.append("")
        lines.extend(f"{label}: {_ids(ids)}." for label, ids in others)
    _checks_unavailable(lines, preview.unavailable)
    if preview.judged:
        lines.extend(
            [
                "",
                "Judged at completion, by a verifier, not you; follow them in "
                "what you change:",
                "",
            ]
        )
        for rule in preview.judged:
            lines.append(f"- `{rule.id}`{rule_scope(rule)} — {rule.summary}")
            if rule.interpretation:
                lines.append(f"  {rule.interpretation}")
    if preview.judged_out_of_scope:
        lines.extend(
            [
                "",
                "Not judged unless your changes reach their scope: "
                f"{_ids(preview.judged_out_of_scope)}.",
            ]
        )
    if preview.judged_left_out:
        lines.extend(
            ["", f"Left out by the rule selection: {_ids(preview.judged_left_out)}."]
        )
    for reason, waived in _waivers(preview.waived):
        lines.extend(["", f"Waived by the operator ({_ids(tuple(waived))}): {reason}."])
    if preview.all_files:
        lines.extend(
            [
                "",
                "There is no change set (no git), so the checks saw every file "
                "of the project their globs select.",
            ]
        )
    lines.extend(
        [
            "",
            "Nothing was recorded: this does not count as an attempt, and the "
            "checks' output was not kept.",
        ]
    )
    return _document(lines)


def render_rule_view(view: RuleView) -> str:
    kind = {
        "rule": "Rule",
        "hook": "Hook check",
        "derived": "Derived check",
    }.get(view.kind, "Check")
    lines: Lines = [f"# {kind} `{view.id}`", "", view.text]
    facts: Lines = []
    if view.paths:
        facts.append(f"- Applies to: {', '.join(view.paths)}")
    if view.contains_in_file:
        facts.append(
            "- Applies to files whose text holds: "
            + ", ".join(f'"{text}"' for text in view.contains_in_file)
        )
    if view.contains_in_diff:
        facts.append(
            "- Applies to files whose changed lines hold: "
            + ", ".join(f'"{text}"' for text in view.contains_in_diff)
        )
    if view.source:
        facts.append(f"- Rule file: {view.source}")
    elif view.kind == "rule":
        facts.append("- Written in the step's own `rules` list.")
    elif view.kind == "hook":
        facts.append("- A `before_complete` hook with `on_failure: fix`.")
    elif view.kind == "derived":
        facts.append(
            "- An approved check from the rule-automation store, covering "
            + _ids(view.covers)
            + "."
        )
    if view.steps:
        facts.append(f"- Steps of this task: {_ids(view.steps)}")
    if view.command:
        facts.append(f"- Command: `{view.command}`")
        if view.assertion:
            facts.append(f"- {view.assertion}")
        if view.max_fixes is not None:
            facts.append(f"- Fix rounds allowed: {view.max_fixes}")
    elif view.kind == "rule":
        facts.append("- No command: a verifier judges it when the step completes.")
    if view.store_status:
        store = f"- Rule-automation store: {view.store_status}"
        if view.store_check:
            store += f" (check `{view.store_check}`)"
        facts.append(store)
    elif view.kind == "rule" and not view.command:
        facts.append("- Rule-automation store: nothing yet")
    if view.interpretation:
        facts.append(f"- Interpretation: {view.interpretation}")
    if view.resolution:
        facts.append(f"- Enforced in the current step as: {view.resolution}")
    if view.text_hash:
        facts.append(f"- Wording hash: {view.text_hash[:12]}")
    lines.extend(["", *facts])
    return _document(lines)


def render_rules_listing(listing: RulesListing) -> str:
    lines: Lines = ["# Rules"]
    if not listing.groups and not listing.steps:
        lines.extend(["", "No rules are declared."])
    for group in listing.groups:
        _append_section(lines, f"Group `{group.name}`")
        filters = [
            f"{label} {_ids(names.listed)}"
            for label, names in (("workflows", group.workflows), ("steps", group.steps))
            if not names.admits_all
        ]
        if group.workflows.admits_none or group.steps.admits_none:
            scope = "only where a step names it"
        elif filters:
            scope = "; ".join(filters)
        else:
            scope = "every step"
        lines.append(f"Applies to: {scope}.")
        if group.origin != "configuration":
            lines.append(f"Shipped by: {group.origin}.")
        if group.hints:
            lines.append(
                "Verifier hints: "
                + ", ".join(f"{key} {value}" for key, value in group.hints.items())
                + "."
            )
        _rule_lines(lines, group.rules)
    for step in listing.steps:
        _append_section(lines, f"Step `{step.step}`")
        if step.groups:
            lines.append(f"Names the groups {_ids(step.groups)}.")
        _rule_lines(lines, step.rules)
    _target_lines(lines, listing)
    return _document(lines)


def _target_lines(lines: Lines, listing: RulesListing) -> None:
    """One line per step of each workflow: its path, and what reaches it."""
    workflows = tuple(dict.fromkeys(target.workflow for target in listing.targets))
    if workflows:
        _append_section(lines, "Steps a filter can name")
        lines.append(
            "A `steps` filter names a step by its leaf name, or by its path "
            "to reach exactly that step. Only an agent step takes rules."
        )
    for workflow in workflows:
        lines.extend(["", f"Workflow `{workflow}`:", ""])
        for target in listing.targets:
            if target.workflow != workflow:
                continue
            if not target.agent_owned:
                reach = "not an agent step, takes no rules"
            elif target.groups:
                reach = f"groups {_ids(target.groups)}"
            else:
                reach = "no group yet"
            lines.append(f"- `{target.path}` — {reach}")


# How a rule without a command is enforced when no store check runs for it.
_JUDGED_STATES = {
    "not_convertible": " (judged: declined for scriptizing)",
    "rejected": " (judged: its check was rejected)",
    "unscriptized": " (judged: not scriptized yet)",
}


def _rule_lines(lines: Lines, rules: tuple[ListedRule, ...]) -> None:
    if not rules:
        return
    lines.append("")
    for rule in rules:
        scope = rule_scope(rule)
        check = (
            " (checked by its command)"
            if rule.has_check
            else f" (checked by store check `{rule.store_check}`)"
            if rule.store_check
            else _JUDGED_STATES.get(rule.scriptize, "")
        )
        disputed = (
            f" (disputed {rule.disputes} time{'s' if rule.disputes != 1 else ''})"
            if rule.disputes
            else ""
        )
        lines.append(f"- `{rule.id}`{scope} — {rule.summary}{check}{disputed}")
        counted = stats_clause(rule.stats)
        if counted:
            lines.append(f"  {counted}")


def stats_clause(stats: RuleStats) -> str:
    """A rule's counters in one phrase; nothing before any completion counted it."""
    if not (stats.applied or stats.waived or stats.not_applicable or stats.left_out):
        return ""
    parts = [
        (
            f"applied {stats.applied} (checked {stats.checked}, judged {stats.judged})"
            if stats.applied
            else "never applied"
        ),
        (
            f"failed {stats.failures} (check {stats.check_failures}, "
            f"verdict {stats.judged_failures})"
            if stats.failures
            else "no failures"
        ),
        f"waived {stats.waived}",
        f"not applicable {stats.not_applicable}",
        *([f"left out {stats.left_out}"] if stats.left_out else []),
    ]
    return ", ".join(parts) + _last_failure(stats, "; last failed ")


def _last_failure(stats: RuleStats, lead: str) -> str:
    failure = stats.last_failure
    if failure is None:
        return ""
    return (
        f"{lead}{stats.last_failed_at} in {failure.task} `{failure.step}` "
        f"({failure.kind})"
    )


def render_rule_stats(listing: RuleStatsListing) -> str:
    """``ww rules stats``: one row per declared rule, the most failing first."""
    lines: Lines = ["# Rule statistics", ""]
    if not listing.rules:
        lines.append("No rules are declared.")
        return _document(lines)
    lines.extend(
        [
            "Counted from every settled completion of a step, accepted or "
            f"rejected, and kept locally in `{reference_label(STATS_FILE)}`. A "
            "rule never applied was waived or left out, by the change set or a rule "
            "selection, every time, or "
            "never reached by a completed step.",
            "",
            "| Rule | Applied | Failed (check/verdict) | Checked | Judged | "
            "Waived | Not applicable | Left out | Last failure |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for entry in listing.rules:
        stats = entry.stats
        lines.append(
            f"| `{entry.id}` | {'never' if entry.never_applied else stats.applied} "
            f"| {stats.failures} ({stats.check_failures}/{stats.judged_failures}) "
            f"| {stats.checked} | {stats.judged} | {stats.waived} "
            f"| {stats.not_applicable} | {stats.left_out} "
            f"| {_last_failure(stats, '').strip() or '—'} |"
        )
    never = tuple(entry.id for entry in listing.rules if entry.never_applied)
    if never:
        lines.extend(["", f"Never applied: {_ids(never)}."])
    return _document(lines)


def render_orphans(listed: Orphans, automation: RuleAutomation) -> str:
    """The store entries ``ww rules prune`` would delete."""
    if not listed:
        return "The rule-automation store has no orphan entries.\n"
    lines = ["Orphan entries in the rule-automation store:"]
    lines.extend(
        f"- rule {key[:12]} ({automation.rules[key].status}): "
        f"{automation.rules[key].text}"
        for key in listed.rules
    )
    lines.extend(
        f"- check {name} ({automation.checks[name].status})" for name in listed.checks
    )
    return "\n".join(lines) + "\n"


def render_convert_preview(
    name: str,
    rules: tuple[RuleDefinition, ...],
    current: RuleAutomation,
    change: StoreChange,
) -> str:
    """What ``ww rules convert`` would record, command in full."""
    spec = change.automation.checks[name].spec
    action = "replaces" if name in current.checks else "creates"
    lines = [
        f"Check {name} ({action} the store's entry): {describe_command(spec.command)}",
    ]
    if spec.command.assertion is not None:
        lines.append(f"- output must be: {spec.command.assertion.describe()}")
    lines.append(
        "- config files: " + (", ".join(spec.config) if spec.config else "none")
    )
    lines.append(f"- proven: {'yes' if spec.proven else 'no'}")
    lines.append(f"- covers {len(rules)} rule(s):")
    _covered_rules(lines, rules, current)
    _side_effects(lines, rules, current, change)
    return "\n".join(lines) + "\n"


def render_decline_preview(
    rules: tuple[RuleDefinition, ...],
    reason: str,
    current: RuleAutomation,
    change: StoreChange,
) -> str:
    """What ``ww rules decline`` would record."""
    lines = [f"Rules to record as not convertible ({reason}):"]
    _covered_rules(lines, rules, current)
    _side_effects(lines, rules, current, change)
    return "\n".join(lines) + "\n"


def _covered_rules(
    lines: Lines, rules: tuple[RuleDefinition, ...], current: RuleAutomation
) -> None:
    """Each rule with where it stands in the store now."""
    for rule in rules:
        entry = current.rules.get(rule.text_hash)
        state: str = scriptize_state(current, rule)
        if state == "converted" and entry is not None and entry.check:
            state = f"converted by check {entry.check}"
        lines.append(f"  - `{rule.id}`: {rule.summary} (now: {state})")


def _side_effects(
    lines: Lines,
    rules: tuple[RuleDefinition, ...],
    current: RuleAutomation,
    change: StoreChange,
) -> None:
    """The store's other changes: moved rules, unscriptized ones, drops."""
    ids = {rule.text_hash: rule.id for rule in rules}
    for key, check in change.moved:
        lines.append(f"- takes `{ids[key]}` out of check {check}")
    for key in change.unscriptized:
        lines.append(
            f"- returns {_rule_name(current, key)} to not scriptized: no longer covered"
        )
    for check in change.dropped_checks:
        status = current.checks[check].status
        lines.append(f"- removes check {check} ({status}): it covers nothing more")
    for check in change.dropped_revisions:
        lines.append(f"- drops the pending revision of check {check}")


def _rule_name(automation: RuleAutomation, key: str) -> str:
    entry = automation.rules.get(key)
    text = entry.text.splitlines()[0] if entry is not None and entry.text else ""
    return f"rule {key[:12]}" + (f" ({text})" if text else "")


def render_revoke_preview(name: str, check: CheckEntry) -> str:
    """The check ``ww rules revoke`` would reject, as the operator reads it."""
    spec = check.pending or check.spec
    lines = [
        f"Check {name} ({check.status}): {describe_command(spec.command)}",
        f"- covers {len(spec.covers)} rule(s)",
    ]
    if check.approved_by is not None:
        lines.append(f"- approved by {check.approved_by}")
    if spec.config:
        lines.append("- config files: " + ", ".join(spec.config))
    return "\n".join(lines) + "\n"


def render_revoked(name: str, rules: tuple[str, ...], config: tuple[str, ...]) -> str:
    """What ``ww rules revoke`` changed, and what it left for the operator."""
    listed = " (" + ", ".join(key[:12] for key in rules) + ")" if rules else ""
    files = f" and the check's config files ({', '.join(config)})" if config else ""
    lines = [
        f"Revoked check {name}: it is rejected in the rule-automation store "
        "and no longer runs.",
        f"Rules rejected with it, judged by a verifier from now on: "
        f"{len(rules)}{listed}",
        f"Nothing else changed: the YAML and rule files{files} stay as they "
        "are, for the operator to keep or remove.",
    ]
    return "\n".join(lines) + "\n"
