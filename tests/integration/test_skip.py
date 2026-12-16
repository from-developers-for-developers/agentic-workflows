# SPDX-License-Identifier: GPL-3.0-or-later
"""``next --skip``: the operator passes over an item, with an artifact or none."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.workflow_helpers import assignment_token
from ww.cli import main
from ww.errors import StateError
from ww.service import WorkflowService
from ww.storage import Storage

TASK = "TASK-1"
WORKFLOWS = """workflows:
  - name: task
    steps:
      - name: design
        description: Design it.
        hooks:
          before_complete:
            - shell: "touch design-before-complete"
          after_complete:
            - shell: "touch design-after-complete"
      - name: review
        description: Review the design.
        assess:
          assess: Does the design need another pass?
          positive:
            goto: design
          negative:
            steps:
              - polish: Polish it.
      - name: build
        description: Build it.
        hooks:
          before_start:
            - shell: "touch build-before-start"
"""


def _started(root: Path, runtime: str = "auto") -> WorkflowService:
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    service = WorkflowService(Storage(root))
    service.start(
        "task",
        TASK,
        agent="codex",
        workflow_runtime=runtime,
        init_artifact="Do it.",
        caller_role="manager",
    )
    return service


def _skip(service: WorkflowService, artifact: str | None = None):
    return service.next(
        TASK,
        caller_role="manager",
        skip=True,
        force_reason="Carried over from the abandoned run.",
        artifact=artifact,
    )


def _record(service: WorkflowService, name: str):
    state, snapshot = service.load(TASK)
    return next(
        record
        for item, record in zip(snapshot.plan.items, state.item_executions, strict=True)
        if item.name == name
    )


def test_a_skipped_step_records_the_given_artifact_and_runs_none_of_its_work(
    tmp_path: Path,
) -> None:
    service = _started(tmp_path)
    assert "with the rest of its own work" in service.skip_target(TASK, artifact=True)

    page = _skip(service, "# Design\n\nQueue-based resize.\n")

    # Nothing of ``design`` ran: neither hook touched its file.
    assert not (tmp_path / "design-before-complete").exists()
    assert not (tmp_path / "design-after-complete").exists()
    design = _record(service, "design")
    assert design.status == "completed"
    assert (
        design.result == "skipped by the operator: Carried over from the abandoned run."
    )
    assert design.artifact is not None
    assert "Queue-based resize." in (tmp_path / design.artifact).read_text("utf-8")
    # The next step is shown, not begun: no assignment is open yet.
    assert page.item_name == "review"
    state, _ = service.load(TASK)
    assert state.assignment_token is None
    assert state.active_item_id is None

    # ``review`` is skipped with its assessment: no outcome is asked, no goto
    # back to ``design`` is taken, and ``polish`` goes with it.
    _skip(service)
    review = _record(service, "review")
    assert (review.artifact, review.assessment_outcome) == (None, "skipped")
    assert _record(service, "polish").status == "completed"
    state, _ = service.load(TASK)
    assert state.gotos == ()

    # ``build`` is dispatched as usual; its own hook runs, not design's.
    page = service.next(TASK, caller_role="manager")
    assert page.item_name == "build"
    assert (tmp_path / "build-before-start").exists()
    assert not (tmp_path / "design-after-complete").exists()


def test_a_skip_ends_the_open_assignment_so_its_worker_can_no_longer_act(
    tmp_path: Path,
) -> None:
    service = _started(tmp_path)
    assert service.next(TASK, caller_role="manager").item_name == "design"
    token = assignment_token(service, TASK)
    assert _record(service, "design").status == "in_progress"

    assert _skip(service).item_name == "review"
    assert _record(service, "design").artifact is None
    with pytest.raises(StateError, match="no assignment is open"):
        service.complete(
            TASK,
            artifact="Late.",
            summary_for_next="Late.",
            caller_role="worker",
            assignment=token,
        )


def test_a_hook_is_skipped_alone(tmp_path: Path) -> None:
    service = _started(tmp_path, runtime="single")
    for _ in range(2):
        _skip(service)
    # The cursor is on ``build``'s hook: only the hook is passed over.
    assert "with the rest" not in service.skip_target(TASK)
    assert _skip(service).item_name == "build"
    assert not (tmp_path / "build-before-start").exists()
    assert _record(service, "build").status == "pending"


def test_a_new_run_carries_over_an_earlier_runs_artifact(tmp_path: Path) -> None:
    service = _started(tmp_path)
    service.next(TASK, caller_role="manager")
    service.complete(
        TASK,
        artifact="Queue-based resize.",
        summary_for_next="Designed.",
        caller_role="worker",
        assignment=assignment_token(service, TASK),
    )
    earlier = (tmp_path / _record(service, "design").artifact).read_text("utf-8")

    service.start(
        "task",
        TASK,
        agent="codex",
        workflow_runtime="auto",
        init_artifact="Do it.",
        caller_role="manager",
        abandon_open_run=True,
    )
    state, _ = service.load(TASK)
    assert state.run_id != "01-task"
    _skip(service, earlier)
    design = _record(service, "design")
    assert design.artifact is not None
    assert state.run_id in design.artifact
    assert "Queue-based resize." in (tmp_path / design.artifact).read_text("utf-8")


def test_a_skip_is_refused_where_it_cannot_apply(tmp_path: Path) -> None:
    service = _started(tmp_path)
    with pytest.raises(StateError, match="requires --reason"):
        service.next(TASK, caller_role="manager", skip=True)
    with pytest.raises(StateError, match="requires --skip"):
        service.next(TASK, caller_role="manager", artifact="x")
    with pytest.raises(StateError, match="takes no other decision"):
        service.next(
            TASK, caller_role="manager", skip=True, force=True, force_reason="x"
        )

    # At an assessment waiting for its outcome, the outcome comes first.
    _skip(service)
    service.next(TASK, caller_role="manager")
    service.complete(
        TASK,
        artifact="Fine.",
        summary_for_next="Fine.",
        caller_role="worker",
        assignment=assignment_token(service, TASK),
    )
    with pytest.raises(StateError, match="waits for its outcome"):
        service.skip_target(TASK)
    with pytest.raises(StateError, match="waits for its outcome"):
        _skip(service)


def _cli(tmp_path: Path, *arguments: str) -> int:
    return main(["--root", str(tmp_path), *arguments])


def test_the_operator_confirms_every_skip(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    start = ["start", TASK, "-w", "task", "-a", "codex", "--description", "d"]
    assert _cli(tmp_path, *start, "--requirements", "Do it.") == 0
    skip = ["next", TASK, "--skip", "--reason", "Done by hand."]

    assert _cli(tmp_path, *skip[:3]) == 1
    assert "next --skip requires --reason" in capsys.readouterr().err

    # No terminal and no --yes: refused before anything changes.
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert _cli(tmp_path, *skip) == 1
    assert "skip needs the operator's confirmation" in capsys.readouterr().err

    # The operator declines at the terminal: nothing is skipped.
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    prompts: list[str] = []
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "n")
    assert _cli(tmp_path, *skip, "--artifact", "Designed by hand.") == 1
    declined = capsys.readouterr().err
    assert prompts == ["Skip it? [y/N] "]
    assert "`ww next --skip` will skip `design` with the rest of its own work" in (
        declined
    )
    assert "recording the given artifact" in declined
    service = WorkflowService(Storage(tmp_path))
    assert _record(service, "design").status == "pending"

    # Confirmed with --yes, as an agent does once the operator agreed.
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert _cli(tmp_path, *skip, "--artifact", "Designed by hand.", "--yes") == 0
    assert "Confirmed with --yes" in capsys.readouterr().err
    assert _record(service, "design").status == "completed"
    records = [
        json.loads(line)
        for line in (tmp_path / ".ww/executions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    skipped = [record for record in records if "--skip" in record["invocation"]]
    assert skipped[-1]["confirmation"] == "--yes"
    assert "--artifact '<redacted>'" in skipped[-1]["invocation"]
    assert "Designed by hand." not in skipped[-1]["invocation"]
