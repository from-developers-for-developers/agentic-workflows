# SPDX-License-Identifier: GPL-3.0-or-later
"""Local debug reports: their value, placeholders, files and conversion."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ww.debug_reports import (
    CHECK_FLAGGED,
    CHECK_NOT_RUN,
    CHECK_PASSED,
    CHECK_WORKFLOW,
    PROMPT,
    DebugReportStore,
    Placeholders,
    abandon_report_items,
    check_command,
    debug_item,
    parse_report_value,
)
from ww.errors import StateError
from ww.project_config import ProjectConfig, load_project_config
from ww.run_reports import record_id
from ww.storage import Storage

FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "formats" / "run-report"
) / "v1.json"
REPORT = {
    "title": "complete refused a valid artifact",
    "errors": ["ww error: artifact is required"],
    "commands": ["./ww next <task>", "./ww complete <task> --artifact x"],
    "actual": "The completion was refused.",
    "expected": "The completion is recorded.",
}


def _config(tmp_path: Path, settings: dict[str, object]) -> ProjectConfig:
    path = tmp_path / "ww.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    return load_project_config(path)


def test_the_item_asks_the_operator_and_puts_the_privacy_rule_first(
    tmp_path: Path,
) -> None:
    assert debug_item(_config(tmp_path, {}), "task") is None
    config = _config(tmp_path, {"debug": {"collect": True}})
    item = debug_item(config, "task")
    assert item is not None and item.name == "assess-ww"
    (variable,) = item.provide
    assert variable.name == "debug_report"
    assert variable.description.startswith("`none` when nothing is worth reporting")
    assert "Placeholders only" in variable.description
    for phrase in (
        "ask the operator whether to write a debug report",
        "one or two sentences what it would cover",
        "Only a yes writes a report",
        "supply `debug_report=none`",
        "**Never reveal the project.**",
        "no real workflow, step, handler, rule, mode or task name",
        "(`workflow-a`, `step-1`, `handler-1`, `rule-1`, ...)",
    ):
        assert phrase in PROMPT
    # The sensitivity check's own runs are never asked for a report.
    assert debug_item(config, CHECK_WORKFLOW) is None
    assert abandon_report_items(config, CHECK_WORKFLOW) == ()
    assert [item.name for item in abandon_report_items(config, "task")] == ["assess-ww"]


def test_the_report_value_is_none_or_a_complete_object() -> None:
    assert parse_report_value("none") is None
    assert parse_report_value(" None ") is None
    assert parse_report_value("null") is None
    parsed = parse_report_value(json.dumps({**REPORT, "details": " More. "}))
    assert parsed == {**REPORT, "details": "More."}
    assert parse_report_value(
        json.dumps({key: REPORT[key] for key in ("title", "actual", "expected")})
    ) == {
        "title": REPORT["title"],
        "actual": REPORT["actual"],
        "expected": REPORT["expected"],
        "errors": [],
        "commands": [],
        "details": "",
    }
    for value, message in (
        ("yes", "must be `none` or a JSON object"),
        ("[]", "must be `none` or a JSON object"),
        (json.dumps({**REPORT, "title": ""}), r"debug_report\.title must be"),
        (json.dumps({**REPORT, "title": "a\nb"}), r"title must be one line"),
        (json.dumps({**REPORT, "actual": 3}), r"debug_report\.actual must be"),
        (json.dumps({**REPORT, "errors": "x"}), r"errors must be an array of"),
        (json.dumps({**REPORT, "details": 1}), r"details must be a string"),
        (json.dumps({**REPORT, "severity": 1}), r"unknown key\(s\): severity"),
    ):
        with pytest.raises(StateError, match=message):
            parse_report_value(value)


def test_placeholders_are_consistent_and_leave_ww_s_own_names() -> None:
    names = Placeholders()
    names.add("billing", "workflow")
    names.add("checkout", "workflow")
    names.add("develop", "step")
    names.add("develop", "handler")
    names.add("develop-verify-1", "step")
    names.add("git-commit", "handler")
    names.add("privacy/no-secrets", "rule")
    names.add("init", "step")
    names.add("ww-check-rules", "workflow")
    names.add("ww/git", "handler")

    assert names.names == {
        "billing": "workflow-a",
        "checkout": "workflow-b",
        "develop": "step-1",
        "develop-verify-1": "step-1-verify-1",
        "git-commit": "handler-1",
        "privacy/no-secrets": "rule-1",
    }
    assert names.get("init") == "init" and names.get("ww-check-rules") == (
        "ww-check-rules"
    )
    assert names.get("develop/git-commit") == "step-1/handler-1"
    assert names.apply(
        "billing's develop step failed on privacy/no-secrets after git-commit; "
        "developer and redevelop stay"
    ) == (
        "workflow-a's step-1 step failed on rule-1 after handler-1; "
        "developer and redevelop stay"
    )


def test_the_check_command_starts_the_builtin_workflow() -> None:
    command = check_command("abc--01-task", "claudecode")
    assert command.startswith(
        "./ww start --workflow ww-check-debug-report --agent claudecode "
        "--runtime auto --requirements"
    )
    assert "Check the debug report abc--01-task" in command
    assert command.endswith("--role manager")


def test_an_older_json_record_is_converted_to_a_report(tmp_path: Path) -> None:
    store = DebugReportStore(Storage(tmp_path))
    record = json.loads(FIXTURE.read_text(encoding="utf-8"))
    record["events"] = [
        {"at": "2026-11-01T12:00:00Z", "source": "ww", "summary": "Stopped at review"}
    ]
    store.directory.mkdir(parents=True)
    legacy = store.directory / f"{record['id']}.json"
    legacy.write_text(json.dumps(record), encoding="utf-8")

    (report,) = store.reports()

    assert not legacy.exists() and report.path == store.path(record["id"])
    assert report.id == record["id"]
    assert report.recorded_at == "2026-11-01T13:00:00Z"
    assert report.title == "complete refused a valid artifact"
    assert report.check == CHECK_NOT_RUN and report.warning is None
    body = report.markdown()
    assert body.startswith("# complete refused a valid artifact\n")
    assert "| ww version | 1.0.0b18 |" in body
    assert "| Workflow | `workflow-a` |" in body
    # The record's own step names become placeholders.
    assert "complete refused a valid artifact (in `implement`)" not in body
    assert "- 2026-11-01T12:00:00Z (ww) Stopped at review" in body
    assert "Inconveniences: The page repeats the requirements" in body
    assert "<!-- ww-debug-report" not in body
    assert report.path.read_text(encoding="utf-8").startswith("<!-- ww-debug-report {")


def test_flags_and_notes_land_on_the_report(tmp_path: Path) -> None:
    store = DebugReportStore(Storage(tmp_path))
    record = json.loads(FIXTURE.read_text(encoding="utf-8"))
    store.directory.mkdir(parents=True)
    (store.directory / f"{record['id']}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    identifier = record["id"]

    flagged = store.flag(identifier, "The  errors section names a file path.")
    assert flagged.check == CHECK_FLAGGED
    assert flagged.warning == "The errors section names a file path."
    assert (
        store.get(identifier)
        .markdown()
        .startswith(
            "> **Warning: this report may not be safe to share.** The errors section "
            "names a file path.\n\n# complete refused"
        )
    )
    assert store.get(identifier).check_label() == (
        "WARNING: The errors section names a file path."
    )
    passed = store.flag(identifier, None)
    assert passed.check == CHECK_PASSED and passed.warning is None
    assert not passed.markdown().startswith(">")
    with pytest.raises(StateError, match="needs the text of the warning"):
        store.flag(identifier, " ")

    noted = store.add_note(
        identifier, summary="Seen again on PROJ-9 in src/a.py", detail="Twice."
    )
    assert "\n## Operator notes\n\n- " in noted.body
    assert "(operator) Seen again on <ticket> in <path>: Twice." in noted.body
    store.add_note(identifier, summary="Third time")
    assert store.get(identifier).body.count("## Operator notes") == 1
    with pytest.raises(StateError, match="unknown debug report 'nope'"):
        store.get("nope")
    with pytest.raises(StateError, match="unknown debug report"):
        store.get("../x")


def test_latest_for_finds_a_task_s_report_by_its_digest(tmp_path: Path) -> None:
    store = DebugReportStore(Storage(tmp_path))
    record = json.loads(FIXTURE.read_text(encoding="utf-8"))
    record["id"] = record_id("TASK-1", "01-task")
    store.directory.mkdir(parents=True)
    (store.directory / f"{record['id']}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )

    latest = store.latest_for("TASK-1")

    assert latest is not None and latest.id == record["id"]
    assert store.latest_for("TASK-2") is None
