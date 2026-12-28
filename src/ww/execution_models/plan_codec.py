# SPDX-License-Identifier: GPL-3.0-or-later
"""Persisted, plan-driven workflow execution models.

These models deliberately contain no YAML or handler-resolution concepts.  A
task starts with a compiled :class:`WorkflowPlan` snapshot and progresses only
through the normalized plan items in that snapshot.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any, cast

from ww.actions import Commands, actions
from ww.agents.launch import Transport
from ww.contracts import (
    CheckSource,
    ChildOperation,
    ExecutionKind,
    ItemOperation,
    PlanItemOwner,
    PlanItemPhase,
    StepRole,
)
from ww.operations import decode_operation
from ww.plan import (
    ParallelBranch,
    PlanItem,
    PlannedCheck,
    PlannedGoto,
    PlannedMode,
    PlannedRule,
    VerificationTarget,
    WorkflowPlan,
)
from ww.plan.models import VerificationPlan
from ww.validation import (
    expect_bool,
    expect_literal,
    expect_optional_string,
    expect_positive_int,
    expect_string,
    is_positive_int,
    reject_unknown_keys,
    require_keys,
)
from ww.workflow_config import (
    ChoiceDefinition,
    DocumentDefinition,
    DocumentScope,
    DocumentUpdate,
    ItemFieldUpdate,
    MetadataScope,
    ProvidedVariable,
    RuleHints,
    SavedMetadata,
)
from ww.workspace import Workdir


def _plan_from_dict(data: Any) -> WorkflowPlan:
    """Decode a persisted plan."""
    if not isinstance(data, dict):
        raise ValueError("plan must be a mapping")
    required = {
        "workflow",
        "workflow_description",
        "agent",
        "task_id",
        "modes",
        "handoff",
        "items",
    }
    require_keys(data, required, "plan")
    if not isinstance(data["items"], list) or not isinstance(data["modes"], list):
        raise ValueError("plan items and modes must be lists")
    items = tuple(
        _plan_item_from_dict(raw, item_index, data["agent"])
        for item_index, raw in enumerate(data["items"])
    )
    if not all(isinstance(item, str) for item in data["modes"]):
        raise ValueError("plan modes must be strings")
    if not isinstance(data["handoff"], bool):
        raise ValueError("plan handoff must be a boolean")
    if not isinstance(data.get("readonly", False), bool):
        raise ValueError("plan readonly must be a boolean")
    excepted = data.get("readonly_except", [])
    if not isinstance(excepted, list) or not all(isinstance(v, str) for v in excepted):
        raise ValueError("plan readonly_except must be a list of strings")
    items = _checked_item_contexts(items)
    return WorkflowPlan(
        workflow=expect_string(data["workflow"], "workflow"),
        workflow_description=expect_string(
            data["workflow_description"], "workflow description"
        ),
        agent=expect_string(data["agent"], "agent"),
        task_id=expect_optional_string(data["task_id"], "task ID"),
        modes=tuple(data["modes"]),
        handoff=data["handoff"],
        items=items,
        documents=_documents_from_list(data.get("documents", [])),
        recommended_next_workflow=expect_optional_string(
            data.get("recommended_next_workflow"), "recommended next workflow"
        ),
        hooks_from=expect_optional_string(data.get("hooks_from"), "hooks_from"),
        gotos=_gotos_from_list(data.get("gotos", [])),
        readonly=data.get("readonly", False),
        readonly_except=tuple(excepted),
        abandon_items=_checked_item_contexts(
            tuple(
                _plan_item_from_dict(raw, item_index, data["agent"])
                for item_index, raw in enumerate(_list(data, "abandon_items"))
            )
        ),
    )


def _list(data: dict[str, Any], key: str) -> list[Any]:
    value = data.get(key, [])
    if not isinstance(value, list):
        raise ValueError(f"plan {key} must be a list")
    return value


def _gotos_from_list(value: Any) -> tuple[PlannedGoto, ...]:
    if not isinstance(value, list):
        raise ValueError("plan gotos must be a list")
    gotos: list[PlannedGoto] = []
    for raw in value:
        if not isinstance(raw, dict):
            raise ValueError("plan goto must be a mapping")
        reject_unknown_keys(raw, {"source", "target", "outcome", "detail"}, "plan goto")
        gotos.append(
            PlannedGoto(
                source=expect_string(raw.get("source"), "plan goto.source"),
                target=expect_string(raw.get("target"), "plan goto.target"),
                outcome=expect_optional_string(raw.get("outcome"), "plan goto.outcome"),
                detail=expect_optional_string(raw.get("detail"), "plan goto.detail"),
            )
        )
    return tuple(gotos)


def _checked_item_contexts(items: tuple[PlanItem, ...]) -> tuple[PlanItem, ...]:
    for item in items:
        if item.item_operation is not None and item.item_context is None:
            raise ValueError("item operation has no collection context")
        if item.child_template and item.child_stage is None:
            raise ValueError("child template item has no child stage")
    return items


_PLAN_ITEM_KEYS = frozenset(field.name for field in fields(PlanItem))


def _plan_item_from_dict(raw: Any, item_index: int, default_agent: Any) -> PlanItem:
    if not isinstance(raw, dict):
        raise ValueError(f"plan.items[{item_index}] must be a mapping")
    item_path = f"plan.items[{item_index}]"
    reject_unknown_keys(raw, _PLAN_ITEM_KEYS, item_path)
    provide = _provided_variables_from_list(raw.get("provide", []), item_path)
    save_metadata = _saved_metadata_from_list(raw.get("save_metadata", []), item_path)
    update_document = _document_updates_from_list(
        raw.get("update_document", []), item_path
    )
    outputs = _string_list(raw.get("outputs", []), "plan item outputs")
    ancestors = _string_list(raw.get("ancestors", []), "plan item ancestors")
    step_ordinals = _positive_int_list(
        raw.get("step_ordinals", []), "plan item step_ordinals"
    )
    dependencies = _string_list(raw.get("dependencies", []), "plan item dependencies")
    return PlanItem(
        id=expect_string(raw.get("id"), "plan item ID"),
        position=expect_positive_int(raw.get("position"), "plan position"),
        name=expect_string(raw.get("name"), "plan item name"),
        description=expect_string(raw.get("description", ""), "description"),
        on_failure=expect_string(raw.get("on_failure", "operator"), "on_failure"),
        on_failure_instruction=expect_optional_string(
            raw.get("on_failure_instruction"), "on_failure_instruction"
        ),
        max_handler_fixes=expect_positive_int(
            raw.get("max_handler_fixes", 3), "max_handler_fixes"
        ),
        operation=decode_operation(raw.get("operation")),
        owner=_plan_item_owner(raw.get("owner")),
        execution=_execution_kind(raw.get("execution")),
        requires_agent_input=expect_bool(
            raw.get("requires_agent_input"), f"{item_path}.requires_agent_input"
        ),
        workflow=expect_string(raw.get("workflow"), "workflow"),
        step=expect_string(raw.get("step"), "step"),
        parent=expect_optional_string(raw.get("parent"), "parent"),
        phase=_plan_item_phase(raw.get("phase")),
        source=expect_string(raw.get("source"), "source"),
        registered_handler=expect_optional_string(
            raw.get("registered_handler"), "registered handler"
        ),
        provide=provide,
        save_metadata=save_metadata,
        update_document=update_document,
        update_item=_item_field_updates_from_list(
            raw.get("update_item", []), item_path
        ),
        item_identity=expect_optional_string(
            raw.get("item_identity"), f"{item_path}.item_identity"
        ),
        item_unique=_string_list(
            raw.get("item_unique", []), f"{item_path}.item_unique"
        ),
        outputs=outputs,
        dependencies=dependencies,
        requested_agent=expect_optional_string(
            raw.get("requested_agent", default_agent), "requested agent"
        ),
        requested_model=expect_optional_string(
            raw.get("requested_model", raw.get("model", "auto")), "requested model"
        ),
        requested_reasoning=expect_optional_string(
            raw.get("requested_reasoning", raw.get("reasoning", "auto")),
            "requested reasoning",
        ),
        requested_run=cast(
            Transport,
            expect_literal(
                raw.get("requested_run", "session"),
                Transport,
                f"{item_path}.requested_run",
            ),
        ),
        role=cast(
            StepRole,
            expect_literal(raw.get("role", "worker"), StepRole, f"{item_path}.role"),
        ),
        subagents=expect_bool(raw.get("subagents", True), f"{item_path}.subagents"),
        interactive=expect_bool(
            raw.get("interactive", False), f"{item_path}.interactive"
        ),
        explicit=expect_bool(raw.get("explicit", False), f"{item_path}.explicit"),
        learnable=expect_bool(raw.get("learnable", False), f"{item_path}.learnable"),
        read_feature_maps=expect_bool(
            raw.get("read_feature_maps", False), f"{item_path}.read_feature_maps"
        ),
        write_feature_maps=expect_bool(
            raw.get("write_feature_maps", False), f"{item_path}.write_feature_maps"
        ),
        choices=_choices_from_list(raw.get("choices", []), item_path),
        ui=expect_bool(raw.get("ui", False), f"{item_path}.ui"),
        model=expect_optional_string(raw.get("model"), "model"),
        reasoning=expect_optional_string(raw.get("reasoning"), "reasoning"),
        profile=expect_optional_string(raw.get("profile"), "profile"),
        profile_instruction=expect_optional_string(
            raw.get("profile_instruction"), "profile instruction"
        ),
        profile_path=expect_optional_string(raw.get("profile_path"), "profile path"),
        workdir=_workdir(raw.get("workdir", "task")),
        summary=expect_bool(raw.get("summary", False), f"{item_path}.summary"),
        item_operation=_item_operation(raw.get("item_operation")),
        child_template=expect_bool(
            raw.get("child_template", False), f"{item_path}.child_template"
        ),
        item_context=expect_optional_string(
            raw.get("item_context"), f"{item_path}.item_context"
        ),
        shared_items=expect_bool(
            raw.get("shared_items", False), f"{item_path}.shared_items"
        ),
        split_instruction=expect_optional_string(
            raw.get("split_instruction"), "split instruction"
        ),
        artifact=expect_bool(raw.get("artifact", True), f"{item_path}.artifact"),
        child_operation=_child_operation(raw.get("child_operation")),
        child_identity=expect_bool(
            raw.get("child_identity", False), f"{item_path}.child_identity"
        ),
        child_stage=expect_optional_string(
            raw.get("child_stage"), f"{item_path}.child_stage"
        ),
        child_number=_optional_positive_int(
            raw.get("child_number"), f"{item_path}.child_number"
        ),
        ancestors=ancestors,
        step_ordinals=step_ordinals,
        artifact_dependencies=_string_list(
            raw.get("artifact_dependencies", []), "plan item artifact dependencies"
        ),
        assessment_question=expect_optional_string(
            raw.get("assessment_question"), "assessment question"
        ),
        assessment_attached=expect_bool(
            raw.get("assessment_attached", False), "attached assessment"
        ),
        repeat_until=expect_optional_string(raw.get("repeat_until"), "repeat until"),
        verification_plan=_verification_plan(
            raw.get("verification_plan"), default_agent
        ),
        repair_of=expect_optional_string(raw.get("repair_of"), "repair source"),
        verification_hook=expect_optional_string(
            raw.get("verification_hook"), "verification hook"
        ),
        assessment_outcomes=tuple(
            _string_list(raw.get("assessment_outcomes", []), "assessment outcomes")
        ),
        assessment_stops=tuple(
            _string_list(raw.get("assessment_stops", []), "assessment stops")
        ),
        assessment_parent=expect_optional_string(
            raw.get("assessment_parent"), "assessment parent"
        ),
        assessment_outcome=expect_optional_string(
            raw.get("assessment_outcome"), "assessment outcome"
        ),
        rules=_planned_rules_from_list(raw.get("rules", []), item_path),
        checks=_planned_checks_from_list(raw.get("checks", []), item_path),
        modes=_planned_modes_from_list(raw.get("modes", []), item_path),
        verifies=_verification_target(raw.get("verifies"), item_path),
        selects_rules_for=_string_list(
            raw.get("selects_rules_for", []), f"{item_path}.selects_rules_for"
        ),
        parallel_branches=_parallel_branches_from_list(
            raw.get("parallel_branches", []), item_path
        ),
    )


def _verification_plan(value: Any, agent: str) -> VerificationPlan | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("verification plan must be a mapping")
    verifier = value.get("verifier", [])
    on_failure = value.get("on_failure", [])
    if not isinstance(verifier, list):
        raise ValueError("verification plan verifier must be a list")
    if not isinstance(on_failure, list):
        raise ValueError("verification plan on_failure must be a list")
    return VerificationPlan(
        verifier=tuple(
            _plan_item_from_dict(item, index, agent)
            for index, item in enumerate(verifier)
        ),
        on_failure=tuple(
            _plan_item_from_dict(item, index, agent)
            for index, item in enumerate(on_failure)
        ),
        goto=expect_optional_string(value.get("goto"), "verification goto"),
        detail=expect_optional_string(value.get("detail"), "verification goto detail"),
    )


def _verification_target(value: Any, item_path: str) -> VerificationTarget | None:
    if value is None:
        return None
    path = f"{item_path}.verifies"
    if not isinstance(value, dict) or not set(value) <= {
        "item_id",
        "ordinal",
        "hints",
    }:
        raise ValueError(f"{path} must be an object of item_id, ordinal, hints")
    require_keys(value, {"item_id", "ordinal"}, path)
    return VerificationTarget(
        item_id=expect_string(value["item_id"], f"{path}.item_id"),
        ordinal=expect_positive_int(value["ordinal"], f"{path}.ordinal"),
        hints=_rule_hints(value.get("hints", {}), f"{path}.hints"),
    )


def _planned_modes_from_list(value: Any, item_path: str) -> tuple[PlannedMode, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.modes must be a list")
    return tuple(
        PlannedMode.from_dict(raw, f"{item_path}.modes[{index}]")
        for index, raw in enumerate(value)
    )


def _parallel_branches_from_list(
    value: Any, item_path: str
) -> tuple[ParallelBranch, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.parallel_branches must be a list")
    return tuple(
        ParallelBranch.from_dict(raw, f"{item_path}.parallel_branches[{index}]")
        for index, raw in enumerate(value)
    )


def _planned_rules_from_list(value: Any, item_path: str) -> tuple[PlannedRule, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.rules must be a list")
    result = []
    for index, raw in enumerate(value):
        path = f"{item_path}.rules[{index}]"
        if not isinstance(raw, dict):
            raise ValueError(f"{path} must be an object")
        require_keys(raw, {"id", "summary", "text", "text_hash"}, path)
        result.append(
            PlannedRule(
                id=expect_string(raw["id"], f"{path}.id"),
                summary=expect_string(raw["summary"], f"{path}.summary"),
                text=expect_string(raw["text"], f"{path}.text"),
                text_hash=expect_string(raw["text_hash"], f"{path}.text_hash"),
                paths=_string_list(raw.get("paths", []), f"{path}.paths"),
                contains_in_file=_contains(raw, "contains_in_file", path),
                contains_in_diff=_contains(raw, "contains_in_diff", path),
                has_command=expect_bool(
                    raw.get("has_command", False), f"{path}.has_command"
                ),
                max_fixes=expect_positive_int(
                    raw.get("max_fixes", 1), f"{path}.max_fixes"
                ),
                hints=_rule_hints(raw.get("hints", {}), f"{path}.hints"),
                source=expect_optional_string(raw.get("source"), f"{path}.source"),
            )
        )
    return tuple(result)


def _contains(raw: dict[str, Any], key: str, path: str) -> tuple[str, ...]:
    return _string_list(raw.get(key, []), f"{path}.{key}")


def _rule_hints(value: Any, path: str) -> RuleHints:
    if not isinstance(value, dict) or not set(value) <= {
        "agent",
        "model",
        "reasoning",
    }:
        raise ValueError(f"{path} must be an object of agent, model, reasoning")
    return RuleHints(
        expect_optional_string(value.get("agent"), f"{path}.agent"),
        expect_optional_string(value.get("model"), f"{path}.model"),
        expect_optional_string(value.get("reasoning"), f"{path}.reasoning"),
    )


def _planned_checks_from_list(value: Any, item_path: str) -> tuple[PlannedCheck, ...]:
    """Decode planned checks; resolved derived checks on records use it too."""
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.checks must be a list")
    result = []
    for index, raw in enumerate(value):
        path = f"{item_path}.checks[{index}]"
        if not isinstance(raw, dict):
            raise ValueError(f"{path} must be an object")
        require_keys(raw, {"id", "source", "summary", "command"}, path)
        command = raw["command"]
        if not isinstance(command, dict):
            raise ValueError(f"{path}.command must be an object")
        decoded = actions.get("cli").decode(command)
        if not isinstance(decoded, Commands):  # pragma: no cover - cli contract
            raise ValueError(f"{path}.command is not a command")
        result.append(
            PlannedCheck(
                id=expect_string(raw["id"], f"{path}.id"),
                source=cast(
                    CheckSource,
                    expect_literal(raw["source"], CheckSource, f"{path}.source"),
                ),
                summary=expect_string(raw["summary"], f"{path}.summary"),
                command=decoded,
                paths=_string_list(raw.get("paths", []), f"{path}.paths"),
                contains_in_file=_contains(raw, "contains_in_file", path),
                contains_in_diff=_contains(raw, "contains_in_diff", path),
                on_failure_instruction=expect_optional_string(
                    raw.get("on_failure_instruction"), "check failure instruction"
                ),
                max_fixes=expect_positive_int(
                    raw.get("max_fixes", 1), f"{path}.max_fixes"
                ),
                covers=_string_list(raw.get("covers", []), f"{path}.covers"),
                files=_string_list(raw.get("files", []), f"{path}.files"),
            )
        )
    return tuple(result)


def _provided_variables_from_list(
    value: Any, item_path: str
) -> tuple[ProvidedVariable, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.provide must be a list")
    if not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{item_path}.provide entries must be objects")
    return tuple(
        ProvidedVariable(
            expect_string(item.get("name"), "provided name"),
            expect_optional_string(item.get("description", ""), "provided description")
            or "",
            expect_bool(item.get("conditional", False), "provided conditional"),
        )
        for item in value
    )


def _choices_from_list(value: Any, item_path: str) -> tuple[ChoiceDefinition, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.choices must be a list")
    if not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{item_path}.choices entries must be objects")
    return tuple(
        ChoiceDefinition(
            expect_string(item.get("label"), "choice label"),
            expect_optional_string(item.get("description", ""), "choice description")
            or "",
        )
        for item in value
    )


def _document_updates_from_list(
    value: Any, item_path: str
) -> tuple[DocumentUpdate, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.update_document must be a list")
    if not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{item_path}.update_document entries must be objects")
    return tuple(
        DocumentUpdate(
            expect_string(item.get("name"), "document update name"),
            expect_optional_string(item.get("instruction", ""), "document instruction")
            or "",
        )
        for item in value
    )


def _documents_from_list(value: Any) -> tuple[DocumentDefinition, ...]:
    if not isinstance(value, list):
        raise ValueError("plan.documents must be a list")
    if not all(isinstance(item, dict) for item in value):
        raise ValueError("plan.documents entries must be objects")
    return tuple(
        DocumentDefinition(
            expect_string(item.get("name"), "document name"),
            expect_optional_string(item.get("description", ""), "document description")
            or "",
            cast(
                DocumentScope,
                expect_literal(
                    item.get("scope", "task"), DocumentScope, "document scope"
                ),
            ),
            path=expect_optional_string(item.get("path"), "document path"),
        )
        for item in value
    )


def _saved_metadata_from_list(value: Any, item_path: str) -> tuple[SavedMetadata, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.save_metadata must be a list")
    if not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{item_path}.save_metadata entries must be objects")
    return tuple(
        SavedMetadata(
            expect_string(item.get("name"), "saved metadata name"),
            expect_string(item.get("key"), "saved metadata key"),
            expect_optional_string(
                item.get("description", ""), "saved metadata description"
            )
            or "",
            _metadata_scope(item.get("scope", "task")),
            append=expect_bool(item.get("append", False), "saved metadata append"),
            source=expect_optional_string(item.get("source"), "saved metadata source"),
        )
        for item in value
    )


def _item_field_updates_from_list(
    value: Any, item_path: str
) -> tuple[ItemFieldUpdate, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{item_path}.update_item must be a list")
    if not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{item_path}.update_item entries must be objects")
    return tuple(
        ItemFieldUpdate(
            expect_string(item.get("name"), "item field name"),
            expect_optional_string(item.get("description", ""), "item field text")
            or "",
        )
        for item in value
    )


def _optional_positive_int(value: Any, context: str) -> int | None:
    if value is None:
        return None
    if not is_positive_int(value):
        raise ValueError(f"{context} must be a positive integer or null")
    return int(value)


def _string_list(value: Any, context: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{context} must be a list of strings")
    return tuple(value)


def _positive_int_list(value: Any, context: str) -> tuple[int, ...]:
    if not isinstance(value, list) or not all(is_positive_int(item) for item in value):
        raise ValueError(f"{context} must be positive integers")
    return tuple(value)


def _plan_item_owner(value: Any) -> PlanItemOwner:
    return cast(PlanItemOwner, expect_literal(value, PlanItemOwner, "plan item owner"))


def _execution_kind(value: Any) -> ExecutionKind:
    return cast(
        ExecutionKind, expect_literal(value, ExecutionKind, "plan item execution")
    )


def _metadata_scope(value: Any) -> MetadataScope:
    return cast(
        MetadataScope, expect_literal(value, MetadataScope, "saved metadata scope")
    )


def _plan_item_phase(value: Any) -> PlanItemPhase:
    return cast(PlanItemPhase, expect_literal(value, PlanItemPhase, "plan item phase"))


def _workdir(value: Any) -> Workdir:
    return cast(Workdir, expect_literal(value, Workdir, "workdir"))


def _item_operation(value: Any) -> ItemOperation | None:
    if value is None:
        return None
    return cast(ItemOperation, expect_literal(value, ItemOperation, "item operation"))


def _child_operation(value: Any) -> ChildOperation | None:
    if value is None:
        return None
    return cast(
        ChildOperation, expect_literal(value, ChildOperation, "child operation")
    )
