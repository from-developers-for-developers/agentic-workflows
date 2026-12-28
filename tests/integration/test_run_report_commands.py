# SPDX-License-Identifier: GPL-3.0-or-later
"""Debug reports and workflow feedback on a run, and their commands."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.workflow_helpers import configured_service
from ww.cli import main
from ww.debug_reports import CHECK_WORKFLOW, report_id
from ww.errors import StateError
from ww.output_adapters.markdown import MarkdownOutputAdapter
from ww.run_reports import record_id
from ww.service import WorkflowService

WORKFLOW = """workflows:
  - name: billing
    description: Implement a change.
    steps:
      - develop: Do the work on the invoices.
"""
REPORT = json.dumps(
    {
        "title": "next showed a stale page after complete in develop",
        "errors": ["ww error: active plan item does not match the execution cursor"],
        "commands": [
            "./ww next TASK-1",
            "./ww complete TASK-1 --artifact docs/billing/plan.md",
            "./ww next TASK-1",
        ],
        "actual": "The billing page for develop was shown again.",
        "expected": "The workflow summary page.",
        "details": "Mail me@acme.example about PROJ-77.",
    }
)
RECORD_1 = report_id("TASK-1", "01-billing")
FEEDBACK_1 = record_id("TASK-1", "01-billing")
md = MarkdownOutputAdapter()


def _project(root: Path, settings: dict[str, object]) -> WorkflowService:
    (root / "ww.json").write_text(json.dumps(settings), encoding="utf-8")
    return configured_service(root, WORKFLOW)


def _reach_question(service: WorkflowService, task_id: str = "TASK-1"):
    service.start("billing", task_id, agent="codex", init_artifact="Do it.")
    service.next(task_id)
    asked = service.complete(task_id, artifact="Worked.", summary_for_next="Done.")
    assert asked.item_name == "assess-ww"
    return asked


def _finish(service: WorkflowService, task_id: str = "TASK-1", report: str = REPORT):
    _reach_question(service, task_id)
    summary = service.complete(task_id, variables=(("debug_report", report),))
    assert summary.item_name == "update-workflow-summary"
    return service.complete(task_id, variables=(("summary", "Done."),))


def _run(
    root: Path, capsys: pytest.CaptureFixture[str], *argv: str
) -> tuple[int, str, str]:
    code = main(["--root", str(root), *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_the_operator_is_asked_and_a_no_writes_nothing(tmp_path: Path) -> None:
    service = _project(
        tmp_path, {"debug": {"collect": True}, "feedback": {"collect": True}}
    )
    started = service.start("billing", "TASK-1", agent="codex", init_artifact="Do it.")
    page = md.render_instruction(started)
    assert "> Tell the operator once, now, that at the end of this run" in page
    assert "`.ww/debug/`" in page and "`.ww/feedback/`" in page

    work = service.next("TASK-1")
    assert "debug report" not in md.render_instruction(work)
    asked = service.complete("TASK-1", artifact="Worked.", summary_for_next="Done.")
    assert asked.item_name == "assess-ww"
    page = md.render_instruction(asked)
    assert "## Manager and worker: perform `assess-ww`" in page
    assert "ask the operator whether to write a debug report" in page
    assert "**Never reveal the project.**" in page
    assert "- `debug_report` — `none` when nothing is worth reporting" in page
    # The page is local: it names each project name beside its placeholder.
    assert "> Placeholders for this run's names: `billing` → `workflow-a`;" in page
    assert "`develop` → `step-1`" in page
    assert "ww observed no events of its own during this run." in page
    assert "feedback_problems" not in page and "summary=" not in page

    with pytest.raises(StateError, match="missing required variable"):
        service.complete("TASK-1", variables=())
    with pytest.raises(StateError, match="must be `none` or a JSON object"):
        service.complete("TASK-1", variables=(("debug_report", "yes please"),))
    with pytest.raises(StateError, match=r"debug_report\.expected must be"):
        service.complete(
            "TASK-1",
            variables=(("debug_report", '{"title": "t", "actual": "a"}'),),
        )

    summary = service.complete("TASK-1", variables=(("debug_report", "none"),))
    assert summary.item_name == "update-workflow-summary"
    assert "debug_report" not in md.render_instruction(summary)
    done = service.complete(
        "TASK-1",
        variables=(
            ("summary", "Done."),
            ("feedback_problems", "[]"),
            ("feedback_improvements", '["Add a test step"]'),
        ),
    )

    assert done.status == "completed" and done.debug_report_check is None
    assert not any((tmp_path / ".ww" / "debug").glob("*.md"))
    feedback = json.loads(
        (tmp_path / ".ww" / "feedback" / f"{FEEDBACK_1}.json").read_text("utf-8")
    )
    assert feedback["improvements"] == [{"summary": "Add a test step"}]


def test_a_yes_writes_one_local_report_in_placeholders(tmp_path: Path) -> None:
    service = _project(tmp_path, {"debug": {"collect": True}})

    done = _finish(service)

    assert done.status == "completed"
    # The single runtime has no sensitivity check.
    assert done.debug_report_check is None
    assert "ww-check-debug-report" not in md.render_instruction(done)
    report = service.debug_reports.get(RECORD_1)
    assert report.check == "not-run" and report.warning is None
    assert report.title == "next showed a stale page after complete in step-1"
    assert RECORD_1 == "05d1ca4b1083--01"
    assert report.path == tmp_path / ".ww" / "debug" / f"{RECORD_1}.md"
    text = report.path.read_text(encoding="utf-8")
    for private in (
        "billing",
        "develop",
        "TASK-1",
        "invoices",
        "Do the work",
        "docs/",
        "me@acme.example",
        "PROJ-77",
    ):
        assert private not in text, private
    body = report.markdown()
    assert body.startswith(f"# {report.title}\n")
    assert "| Runtime | single |" in body and "| Run outcome | completed |" in body
    assert "| Agent | codex |" in body and "| ww version |" in body
    assert (
        "## Errors seen\n\n```text\nww error: active plan item does not match the "
        "execution cursor\n```"
    ) in body
    assert (
        "1. ./ww next <task>\n2. ./ww complete <task> --artifact <path>\n"
        "3. ./ww next <task>"
    ) in body
    assert "## Actual result\n\nThe workflow-a page for step-1 was shown again." in (
        body
    )
    assert "## Expected result\n\nThe workflow summary page." in body
    assert "Workflow `workflow-a`: 4 items, 2 steps, 2 hooks." in body
    assert "2. `step-1` — step, prompt, agent, worker" in body
    assert "3. `assess-ww` — in `step-1`, before_complete_workflow" in body
    assert "## Other details\n\nMail <email> about <ticket>." in body


@pytest.mark.usefixtures("shipped_builtins")
def test_under_auto_the_manager_asks_and_a_cheap_worker_checks_the_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The readonly check workflow needs git to show it changed nothing.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    service = _project(tmp_path, {"debug": {"collect": True}})
    service.start(
        "billing",
        "TASK-1",
        agent="claudecode",
        init_artifact="Do it.",
        workflow_runtime="auto",
        caller_role="manager",
    )
    _, snapshot = service.load("TASK-1")
    (question,) = [item for item in snapshot.plan.items if item.name == "assess-ww"]
    assert question.role == "manager" and question.owner == "agent"
    dispatch = service.next("TASK-1", caller_role="manager")
    service.fail(
        "TASK-1",
        "The build exploded in src/billing/app.py.",
        caller_role="worker",
        assignment=dispatch.assignment_token,
    )
    service.next("TASK-1", caller_role="manager", retry=True)
    service.complete(
        "TASK-1",
        artifact="Done.",
        summary_for_next="Done.",
        caller_role="worker",
        assignment=dispatch.assignment_token,
    )
    page = service.next("TASK-1", caller_role="manager")
    assert page.item_name == "assess-ww" and page.role == "manager"
    text = md.render_instruction(page)
    assert "## Manager: perform the `assess-ww` assignment" in text
    assert "ww observed these events during this run; a report includes them" in (text)
    assert "(ww) Worker reported `develop` failed: The build exploded in" in text
    assert "./ww complete TASK-1 --role manager --variable debug_report=" in text

    service.complete(
        "TASK-1", variables=(("debug_report", REPORT),), caller_role="manager"
    )
    done = service.complete(
        "TASK-1", variables=(("summary", "Done."),), caller_role="manager"
    )

    assert done.status == "completed"
    report = service.debug_reports.get(RECORD_1)
    assert report.check == "pending"
    assert "| Runtime | auto |" in report.body
    # ww's own events are in the report, in placeholders and redacted.
    assert "(ww) Worker reported `step-1` failed: The build exploded in <path>" in (
        report.body
    )
    assert "src/billing" not in report.body
    assert done.debug_report_check is not None
    identifier, command = done.debug_report_check
    assert identifier == RECORD_1
    assert command.startswith(
        f"./ww start --workflow {CHECK_WORKFLOW} --agent claudecode --runtime auto"
    )
    page = md.render_instruction(done)
    assert f"This run wrote the debug report `{RECORD_1}`" in page
    assert "separate worker on the cheapest model with low reasoning" in page
    assert command in page
    assert done.to_dict()["debug_report_check"] == {
        "report": RECORD_1,
        "command": command,
    }

    # The check: a manual, readonly built-in whose one step asks for a cheap
    # worker, and that asks for no debug report itself.
    service.start(
        CHECK_WORKFLOW,
        "CHECK-1",
        agent="claudecode",
        init_artifact=f"Check the debug report {RECORD_1}.",
        workflow_runtime="auto",
        caller_role="manager",
    )
    _, snapshot = service.load("CHECK-1")
    assert snapshot.plan.readonly
    assert [item.name for item in snapshot.plan.items] == [
        "init",
        "review",
        "update-workflow-summary",
    ]
    review = snapshot.plan.items[1]
    assert (review.requested_model, review.requested_reasoning) == ("cheapest", "low")
    assert "debug flag <id> --warning" in review.description
    assert "debug flag <id> --clean" in review.description
    code, out, _ = _run(tmp_path, capsys, "discover")
    assert code == 0 and CHECK_WORKFLOW not in out

    code, out, _ = _run(
        tmp_path,
        capsys,
        "debug",
        "flag",
        RECORD_1,
        "--warning",
        "The details section names a person's email domain.",
    )
    assert code == 0 and f"Flagged debug report `{RECORD_1}`" in out
    code, out, _ = _run(tmp_path, capsys, "debug", "list")
    assert code == 0
    assert (
        f"- `{RECORD_1}` — {report.recorded_at[:10]} — {report.title} (WARNING: "
        "The details section names a person's email domain.)"
    ) in out
    code, out, _ = _run(tmp_path, capsys, "debug", "show", RECORD_1)
    assert code == 0 and out.startswith(
        "> **Warning: this report may not be safe to share.** The details section"
    )
    code, out, _ = _run(tmp_path, capsys, "debug", "flag", RECORD_1, "--clean")
    assert code == 0 and "passed its sensitivity check" in out
    code, out, _ = _run(tmp_path, capsys, "debug", "list")
    assert "(sensitivity check passed)" in out
    # A checked report no longer asks for its check.
    assert service.debug_report_check(service.load("TASK-1")[0]) is None


def test_the_commands_list_show_note_and_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = _project(tmp_path, {"debug": {"collect": True}})
    code, out, _ = _run(tmp_path, capsys, "debug")
    assert code == 0 and "No reports under `.ww/debug/`." in out
    _finish(service)

    code, out, _ = _run(tmp_path, capsys, "debug", "list", "--json")
    assert code == 0
    listing = json.loads(out)
    assert listing["total"] == 1 and listing["path"] == ".ww/debug/"
    (entry,) = listing["reports"]
    assert entry["id"] == RECORD_1 and entry["check"] == "not-run"
    assert "markdown" not in entry
    code, out, _ = _run(tmp_path, capsys, "debug", "list")
    assert code == 0 and "(no sensitivity check)" in out and "TASK-1" not in out
    code, out, _ = _run(tmp_path, capsys, "debug", "show", RECORD_1)
    assert code == 0 and out.startswith("# next showed a stale page")
    assert "<!--" not in out
    code, out, _ = _run(tmp_path, capsys, "debug", "show", RECORD_1, "--path")
    assert code == 0 and out == f"{tmp_path / '.ww' / 'debug' / RECORD_1}.md\n"
    code, out, _ = _run(tmp_path, capsys, "debug", "show", RECORD_1, "--json")
    assert code == 0 and json.loads(out)["markdown"].startswith("# next showed")

    code, out, _ = _run(
        tmp_path, capsys, "debug", "note", "TASK-1", "--summary", "Again on TASK-1"
    )
    assert code == 0 and f"Note added to debug report `{RECORD_1}`." in out
    assert "(operator) Again on <task>" in service.debug_reports.get(RECORD_1).body

    for argv, message in (
        (("debug", "show"), "debug show needs a report ID"),
        (("debug", "show", "nope"), "unknown debug report 'nope'"),
        (("debug", "flag", RECORD_1), "needs either --warning"),
        (("debug", "note", RECORD_1), "debug note needs --summary"),
    ):
        code, _, err = _run(tmp_path, capsys, *argv)
        assert code == 1 and message in err, argv
    # ww sends nothing: there is no report command.
    with pytest.raises(SystemExit):
        main(["--root", str(tmp_path), "debug", "report"])
    assert "invalid choice: 'report'" in capsys.readouterr().err


def test_discover_never_mentions_debug_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = _project(tmp_path, {"debug": {"collect": True}})
    _finish(service)

    code, out, _ = _run(tmp_path, capsys, "discover")
    assert code == 0
    assert "debug" not in out.lower()


def test_an_abandoned_run_asks_before_it_closes(tmp_path: Path) -> None:
    service = _project(
        tmp_path, {"debug": {"collect": True}, "feedback": {"collect": True}}
    )
    service.start("billing", "TASK-1", agent="codex", init_artifact="Do it.")
    service.next("TASK-1")

    asked = service.start(
        "billing",
        "TASK-1",
        agent="codex",
        init_artifact="Again.",
        abandon_open_run=True,
    )
    assert (asked.run_id, asked.item_name) == ("01-billing", "assess-ww")
    page = md.render_instruction(asked)
    assert "Run `01-billing` of `billing` on TASK-1 is being abandoned" in page
    assert "ask the operator whether to write a debug report" in page

    feedback = service.complete("TASK-1", variables=(("debug_report", REPORT),))
    assert feedback.item_name == "assess-abandoned-workflow"
    done = service.complete(
        "TASK-1",
        variables=(
            ("feedback_problems", "[]"),
            ("feedback_improvements", '["Split the work step"]'),
        ),
    )
    assert done.status == "abandoned"
    report = service.debug_reports.get(RECORD_1)
    assert "| Run outcome | abandoned |" in report.body
    assert (tmp_path / ".ww" / "feedback" / f"{FEEDBACK_1}.json").is_file()

    second = service.start(
        "billing",
        "TASK-1",
        agent="codex",
        init_artifact="Again.",
        abandon_open_run=True,
    )
    assert second.run_id == "02-billing"


def test_nothing_is_asked_or_written_by_default(tmp_path: Path) -> None:
    service = _project(tmp_path, {})
    started = service.start("billing", "TASK-1", agent="codex", init_artifact="Do it.")
    assert "Tell the operator once" not in md.render_instruction(started)
    _, snapshot = service.load("TASK-1")
    assert [item.name for item in snapshot.plan.items] == [
        "init",
        "develop",
        "update-workflow-summary",
    ]
    service.next("TASK-1")
    service.complete("TASK-1", artifact="Worked.", summary_for_next="Done.")
    done = service.complete("TASK-1", variables=(("summary", "Done."),))

    assert done.status == "completed"
    assert not (tmp_path / ".ww" / "debug").exists()
    assert not (tmp_path / ".ww" / "feedback").exists()
