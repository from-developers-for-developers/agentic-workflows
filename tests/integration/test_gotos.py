# SPDX-License-Identifier: GPL-3.0-or-later
"""Goto: a step sends the flow back to an earlier step, or ahead past others."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from tests.workflow_helpers import assignment_token
from ww.assessments import pending_assessment
from ww.cli import main
from ww.errors import ConfigurationError, StateError
from ww.instructions import Instruction
from ww.items import WorkItem
from ww.output_adapters.markdown import MarkdownOutputAdapter
from ww.service import WorkflowService
from ww.storage import Storage

md = MarkdownOutputAdapter()
TASK = "TASK-1"

# ``review`` may send the work back to ``develop``, and ``develop`` may skip
# ahead to ``publish``.
REVIEWED = """workflows:
  - name: task
    steps:
      - develop: Develop it.
        assess:
          assess: Is this already complete?
          positive:
            goto: publish
      - review: Review it.
        assess:
          assess: Are there issues?
          positive:
            goto: develop
      - check: Check it.
      - publish: Publish it.
"""
# An assessment outcome goes back to ``develop``; the short form passes the
# assessment's summary, the long form adds a detail alongside it.
ASSESSED = """workflows:
  - name: task
    steps:
      - develop: Develop it.
      - assess:
          assess: Did the review find issues that must be fixed?
          outcomes:
            positive:
              goto: {goto}
      - publish: Publish it.
"""
# A goto between substeps, named by their full paths.
NESTED = """workflows:
  - name: task
    steps:
      - name: develop
        steps:
          - write: Write it.
          - review: Review it.
            assess:
              assess: Does it need rewriting?
              positive:
                goto: develop/write
      - publish: Publish it.
"""
# A goto inside one items body.
ITEMS = """workflows:
  - name: task
    steps:
      - name: triage
        description: Collect the issues.
        items:
          steps:
            - fix: Fix them.
            - review: Review the fixes.
              assess:
                assess: Do the fixes need more work?
                positive:
                  goto: triage/fix
      - publish: Publish it.
