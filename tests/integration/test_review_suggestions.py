# SPDX-License-Identifier: GPL-3.0-or-later
"""The completed-workflow page suggests reviewing feedback that piled up."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.workflow_helpers import configured_service
from ww.cli import main
from ww.instructions import Instruction
from ww.output_adapters.markdown import MarkdownOutputAdapter
from ww.reviews import SNOOZE_RUNS, THRESHOLD
from ww.run_reports import DEBUG
from ww.service import WorkflowService

WORKFLOW = """workflows:
  - name: task
    steps:
      - implement: Implement it.
"""


def _finish(service: WorkflowService, task_id: str) -> Instruction:
    service.start("task", task_id, agent="codex", init_artifact="Do it.")
    service.next(task_id)
    done = service.complete(task_id, artifact="Done.", summary_for_next="Done.")
    if done.status != "completed":
        done = service.complete(task_id, variables=(("summary", "Done."),))
    assert done.status == "completed"
    return done


def _debug_records(service: WorkflowService, count: int, prefix: str) -> None:
    store = service.run_reports[DEBUG.name]
    for index in range(count):
        store.record(
            task_id=f"{prefix}-{index}",
            run_id="01-task",
            workflow="task",
            agent="codex",
            runtime=None,
            modes=(),
            values={"debug_errors": "[]", "debug_inconveniences": "[]"},
            workflow_shape=None,
        )


def _cli(root: Path, *args: str) -> int:
    return main(["--root", str(root), *args])


def test_a_review_is_suggested_once_enough_piled_up_and_snoozed_when_declined(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = configured_service(tmp_path, WORKFLOW)
    _debug_records(service, THRESHOLD - 1, "OLD")
    done = _finish(service, "TASK-1")
    assert done.review_suggestions == ()
    assert "piled up" not in MarkdownOutputAdapter().render_instruction(done)

    _debug_records(service, 1, "NEW")
    done = _finish(service, "TASK-2")
    rendered = MarkdownOutputAdapter().render_instruction(done)
    assert f"- {THRESHOLD} unreviewed debug records: the `ww-debug-report`" in rendered
    assert "run none of them on your own" in rendered
    assert "review decline debug" in rendered
    # The existing deduction suggestion is unaffected: nothing learnable here.
    assert done.feedback_deduction_command is None
    assert done.to_dict()["review_suggestions"][0]["kind"] == "debug"

    capsys.readouterr()
    assert _cli(tmp_path, "review", "decline", "debug") == 0
    assert f"next {SNOOZE_RUNS} completed runs" in capsys.readouterr().out
    for index in range(SNOOZE_RUNS):
        assert _finish(service, f"TASK-{index + 10}").review_suggestions == ()
    assert _finish(service, "TASK-20").review_suggestions != ()

    assert _cli(tmp_path, "review", "done", "debug") == 0
    capsys.readouterr()
    assert _cli(tmp_path, "review", "--json") == 0
    status = json.loads(capsys.readouterr().out)
    debug = next(kind for kind in status["kinds"] if kind["kind"] == "debug")
    assert debug["unreviewed"] == 0
    assert debug["due"] is False
    assert _finish(service, "TASK-21").review_suggestions == ()


def test_review_done_and_decline_need_a_kind(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    configured_service(tmp_path, WORKFLOW)
    assert _cli(tmp_path, "review", "done") != 0
    assert "needs a kind" in capsys.readouterr().err
