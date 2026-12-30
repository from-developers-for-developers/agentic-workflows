# SPDX-License-Identifier: GPL-3.0-or-later
"""The outcomes of an ``assess`` step, and when one is waiting to be chosen.

An assessment is completed like any agent step; its answer is then given to
``next --outcome``. The transition that applies the answer and the pages that
ask for it both read the choice from here, so they cannot disagree about which
answers exist or what each one does.
"""

from __future__ import annotations

from dataclasses import dataclass

from ww.errors import StateError
from ww.execution_models import ExecutionState
from ww.plan import PlanItem, WorkflowPlan

# The answers every assessment with declared outcomes accepts. One it does not
# declare runs nothing and continues after the assessment, so a gate declares
# only the outcome that has work. The compact form keeps its own rule:
# positive continues, negative ends the workflow.
STANDARD_OUTCOMES = ("positive", "negative", "mixed")


@dataclass(frozen=True)
class AssessmentOutcome:
    """One answer: the step it runs first, that it ends the workflow, or the
    step it sends the flow to."""

    label: str
    stops: bool = False
    first_step: str | None = None
    goto: str | None = None
    # A standard answer the assessment does not declare: it skips every
    # outcome's work and continues after the assessment.
    declared: bool = True


@dataclass(frozen=True)
class PendingAssessment:
    """A completed assessment whose outcome ``next`` must be given."""

    index: int
    question: str
    outcomes: tuple[AssessmentOutcome, ...]
    # Declared outcomes, as opposed to the compact form.
    declared: bool

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(outcome.label for outcome in self.outcomes)

    def outcome(self, label: str) -> AssessmentOutcome | None:
        return next((item for item in self.outcomes if item.label == label), None)


def assessment_outcomes(
    plan: WorkflowPlan, index: int
) -> tuple[AssessmentOutcome, ...]:
    """What each answer to the assessment at ``index`` does."""
    item = plan.items[index]
    if not item.assessment_outcomes:
        return (
            AssessmentOutcome("positive", first_step=_following(plan, index, index)),
            AssessmentOutcome("negative", stops=True),
        )
    region = outcome_region(plan, index)
    following = _following(plan, index, max(region, default=index))
    declared = tuple(
        AssessmentOutcome(
            label,
            stops=label in item.assessment_stops,
            goto=next(
                (
                    goto.target
                    for goto in plan.gotos
                    if goto.source == item.step and goto.outcome == label
                ),
                None,
            ),
            first_step=next(
                (
                    plan.items[position].name
                    for position in region
                    if outcome_of(plan, position, item.step) == label
                ),
                None,
            ),
        )
        for label in item.assessment_outcomes
    )
    implied = tuple(
        AssessmentOutcome(
            label,
            first_step=following,
            declared=False,
        )
        for label in STANDARD_OUTCOMES
        if label not in item.assessment_outcomes
    )
    return (*declared, *implied)


def outcome_region(plan: WorkflowPlan, index: int) -> tuple[int, ...]:
    """The plan positions of every declared outcome's work, in order.

    The work of an assessment nested in an outcome is part of that outcome.
    """
    step = plan.items[index].step
    return tuple(
        position
        for position in range(len(plan.items))
        if outcome_of(plan, position, step) is not None
    )


def outcome_of(plan: WorkflowPlan, position: int, assessment: str) -> str | None:
    """The outcome of ``assessment`` the item at ``position`` works for, if any."""
    return dict(_enclosing(plan, position)).get(assessment)


def _enclosing(plan: WorkflowPlan, position: int) -> tuple[tuple[str, str | None], ...]:
    """Each assessment the item is an outcome's work of, innermost first."""
    found: list[tuple[str, str | None]] = []
    item: PlanItem | None = plan.items[position]
    while item is not None:
        parent = _assessment_parent(item)
        if parent is None:
            break
        found.append((parent, item.assessment_outcome))
        owner = _assessment_index(plan, parent)
        item = plan.items[owner] if owner is not None else None
    return tuple(found)