"""


def _service(
    tmp_path: Path, workflows: str = REVIEWED, **limits: int
) -> WorkflowService:
    (tmp_path / "ww.yaml").write_text(workflows, encoding="utf-8")
    if limits:
        (tmp_path / "ww.json").write_text(
            json.dumps({"limits": limits}), encoding="utf-8"
        )
    service = WorkflowService(Storage(tmp_path))
    service.start("task", TASK, agent="codex", init_artifact="Do it.")
    return service


def _complete(
    service: WorkflowService, artifact: str, summary: str, goto: str | None = None
) -> Instruction:
    page = service.complete(
        TASK, artifact=artifact, summary_for_next=summary, goto=goto
    )
    state, snapshot = service.load(TASK)
    pending = pending_assessment(state, snapshot.plan)
    if pending is not None and snapshot.plan.items[pending.index].assessment_attached:
        label = (
            "negative"
            if goto is None
            else next(
                edge.outcome
                for edge in snapshot.plan.gotos
                if edge.source == snapshot.plan.items[pending.index].step
                and edge.target == goto
            )
        )
        return service.next(TASK, outcome=label)
    return page


def _to_review(service: WorkflowService) -> Instruction:
    assert service.next(TASK).item_name == "develop"
    page = _complete(service, "Developed.", "Developed it.")
    assert page.item_name == "review"
    return page


def test_a_page_offers_the_gotos_its_step_may_take(tmp_path: Path) -> None:
    page = _to_review(_service(tmp_path))
    rendered = md.render_instruction(page)

    assert page.goto_targets == ("develop",)
    assert "Declared assessment destinations permit `--goto develop`." in rendered


def test_a_page_without_an_allowed_goto_offers_none(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _to_review(service)
    page = _complete(service, "Reviewed.", "Fine.")

    assert page.item_name == "check"
    assert page.goto_targets == ()
    assert "--goto" not in md.render_instruction(page)


def test_a_goto_back_runs_the_steps_again_with_what_sent_it_back(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    _to_review(service)

    page = _complete(service, "Two issues.", "Fix the two issues.", goto="develop")

    assert page.item_name == "develop"
    assert page.goto_notice is not None
    assert page.goto_notice.kind == "target"
    assert page.goto_notice.text == "Fix the two issues."
    rendered = md.render_instruction(page)
    assert "### Sent back by a goto" in rendered
    assert "`review` sent the flow back to this step (goto round 1)" in rendered
    review_artifact = page.goto_notice.artifact
    assert review_artifact is not None
    assert review_artifact.endswith("steps/03-review.md")
    # The previous step is the one that sent the flow back: its result,
    # summary and artifact, is the reason, given once.
    assert page.previous_step == "review"
    assert page.previous_step_artifact == review_artifact
    assert "Why: `review`'s result, below." in rendered
    assert "Why, from" not in rendered

    state, _ = service.load(TASK)
    (goto,) = state.gotos
    assert (goto.source, goto.target, goto.direction, goto.round) == (
        "review",
        "develop",
        "back",
        1,
    )
    # The earlier round's records stay in the run's history.
    assert {record.summary_for_next for record in state.execution_history} >= {
        "Developed it.",
        "Fix the two issues.",
    }


def test_the_steps_on_the_way_back_know_they_run_again(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _to_review(service)
    _complete(service, "Two issues.", "Fix the two issues.", goto="develop")

    page = _complete(service, "Fixed.", "Fixed both.")

    assert page.item_name == "review"
    assert page.goto_notice is not None
    assert page.goto_notice.kind == "source"
    rendered = md.render_instruction(page)
    assert "### Running again after a goto" in rendered
    assert (
        "This step sent the flow back to `develop` (goto round 1), and the "
        "steps from `develop` to here ran again since." in rendered
    )
    assert f"Your earlier result: `{page.goto_notice.artifact}`" in rendered
    # Its previous step is the new round's develop, not its own earlier round.
    assert page.previous_step == "develop"
    assert page.previous_step_summary == "Fixed both."
    # Past the step that asked, the flow goes on as usual.
    after = _complete(service, "Clean.", "All fixed.")
    assert after.item_name == "check"
    assert after.goto_notice is None


def test_a_later_round_keeps_its_artifacts_apart(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _to_review(service)
    _complete(service, "Two issues.", "Fix the two issues.", goto="develop")
    _complete(service, "Fixed.", "Fixed both.")
    _complete(service, "Clean.", "All fixed.")

    steps = tmp_path / ".ww/tasks" / TASK / "runs/01-task/steps"
    assert sorted(path.name for path in steps.glob("*.md")) == [
        "01-init.md",
        "02-develop-1.md",
        "02-develop.md",
        "03-review-1.md",
        "03-review.md",
    ]
    assert "Developed." in (steps / "02-develop.md").read_text(encoding="utf-8")
    assert "Fixed." in (steps / "02-develop-1.md").read_text(encoding="utf-8")


def test_a_goto_ahead_skips_the_steps_between(tmp_path: Path) -> None:
    service = _service(tmp_path)
    assert service.next(TASK).item_name == "develop"

    page = _complete(service, "Nothing to do.", "Already done.", goto="publish")

    assert page.item_name == "publish"
    assert page.goto_notice is not None
    assert page.goto_notice.kind == "ahead"
    rendered = md.render_instruction(page)
    assert "### Reached by a goto" in rendered
    assert "`develop` sent the flow ahead to this step" in rendered
    state, snapshot = service.load(TASK)
    skipped = {
        item.step: record.result
        for item, record in zip(snapshot.plan.items, state.item_executions, strict=True)
        if item.step in {"review", "check"}
    }
    assert skipped == {
        "review": "skipped: goto from develop to publish",
        "check": "skipped: goto from develop to publish",
    }
    assert state.gotos[0].direction == "forward"


def test_a_goto_the_workflow_does_not_allow_is_refused(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _to_review(service)

    with pytest.raises(StateError, match="'review' may not go to 'publish'"):
        _complete(service, "Reviewed.", "Fine.", goto="publish")
    _complete(service, "Reviewed.", "Fine.")
    with pytest.raises(StateError, match="no assessment branch declares this goto"):
        _complete(service, "Checked.", "Fine.", goto="develop")


def test_a_goto_stops_for_the_operator_at_its_limit(tmp_path: Path) -> None:
    service = _service(tmp_path, gotos=1)
    _to_review(service)
    _complete(service, "Issues.", "Fix them.", goto="develop")
    _complete(service, "Fixed.", "Fixed.")

    stopped = _complete(service, "Still issues.", "Fix again.", goto="develop")

    assert stopped.status == "failed"
    assert stopped.operator_reason == "goto_limit"
    rendered = md.render_instruction(stopped)
    assert "Operator decision: a goto reached its limit" in rendered
    assert "that goto already ran 1 times (limits.gotos)" in rendered
    assert "To take the goto once more:" in rendered
    # Left untaken, the run continues after the step that asked.
    forced = service.next(TASK, force=True, force_reason="Good enough.")
    assert forced.item_name == "check"


def test_the_operator_may_let_a_goto_run_once_more(tmp_path: Path) -> None:
    service = _service(tmp_path, gotos=1)
    _to_review(service)
    _complete(service, "Issues.", "Fix them.", goto="develop")
    _complete(service, "Fixed.", "Fixed.")
    _complete(service, "Still issues.", "Fix again.", goto="develop")

    page = service.next(TASK)

    assert page.item_name == "develop"
    assert page.goto_notice is not None
    assert page.goto_notice.round == 2  # noqa: PLR2004


def test_an_assessment_outcome_goes_back_with_the_summary(tmp_path: Path) -> None:
    service = _service(tmp_path, ASSESSED.format(goto="develop"))
    assert service.next(TASK).item_name == "develop"
    assess = _complete(service, "Developed.", "Developed it.")
    assert "- `positive` — sends the flow to `develop` with a goto." in (
        md.render_instruction(assess)
    )
    _complete(service, "Two issues.", "Fix the two issues.")

    page = service.next(TASK, outcome="positive")

    assert page.item_name == "develop"
    assert page.goto_notice is not None
    assert page.goto_notice.source == "assess"
    assert page.goto_notice.text == "Fix the two issues."


def test_an_assessment_outcome_continues_when_it_has_no_goto(tmp_path: Path) -> None:
    service = _service(tmp_path, ASSESSED.format(goto="develop"))
    service.next(TASK)
    _complete(service, "Developed.", "Developed it.")
    _complete(service, "No issues.", "All good.")

    page = service.next(TASK, outcome="negative")

    assert page.item_name == "publish"


@pytest.mark.parametrize(
    "detail", ["Fix the findings.", "Fix what {{ww.goto.from}} found."]
)
def test_a_goto_detail_always_keeps_the_summary(tmp_path: Path, detail: str) -> None:
    service = _service(
        tmp_path,
        ASSESSED.format(goto=f'[develop, "{detail}"]'),
    )
    service.next(TASK)
    _complete(service, "Developed.", "Developed it.")
    _complete(service, "Two issues.", "Fix the two issues.")

    page = service.next(TASK, outcome="positive")

    assert page.goto_notice is not None
    expected = "Fix the two issues.\n\n" + detail.replace("{{ww.goto.from}}", "assess")
    assert page.goto_notice.text == expected
    assert expected in md.render_instruction(page)
    resumed = WorkflowService(Storage(tmp_path)).instruction(TASK)
    assert resumed.goto_notice is not None
    assert resumed.goto_notice.text == expected


def test_a_goto_detail_rejects_the_removed_summary_variable(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="source summary is always passed"):
        _service(
            tmp_path,
            ASSESSED.format(goto='[develop, "Fix {{ww.goto.summary}}"]'),
        )


def test_a_goto_between_substeps_uses_their_paths(tmp_path: Path) -> None:
    service = _service(tmp_path, NESTED)
    assert service.next(TASK).item_name == "write"
    review = _complete(service, "Written.", "Wrote it.")
    assert review.goto_targets == ("develop/write",)

    page = _complete(service, "Unclear.", "Rewrite it.", goto="develop/write")

    assert page.item_name == "write"
    assert page.goto_notice is not None
    assert page.goto_notice.kind == "target"


def test_a_goto_inside_an_items_body(tmp_path: Path) -> None:
    service = _service(tmp_path, ITEMS)
    assert service.next(TASK).item_name == "triage"
    service.add_item(TASK, WorkItem("1", "One issue."))
    assert _complete(service, "Collected.", "One issue.").item_name == "fix"
    assert _complete(service, "Fixed.", "Fixed it.").item_name == "review"

    page = _complete(service, "Not fixed.", "Fix it properly.", goto="triage/fix")

    assert page.item_name == "fix"
    assert page.goto_notice is not None


def test_a_goto_ends_the_workers_assignment(tmp_path: Path) -> None:
    (tmp_path / "ww.yaml").write_text(REVIEWED, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start(
        "task", TASK, agent="codex", workflow_runtime="auto", init_artifact="Do it."
    )
    service.next(TASK, caller_role="manager")
    service.complete(
        TASK,
        artifact="Developed.",
        summary_for_next="Developed it.",
        caller_role="worker",
        assignment=assignment_token(service, TASK),
    )
    service.next(TASK, caller_role="manager", outcome="negative")

    ended = service.complete(
        TASK,
        artifact="Issues.",
        summary_for_next="Fix them.",
        caller_role="worker",
        assignment=assignment_token(service, TASK),
        goto="develop",
    )

    assert ended.next_role == "manager"
    page = service.next(TASK, caller_role="manager", outcome="positive")
    assert page.item_name == "develop"


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("nowhere", "'nowhere' is not a step of the workflow"),
        ("review", "a step cannot go to itself"),
        ("init", "init takes no goto"),
    ],
)
def test_declared_goto_targets_are_checked(
    tmp_path: Path, target: str, message: str
) -> None:
    workflows = REVIEWED.replace("goto: develop", f"goto: {target}")
    with pytest.raises(ConfigurationError, match=message):
        _service(tmp_path, workflows)


def test_a_goto_cannot_cross_an_items_boundary(tmp_path: Path) -> None:
    workflows = ITEMS.replace("goto: triage/fix", "goto: publish")
    (tmp_path / "ww.yaml").write_text(workflows, encoding="utf-8")

    with pytest.raises(ConfigurationError, match="not in the same items body"):
        WorkflowService(Storage(tmp_path)).start(
            "task", TASK, agent="codex", init_artifact="Do it."
        )


def test_a_goto_detail_reads_only_the_goto_values(tmp_path: Path) -> None:
    (tmp_path / "ww.yaml").write_text(
        ASSESSED.format(goto='[develop, "Fix {{ww.task.id}}"]'), encoding="utf-8"
    )

    with pytest.raises(ConfigurationError, match="the detail reads"):
        WorkflowService(Storage(tmp_path)).start(
            "task", TASK, agent="codex", init_artifact="Do it."
        )


def test_an_outcome_goto_stands_alone(tmp_path: Path) -> None:
    (tmp_path / "ww.yaml").write_text(
        ASSESSED.format(goto="develop\n              stop_workflow: true"),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="stand alone"):
        WorkflowService(Storage(tmp_path)).start(
            "task", TASK, agent="codex", init_artifact="Do it."
        )


def test_a_step_between_knows_it_is_on_the_way_back(tmp_path: Path) -> None:
    workflows = REVIEWED.replace(
        "      - review: Review it",
        "      - document: Document it.\n      - review: Review it",
    )
    service = _service(tmp_path, workflows)
    service.next(TASK)
    _complete(service, "Developed.", "Developed it.")
    _complete(service, "Documented.", "Documented it.")
    _complete(service, "Two issues.", "Fix the two issues.", goto="develop")

    page = _complete(service, "Fixed.", "Fixed both.")

    assert page.item_name == "document"
    assert page.goto_notice is not None
    assert page.goto_notice.kind == "path"
    rendered = md.render_instruction(page)
    assert (
        "`review` sent the flow back to `develop` (goto round 1), and this "
        "step runs again on the way back to `review`." in rendered
    )
    assert "Why, from `review`: Fix the two issues." in rendered
    assert f"`review`'s artifact: `{page.goto_notice.artifact}`" in rendered


def test_complete_takes_goto_on_the_command_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    service = _service(tmp_path)
    _to_review(service)
    monkeypatch.chdir(tmp_path)

    code = main(
        [
            "complete",
            TASK,
            "--role",
            "worker",
            "--artifact",
            "Issues.",
            "--summary",
            "Fix them.",
            "--goto",
            "develop",
        ]
    )

    assert code == 0
    assert main(["next", TASK, "--outcome", "positive"]) == 0
    assert "### Sent back by a goto" in capsys.readouterr().out


def test_a_goto_waits_for_the_verifier_of_a_held_completion(tmp_path: Path) -> None:
    workflows = REVIEWED.replace(
        "      - review: Review it.\n",
        "      - name: review\n"
        "        description: Review it; when it needs more work, send it back.\n"
        "        rules: [Keep the public CLI unchanged.]\n",
    )
    (tmp_path / "ww.yaml").write_text(workflows, encoding="utf-8")
    for arguments in (
        ("init", "-q", "-b", "main", "."),
        ("config", "user.email", "t@e.st"),
        ("config", "user.name", "Test"),
        ("commit", "-q", "--allow-empty", "-m", "seed"),
    ):
        subprocess.run(["git", *arguments], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text(".ww/\n", encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start("task", TASK, agent="codex", init_artifact="Do it.")
    _to_review(service)
    (tmp_path / "notes.md").write_text("Two issues.\n", encoding="utf-8")

    held = _complete(service, "Two issues.", "Fix the two issues.", goto="develop")

    assert held.completion_held is True
    page = service.complete(
        TASK,
        artifact="Checked.",
        rule_results=(
            json.dumps(
                {
                    "id": "review/1",
                    "status": "judged",
                    "verdict": "pass",
                    "checked": "c",
                }
            ),
        ),
    )
    page = service.next(TASK, outcome="positive")
    assert page.item_name == "develop"
    assert page.goto_notice is not None
    assert page.goto_notice.source == "review"


def test_an_outcome_goto_has_at_most_a_step_and_a_detail(tmp_path: Path) -> None:
    (tmp_path / "ww.yaml").write_text(
        ASSESSED.format(goto="[develop, one, two]"), encoding="utf-8"
    )

    with pytest.raises(ConfigurationError, match=r"or \[<step path>, <detail>\]"):
        WorkflowService(Storage(tmp_path)).start(
            "task", TASK, agent="codex", init_artifact="Do it."
        )


def test_an_inheriting_workflow_keeps_the_gotos_it_copies(tmp_path: Path) -> None:
    workflows = REVIEWED + "  - name: copy\n    inherit: task\n"
    (tmp_path / "ww.yaml").write_text(workflows, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start("copy", TASK, agent="codex", init_artifact="Do it.")
    service.next(TASK)

    page = _complete(service, "Developed.", "Developed it.")

    assert page.goto_targets == ("develop",)


def test_only_a_goto_detail_reads_the_goto_values(tmp_path: Path) -> None:
    (tmp_path / "ww.yaml").write_text(
        "workflows:\n  - name: task\n    steps:\n"
        '      - develop: "Develop {{ww.goto.summary}}."\n',
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match="unavailable variable"):
        WorkflowService(Storage(tmp_path)).start(
            "task", TASK, agent="codex", init_artifact="Do it."
        )


CHECKED = """handlers:
  - lint: ~
    shell: "true"
  - commit: ~
    shell: "true"
