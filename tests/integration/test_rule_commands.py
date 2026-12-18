# SPDX-License-Identifier: GPL-3.0-or-later
"""The agent's and the operator's rule commands: check, dispute, rule, rules."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.workflow_helpers import assignment_token
from ww.cli import main
from ww.config.rules import rule_text_hash
from ww.errors import StateError
from ww.execution_models import ExecutionState, PlanItemExecution, TaskRunAggregate
from ww.instructions import Instruction
from ww.output_adapters.json_adapter import JsonOutputAdapter
from ww.output_adapters.markdown import MarkdownOutputAdapter
from ww.output_adapters.rule_pages import render_check_preview
from ww.rule_disputes import DISPUTES_FILE, DisputeLog
from ww.rule_stats import RuleEvaluation, RuleStatsStore
from ww.rule_store import STORE_FILE, RuleStore
from ww.service import WorkflowService
from ww.storage import Storage

JUDGED = "Keep the public CLI unchanged."
# A judged rule, a rule with a command scoped to Markdown, and a ``fix`` hook.
WORKFLOWS = f"""rules:
  docs: [rules/docs/]
workflows:
  - name: task
    steps:
      - name: develop
        description: Develop it.
        rules:
          - {JUDGED}
        hooks:
          before_complete:
            - argv: [sh, -c, "test ! -e broken"]
              on_failure: fix
      - check: Check it.
"""
HEADER_RULE = """---
paths: ["*.md"]
check:
  shell: grep -L foo $WW_STEP_CHANGED_FILES || true
  assert: [empty]
---
Include "foo" in every Markdown file you change.

