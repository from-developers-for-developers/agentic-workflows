# SPDX-License-Identifier: GPL-3.0-or-later
"""Assessment outcomes: named on the pages, chosen with ``next --outcome``."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.workflow_helpers import assignment_token, start_after_init
from ww.config import load_configuration
from ww.errors import ConfigurationError, StateError
from ww.instructions import Instruction
from ww.instructions.handoff import handoff_markdown
from ww.items import WorkItem
from ww.output_adapters.markdown import MarkdownOutputAdapter
from ww.service import WorkflowService
from ww.storage import Storage

DECLARED = """workflows:
  - name: merge
    steps:
      - merge: Merge.
      - assess:
          question: Were conflicts resolved in non-trivial code?
          outcomes:
            positive:
              steps:
                - review: Review the resolutions.
            negative:
              stop_workflow: true
      - tests: Run the tests.
"""
COMPACT = """workflows:
  - name: merge
    steps:
      - assess: Is the merge worth reviewing?
      - tests: Run the tests.
"""
DIRECT = """workflows:
  - name: merge
    steps:
      - assess:
          question: Were conflicts resolved in non-trivial code?
          positive:
            steps:
              - review-conflicts: Review the conflicts.
          negative:
            stop_workflow: true
      - tests: Run the tests.
"""
md = MarkdownOutputAdapter()


def _assessed(
    tmp_path: Path, workflows: str
) -> tuple[WorkflowService, Instruction, Instruction]:
    """Run up to the assessment's completion; return its page and the next."""
    (tmp_path / "ww.yaml").write_text(workflows, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start("merge", "TASK-1", agent="codex", init_artifact="Merge.")
    page = service.next("TASK-1")
    if page.item_name != "assess":
        page = service.complete("TASK-1", artifact="Merged.", summary_for_next="Ok.")
    after = service.complete(
        "TASK-1", artifact="Conflicts in code.", summary_for_next="Assessed."
    )
    return service, page, after


def test_the_assessment_page_names_each_outcome_and_its_effect(
    tmp_path: Path,
) -> None:
    _, page, _ = _assessed(tmp_path, DECLARED)
    rendered = md.render_instruction(page)

    assert "### Possible outcomes" in rendered
    assert "- `positive` — continues with `review`." in rendered
    assert "- `negative` — ends the workflow here" in rendered
    # An undeclared standard answer is accepted too, and runs nothing extra.
    assert "- `mixed` — runs nothing extra and continues with `tests`." in rendered
    # The step's performer only answers; recording the answer is the manager's.
    assert (
        "the manager records the outcome with "
        "`./ww next TASK-1 --role manager --outcome <label>`." in rendered
    )
    assert [outcome.label for outcome in page.assessment_outcomes] == [
        "positive",
        "negative",
        "mixed",
    ]


def test_the_next_page_asks_for_the_outcome_with_a_command_each(
    tmp_path: Path,
) -> None:
    _, _, after = _assessed(tmp_path, DECLARED)
    rendered = md.render_instruction(after)

    assert after.choosing_outcome_of == "assess"
    assert "choose the outcome of `assess`" in rendered
    assert "./ww next TASK-1 --role manager --outcome positive" in rendered
    assert "./ww next TASK-1 --role manager --outcome negative" in rendered
    # The plain command that ww would refuse is not offered.
    assert "./ww next TASK-1 --role manager\n" not in rendered
    assert "review" not in rendered.split("### Choose the outcome")[0]
    assert after.continuation_command == (
        "./ww next TASK-1 --role manager --outcome <outcome>"
    )


def test_a_stopping_outcome_completes_the_workflow(tmp_path: Path) -> None:
    service, _, _ = _assessed(tmp_path, DECLARED)

    done = service.next("TASK-1", outcome="negative", caller_role="manager")

    assert done.status == "completed"


def test_a_working_outcome_runs_and_the_workflow_continues(tmp_path: Path) -> None:
    service, _, _ = _assessed(tmp_path, DECLARED)

    review = service.next("TASK-1", outcome="positive", caller_role="manager")
    assert review.item_name == "review"
    # Showing the chosen step again needs no outcome.
    assert service.next("TASK-1", caller_role="manager").item_name == "review"
    tests = service.complete(
        "TASK-1",
        artifact="Reviewed.",
        summary_for_next="Reviewed.",
        caller_role="worker",
        assignment=assignment_token(service, "TASK-1"),
    )
    assert tests.item_name == "tests"


GATE = """workflows:
  - name: merge
    steps:
      - merge: Merge.
      - assess:
          question: Were conflicts resolved in non-trivial code?
          outcomes:
            positive:
              steps:
                - review: Review the resolutions.
      - tests: Run the tests.
"""


@pytest.mark.parametrize("answer", ["negative", "mixed"])
def test_an_undeclared_standard_outcome_skips_straight_past(
    tmp_path: Path, answer: str
) -> None:
    service, _, after = _assessed(tmp_path, GATE)
    assert f"--outcome {answer}" in md.render_instruction(after)

    tests = service.next("TASK-1", outcome=answer, caller_role="manager")

    assert tests.item_name == "tests"


def test_a_custom_label_must_still_be_declared(tmp_path: Path) -> None:
    service, _, _ = _assessed(tmp_path, GATE)

    with pytest.raises(StateError, match="unknown assessment outcome 'maybe'"):
        service.next("TASK-1", outcome="maybe", caller_role="manager")


def test_the_compact_form_gets_the_same_pages(tmp_path: Path) -> None:
    service, page, after = _assessed(tmp_path, COMPACT)

    assert "- `positive` — continues with `tests`." in md.render_instruction(page)
    assert "--outcome negative" in md.render_instruction(after)
    # A plain next runs nothing; it shows the choice again.
    shown = service.next("TASK-1", caller_role="manager")
    assert shown.choosing_outcome_of == "assess"
    assert "--outcome negative" in md.render_instruction(shown)
    assert service.instruction("TASK-1").choosing_outcome_of == "assess"


def test_direct_standard_branches_use_the_existing_outcome_transitions(
    tmp_path: Path,
) -> None:
    service, page, _ = _assessed(tmp_path, DIRECT)

    assert [outcome.label for outcome in page.assessment_outcomes] == [
        "positive",
        "negative",
        "mixed",
    ]
    assert "continues with `review-conflicts`" in md.render_instruction(page)
    assert service.instruction("TASK-1").choosing_outcome_of == "assess"
    assert service.resume(*service.load("TASK-1")).choosing_outcome_of == "assess"
    chosen = service.next("TASK-1", outcome="positive", caller_role="manager")
    assert chosen.item_name == "review-conflicts"
    assert chosen.choosing_outcome_of is None
    assert "--outcome" not in md.render_instruction(chosen)


@pytest.mark.parametrize(
    ("branch", "message"),
    [
        (
            "          positive:\n"
            "            steps:\n"
            "              - review: Review it.\n"
            "          outcomes:\n"
            "            negative:\n"
            "              stop_workflow: true\n",
            ".outcomes cannot be combined with direct",
        ),
        (
            "          positiv:\n"
            "            steps:\n"
            "              - review: Review it.\n",
            ".positiv is not a direct assessment branch",
        ),
    ],
)
def test_invalid_direct_assessment_branches_report_their_paths(
    tmp_path: Path, branch: str, message: str
) -> None:
    path = tmp_path / "ww.yaml"
    path.write_text(
        "workflows:\n  - name: m\n    steps:\n      - assess:\n"
        "          question: Q?\n" + branch,
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match=message):
        load_configuration(path)


def test_direct_assessment_branches_require_a_question(tmp_path: Path) -> None:
    path = tmp_path / "ww.yaml"
    path.write_text(
        "workflows:\n  - name: m\n    steps:\n      - assess:\n"
        "          positive:\n            stop_workflow: true\n",
        encoding="utf-8",
    )

    with pytest.raises(
        ConfigurationError, match=r"\.positive requires an assess question"
    ):
        load_configuration(path)


def test_a_delegating_manager_chooses_without_a_worker_preview(
    tmp_path: Path,
) -> None:
    (tmp_path / "ww.yaml").write_text(DECLARED, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start(
        "merge",
        "TASK-1",
        agent="codex",
        init_artifact="Merge.",
        workflow_runtime="auto",
        caller_role="manager",
    )
    for _ in ("merge", "assess"):
        service.next("TASK-1", caller_role="manager")
        service.complete(
            "TASK-1",
            artifact="Done.",
            summary_for_next="Done.",
            caller_role="worker",
            assignment=assignment_token(service, "TASK-1"),
        )

    returned = md.render_instruction(
        service.instruction(
            "TASK-1",
            caller_role="worker",
            assignment=assignment_token(service, "TASK-1"),
        )
    )
    # The worker that assessed hands back; choosing is the manager's.
    assert "## Worker: return control to the manager" in returned
    assert "choose the outcome" not in returned.split("\n### ")[0]

    shown = service.instruction("TASK-1", caller_role="manager")

    assert shown.choosing_outcome_of == "assess"
    assert shown.assignment_preview is None
    rendered = md.render_instruction(shown)
    assert "Upcoming assignment" not in rendered
    assert "to the selected worker" not in rendered
    assert "--outcome positive" in rendered


def test_the_handoff_block_of_an_assessment_names_one_command_per_outcome(
    tmp_path: Path,
) -> None:
    (tmp_path / "ww.yaml").write_text(DECLARED, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start(
        "merge",
        "TASK-1",
        agent="codex",
        init_artifact="Merge.",
        workflow_runtime="auto",
        caller_role="manager",
    )
    for _ in ("merge", "assess"):
        service.next("TASK-1", caller_role="manager")
        ended = service.complete(
            "TASK-1",
            artifact="Done.",
            summary_for_next="Done.",
            caller_role="worker",
            assignment=assignment_token(service, "TASK-1"),
        )
    block = ended.handoff_block

    assert block is not None
    assert block.choosing_outcome_of == "assess"
    assert block.outcomes == ("positive", "negative", "mixed")
    rendered = md.render_instruction(ended)
    assert (
        "Manager: `assess` is complete. Read its artifact, choose the outcome "
        "it supports, and continue with that outcome's command:\n"
        "- positive: `./ww next TASK-1 --role manager --outcome positive`\n"
        "- negative: `./ww next TASK-1 --role manager --outcome negative`\n"
        "- mixed: `./ww next TASK-1 --role manager --outcome mixed`\n"
    ) in rendered
    # The plain command, which would run nothing, is not offered.
    assert "continue with `./ww next TASK-1 --role manager`" not in rendered
    assert service.handoff("TASK-1") == block
    assert service.handoff("TASK-1").to_dict()["outcomes"] == [
        "positive",
        "negative",
        "mixed",
    ]

    # A plain next dispatches nothing: it shows the choice again.
    shown = service.next("TASK-1", caller_role="manager")
    assert shown.choosing_outcome_of == "assess"
    assert shown.assignment_preview is None
    assert assignment_token(service, "TASK-1") is None
    assert "--outcome positive" in md.render_instruction(shown)

    review = service.next("TASK-1", outcome="positive", caller_role="manager")
    assert review.item_name == "review"
    # Once chosen, the reprinted block continues plainly.
    reprinted = service.handoff("TASK-1")
    assert reprinted.outcomes == ()
    assert "Manager: continue with `./ww next TASK-1 --role manager`" in (
        handoff_markdown(reprinted)
    )


@pytest.mark.parametrize(
    ("outcomes", "message"),
    [
        (
            "positive:\n              stop_workflow: true\n"
            "              steps:\n                - x: X.",
            "must be true and stand alone",
        ),
        ("positive:\n              stop_workflow: false", "must be true"),
        (
            "positive:\n              stop_workflow: true\n"
            "            negative:\n              stop_workflow: true",
            "only outcomes that stop the workflow",
        ),
    ],
)
def test_invalid_stops_are_rejected(
    tmp_path: Path, outcomes: str, message: str
) -> None:
    path = tmp_path / "ww.yaml"
    path.write_text(
        "workflows:\n  - name: m\n    steps:\n      - assess:\n"
        "          question: Q?\n          outcomes:\n            " + outcomes + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match=message):
        load_configuration(path)


@pytest.mark.parametrize("first_outcome", ["positive", "negative"])
def test_an_assessment_inside_an_items_context_runs_once_for_the_collection(
    tmp_path: Path, first_outcome: str
) -> None:
    (tmp_path / "ww.yaml").write_text("""workflows:
  - task: ~
    steps:
      - collect: Collect comments.
        items:
          steps:
            - assess:
                question: Do any comments need operator input?
                outcomes:
                  positive:
                    steps:
                      - discuss: Discuss the questions.
                  mixed:
                    steps:
                      - clarify: Clarify the questions.
            - resolve: Resolve the comments.
""")
    service = WorkflowService(Storage(tmp_path))
    service.start("task", "TASK-1", agent="codex", init_artifact="Review.")
    service.next("TASK-1")
    for item_id in ("one", "two"):
        service.add_item("TASK-1", WorkItem(item_id, "Comment."))
    service.complete("TASK-1", artifact="Collected.", summary_for_next="Assess.")
    _, snapshot = service.load("TASK-1")
    assert [item.name for item in snapshot.plan.items].count("assess") == 1
    assert all(
        item.item_context == "collect"
        for item in snapshot.plan.items
        if item.step.startswith("collect/")
    )
    page = service.next("TASK-1")
    assert page.item_name == "assess"
    assert "items context `collect`" in (page.action_text or "")
    choice = service.complete(
        "TASK-1", artifact="Assessed.", summary_for_next="Choose."
    )
    assert choice.choosing_outcome_of == "assess"
    assert service.instruction("TASK-1").choosing_outcome_of == "assess"
    selected = service.next("TASK-1", outcome=first_outcome)
    if first_outcome == "positive":
        assert selected.item_name == "discuss"
        service.complete("TASK-1", artifact="Discussed.", summary_for_next="Resolve.")
        service.next("TASK-1")
    assert service.instruction("TASK-1").item_name == "resolve"
    for item_id in ("one", "two"):
        service.resolve_item("TASK-1", item_id)
        service.report_item("TASK-1", item_id)
    service.complete("TASK-1", artifact="Resolved.", summary_for_next="Summarize.")
    state, snapshot = service.load("TASK-1")
    skipped = [
        item.name
        for item, record in zip(snapshot.plan.items, state.item_executions, strict=True)
        if record.result and record.result.startswith("skipped: assessment selected")
    ]
    assert skipped == (
        ["clarify"] if first_outcome == "positive" else ["discuss", "clarify"]
    )
    assert service.next("TASK-1").item_name == "update-workflow-summary"


def test_direct_assessment_branches_resume_inside_an_items_context(
    tmp_path: Path,
) -> None:
    (tmp_path / "ww.yaml").write_text(
        """handlers:
  - discuss: Discuss the items.
workflows:
  - task: ~
    steps:
      - collect: Collect items.
        items:
          steps:
            - assess:
                question: Does this need discussion?
                positive:
                  handler: discuss
                mixed:
                  handlers:
                    - argv: [printf, recorded]
            - resolve: Resolve the items.
""",
        encoding="utf-8",
    )
    service = WorkflowService(Storage(tmp_path))
    start_after_init(service, "task", "TASK-DIRECT-ITEM", agent="codex")
    service.next("TASK-DIRECT-ITEM")
    for item_id in ("one", "two"):
        service.add_item("TASK-DIRECT-ITEM", WorkItem(item_id, "Item."))
    service.complete(
        "TASK-DIRECT-ITEM", artifact="Collected.", summary_for_next="Assess."
    )

    assert service.next("TASK-DIRECT-ITEM").item_name == "assess"
    service.complete(
        "TASK-DIRECT-ITEM", artifact="Positive.", summary_for_next="Choose."
    )
    waiting = service.instruction("TASK-DIRECT-ITEM")
    assert waiting.choosing_outcome_of == "assess"
    assert service.resume(*service.load("TASK-DIRECT-ITEM")).choosing_outcome_of == (
        "assess"
    )
    assert "--outcome positive" in md.render_instruction(
        service.instruction("TASK-DIRECT-ITEM")
    )
    assert service.next("TASK-DIRECT-ITEM", outcome="positive").item_name == "positive"
    service.complete(
        "TASK-DIRECT-ITEM", artifact="Discussed.", summary_for_next="Resolve."
    )
    assert service.next("TASK-DIRECT-ITEM").item_name == "resolve"
    service.complete("TASK-DIRECT-ITEM", artifact="Resolved.", summary_for_next="Gate.")
    gate = service.next("TASK-DIRECT-ITEM")
    assert gate.item_name == "collect"
    assert "one: unresolved" in (gate.action_text or "")


def test_direct_assessment_branches_resume_inside_a_group(tmp_path: Path) -> None:
    (tmp_path / "ww.yaml").write_text(
        """handlers:
  - discuss: Discuss this round.
workflows:
  - task: ~
    steps:
      - reconsider: ~
        steps:
          - assess:
              question: Did the round resolve the issue?
              positive:
                handler: discuss
              negative:
                handlers:
                  - argv: [printf, recorded]
          - review: Review the result.

""",
        encoding="utf-8",
    )
    service = WorkflowService(Storage(tmp_path))
    start_after_init(service, "task", "TASK-DIRECT-GROUP", agent="codex")

    assert service.next("TASK-DIRECT-GROUP").item_name == "assess"
    service.complete(
        "TASK-DIRECT-GROUP", artifact="Positive.", summary_for_next="Choose."
    )
    waiting = service.instruction("TASK-DIRECT-GROUP")
    assert waiting.choosing_outcome_of == "assess"
    assert service.resume(*service.load("TASK-DIRECT-GROUP")).choosing_outcome_of == (
        "assess"
    )
    assert service.next("TASK-DIRECT-GROUP", outcome="positive").item_name == "positive"


AUTOMATIC = """workflows:
  - name: merge
    steps:
      - merge: Merge.
      - assess:
          question: Is the merge clean?
          outcomes:
            clean:
              argv: [python3, -c, "open('ran', 'w')"]
            messy:
              steps:
                - resolve: Resolve the conflicts.
      - tests: Run the tests.
"""


def test_an_outcome_with_automatic_work_waits_for_the_answer(tmp_path: Path) -> None:
    service, _, after = _assessed(tmp_path, AUTOMATIC)

    assert after.choosing_outcome_of == "assess"
    assert not (tmp_path / "ran").exists()
    resolved = service.next("TASK-1", outcome="messy", caller_role="manager")
    assert resolved.item_name == "resolve"
    assert not (tmp_path / "ran").exists()


def test_a_chosen_outcome_runs_its_automatic_work(tmp_path: Path) -> None:
    service, _, _ = _assessed(tmp_path, AUTOMATIC)

    tests = service.next("TASK-1", outcome="clean")

    assert (tmp_path / "ran").exists()
    assert tests.item_name == "tests"


def test_a_manager_choosing_an_automatic_outcome_skips_the_other_branch(
    tmp_path: Path,
) -> None:
    service, _, _ = _assessed(tmp_path, AUTOMATIC)

    page = service.next("TASK-1", outcome="clean", caller_role="manager")

    assert (tmp_path / "ran").exists()
    assert page.item_name == "tests"
    assert service.instruction("TASK-1").item_name == "tests"
    assert service.instruction("TASK-1").item_name == "tests"
    skipped = [
        record.status
        for item, record in zip(*_plan_and_records(service), strict=True)
        if item.name == "resolve"
    ]
    assert skipped == ["completed"]


def test_a_manager_choosing_the_agent_outcome_does_not_run_the_automatic_one(
    tmp_path: Path,
) -> None:
    service, _, _ = _assessed(tmp_path, AUTOMATIC)

    page = service.next("TASK-1", outcome="messy", caller_role="manager")

    assert page.item_name == "resolve"
    assert not (tmp_path / "ran").exists()
    assert service.instruction("TASK-1").item_name == "resolve"


def _plan_and_records(service: WorkflowService):  # noqa: ANN202
    state, snapshot = service.load("TASK-1")
    return snapshot.plan.items, state.item_executions


NESTED = """workflows:
  - name: task
    steps:
      - assess:
          question: How big is it?
          outcomes:
            large:
              steps:
                - analysis: ~
                  steps:
                    - assess:
                        question: Is the analysis ready?
                        positive:
                          steps:
                            - build: Build it.
                        negative:
                          steps:
                            - rethink: Rethink it.
                - wrap: Wrap it up.
            small:
              steps:
                - quick: Do it quickly.
      - tests: Run the tests.
"""


def _nested(tmp_path: Path, workflows: str) -> WorkflowService:
    """A run waiting for the outcome of its outer assessment."""
    (tmp_path / "ww.yaml").write_text(workflows, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    start_after_init(service, "task", "TASK-1", agent="codex")
    assert service.next("TASK-1").item_name == "assess"
    _done(service)
    return service


def _done(service: WorkflowService) -> None:
    service.complete("TASK-1", artifact="Done.", summary_for_next="Go on.")


def _steps_run(service: WorkflowService, page: Instruction) -> list[str]:
    """Complete every step from ``page`` until the tests; return their names."""
    names = []
    while page.item_name != "tests":
        assert page.item_name is not None
        names.append(page.item_name)
        _done(service)
        page = service.next("TASK-1")
    return names


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        ("positive", ["build", "wrap"]),
        ("negative", ["rethink", "wrap"]),
        ("mixed", ["wrap"]),
    ],
)
def test_a_nested_assessment_waits_for_its_own_outcome(
    tmp_path: Path, outcome: str, expected: list[str]
) -> None:
    service = _nested(tmp_path, NESTED)
    inner = service.next("TASK-1", outcome="large")
    assert inner.item_name == "assess"
    _done(service)

    waiting = service.instruction("TASK-1")
    assert waiting.choosing_outcome_of == "assess"
    page = md.render_instruction(waiting)
    assert "--outcome positive" in page
    assert "--outcome negative" in page
    assert "--outcome large" not in page
    # A plain next runs nothing: it asks again.
    assert service.next("TASK-1").choosing_outcome_of == "assess"

    assert _steps_run(service, service.next("TASK-1", outcome=outcome)) == expected


@pytest.mark.parametrize(("outcome", "expected"), [("small", ["quick"]), ("mixed", [])])
def test_an_outer_outcome_skips_the_assessment_nested_in_another(
    tmp_path: Path, outcome: str, expected: list[str]
) -> None:
    service = _nested(tmp_path, NESTED)

    assert _steps_run(service, service.next("TASK-1", outcome=outcome)) == expected
    skipped = {
        item.name
        for item, record in zip(*_plan_and_records(service), strict=True)
        if (record.result or "").startswith("skipped: assessment selected")
    }
    assert {"build", "rethink", "wrap"} <= skipped


def test_a_nested_assessment_ending_its_outcome_passes_over_the_others(
    tmp_path: Path,
) -> None:
    service = _nested(
        tmp_path, NESTED.replace("                - wrap: Wrap it up.\n", "")
    )
    service.next("TASK-1", outcome="large")
    _done(service)

    page = md.render_instruction(service.instruction("TASK-1"))
    assert "quick" not in page
    assert service.next("TASK-1", outcome="mixed").item_name == "tests"


@pytest.mark.parametrize("after", ["                - wrap: Wrap it up.\n", ""])
def test_a_short_nested_assessment_waits_for_its_outcome(
    tmp_path: Path, after: str
) -> None:
    head, rest = NESTED.split("                - analysis: ~\n")
    tail = rest.split("                - wrap: Wrap it up.\n")[1]
    service = _nested(
        tmp_path, f"{head}                - assess: Is it worth doing?\n{after}{tail}"
    )
    service.next("TASK-1", outcome="large")
    _done(service)

    waiting = service.next("TASK-1")
    assert waiting.choosing_outcome_of == "assess"
    assert "quick" not in md.render_instruction(waiting)
    assert service.next("TASK-1", outcome="positive").item_name == (
        "wrap" if after else "tests"
    )


def test_an_assessment_attached_inside_an_outcome_waits_for_its_outcome(
    tmp_path: Path,
) -> None:
    service = _nested(
        tmp_path,
        """workflows:
  - name: task
    steps:
      - assess:
          question: How big is it?
          positive:
            steps:
              - review: Review it.
                assess:
                  question: Are there issues?
                  repeat_until: negative
                  positive:
                    steps:
                      - fix: Fix them.
          negative:
            steps:
              - quick: Do it quickly.
      - tests: Run the tests.
""",
    )
    assert service.next("TASK-1", outcome="positive").item_name == "review"
    _done(service)
    assert service.next("TASK-1").choosing_outcome_of == "review"

    assert service.next("TASK-1", outcome="positive").item_name == "fix"
    _done(service)
    assert service.next("TASK-1").item_name == "review"
    _done(service)
    assert service.next("TASK-1", outcome="negative").item_name == "tests"


def test_an_assessment_nested_twice_belongs_to_each_enclosing_outcome(
    tmp_path: Path,
) -> None:
    service = _nested(
        tmp_path,
        NESTED.replace(
            "                            - build: Build it.\n",
            """                            - assess:
                                question: In one go?
                                positive:
                                  steps:
                                    - build: Build it.
                                negative:
                                  steps:
                                    - split: Split it.
""",
        ),
    )
    service.next("TASK-1", outcome="large")
    _done(service)
    assert service.next("TASK-1", outcome="positive").item_name == "assess"
    _done(service)
    assert service.next("TASK-1").choosing_outcome_of == "assess"
    assert _steps_run(service, service.next("TASK-1", outcome="negative")) == [
        "split",
        "wrap",
    ]