workflows:
  - name: task
    steps:
      - develop: Develop it.
      - name: stabilize
        steps:
          - lint: ~
          - self-review: Review it.
            assess:
              assess: Did the review change anything?
              positive:
                goto: stabilize/lint
          - commit: ~
      - publish: Publish it.
"""


def test_a_step_an_outcome_goto_reaches_again_gets_its_own_assignment(
    tmp_path: Path,
) -> None:
    (tmp_path / "ww.yaml").write_text(CHECKED, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start(
        "task", TASK, agent="codex", workflow_runtime="auto", init_artifact="Do it."
    )

    def dispatch(**outcome: str) -> Instruction:
        page = service.next(TASK, caller_role="manager", **outcome)
        while service.load(TASK)[0].assignment_token is None:
            assert page.next_role == "manager"
            page = service.next(TASK, caller_role="manager")
        return page

    def work(text: str) -> Instruction:
        return service.complete(
            TASK,
            artifact=text,
            summary_for_next=text,
            caller_role="worker",
            assignment=assignment_token(service, TASK),
        )

    dispatch()
    work("Developed.")
    assert dispatch().item_name == "self-review"
    work("Changed the code.")

    # The outcome goes back through ``lint``; ``self-review`` is dispatched
    # again with a token of its own, and its worker can complete it.
    assert dispatch(outcome="positive").item_name == "self-review"
    work("Nothing left.")
    assert dispatch(outcome="negative").item_name == "publish"


APPROVED = """workflows:
  - name: task
    steps:
      - name: architecture
        steps:
          - architect: Design it.
          - name: approve
            description: Approve it with the operator.
            interactive: true
            assess:
              assess: Did the operator ask for changes?
              positive:
                goto: architecture/architect
      - build: Build it.