A marker keeps the documentation searchable.
"""
PASS = {"id": "develop/1", "status": "judged", "verdict": "pass", "checked": "c"}


def _git(*arguments: str, cwd: Path) -> None:
    subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True)


def _project(root: Path, workflows: str = WORKFLOWS) -> Path:
    rules = root / "rules/docs"
    rules.mkdir(parents=True)
    (rules / "header.md").write_text(HEADER_RULE, encoding="utf-8")
    (root / "ww.yaml").write_text(workflows, encoding="utf-8")
    (root / "README.md").write_text("foo seed\n", encoding="utf-8")
    _git("init", "-q", "-b", "main", ".", cwd=root)
    _git("config", "user.email", "t@e.st", cwd=root)
    _git("config", "user.name", "Test", cwd=root)
    (root / ".gitignore").write_text(".ww/\n", encoding="utf-8")
    _git("add", "-A", cwd=root)
    _git("commit", "-qm", "seed", cwd=root)
    return root


def _develop(root: Path, runtime: str = "single") -> WorkflowService:
    service = WorkflowService(Storage(root))
    service.start(
        "task", "TASK-1", agent="codex", workflow_runtime=runtime, init_artifact="Do."
    )
    service.next("TASK-1", caller_role="manager" if runtime == "auto" else None)
    return service


def _violate(root: Path) -> None:
    (root / "notes.md").write_text("no marker here\n", encoding="utf-8")
    (root / "broken").write_text("", encoding="utf-8")


def _complete(service: WorkflowService, artifact: str = "Done.") -> Instruction:
    return service.complete("TASK-1", artifact=artifact, summary_for_next="Done.")


def _record(service: WorkflowService) -> tuple[ExecutionState, PlanItemExecution]:
    state, snapshot = service.load("TASK-1")
    index = next(
        index
        for index, item in enumerate(snapshot.plan.items)
        if item.name == "develop" and item.phase == "step"
    )
    return state, state.item_executions[index]


def _markdown(instruction: Instruction) -> str:
    return MarkdownOutputAdapter().render_instruction(instruction)


def _artifact(root: Path) -> str:
    return (root / ".ww/tasks/TASK-1/runs/01-task/steps/02-develop.md").read_text(
        encoding="utf-8"
    )


def _rejected(root: Path) -> WorkflowService:
    service = _develop(root)
    _violate(root)
    rejected = _complete(service, "First try.")
    assert rejected.fix_required is not None
    return service


# The page names the commands --------------------------------------------------


def test_the_step_page_names_check_and_rule(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = WorkflowService(Storage(root))
    service.start("task", "TASK-1", agent="codex", init_artifact="Do.")

    rendered = _markdown(service.next("TASK-1"))

    assert (
        "ww checks them when you complete. Preview with `./ww check TASK-1`; "
        "read a full rule with `./ww rule TASK-1 <id>`." in rendered
    )


def test_the_fix_page_offers_check_and_dispute(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root)
    _violate(root)

    rendered = _markdown(_complete(service))

    assert "`./ww check TASK-1` previews the checks" in rendered
    assert (
        "./ww dispute TASK-1 --role worker --rule <id> "
        '--reason "<why the check is wrong here>"' in rendered
    )


# ww check ---------------------------------------------------------------------


def test_check_runs_the_checks_and_records_nothing(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root)
    _violate(root)
    before = _record(service)

    preview = service.check("TASK-1")

    assert [failure.id for failure in preview.failures] == ["docs/header", "develop/sh"]
    assert preview.failures[0].output == "notes.md"
    assert preview.failures[0].text is not None
    assert preview.failures[0].text.startswith('Include "foo"')
    assert preview.checks == 2
    assert [rule.id for rule in preview.judged] == ["develop/1"]
    assert _record(service) == before
    assert not (root / ".ww/tasks/TASK-1/runs/01-task/command-output").exists()
    assert not any("check" in entry for entry in service.artifacts("TASK-1"))
    (root / "notes.md").write_text("foo\n", encoding="utf-8")
    (root / "broken").unlink()
    clean = service.check("TASK-1")
    assert clean.failures == ()
    assert clean.passed == ("docs/header", "develop/sh")
    rejected = _complete(service)
    assert rejected.fix_required is None


def test_check_marks_a_check_whose_globs_match_nothing(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root)
    (root / "app.py").write_text("x\n", encoding="utf-8")

    preview = service.check("TASK-1")

    assert preview.not_applicable == ("docs/header",)
    assert preview.passed == ("develop/sh",)


def test_check_lists_the_judged_rules_the_change_set_reaches(tmp_path: Path) -> None:
    root = _project(tmp_path)
    (root / "rules/docs/api.md").write_text(
        '---\npaths: ["api/*.py"]\n---\nDocument every public API function.\n',
        encoding="utf-8",
    )
    _git("add", "-A", cwd=root)
    _git("commit", "-qm", "api rule", cwd=root)
    service = _develop(root)
    (root / "app.py").write_text("x\n", encoding="utf-8")

    outside = service.check("TASK-1")

    assert [rule.id for rule in outside.judged] == ["develop/1"]
    assert outside.judged[0].summary == JUDGED
    assert outside.judged_out_of_scope == ("docs/api",)
    assert "Not judged unless your changes reach their scope: `docs/api`." in (
        render_check_preview(outside)
    )
    (root / "api").mkdir()
    (root / "api/v1.py").write_text("x\n", encoding="utf-8")

    inside = service.check("TASK-1")

    assert [rule.id for rule in inside.judged] == ["docs/api", "develop/1"]
    assert inside.judged_out_of_scope == ()
    assert (
        "- `docs/api` — api/*.py — Document every public API function."
        in render_check_preview(inside)
    )


def test_check_on_the_command_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    _develop(root)
    _violate(root)

    code = main(["--root", str(root), "check", "TASK-1"])

    out = capsys.readouterr().out
    assert code == 1
    assert "# TASK-1 · check `develop`" in out
    assert "## 2 of 2 checks failed" in out
    assert "### `develop/sh` (hook)" in out
    assert "    notes.md" in out
    assert f"- `develop/1` — {JUDGED}" in out
    assert "Nothing was recorded" in out
    assert main(["--root", str(root), "check", "TASK-1", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["passed"] is False
    assert [failure["id"] for failure in data["failures"]] == [
        "docs/header",
        "develop/sh",
    ]
    assert [rule["id"] for rule in data["judged_at_completion"]] == ["develop/1"]
    (root / "notes.md").unlink()
    (root / "broken").unlink()
    assert main(["--root", str(root), "check", "TASK-1"]) == 0
    assert "All checks pass (2 run)." in capsys.readouterr().out


def test_check_is_not_logged(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _develop(root)
    log = root / ".ww/log.jsonl"
    before = log.read_text(encoding="utf-8") if log.exists() else ""

    main(["--root", str(root), "check", "TASK-1"])

    after = log.read_text(encoding="utf-8") if log.exists() else ""
    assert after == before


def test_check_needs_a_step_in_progress(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = WorkflowService(Storage(root))
    service.start("task", "TASK-1", agent="codex", init_artifact="Do.")

    with pytest.raises(StateError, match="nothing to check: no step"):
        service.check("TASK-1")


def test_check_refuses_a_verification_item(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root)
    held = _complete(service)
    assert held.item_name == "develop-verify-1"

    with pytest.raises(StateError, match="verifies another step's rules"):
        service.check("TASK-1")


# ww dispute -------------------------------------------------------------------


def test_a_dispute_needs_a_rejection_naming_the_check(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root)

    with pytest.raises(StateError, match="nothing to dispute.*run check first"):
        service.dispute("TASK-1", ("docs/header",), "It is fine.")
    _violate(root)
    _complete(service)
    with pytest.raises(StateError, match="nothing to dispute.*'develop/1'"):
        service.dispute("TASK-1", ("develop/1",), "It is fine.")
    # All or nothing: one unknown ID refuses the whole dispute.
    with pytest.raises(StateError, match="failed 'develop/1'"):
        service.dispute("TASK-1", ("docs/header", "develop/1"), "It is fine.")
    with pytest.raises(StateError, match="--reason must be non-empty"):
        service.dispute("TASK-1", ("docs/header",), "  ")
    _, record = _record(service)
    assert record.disputes == ()
    assert not (root / DISPUTES_FILE).exists()


def test_a_dispute_stops_the_task_for_the_operator(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _rejected(root)

    stop = service.dispute(
        "TASK-1", ("docs/header",), "notes.md is a scratch file, not documentation."
    )

    assert stop.status == "failed"
    assert stop.control == "awaiting_operator"
    assert stop.operator_reason == "check_disputed"
    assert stop.error == "check disputed: docs/header"
    (dispute,) = stop.disputes
    assert dispute.attempt == 1
    assert dispute.failure.output == "notes.md"
    assert [command.action for command in stop.recovery_commands] == [
        "retry",
        "force",
    ]
    rendered = _markdown(stop)
    assert "the step's worker disputed a check" in rendered
    assert "The step's worker disputes `docs/header`" in rendered
    assert "> notes.md is a scratch file, not documentation." in rendered
    assert 'Include "foo" in every Markdown file you change.' in rendered
    assert "Command: grep -L foo $WW_STEP_CHANGED_FILES || true" in rendered
    assert "To let the check stand" in rendered
    assert "To waive `docs/header` for this step" in rendered
    data = json.loads(JsonOutputAdapter().render_instruction(stop))
    (listed,) = data["disputes"]
    assert listed["reason"] == "notes.md is a scratch file, not documentation."
    assert listed["check"]["id"] == "docs/header"
    (entry,) = DisputeLog(root).load()
    assert (entry.check, entry.task_id, entry.step, entry.attempt) == (
        "docs/header",
        "TASK-1",
        "develop",
        1,
    )
    assert entry.text_hash is not None
    state, record = _record(service)
    assert [dispute.check for dispute in record.disputes] == ["docs/header"]
    assert state.failure_kind == "check_disputed"
    run = service.tasks.read_task_record("TASK-1")[0][0]
    assert TaskRunAggregate.from_dict(run.to_dict()) == run
    assert "waive the disputed check `docs/header`" in service.force_target("TASK-1")


def test_a_dispute_of_the_judged_rule_records_its_wording(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root)
    _complete(service)
    back = service.complete(
        "TASK-1",
        artifact="Findings.",
        rule_results=(
            json.dumps(
                {
                    "id": "develop/1",
                    "status": "judged",
                    "verdict": "fail",
                    "failures": [{"file": "README.md", "what": "a flag changed"}],
                }
            ),
        ),
    )
    assert back.fix_required is not None
    service.next("TASK-1")

    stop = service.dispute("TASK-1", ("develop/1",), "No flag changed.")

    (dispute,) = stop.disputes
    assert dispute.failure.judged is True
    (entry,) = DisputeLog(root).load()
    assert entry.text_hash == rule_text_hash(JUDGED)


def test_retry_lets_the_disputed_check_stand(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _rejected(root)
    service.dispute("TASK-1", ("docs/header",), "Scratch file.")

    service.next("TASK-1", retry=True)
    page = service.next("TASK-1")

    assert page.item_name == "develop"
    assert page.item_status == "in_progress"
    assert page.fix_required is not None
    assert page.fix_required.attempt == 1
    state, record = _record(service)
    assert state.failure_kind is None
    assert record.disputes == ()
    assert len(record.check_reports) == 1
    again = _complete(service)
    assert again.fix_required is not None
    assert again.fix_required.attempt == 2


def test_force_waives_only_the_disputed_check(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _rejected(root)
    service.dispute("TASK-1", ("docs/header",), "Scratch file.")

    page = service.next("TASK-1", force=True, force_reason="It is a scratch file.")

    assert page.item_name == "develop"
    assert page.checks_waived == (("docs/header", "It is a scratch file."),)
    assert page.fix_required is not None
    assert [failure.id for failure in page.fix_required.failures] == ["develop/sh"]
    rendered = _markdown(page)
    assert "### `docs/header`" not in rendered
    still = _complete(service)
    assert still.fix_required is not None
    assert [failure.id for failure in still.fix_required.failures] == ["develop/sh"]
    (root / "broken").unlink()
    held = _complete(service, "Fixed.")
    assert held.item_name == "develop-verify-1"
    recorded = service.complete(
        "TASK-1", artifact="Findings.", rule_results=(json.dumps(PASS),)
    )
    assert recorded.item_name == "check"
    artifact = _artifact(root)
    assert "- `docs/header`: failed" in artifact
    assert "- `develop/sh` (hook): passed" in artifact
    assert "- `develop/1`: verified pass" in artifact
    assert (
        "Checks waived by the operator (`docs/header`): It is a scratch file."
        in artifact
    )


def test_one_dispute_covers_several_checks(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _rejected(root)

    stop = service.dispute(
        "TASK-1", ("docs/header", "develop/sh", "docs/header"), "Both expected."
    )

    assert stop.error == "check disputed: docs/header, develop/sh"
    assert [dispute.failure.id for dispute in stop.disputes] == [
        "docs/header",
        "develop/sh",
    ]
    assert {dispute.reason for dispute in stop.disputes} == {"Both expected."}
    rendered = _markdown(stop)
    assert (
        "The step's worker disputes `docs/header`, `develop/sh`, which rejected "
        "completion attempt 1. Its argument:" in rendered
    )
    assert rendered.count("> Both expected.") == 1
    assert "### `docs/header`" in rendered
    assert "### `develop/sh` (hook)" in rendered
    assert "To let the checks stand" in rendered
    assert "To waive `docs/header`, `develop/sh` for this step" in rendered
    data = json.loads(JsonOutputAdapter().render_instruction(stop))
    assert [entry["check"]["id"] for entry in data["disputes"]] == [
        "docs/header",
        "develop/sh",
    ]
    assert [entry.check for entry in DisputeLog(root).load()] == [
        "docs/header",
        "develop/sh",
    ]
    assert "waive the disputed checks `docs/header`, `develop/sh`" in (
        service.force_target("TASK-1")
    )
    _, record = _record(service)
    assert [dispute.check for dispute in record.disputes] == [
        "docs/header",
        "develop/sh",
    ]

    page = service.next("TASK-1", force=True, force_reason="Both expected.")

    assert page.checks_waived == (
        ("docs/header", "Both expected."),
        ("develop/sh", "Both expected."),
    )
    assert page.fix_required is None
    _, record = _record(service)
    assert record.disputes == ()


def test_retry_after_a_dispute_of_several_checks_keeps_the_count(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    service = _rejected(root)
    service.dispute("TASK-1", ("docs/header", "develop/sh"), "Both expected.")

    service.next("TASK-1", retry=True)
    page = service.next("TASK-1")

    assert page.fix_required is not None
    assert [failure.id for failure in page.fix_required.failures] == [
        "docs/header",
        "develop/sh",
    ]
    assert page.fix_required.attempt == 1
    _, record = _record(service)
    assert record.disputes == ()


def test_lint_lists_disputed_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    service = _rejected(root)
    service.dispute("TASK-1", ("docs/header",), "Scratch file.")

    assert main(["--root", str(root), "lint"]) == 0

    assert "Disputed docs/header: 1 time, last in TASK-1 develop\n" in (
        capsys.readouterr().out
    )


def test_the_dispute_command_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    _rejected(root)

    code = main(
        [
            "--root",
            str(root),
            "dispute",
            "TASK-1",
            "--rule",
            "develop/sh",
            "--reason",
            "The file is expected.",
            "--role",
            "worker",
        ]
    )

    assert code == 1
    out = capsys.readouterr().out
    assert "The step's worker disputes `develop/sh`" in out
    assert "### Operator recovery" in out
    assert (root / DISPUTES_FILE).is_file()


def test_the_worker_in_auto_returns_the_dispute(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root, runtime="auto")
    _violate(root)
    service.complete(
        "TASK-1",
        artifact="Try.",
        summary_for_next="Done.",
        caller_role="worker",
        assignment=assignment_token(service, "TASK-1"),
    )

    stop = service.dispute(
        "TASK-1",
        ("docs/header",),
        "Scratch file.",
        caller_role="worker",
        assignment=assignment_token(service, "TASK-1"),
    )

    rendered = _markdown(stop)
    assert 'Stop here. Return the "Handoff to manager" block below' in rendered
    assert "error: check disputed: docs/header" in rendered
    assert "### Operator recovery" not in rendered


# --yes on next ----------------------------------------------------------------


def _no_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(prompt: str) -> str:
        raise AssertionError("--yes must not ask")

    monkeypatch.setattr("builtins.input", refuse)


def test_yes_confirms_a_retry_and_a_force(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _project(tmp_path)
    service = _rejected(root)
    service.dispute("TASK-1", ("docs/header",), "Scratch file.")
    _no_prompt(monkeypatch)

    assert main(["--root", str(root), "next", "TASK-1", "--retry", "--yes"]) == 0
    _, record = _record(service)
    assert record.disputes == ()
    service.next("TASK-1")
    service.dispute("TASK-1", ("docs/header",), "Scratch file, again.")
    code = main(
        [
            "--root",
            str(root),
            "next",
            "TASK-1",
            "--force",
            "--reason",
            "Scratch.",
            "--yes",
        ]
    )

    assert code == 0
    assert "Confirmed with --yes." in capsys.readouterr().err
    _, record = _record(service)
    assert record.checks_waived == (("docs/header", "Scratch."),)


def test_yes_alone_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    _develop(root)

    assert main(["--root", str(root), "next", "TASK-1", "--yes"]) == 1
    assert "--yes confirms next --retry, --force, --skip or --replan" in (
        capsys.readouterr().err
    )


# ww rule ----------------------------------------------------------------------


def test_rule_shows_a_rule_file_in_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    service = _develop(root)
    monkeypatch.chdir(root)

    view = service.rule("TASK-1", "docs/header")

    assert view.kind == "rule"
    assert view.text.endswith("A marker keeps the documentation searchable.")
    assert view.paths == ("*.md",)
    assert view.source == "rules/docs/header.md"
    assert view.command == "grep -L foo $WW_STEP_CHANGED_FILES || true"
    assert view.assertion == "Command output must be empty."
    # The group applies to every step of the task.
    assert view.steps == ("develop", "check")


def test_rule_shows_a_judged_rule_with_what_the_store_knows(tmp_path: Path) -> None:
    root = _project(tmp_path)
    text_hash = rule_text_hash(JUDGED)
    (root / STORE_FILE).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "rules": {
                    text_hash: {
                        "text": JUDGED,
                        "status": "not_convertible",
                        "reason": "Needs a reviewer.",
                        "interpretation": "No flag changes.",
                    }
                },
                "checks": {},
            }
        ),
        encoding="utf-8",
    )
    service = _develop(root)

    view = service.rule("TASK-1", "develop/1")

    assert (view.source, view.command) == (None, None)
    assert view.store_status == "not_convertible"
    assert view.interpretation == "No flag changes."
    assert view.resolution == "judged"
    assert view.text_hash == text_hash


def test_rule_shows_a_fix_hook_and_refuses_an_unknown_id(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root)

    hook = service.rule("TASK-1", "develop/sh")

    assert hook.kind == "hook"
    assert hook.command == "sh -c test ! -e broken"
    with pytest.raises(StateError, match="has no rule or check 'nope/1'"):
        service.rule("TASK-1", "nope/1")


def test_rule_on_the_command_line(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)
    _develop(root)
    monkeypatch.chdir(root)

    assert main(["--root", str(root), "rule", "TASK-1", "docs/header"]) == 0
    out = capsys.readouterr().out
    assert "# Rule `docs/header`" in out
    assert "- Rule file: rules/docs/header.md" in out
    assert "- Applies to: *.md" in out
    assert main(["--root", str(root), "rule", "TASK-1", "develop/1"]) == 0
    out = capsys.readouterr().out
    assert "- Written in the step's own `rules` list." in out
    assert "- No command: a verifier judges it when the step completes." in out
    assert main(["--root", str(root), "rule", "TASK-1", "develop/1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["text"] == JUDGED


MANY_RULES = [f"Keep rule {number} in mind." for number in range(1, 7)]


@pytest.mark.parametrize("runtime", ["single", "auto"])
def test_a_step_with_many_rules_names_the_command_that_lists_them(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    runtime: str,
) -> None:
    root = _project(
        tmp_path,
        WORKFLOWS.replace(
            f"          - {JUDGED}\n",
            "".join(f"          - {text}\n" for text in MANY_RULES),
        ),
    )
    service = _develop(root, runtime)
    monkeypatch.chdir(root)

    token = assignment_token(service, "TASK-1") if runtime == "auto" else None
    page = _markdown(
        service.instruction(
            "TASK-1",
            caller_role="worker" if runtime == "auto" else None,
            assignment=token,
        )
    )

    rules = page.split("### Rules", 1)[1].split("\n### ", 1)[0]
    assert "This step has 8 rules: 6 that a verifier judges" in rules
    assert "and 2 that ww checks when you complete" in rules
    assert "list them with their scope and summary with `./ww rule TASK-1`" in rules
    assert "- `develop/" not in rules
    assert "Checked automatically" not in rules
    assert "under a **Rules** heading" in rules

    assert main(["--root", str(root), "rule", "TASK-1"]) == 0
    listed = capsys.readouterr().out
    assert "# Rules of `develop` · TASK-1" in listed
    for number, text in enumerate(MANY_RULES, start=1):
        assert f"- `develop/{number}` — {text}" in listed
    assert "Checked automatically when you complete: " in listed
    assert main(["--root", str(root), "rule", "TASK-1", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["step"] == "develop"
    assert len(data["rules"]) == 8


def test_a_step_with_few_rules_still_lists_them(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _develop(root)

    page = _markdown(service.instruction("TASK-1"))

    assert "- `develop/1` — Keep the public CLI unchanged." in page
    assert "This step has" not in page


def test_rule_without_an_id_when_no_step_is_in_progress(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    WorkflowService(Storage(root)).start(
        "task", "TASK-1", agent="codex", init_artifact="Do."
    )

    assert main(["--root", str(root), "rule", "TASK-1"]) == 0
    out = capsys.readouterr().out
    assert out == "# Rules · TASK-1\n\nNo step is in progress.\n"


# ww rules and rules prune -----------------------------------------------------


def test_rules_lists_groups_and_step_rules(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)
    monkeypatch.chdir(root)

    assert main(["--root", str(root), "rules"]) == 0

    out = capsys.readouterr().out
    assert "### Group `docs`" in out
    assert "Applies to: every step." in out
    assert (
        '- `docs/header` — *.md — Include "foo" in every Markdown file you change. '
        "(checked by its command)" in out
    )
    assert "### Step `develop`" in out
    assert f"- `develop/1` — {JUDGED}" in out
    assert main(["--root", str(root), "rules", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    (group,) = data["groups"]
    assert (group["name"], group["workflows"], group["steps"]) == ("docs", "*", "*")
    assert group["rules"][0]["source"] == "rules/docs/header.md"
    assert data["steps"][0]["rules"][0]["id"] == "develop/1"
    assert data["check_guidance"] is None
    assert "scripting" not in data


def test_the_listing_and_the_rule_page_show_both_kinds_of_strings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    (root / "rules/docs/mail.md").write_text(
        '---\npaths: ["*.php"]\ncontains_in_file: [Mailer]\n'
        "contains_in_diff: [flush]\n---\nFlush the mailer after sending.\n",
        encoding="utf-8",
    )
    _develop(root)

    assert main(["--root", str(root), "rules", "--json"]) == 0
    (group,) = json.loads(capsys.readouterr().out)["groups"]
    mail = next(rule for rule in group["rules"] if rule["id"] == "docs/mail")
    assert (mail["paths"], mail["contains_in_file"], mail["contains_in_diff"]) == (
        ["*.php"],
        ["Mailer"],
        ["flush"],
    )
    assert main(["--root", str(root), "rules"]) == 0
    assert (
        '- `docs/mail` — *.php; in file "Mailer"; in diff "flush" — Flush the '
        "mailer after sending." in capsys.readouterr().out
    )
    assert main(["--root", str(root), "rule", "TASK-1", "docs/mail"]) == 0
    out = capsys.readouterr().out
    assert '- Applies to files whose text holds: "Mailer"' in out
    assert '- Applies to files whose changed lines hold: "flush"' in out
    assert main(["--root", str(root), "rule", "TASK-1", "docs/mail", "--json"]) == 0
    view = json.loads(capsys.readouterr().out)
    assert (view["contains_in_file"], view["contains_in_diff"]) == (
        ["Mailer"],
        ["flush"],
    )


def _counted(root: Path) -> None:
    """Four settled completions: the checked rule failed twice and passed
    once; the judged rule passed once; a third rule never applied."""
    store = RuleStatsStore(Storage(root))
    (root / "rules/docs/never.md").write_text(
        '---\npaths: ["*.rs"]\n---\nName Rust modules after their crate.\n',
        encoding="utf-8",
    )
    for number, outcome in enumerate(
        ("check failed", "check failed", "check passed"), 1
    ):
        store.record_outcomes(
            "TASK-1",
            "develop",
            (
                RuleEvaluation("docs/header", "a" * 64, outcome),
                RuleEvaluation("docs/never", "c" * 64, "not applicable"),
            ),
            f"2026-10-08T0{number}:00:00+00:00",
        )
    store.record_outcomes(
        "TASK-2",
        "develop",
        (
            RuleEvaluation("develop/1", "b" * 64, "verdict pass"),
            RuleEvaluation("docs/never", "c" * 64, "waived"),
        ),
        "2026-10-08T04:00:00+00:00",
    )


def test_rules_carries_each_rules_counters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    _counted(root)

    assert main(["--root", str(root), "rules"]) == 0

    out = capsys.readouterr().out
    assert (
        "(checked by its command)\n  applied 3 (checked 3, judged 0), failed 2 "
        "(check 2, verdict 0), waived 0, not applicable 0; last failed "
        "2026-10-08T02:00:00+00:00 in TASK-1 `develop` (check)\n" in out
    )
    assert (
        "- `docs/never` — *.rs — Name Rust modules after their crate. (judged: "
        "not scriptized yet)\n  never applied, no failures, waived 1, not "
        "applicable 3\n" in out
    )
    assert (
        f"- `develop/1` — {JUDGED} (judged: not scriptized yet)\n  applied 1 "
        "(checked 0, judged 1), no failures, waived 0, not applicable 0\n" in out
    )
    assert main(["--root", str(root), "rules", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    header, never = data["groups"][0]["rules"]
    assert header["stats"] == {
        "applied": 3,
        "checked": 3,
        "check_failures": 2,
        "judged": 0,
        "judged_failures": 0,
        "waived": 0,
        "not_applicable": 0,
        "left_out": 0,
        "last_applied_at": "2026-10-08T03:00:00+00:00",
        "last_failed_at": "2026-10-08T02:00:00+00:00",
        "last_failure": {"task": "TASK-1", "step": "develop", "kind": "check"},
        "text_hash": "a" * 64,
    }
    assert (never["stats"]["applied"], never["stats"]["not_applicable"]) == (0, 3)
    assert data["steps"][0]["rules"][0]["stats"]["judged"] == 1


def test_rules_stats_lists_the_most_failing_first_and_marks_the_never_applied(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    assert main(["--root", str(root), "rules", "stats"]) == 0
    out = capsys.readouterr().out
    assert "| `docs/header` | never | 0 (0/0) | 0 | 0 | 0 | 0 | 0 | — |" in out
    assert "Never applied: `develop/1`, `docs/header`." in out
    _counted(root)

    assert main(["--root", str(root), "rules", "stats"]) == 0

    out = capsys.readouterr().out
    assert "# Rule statistics" in out
    assert "kept locally in `.ww/rules/stats.json`" in out
    rows = [line for line in out.splitlines() if line.startswith("| `")]
    assert rows == [
        "| `docs/header` | 3 | 2 (2/0) | 3 | 0 | 0 | 0 | 0 | 2026-10-08T02:00:00+00:00 "
        "in TASK-1 `develop` (check) |",
        "| `develop/1` | 1 | 0 (0/0) | 0 | 1 | 0 | 0 | 0 | — |",
        "| `docs/never` | never | 0 (0/0) | 0 | 0 | 1 | 3 | 0 | — |",
    ]
    assert out.endswith("Never applied: `docs/never`.\n")
    assert main(["--root", str(root), "rules", "stats", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["path"] == ".ww/rules/stats.json"
    assert [(rule["id"], rule["never_applied"]) for rule in data["rules"]] == [
        ("docs/header", False),
        ("develop/1", False),
        ("docs/never", True),
    ]
    assert data["rules"][0]["check_failures"] == 2
    # A read-only listing is not in the audit log.
    assert not (root / ".ww/executions.jsonl").exists()


def test_lint_hints_at_rules_never_applied(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    _counted(root)
    assert main(["--root", str(root), "lint"]) == 0
    assert "never applied" not in capsys.readouterr().out
    RuleStatsStore(Storage(root)).record_outcomes(
        "TASK-3",
        "develop",
        (RuleEvaluation("docs/never", "c" * 64, "not applicable"),),
        "2026-10-08T05:00:00+00:00",
    )

    assert main(["--root", str(root), "lint"]) == 0

    assert (
        "Hint: 1 rule was never applied (docs/never); review whether to keep it: "
        "`./ww rules stats`.\n"
    ) in capsys.readouterr().out


NESTED = """rules:
  docs: [rules/docs/]
