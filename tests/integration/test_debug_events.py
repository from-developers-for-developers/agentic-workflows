# SPDX-License-Identifier: GPL-3.0-or-later
"""The events ww observed and the operator's notes reach a debug report."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.workflow_helpers import configured_service
from ww.cli import main
from ww.debug_reports import report_id
from ww.service import WorkflowService

WORKFLOW = """workflows:
  - name: task
    description: Implement a change.
    steps:
      - work: Do the work.
  - name: jira-task
    steps:
      - name: create-jira
        mcp: jira
        description: Create the Jira issue.
        variables:
          - name: task_id
      - name: develop
        description: Implement work for {{task_id}}.
"""
REPORT = json.dumps(
    {
        "title": "The fail page sent the run back to the operator",
        "actual": "The run stopped.",
        "expected": "A retry was offered.",
    }
)
SUMMARY = (("summary", "Done."),)
REPORT_1 = report_id("TASK-1", "01-task")


def _project(root: Path, settings: dict[str, object] | None = None) -> WorkflowService:
    (root / "ww.json").write_text(
        json.dumps({"debug": {"collect": True}} if settings is None else settings),
        encoding="utf-8",
    )
    return configured_service(root, WORKFLOW)


def _pending(root: Path, owner: str) -> list[dict]:
    path = root / ".ww" / "debug" / "pending" / f"{owner}.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def _failed_work(service: WorkflowService, task_id: str = "TASK-1") -> None:
    service.start("task", task_id, agent="codex", init_artifact="Do it.")
    service.next(task_id)
    service.fail(task_id, "The build exploded.")


def _finish(service: WorkflowService, task_id: str = "TASK-1", report: str = REPORT):
    service.complete(task_id, artifact="Worked.", summary_for_next="Done.")
    service.complete(task_id, variables=(("debug_report", report),))
    return service.complete(task_id, variables=SUMMARY)


def _run(
    root: Path, capsys: pytest.CaptureFixture[str], *argv: str
) -> tuple[int, str, str]:
    code = main(["--root", str(root), *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_fail_on_a_task_is_kept_and_reaches_the_report(tmp_path: Path) -> None:
    service = _project(tmp_path)
    _failed_work(service)

    events = _pending(tmp_path, "TASK-1")
    assert [event["source"] for event in events] == ["ww", "ww"]
    assert events[0]["summary"] == "Stopped for the operator (work_failed) at `work`"
    assert events[0]["detail"] == "agent item 'work' failed: The build exploded."
    assert events[1]["summary"] == "Worker reported `work` failed"

    service.next("TASK-1")
    done = _finish(service)

    assert done.status == "completed"
    body = service.debug_reports.get(REPORT_1).body
    # The report keeps the events with the step as its placeholder.
    assert "(ww) Stopped for the operator (work_failed) at `step-1`" in body
    assert "(ww) Worker reported `step-1` failed: The build exploded." in body
    assert "agent item 'step-1' failed: The build exploded." in body
    assert "TASK-1" not in body and "`work`" not in body
    assert not (tmp_path / ".ww" / "debug" / "pending" / "TASK-1.jsonl").exists()


def test_a_no_drops_the_events_and_writes_nothing(tmp_path: Path) -> None:
    service = _project(tmp_path)
    _failed_work(service)
    service.next("TASK-1")

    done = _finish(service, report="none")

    assert done.status == "completed"
    assert not list((tmp_path / ".ww" / "debug").glob("*.md"))
    assert not _pending(tmp_path, "TASK-1")


def test_nothing_is_observed_unless_debug_is_collected(tmp_path: Path) -> None:
    service = _project(tmp_path, {})
    _failed_work(service)

    assert not (tmp_path / ".ww" / "debug").exists()


def test_a_stop_is_recorded_once_however_often_the_run_is_committed(
    tmp_path: Path,
) -> None:
    service = _project(tmp_path)
    _failed_work(service)
    service.instruction("TASK-1")
    service.instruction("TASK-1")
    state, snapshot = service.load("TASK-1")
    service.commit(state, snapshot)

    stops = [
        event
        for event in _pending(tmp_path, "TASK-1")
        if event["summary"].startswith("Stopped for the operator")
    ]
    assert len(stops) == 1


def test_next_force_records_what_the_operator_forced(tmp_path: Path) -> None:
    service = _project(tmp_path)
    _failed_work(service)

    service.next("TASK-1", force=True, force_reason="Operator resolved it by hand")

    (forced,) = [
        event
        for event in _pending(tmp_path, "TASK-1")
        if event["summary"].startswith("Operator forced next")
    ]
    assert forced == {
        "at": forced["at"],
        "source": "ww",
        "summary": (
            "Operator forced next: skip the failed item `work` without running it"
        ),
        "detail": "Operator resolved it by hand",
    }


def test_fail_on_a_request_reaches_the_report_of_the_task_it_binds(
    tmp_path: Path,
) -> None:
    service = _project(tmp_path)
    pending = service.start("jira-task", None, agent="codex")
    request_id = pending.task_id
    service.next(request_id)

    stop = service.fail(request_id, "Jira refused the issue.")

    assert stop.control == "awaiting_operator"
    (event,) = _pending(tmp_path, request_id)
    assert event["summary"] == "Worker reported the bootstrap step failed"

    service.next(request_id, retry=True)
    bound = service.complete(
        request_id, (("task_id", "PROJ-123"),), "Created.", summary_for_next="Done."
    )
    assert bound.task_id == "PROJ-123"
    service.next("PROJ-123")
    done = _finish(service, "PROJ-123")

    assert done.status == "completed"
    body = service.debug_reports.get(report_id("PROJ-123", "01-jira-task")).body
    assert "(ww) Worker reported the bootstrap step failed" in body
    assert "PROJ-123" not in body and "jira-task" not in body
    assert not (tmp_path / ".ww" / "debug" / "pending" / f"{request_id}.jsonl").exists()


def test_the_operator_notes_a_task_before_and_after_its_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = _project(tmp_path)
    service.start("task", "TASK-1", agent="codex", init_artifact="Do it.")

    code, out, _ = _run(
        tmp_path,
        capsys,
        "debug",
        "note",
        "TASK-1",
        "--summary",
        "The start page repeated itself",
        "--detail",
        "Twice.",
    )

    assert code == 0
    assert "Note kept with the pending events of `TASK-1`" in out
    (event,) = _pending(tmp_path, "TASK-1")
    assert event["source"] == "operator"
    assert event["summary"] == "The start page repeated itself"
    # No report is written for a note on its own.
    assert not list((tmp_path / ".ww" / "debug").glob("*.md"))

    service.next("TASK-1")
    asked = service.complete("TASK-1", artifact="Worked.", summary_for_next="Done.")
    assert asked.item_name == "assess-ww"
    assert any(
        "(operator) The start page repeated itself: Twice." in notice
        for notice in asked.notices
    )
    service.complete("TASK-1", variables=(("debug_report", REPORT),))
    service.complete("TASK-1", variables=SUMMARY)
    body = service.debug_reports.get(REPORT_1).body
    assert "(operator) The start page repeated itself: Twice." in body

    code, out, _ = _run(
        tmp_path, capsys, "debug", "note", "TASK-1", "--summary", "Afterwards", "--json"
    )
    assert code == 0
    assert json.loads(out) == {"target": "TASK-1", "report": REPORT_1, "pending": False}
    assert "## Operator notes" in service.debug_reports.get(REPORT_1).body
    assert not _pending(tmp_path, "TASK-1")


def test_the_operator_notes_a_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = _project(tmp_path)
    request_id = service.start("jira-task", None, agent="codex").task_id

    code, out, _ = _run(
        tmp_path, capsys, "debug", "note", request_id, "--summary", "Jira page unclear"
    )

    assert code == 0 and f"pending events of `{request_id}`" in out
    assert _pending(tmp_path, request_id)[0]["summary"] == "Jira page unclear"
    code, _, err = _run(tmp_path, capsys, "debug", "note", request_id)
    assert code == 1 and "debug note needs --summary" in err
    code, _, err = _run(tmp_path, capsys, "debug", "note", "--summary", "x")
    assert code == 1 and "debug note needs a report, task or request ID" in err