"""


@pytest.mark.parametrize("reassign", [False, True])
def test_a_worker_step_left_in_progress_without_an_assignment_is_dispatched_again(
    tmp_path: Path, reassign: bool
) -> None:
    (tmp_path / "ww.yaml").write_text(APPROVED, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start(
        "task",
        TASK,
        agent="codex",
        workflow_runtime="auto",
        init_artifact="Do it.",
        caller_role="manager",
    )
    service.next(TASK, caller_role="manager")
    service.complete(
        TASK,
        artifact="Designed.",
        summary_for_next="Designed.",
        caller_role="worker",
        assignment=assignment_token(service, TASK),
    )
    service.next(TASK, caller_role="manager")
    service.interact(TASK, operator="Refine it.", caller_role="manager")
    service.interact(TASK, end=True, caller_role="manager")
    service.complete(
        TASK, artifact="Refine.", summary_for_next="Refine.", caller_role="manager"
    )
    assert service.next(TASK, caller_role="manager", outcome="positive").item_name == (
        "architect"
    )

    # The state an earlier ww left: the step the goto reached is in progress
    # for a worker, but no assignment is open, so no worker can complete it.
    state, snapshot = service.load(TASK)
    service.commit(
        replace(state, assignment_item_id=None, assignment_token=None), snapshot
    )
    with pytest.raises(StateError, match="no assignment is open"):
        service.complete(
            TASK,
            artifact="x",
            summary_for_next="x",
            caller_role="worker",
            assignment="stale",
        )

    page = service.next(TASK, caller_role="manager", reassign=reassign)
    token = assignment_token(service, TASK)
    assert page.item_name == "architect"
    assert token is not None
    assert f"--assignment {token}" in MarkdownOutputAdapter().render_instruction(page)
    assert (
        service.complete(
            TASK,
            artifact="Redesigned.",
            summary_for_next="Redesigned.",
            caller_role="worker",
            assignment=token,
        ).item_name
        == "approve"
    )
