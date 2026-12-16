# SPDX-License-Identifier: GPL-3.0-or-later
"""Workflow feedback records, and the helpers debug reports share with them."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ww.errors import StateError
from ww.execution_models.runs import PLAN_SCHEMA_VERSION
from ww.project_config import ProjectConfig, load_project_config
from ww.run_reports import (
    FEEDBACK,
    RunReportStore,
    abandon_feedback_item,
    record_id,
    redact,
    render_listing,
    render_record,
    start_notice,
    summary_prompt,
    summary_variables,
    validate_report_values,
)
from ww.storage import Storage
from ww.storage_adapters.task_document import TASK_STATE_SCHEMA_VERSION

SHAPE = {"workflow": "task", "items": [{"name": "work", "kind": "prompt"}]}
RECORD_1 = record_id("TASK-1", "01-task")


def _config(tmp_path: Path, settings: dict[str, object]) -> ProjectConfig:
    path = tmp_path / "ww.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    return load_project_config(path)


def _values(**overrides: str) -> dict[str, str]:
    values = {
        "summary": "Done.",
        "feedback_problems": "[]",
        "feedback_improvements": '[{"summary": "Add a test step", "step": "work"}]',
    }
    values.update(overrides)
    return values


def _record(tmp_path: Path, **overrides: str) -> dict:
    record = RunReportStore(Storage(tmp_path), FEEDBACK).record(
        task_id="TASK-1",
        run_id="01-task",
        workflow="task",
        agent="codex",
        runtime="single",
        modes=("economy",),
        values=_values(**overrides),
        workflow_shape=SHAPE,
        now="2026-10-06T07:45:13Z",
    )
    assert record is not None
    return record


def test_the_run_asks_only_for_what_is_switched_on(tmp_path: Path) -> None:
    off = _config(tmp_path, {})
    assert summary_variables(off) == ()
    assert summary_prompt("Summarize.", off) == "Summarize."
    assert start_notice(off) is None
    assert abandon_feedback_item(off) is None

    feedback = _config(tmp_path, {"feedback": {"collect": True}})
    names = [variable.name for variable in summary_variables(feedback)]
    assert names == ["feedback_problems", "feedback_improvements"]
    assert summary_prompt("Summarize.", feedback).startswith(
        "Summarize. Also assess, from this run alone, how well the workflow"
    )
    item = abandon_feedback_item(feedback)
    assert item is not None and item.name == "assess-abandoned-workflow"

    debug = _config(tmp_path, {"debug": {"collect": True}})
    # The debug report is asked by an item of its own, never by the summary.
    assert summary_variables(debug) == ()
    notice = start_notice(debug)
    assert notice is not None
    assert "worth a local debug report (kept under `.ww/debug/`" in notice
    assert "written only if they say yes" in notice
    assert "ww never sends anything anywhere" in notice


def test_redaction_hides_the_task_paths_values_emails_and_keys() -> None:
    text = (
        "`./ww complete TASK-42/TASK-42-01A --artifact docs/plan.md` refused at "
        "`work` in run 01-task: agent item 'work' failed, see /Users/me/x.py and "
        'notes.txt; mail dev@example.com about PROJ-7 or "the fix"; ww\'s page '
        "didn't say why. Record TASK-42-TASK-42-01A--01-task."
    )

    redacted = redact(text, task_id="TASK-42/TASK-42-01A", run_id="01-task")

    assert redacted == (
        "`./ww complete <task> --artifact <path>` refused at <value> in run "
        "<run>: agent item <value> failed, see <path> and <path>; mail <email> "
        "about <ticket> or <value>; ww's page didn't say why. Record <task>--<run>."
    )
    # Without the IDs, a Jira-like task ID is still a ticket key.
    assert redact("TASK-1 failed in a/b") == "<ticket> failed in <path>"
    assert redact("plain words stay") == "plain words stay"


def test_redaction_keeps_a_debug_report_s_placeholders() -> None:
    assert redact(
        "`step-1` of 'workflow-a' ran `handler-2` and \"rule-3\"; "
        "step-1/step-2 and `step-1-verify-1` stay, `develop` does not"
    ) == (
        "`step-1` of 'workflow-a' ran `handler-2` and \"rule-3\"; "
        "step-1/step-2 and `step-1-verify-1` stay, <value> does not"
    )


def test_report_values_are_parsed_and_malformed_ones_refused() -> None:
    parsed = validate_report_values(_values())
    assert parsed["feedback_improvements"] == [
        {"summary": "Add a test step", "step": "work"}
    ]
    assert validate_report_values({"summary": "Done."}) == {}
    assert validate_report_values(
        {"feedback_problems": '[" x ", {"summary": "y", "detail": "", "step": null}]'}
    ) == {"feedback_problems": [{"summary": "x"}, {"summary": "y"}]}
    # The debug report is not one of these arrays.
    assert validate_report_values({"debug_report": "none"}) == {}

    for value, message in (
        ("not json", "must be a JSON array"),
        ('{"summary": "x"}', "must be a JSON array of objects"),
        ("[1]", r"feedback_problems\[0\] must be an object"),
        ('[{"detail": "x"}]', r"\[0\]\.summary must be a non-empty string"),
        ('[{"summary": "x", "severity": 1}]', r"unknown key\(s\): severity"),
        ('[{"summary": "x", "step": 3}]', r"\[0\]\.step must be a string or null"),
    ):
        with pytest.raises(StateError, match=message):
            validate_report_values({"feedback_problems": value})


def test_the_store_keeps_one_record_per_run(tmp_path: Path) -> None:
    store = RunReportStore(Storage(tmp_path), FEEDBACK)
    assert store.records() == []
    assert (
        store.record(
            task_id="TASK-1",
            run_id="01-task",
            workflow="task",
            agent="codex",
            runtime="single",
            modes=(),
            values={"summary": "Done."},
            workflow_shape=None,
        )
        is None
    )
    assert not (tmp_path / ".ww" / "feedback").exists()

    record = _record(tmp_path, feedback_problems='["The build is slow in a/b.py"]')
    path = tmp_path / ".ww" / "feedback" / f"{RECORD_1}.json"
    assert json.loads(path.read_text(encoding="utf-8")) == record
    assert record["id"] == RECORD_1 and record["kind"] == "feedback"
    assert "task_id" not in record and record["run_id"] == "01-task"
    assert record["recorded_at"] == "2026-10-06T07:45:13Z"
    assert record["modes"] == ["economy"]
    assert record["plan_schema_version"] == PLAN_SCHEMA_VERSION
    assert record["task_state_schema_version"] == TASK_STATE_SCHEMA_VERSION
    assert record["workflow_shape"] == SHAPE
    assert record["problems"] == [{"summary": "The build is slow in <path>"}]
    assert "reported" not in record and "errors" not in record

    # A completed run committed again keeps its first record.
    assert _record(tmp_path, feedback_problems="[]") == record
    assert [r["id"] for r in store.records()] == [RECORD_1]
    with pytest.raises(StateError, match="unknown feedback record 'nope'"):
        store.get("nope")

    listing = render_listing(store)
    assert "# Workflow feedback records" in listing
    assert f"- `{RECORD_1}` — `task` at 2026-10-06T07:45:13Z: problems: 1" in listing
    rendered = render_record(record, FEEDBACK)
    assert rendered.startswith("# Workflow feedback record: `task` at 2026-10-06")
    assert "## Workflow improvements\n\n- **Add a test step** (step `work`)" in (
        rendered
    )


def test_a_malformed_record_file_is_reported_with_its_path(tmp_path: Path) -> None:
    store = RunReportStore(Storage(tmp_path), FEEDBACK)
    store.directory.mkdir(parents=True)
    (store.directory / "bad.json").write_text("{}", encoding="utf-8")

    with pytest.raises(StateError, match="invalid feedback record .*bad.json"):
        store.records()


def test_record_ids_name_the_task_by_its_digest_and_the_run() -> None:
    # Twelve hex digits of the task ID's SHA-256: the ID itself stays out.
    assert record_id("TASK-1", "01-task") == "05d1ca4b1083--01-task"
    assert record_id("TASK-42/TASK-42-01A", "03-task") == "c3014dd14e2f--03-task"
    assert record_id("TASK-1", "01-task") != record_id("TASK-2", "01-task")