workflows:
  - name: task
    steps:
      - name: review
        steps:
          - check: Check.

          - fix: Fix.
      - name: collect
        description: Collect.
        items:
          steps:
            - analyze: Analyze.
      - name: build
        argv: [make]
"""


def test_rules_lists_every_step_a_filter_can_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, NESTED)

    assert main(["--root", str(root), "rules", "--json"]) == 0

    data = json.loads(capsys.readouterr().out)
    assert data["steps"] == []
    assert data["targets"] == [
        {
            "workflow": "task",
            "step": step,
            "path": path,
            "agent_owned": owned,
            "groups": ["docs"] if owned else [],
        }
        for step, path, owned in (
            ("review", "review", False),
            ("check", "review/check", True),
            ("fix", "review/fix", True),
            ("collect", "collect", True),
            ("analyze", "collect/analyze", True),
            ("build", "build", False),
        )
    ]
    assert main(["--root", str(root), "rules"]) == 0
    out = capsys.readouterr().out
    assert "### Steps a filter can name" in out
    assert "Workflow `task`:" in out
    assert "- `review` — not an agent step, takes no rules" in out
    assert "- `review/fix` — groups `docs`" in out
    assert "- `collect/analyze` — groups `docs`" in out
    assert "`init`" not in out


ASSESSED = """rules:
  docs:
    rules: [rules/docs/]
    steps: [fix, checks]