def _assessment_index(plan: WorkflowPlan, step: str) -> int | None:
    return next(
        (
            index
            for index, candidate in enumerate(plan.items)
            if candidate.step == step and candidate.assessment_question is not None
        ),
        None,
    )


def _following(plan: WorkflowPlan, index: int, last: int) -> str | None:
    """The step after ``last`` once the assessment at ``index`` is done.

    Inside another assessment's outcome, that assessment's other outcomes do
    not run, so their work is passed over.
    """
    chosen = dict(_enclosing(plan, index))
    return next(
        (
            plan.items[position].name
            for position in range(last + 1, len(plan.items))
            if all(
                chosen.get(step, label) == label
                for step, label in _enclosing(plan, position)
            )
        ),
        None,
    )


def _last_run(state: ExecutionState, plan: WorkflowPlan) -> int | None:
    """The position before the cursor, past the work of outcomes not chosen."""
    for position in range(state.cursor - 1, -1, -1):
        for step, label in _enclosing(plan, position):
            owner = _assessment_index(plan, step)
            if (
                owner is not None
                and state.item_executions[owner].assessment_outcome != label
            ):
                break
        else:
            return position
    return None


def pending_assessment(
    state: ExecutionState, plan: WorkflowPlan
) -> PendingAssessment | None:
    """The assessment just completed whose outcome is still to be chosen.

    Its outcome items, or for the compact form the step after it, are still
    pending at the cursor until an outcome is chosen; the choice is recorded
    on the assessment's record and the cursor moves into its work.
    """
    if not 0 < state.cursor < len(plan.items):
        return None
    if state.item_executions[state.cursor].status != "pending":
        return None
    item = plan.items[state.cursor]
    parent = _assessment_parent(item)
    if parent is not None:
        group = [
            index
            for index, candidate in enumerate(plan.items)
            if _assessment_parent(candidate) == parent
        ]
        if state.cursor == min(group):
            index = _assessment_index(plan, parent)
            if index is None:
                raise StateError(
                    f"assessment outcome has no parent assessment: {parent}"
                )
            return _unanswered(state, plan, index, declared=True)
    last = _last_run(state, plan)
    if last is None or plan.items[last].assessment_question is None:
        return None
    if not plan.items[last].assessment_outcomes:
        return _unanswered(state, plan, last, declared=False)
    if not outcome_region(plan, last):
        # Every declared outcome goes to a step: none has work of its own.
        return _unanswered(state, plan, last, declared=True)
    return None


def _unanswered(
    state: ExecutionState, plan: WorkflowPlan, index: int, *, declared: bool
) -> PendingAssessment | None:
    """The assessment at ``index``, unless its outcome is already chosen.

    A chosen outcome is kept on the assessment's record, so a stop between
    the answer and the next step, such as a pass gate, never asks again.
    """
    if state.item_executions[index].assessment_outcome is not None:
        return None
    return _pending(plan, index, declared=declared)


def _pending(plan: WorkflowPlan, index: int, *, declared: bool) -> PendingAssessment:
    question = plan.items[index].assessment_question
    assert question is not None  # pragma: no cover - callers check it
    return PendingAssessment(
        index, question, assessment_outcomes(plan, index), declared
    )


def _assessment_parent(item: PlanItem) -> str | None:
    """Resolve template paths retained by previously materialized snapshots.

    Keep the persisted plan unchanged so its digest and completed work remain
    valid. Concrete paths bind each outcome to its own item or child.
    """
    parent = item.assessment_parent
    if parent is None:
        return None
    parts = parent.split("/")
    step_parts = item.step.split("/")
    for index, part in enumerate(parts):
        if part in {"{item}", "{child}"} and index < len(step_parts):
            parts[index] = step_parts[index]
    return "/".join(parts)