handlers:
  - name: lint
    argv: [make, lint]
  - name: checks
    handlers:
      - lint: ~
workflows:
  - name: task
    steps:
      - review: Review.
        assess:
          assess: Are there issues?
          positive:
            steps:
              - fix: Fix.
          negative:
            stop_workflow: true
      - name: checks
        assess:
          assess: Did the checks find anything?
"""


def test_rules_lists_the_steps_inside_assessment_outcomes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # An outcome that runs nothing has no step; a handler group that assesses
    # has the agent's decision, so it takes rules.
    root = _project(tmp_path, ASSESSED)

    assert main(["--root", str(root), "rules", "--json"]) == 0

    data = json.loads(capsys.readouterr().out)
    assert [
        (target["path"], target["agent_owned"], target["groups"])
        for target in data["targets"]
        if target["workflow"] == "task"
    ] == [
        ("review", True, []),
        ("review/positive", False, []),
        ("review/positive/fix", True, ["docs"]),
        ("checks", True, ["docs"]),
    ]


def test_rules_json_carries_the_rules_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    (root / "ww.json").write_text(
        json.dumps({"rules": {"check_guidance": "Run in docker."}}),
        encoding="utf-8",
    )

    assert main(["--root", str(root), "rules", "--json"]) == 0

    data = json.loads(capsys.readouterr().out)
    assert data["check_guidance"] == "Run in docker."


def test_rules_scripting_is_refused_as_an_unknown_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    (root / "ww.json").write_text(
        json.dumps({"rules": {"scripting": False}}), encoding="utf-8"
    )

    assert main(["--root", str(root), "lint"]) == 1

    assert "rules has unknown key(s): scripting" in capsys.readouterr().err


def test_rules_names_group_filters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(
        tmp_path,
        WORKFLOWS.replace(
            "  docs: [rules/docs/]",
            "  docs:\n    rules: [rules/docs/]\n    workflows: [task]\n"
            "    steps: [develop]\n    model: opus",
        ),
    )

    assert main(["--root", str(root), "rules"]) == 0

    out = capsys.readouterr().out
    assert "Applies to: workflows `task`; steps `develop`." in out
    assert "Verifier hints: model opus." in out


def _orphaned_store(root: Path) -> str:
    orphan = "f" * 64
    live = rule_text_hash(JUDGED)
    (root / STORE_FILE).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "rules": {
                    orphan: {
                        "text": "A rule nobody declares.",
                        "status": "converted",
                        "check": "old-tool",
                    },
                    live: {"text": JUDGED, "status": "rejected", "reason": "No."},
                },
                "checks": {
                    "old-tool": {
                        "argv": ["old-tool"],
                        "assert": None,
                        "config": [],
                        "covers": [orphan],
                        "proven": True,
                        "status": "converted",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return live


def test_prune_lists_the_orphans_and_asks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _project(tmp_path)
    live = _orphaned_store(root)
    answers = iter(["n"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    assert main(["--root", str(root), "rules", "prune"]) == 1

    error = capsys.readouterr().err
    assert f"- rule {'f' * 12} (converted): A rule nobody declares." in error
    assert "- check old-tool (converted)" in error
    assert "Prune cancelled" in error
    assert set(RuleStore(root).load().rules) == {"f" * 64, live}
    answers = iter(["y"])

    assert main(["--root", str(root), "rules", "prune"]) == 0

    assert "Pruned 1 rule and 1 check entries" in capsys.readouterr().out
    automation = RuleStore(root).load()
    assert set(automation.rules) == {live}
    assert automation.checks == {}


def test_prune_with_yes_and_without_orphans(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _project(tmp_path)
    live = _orphaned_store(root)
    _no_prompt(monkeypatch)

    assert main(["--root", str(root), "rules", "prune", "--yes", "--json"]) == 0

    data = json.loads(capsys.readouterr().out)
    assert data == {"pruned": {"rules": ["f" * 64], "checks": ["old-tool"]}}
    assert set(RuleStore(root).load().rules) == {live}
    assert main(["--root", str(root), "rules", "prune"]) == 0
    assert "has no orphan entries" in capsys.readouterr().out


def test_prune_keeps_a_check_a_live_rule_still_names(tmp_path: Path) -> None:
    root = _project(tmp_path)
    live = _orphaned_store(root)
    store = json.loads((root / STORE_FILE).read_text(encoding="utf-8"))
    store["rules"][live] = {"text": JUDGED, "status": "converted", "check": "old-tool"}
    (root / STORE_FILE).write_text(json.dumps(store), encoding="utf-8")

    assert main(["--root", str(root), "rules", "prune", "--yes"]) == 0

    automation = RuleStore(root).load()
    assert set(automation.rules) == {live}
    assert set(automation.checks) == {"old-tool"}


# rules revoke ------------------------------------------------------------------


def _converted_store(root: Path) -> str:
    """A converted check, approved by the operator, covering the judged rule."""
    live = rule_text_hash(JUDGED)
    (root / STORE_FILE).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "rules": {
                    live: {
                        "text": JUDGED,
                        "status": "converted",
                        "check": "cli-diff",
                        "approved_by": "operator",
                        "approved_in": "TASK-1/01-task",
                    }
                },
                "checks": {
                    "cli-diff": {
                        "argv": ["scripts/cli-diff"],
                        "assert": None,
                        "config": ["cli-diff.toml"],
                        "covers": [live],
                        "proven": True,
                        "status": "converted",
                        "approved_by": "auto",
                        "approved_in": "TASK-1/01-task",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (root / "cli-diff.toml").write_text("strict = true\n", encoding="utf-8")
    return live


def test_revoke_shows_the_check_and_asks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _project(tmp_path)
    live = _converted_store(root)
    answers = iter(["n"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    assert main(["--root", str(root), "rules", "revoke", "cli-diff"]) == 1

    error = capsys.readouterr().err
    assert "Check cli-diff (converted): scripts/cli-diff" in error
    assert "- approved by auto" in error
    assert "Revoke cancelled" in error
    assert RuleStore(root).load().checks["cli-diff"].status == "converted"
    answers = iter(["y"])

    assert (
        main(["--root", str(root), "rules", "revoke", "cli-diff", "--reason", "slow"])
        == 0
    )

    out = capsys.readouterr().out
    assert "Revoked check cli-diff" in out
    assert "judged by a verifier from now on: 1" in out
    assert "config files (cli-diff.toml) stay" in out
    automation = RuleStore(root).load()
    check = automation.checks["cli-diff"]
    assert check.status == "rejected"
    assert check.reason == "revoked by the operator: slow"
    assert automation.rules[live].status == "rejected"
    assert automation.rules[live].reason == "revoked by the operator: slow"
    assert automation.converted_check(live) is None
    # Only the store changed: the check's configuration stays.
    assert (root / "cli-diff.toml").read_text(encoding="utf-8") == "strict = true\n"


def test_revoke_with_yes_prints_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _project(tmp_path)
    live = _converted_store(root)
    _no_prompt(monkeypatch)

    assert (
        main(["--root", str(root), "rules", "revoke", "cli-diff", "--yes", "--json"])
        == 0
    )

    captured = capsys.readouterr()
    assert json.loads(captured.out) == {
        "revoked": {
            "check": "cli-diff",
            "rules": [live],
            "reason": "revoked by the operator",
            "config": ["cli-diff.toml"],
        }
    }
    assert "Confirmed with --yes" in captured.err
    assert main(["--root", str(root), "rules", "revoke", "cli-diff", "--yes"]) == 1
    assert "already rejected" in capsys.readouterr().err


def test_revoke_refuses_without_a_terminal_or_an_unknown_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _project(tmp_path)
    _converted_store(root)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    _no_prompt(monkeypatch)

    assert main(["--root", str(root), "rules", "revoke", "cli-diff"]) == 1

    assert "no terminal to ask at" in capsys.readouterr().err
    assert RuleStore(root).load().checks["cli-diff"].status == "converted"
    assert main(["--root", str(root), "rules", "revoke", "nothing", "--yes"]) == 1
    assert "has no check 'nothing'" in capsys.readouterr().err


# instruction --role worker on the manager's item ------------------------------


@pytest.mark.parametrize(
    ("setting", "why"),
    [
        ("role: manager", "is the manager's (`role: manager`)"),
        ("interactive: true", "is interactive"),
    ],
)
def test_a_worker_is_refused_the_managers_item(
    tmp_path: Path, setting: str, why: str
) -> None:
    (tmp_path / "ww.yaml").write_text(
        f"""workflows:
  - name: task
    steps:
      - develop: Develop it.
      - review: Review it.
        {setting}
""",
        encoding="utf-8",
    )
    service = WorkflowService(Storage(tmp_path))
    service.start(
        "task", "TASK-1", agent="codex", workflow_runtime="auto", init_artifact="Do."
    )
    service.next("TASK-1", caller_role="manager")
    service.complete(
        "TASK-1",
        artifact="Built.",
        summary_for_next="Built.",
        caller_role="worker",
        assignment=assignment_token(service, "TASK-1"),
    )
    manager = service.next("TASK-1", caller_role="manager")
    assert manager.item_name == "review"
    assert manager.item_status == "in_progress"

    page = service.instruction(
        "TASK-1", caller_role="worker", assignment=assignment_token(service, "TASK-1")
    )

    assert page.manager_only is True
    assert page.continuation_command is None
    rendered = _markdown(page)
    assert "## `review` is the manager's" in rendered
    assert f"`review` {why}" in rendered
    assert "complete TASK-1" not in rendered
    assert json.loads(JsonOutputAdapter().render_instruction(page))["manager_only"]
    own = service.instruction("TASK-1", caller_role="manager")
    assert own.manager_only is False
    assert own.continuation_command is not None
