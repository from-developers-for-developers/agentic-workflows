# SPDX-License-Identifier: GPL-3.0-or-later
"""Compile normalized workflow definitions into a flat, inspectable plan."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path

from ww.actions import (
    Commands,
    DefinedAction,
    Extension,
    PlannedAction,
    Prompt,
    actions,
)
from ww.agents import AgentDiscovery, AgentRegistry, HeadlessLauncher, Transport
from ww.config.rules import rule_source
from ww.contracts import (
    ExecutionKind,
    HookPhase,
    PlanItemKind,
    PlanItemOwner,
    PlanItemPhase,
    StepRole,
)
from ww.control import child_workflow, workflow_transition
from ww.debug_reports import abandon_report_items, debug_item
from ww.errors import ConfigurationError
from ww.extensions import ExtensionRegistry, is_extension_reference
from ww.interpolation import dependencies, interpolate
from ww.operations import PlanOperation, WorkflowHandoff
from ww.project_config import ProjectConfig
from ww.run_reports import summary_prompt, summary_variables
from ww.variables import (
    CHILD_FIELD_PREFIX,
    CHILD_VALUE_NAMES,
    CHILD_VALUE_PREFIX,
    CHOICES,
    CORE_VARIABLE_NAMES,
    DOCUMENTS_PREFIX,
    child_value_name,
    compile_variable_values,
    validate_item_references,
)
from ww.workflow_config import (
    FIX_RULE_VIOLATIONS,
    FIX_RULE_VIOLATIONS_PROMPT,
    INIT_STEP_NAME,
    HandlerDefinition,
    HookDefinition,
    ProvidedVariable,
    RuleDefinition,
    RuleGroupRef,
    StepDefinition,
    WorkflowConfiguration,
    WorkflowDefinition,
    binds_task_identity,
    step_paths,
)
from ww.workflow_validation import implicit_init_step, validate_configuration
from ww.workspace import Workdir, relative_workspace

from .actions import ActionResolver
from .constructs import (
    EMPTY_ITEM_ANNOTATIONS,
    ConstructPlannerRegistry,
    ItemAnnotations,
    LeafRequest,
    PlanningContext,
    PlanningScope,
    builtin_construct_planners,
    normalize_construct,
    step_annotations,
)
from .gotos import planned_gotos
from .models import (
    ParallelBranch,
    PlanItem,
    PlannedCheck,
    PlannedMode,
    PlannedRule,
    WorkflowPlan,
    number_step_paths,
)


@dataclass(frozen=True)
class ExecutionHints:
    """The worker shape a step requests: agent, model, reasoning, and profile.

    Every field is inherited along the same chain, workflow, then each
    enclosing step, then the step itself, so a parent step
    can set the profile for its whole body.  ``workdir`` follows the same
    chain, but only steps declare it: a hook chooses its own directory.
    """

    agent: str
    model: str = "auto"
    reasoning: str = "auto"
    profile: str | None = None
    profile_description: str | None = None
    workdir: Workdir = "task"
    # Who performs the steps below: inherited like the profile.
    role: StepRole = "worker"
    # Whether their performer may spawn subagents, inherited the same way.
    subagents: bool = True
    # How ``agent`` runs; it is set and inherited together with the agent.
    run: Transport = "session"

    @classmethod
    def builtin(cls, agent: str, settings: dict[str, str]) -> ExecutionHints:
        """The worker shape of a built-in step from its model/reasoning request."""
        return cls(agent, settings["model"], settings["reasoning"])

    def overlay(self, value: HandlerDefinition | WorkflowDefinition) -> ExecutionHints:
        agent, run = self.agent, self.run
        if value.agent is not None:
            agent, run = value.agent, value.run or "session"
        model = self.model
        reasoning = self.reasoning
        if value.model is not None:
            if value.reasoning is None and value.model != model:
                reasoning = "auto"
            model = value.model
        if value.reasoning is not None:
            reasoning = value.reasoning
        profile, profile_description = self.profile, self.profile_description
        workdir = self.workdir
        # Hooks, handlers, and modes cannot declare profiles.
        if isinstance(value, StepDefinition | WorkflowDefinition):
            if value.profile is not None:
                profile = value.profile
            if value.profile_description is not None:
                profile_description = value.profile_description
        if isinstance(value, StepDefinition) and value.workdir is not None:
            workdir = value.workdir
        role, subagents = self.role, self.subagents
        if isinstance(value, StepDefinition | WorkflowDefinition):
            if value.role:
                role = value.role
            if value.subagents is not None:
                subagents = value.subagents
        return ExecutionHints(
            agent,
            model,
            reasoning,
            profile,
            profile_description,
            workdir,
            role,
            subagents,
            run,
        )


@dataclass(frozen=True)
class PlanCompilationOptions:
    """Context-dependent choices applied while producing the final plan.

    ``task_id`` makes that ID authoritative and removes it from agent-provided
    values. ``completed_bootstrap_step`` omits an identity action that already
    ran before the durable task was created, while retaining normal start hooks.
    Keeping both transformations here gives ``plan`` and ``start`` one plan
    interpretation instead of service-only rewriting.
    """

    task_id: str | None = None
    completed_bootstrap_step: str | None = None
    # The configured project the run works in; extension items working there
    # freeze that project's settings instead of the root's.
    project: str | None = None
    # The modes selected for the run; ``None`` takes the workflow's defaults.
    modes: tuple[str, ...] | None = None


@dataclass(frozen=True)
class _CompilerPlanningContext(PlanningContext):
    """Compiler-private implementation of the construct planning primitives."""

    scope: PlanningScope
    _compile: Callable[[tuple[StepDefinition, ...], PlanningScope], tuple[str, ...]]
    _compile_region: Callable[
        [tuple[StepDefinition, ...], PlanningScope, ItemAnnotations], tuple[str, ...]
    ]
    _emit_leaf: Callable[[LeafRequest], tuple[str, ...]]

    def derive_scope(
        self,
        *,
        parent: str,
        parent_ancestors: tuple[str, ...],
        child_template: bool | None = None,
    ) -> PlanningScope:
        return replace(
            self.scope,
            parent=parent,
            ancestors=parent_ancestors,
            child_template=(
                self.scope.child_template if child_template is None else child_template
            ),
        )

    def compile_steps(
        self, steps: tuple[StepDefinition, ...], scope: PlanningScope
    ) -> tuple[str, ...]:
        return self._compile(steps, scope)

    def compile_scoped_region(
        self,
        steps: tuple[StepDefinition, ...],
        scope: PlanningScope,
        annotations: ItemAnnotations,
    ) -> tuple[str, ...]:
        return self._compile_region(steps, scope, annotations)

    def emit_leaf(self, request: LeafRequest) -> tuple[str, ...]:
        return self._emit_leaf(request)


class WorkflowPlanCompiler:
    """Resolve a selected workflow into exactly the actions it will perform."""

    def __init__(
        self,
        configuration: WorkflowConfiguration,
        root: Path,
        agent: str,
        task_id: str | None = None,
        extensions: ExtensionRegistry | None = None,
        options: PlanCompilationOptions | None = None,
        project_config: ProjectConfig | None = None,
        construct_planners: ConstructPlannerRegistry | None = None,
        construct_normalizer: Callable[[StepDefinition], object] = normalize_construct,
    ) -> None:
        self.configuration = validate_configuration(configuration, extensions)
        self.root = root
        self.agent = agent
        if options is not None and task_id is not None and options.task_id != task_id:
            raise ValueError("task_id and compilation options disagree")
        self.options = options or PlanCompilationOptions(task_id=task_id)
        self.task_id = self.options.task_id
        self.extensions = extensions
        self.project_config = project_config or ProjectConfig()
        self.registry = AgentRegistry(self.project_config.agents, extensions)
        host = self.registry.resolve(agent)
        self.discovery = AgentDiscovery(root, host.layout)
        self.available = self.discovery.available()
        self.builtins = compile_variable_values(
            tuple(item.name for item in self.configuration.workflows), self.task_id
        )
        self.actions = ActionResolver(
            self.configuration,
            self.agent,
            self.extensions,
            self.available,
            self.builtins,
            self.options.project,
        )
        self.construct_planners = construct_planners or builtin_construct_planners()
        self.construct_normalizer = construct_normalizer
        # Step paths whose agent item took the step's ``fix`` hooks as checks;
        # those hooks are then not compiled as hook items as well.
        self._checked_steps: set[tuple[str, str]] = set()
        # The run's selected modes, resolved when a workflow is compiled.
        self._selected_modes: tuple[PlannedMode, ...] = ()

    @cached_property
    def _namespace_variables(self) -> tuple[str, ...]:
        """Values configured extensions provide under ``{{ww.<namespace>.*}}``."""
        if self.extensions is None:
            return ()
        return self.extensions.namespace_variables()

    @cached_property
    def _child_variables(self) -> tuple[str, ...]:
        """The exact ``{{ww.child.*}}`` names a per-child stage may read.

        ``{{ww.child.field.<name>}}`` is open-ended and admitted by prefix.
        Every extension namespace value is also offered for the child, as
        ``{{ww.child.<namespace>.<name>}}``.
        """
        return (
            *CHILD_VALUE_NAMES,
            *(child_value_name(name) for name in self._namespace_variables),
        )

    def _check_child_values(
        self,
        handler: HandlerDefinition,
        names: tuple[str, ...],
        step_path: str,
        annotations: ItemAnnotations,
    ) -> None:
        """Only a per-child stage reads ``{{ww.child.*}}``, and only real names.

        The child's extension values (``{{ww.child.git.branch}}``) exist once
        its task does, so a stage before the one that runs the child reads
        only its record: ``id``, ``text``, ``project``, and ``field.*``.
        """
        wanted = [name for name in names if name.startswith(CHILD_VALUE_PREFIX)]
        if not wanted:
            return
        child_stage = annotations.child_stage
        if child_stage is None:
            raise ConfigurationError(
                f"handler {handler.name!r} reads {{{{{wanted[0]}}}}}, which only "
                "a stage under children.steps can read"
            )
        unknown = [
            name
            for name in wanted
            if name not in self._child_variables
            and not name.startswith(CHILD_FIELD_PREFIX)
        ]
        if unknown:
            raise ConfigurationError(
                f"handler {handler.name!r} references unknown child value(s): "
                + ", ".join(sorted(unknown))
            )
        stage = step_path.removeprefix(f"{child_stage}/{{child}}/").split("/")[0]
        extension = [
            name
            for name in wanted
            if name not in CHILD_VALUE_NAMES and not name.startswith(CHILD_FIELD_PREFIX)
        ]
        if extension and stage in annotations.child_before_run:
            raise ConfigurationError(
                f"handler {handler.name!r} in per-child stage {stage!r} reads "
                f"{{{{{extension[0]}}}}}, but that stage runs before the child "
                "task exists; read child extension values only in the stages "
                "after the one that runs the child (ww.child.id, text, project, "
                "and field.* are readable in every stage)"
            )

    def compile(self, workflow_name: str) -> WorkflowPlan:
        try:
            workflow = self.configuration.workflows_by_name[workflow_name]
        except KeyError as error:
            raise ConfigurationError(f"workflow not found: {workflow_name}") from error
        selected = (
            self.options.modes if self.options.modes is not None else workflow.modes
        )
        self._selected_modes = self._resolve_modes(selected)
        effective_steps = (implicit_init_step(), *workflow.steps)
        items: list[PlanItem] = []
        workflow_hints = ExecutionHints(self.agent).overlay(workflow)
        start_values = self._append_hooks(
            items,
            workflow,
            effective_steps[0],
            INIT_STEP_NAME,
            None,
            "before_start_workflow",
            (),
            boundary_hints=workflow_hints,
        )
        available_values = self._compile_steps(
            items,
            workflow,
            effective_steps,
            None,
            start_values,
            parent_hints=workflow_hints,
        )
        # Validation leaves a handoff workflow's transition as its last item.
        transition = (
            items.pop()
            if workflow.hands_off and workflow_transition(items[-1]) is not None
            else None
        )
        terminal_step = effective_steps[-1]
        self._append_hooks(
            items,
            workflow,
            terminal_step,
            terminal_step.name,
            None,
            "before_complete_workflow",
            (),
            available_values,
            boundary_hints=workflow_hints,
        )
        if transition is not None:
            items.append(transition)
        summary_hints = ExecutionHints.builtin(
            self.agent, self.project_config.builtin_settings("workflow_summary")
        )
        assessment = debug_item(self.project_config, workflow.name)
        if not workflow.hands_off and assessment is not None:
            # With ``debug.collect`` on, the session that drove the run, the
            # manager under ``auto``, asks the operator about a debug report
            # before the summary.
            self._append_handler(
                items,
                workflow,
                terminal_step,
                terminal_step.name,
                None,
                "before_complete_workflow",
                "internal",
                assessment,
                (),
                boundary_hints=replace(summary_hints, role="manager"),
                annotations=step_annotations(terminal_step),
            )
        if not workflow.hands_off:
            self._append_handler(
                items,
                workflow,
                terminal_step,
                terminal_step.name,
                None,
                "before_complete_workflow",
                "internal",
                HandlerDefinition(
                    "update-workflow-summary",
                    description=(
                        "Provide a concise summary of this workflow run's "
                        "goal and result."
                    ),
                    action=DefinedAction(
                        "prompt",
                        Prompt(
                            summary_prompt(
                                "Provide a concise summary of this workflow run's "
                                "goal and result.",
                                self.project_config,
                            )
                        ),
                    ),
                    # With ``feedback.collect`` on, the summary also asks for
                    # the workflow's assessment, kept locally as a run report.
                    provide=(
                        ProvidedVariable(
                            "summary",
                            "A short goal/result summary for the task workflow ledger.",
                        ),
                        *summary_variables(self.project_config),
                    ),
                ),
                (),
                summary=True,
                boundary_hints=summary_hints,
                annotations=step_annotations(terminal_step),
            )
        abandon_items: list[PlanItem] = []
        self._append_hooks(
            abandon_items,
            workflow,
            terminal_step,
            terminal_step.name,
            None,
            "before_abandon_workflow",
            (),
            available_values,
            boundary_hints=workflow_hints,
        )
        for item in abandon_items:
            # ww runs these inside the start that abandons the run, where no
            # agent is there to take a step or answer for a value.
            if (
                item.execution != "automatic"
                or item.owner != "ww"
                or item.requires_agent_input
                or item.on_failure == "fix"
                or workflow_transition(item) is not None
                or child_workflow(item) is not None
            ):
                raise ConfigurationError(
                    f"{workflow.name}: before_abandon_workflow hook "
                    f"{item.name!r} must be a command or an extension handler "
                    "that needs no agent and no provided value"
                )
        if not workflow.hands_off:
            # After the hooks, the reports a finished run would collect, asked
            # of the session that drove the run (the manager under ``auto``).
            for report in abandon_report_items(self.project_config, workflow.name):
                self._append_handler(
                    abandon_items,
                    workflow,
                    terminal_step,
                    terminal_step.name,
                    None,
                    "before_abandon_workflow",
                    "internal",
                    report,
                    (),
                    boundary_hints=replace(summary_hints, role="manager"),
                    annotations=step_annotations(terminal_step),
                )
        items = self._mark_child_identity(items)
        items = _resolve_rule_selections(items)
        items = self._verification_templates(workflow, items)
        plan = WorkflowPlan(
            workflow=workflow.name,
            workflow_description=workflow.description,
            agent=self.agent,
            task_id=self.task_id,
            modes=selected,
            handoff=workflow.hands_off,
            items=number_step_paths(tuple(items)),
            documents=self.configuration.documents,
            recommended_next_workflow=workflow.recommended_next_workflow,
            hooks_from=workflow.hooks_from,
            readonly=workflow.readonly,
            readonly_except=workflow.readonly_except,
            abandon_items=number_step_paths(tuple(abandon_items)),
        )
        plan = replace(plan, gotos=planned_gotos(workflow, plan.items))
        from ww.assessment_repeats import validate_repeats

        validate_repeats(plan)
        return self._apply_options(plan)

    def _verification_templates(
        self, workflow: WorkflowDefinition, items: list[PlanItem]
    ) -> list[PlanItem]:
        from ww.plan.gotos import _paths
        from ww.plan.models import VerificationPlan

        definitions = dict(_paths(workflow.steps, None))
        result = []
        for item in items:
            definition = definitions.get(item.step)
            if (
                definition is None
                or item.phase != "step"
                or item.owner != "agent"
                or not item.rules
            ):
                if (
                    definition is not None
                    and definition.verification is not None
                    and item.phase == "step"
                    and item.owner != "agent"
                ):
                    raise ConfigurationError(
                        f"{item.step}.verification requires an agent step"
                    )
                result.append(item)
                continue
            configured = definition.verification
            hints = ExecutionHints(
                item.requested_agent or self.agent,
                item.model or "auto",
                item.reasoning or "auto",
                item.profile,
                definition.profile_description,
                item.workdir,
                "worker",
                item.subagents,
            )

            def compile_template(
                step: StepDefinition,
                name: str,
                *,
                item: PlanItem = item,
                hints: ExecutionHints = hints,
            ) -> tuple[PlanItem, ...]:
                compiled: list[PlanItem] = []
                available = tuple(
                    dict.fromkeys(
                        variable
                        for prior in items
                        if prior.position <= item.position
                        for variable in (
                            *(value.name for value in prior.provide),
                            *prior.outputs,
                        )
                    )
                )
                self._compile_steps(
                    compiled,
                    workflow,
                    (replace(step, name=name, role=None),),
                    item.step,
                    available,
                    parent_ancestors=item.ancestors,
                    parent_hints=hints,
                    annotations=ItemAnnotations(item_context=item.item_context),
                )
                return tuple(
                    replace(entry, name=step.name)
                    if entry.phase == "step" and entry.step == f"{item.step}/{name}"
                    else entry
                    for entry in compiled
                )

            repair = (
                configured.on_failure
                if configured is not None and configured.on_failure is not None
                else StepDefinition(
                    FIX_RULE_VIOLATIONS,
                    description=FIX_RULE_VIOLATIONS_PROMPT,
                    action=DefinedAction("prompt", Prompt(FIX_RULE_VIOLATIONS_PROMPT)),
                )
            )
            verifier = (
                compile_template(configured.verifier, "__verification")
                if configured is not None
                else ()
            )
            failure = (
                ()
                if configured is not None and configured.goto is not None
                else compile_template(repair, "__verification_fix")
            )
            result.append(
                replace(
                    item,
                    verification_plan=VerificationPlan(
                        verifier,
                        failure,
                        configured.goto.target
                        if configured and configured.goto
                        else None,
                        configured.goto.detail
                        if configured and configured.goto
                        else None,
                    ),
                )
            )
        return result

    def _mark_child_identity(self, items: list[PlanItem]) -> list[PlanItem]:
        """Flag the children collection when the child workflow binds its ID."""
        target = next(
            (
                coordinator.workflow
                for coordinator in map(child_workflow, items)
                if coordinator is not None
            ),
            None,
        )
        if target is None:
            return items
        child = self.configuration.workflows_by_name.get(target)
        if child is None or not binds_task_identity(child):
            return items
        return [
            replace(item, child_identity=True)
            if item.child_operation == "collect"
            else item
            for item in items
        ]

    def _apply_options(self, plan: WorkflowPlan) -> WorkflowPlan:
        completed = self.options.completed_bootstrap_step
        if completed is not None:
            if self.options.task_id is None:
                raise ConfigurationError(
                    "a completed bootstrap step requires an authoritative task ID"
                )
            if not any(
                item.step == completed and item.phase == "step" for item in plan.items
            ):
                raise ConfigurationError(
                    f"completed bootstrap step not found in plan: {completed}"
                )
        retained = tuple(
            item
            for item in plan.items
            if completed is None
            or item.step != completed
            or item.phase == "before_start_workflow"
        )
        if self.options.task_id is not None:
            without_task_id = []
            for item in retained:
                provide = tuple(
                    value for value in item.provide if value.name != "task_id"
                )
                without_task_id.append(
                    replace(
                        item,
                        provide=provide,
                        requires_agent_input=(
                            item.execution == "automatic" and bool(provide)
                        ),
                    )
                )
            retained = tuple(without_task_id)
        return replace(
            plan,
            items=tuple(
                replace(item, position=index) for index, item in enumerate(retained, 1)
            ),
        )

    def _compile_steps(
        self,
        items: list[PlanItem],
        workflow: WorkflowDefinition,
        steps: tuple[StepDefinition, ...],
        parent: str | None,
        available_values: tuple[str, ...],
        child_template: bool = False,
        parent_ancestors: tuple[str, ...] = (),
        parent_hints: ExecutionHints | None = None,
        annotations: ItemAnnotations = EMPTY_ITEM_ANNOTATIONS,
    ) -> tuple[str, ...]:
        """Flatten a recursive step tree while retaining each logical lifecycle."""
        values = available_values
        for step in steps:
            inherited_hints = parent_hints or ExecutionHints(self.agent).overlay(
                workflow
            )
            step_hints = inherited_hints.overlay(step)
            action_hints = step_hints
            if step.name == INIT_STEP_NAME:
                settings = self.project_config.builtin_settings("init")
                action_hints = ExecutionHints.builtin(self.agent, settings)
            path = f"{parent}/{step.name}" if parent else step.name
            ancestors = (*parent_ancestors, parent) if parent else ()
            step_annotations = annotations
            if step.items is not None:
                step_annotations = replace(annotations, item_context=path)
            scope = PlanningScope(
                workflow,
                step,
                path,
                parent,
                ancestors,
                values,
                child_template,
                step_annotations,
            )
            values = (
                *values,
                *self._append_hooks(
                    items,
                    workflow,
                    step,
                    path,
                    parent,
                    "before_start",
                    values,
                    child_template=child_template,
                    ancestors=ancestors,
                    boundary_hints=step_hints,
                    annotations=step_annotations,
                ),
            )
            scope = replace(scope, available_values=values)

            def compile_nested(
                nested_steps: tuple[StepDefinition, ...],
                nested_scope: PlanningScope,
                current_hints: ExecutionHints = step_hints,
            ) -> tuple[str, ...]:
                return self._compile_steps(
                    items,
                    workflow,
                    nested_steps,
                    nested_scope.parent,
                    nested_scope.available_values,
                    nested_scope.child_template,
                    parent_ancestors=nested_scope.ancestors,
                    parent_hints=current_hints,
                    annotations=nested_scope.annotations,
                )

            def compile_region(
                nested_steps: tuple[StepDefinition, ...],
                nested_scope: PlanningScope,
                region_annotations: ItemAnnotations,
                current_step: StepDefinition = step,
                current_hints: ExecutionHints = step_hints,
            ) -> tuple[str, ...]:
                start = len(items)
                # A region's own tags replace the scope's, except that an
                # outcome inside an items context keeps the context's
                # ``item_context`` annotation.
                result = compile_nested(
                    nested_steps,
                    replace(
                        nested_scope,
                        annotations=replace(
                            region_annotations,
                            item_context=nested_scope.annotations.item_context,
                        ),
                    ),
                    current_hints=(
                        replace(current_hints, role="worker")
                        if current_step.repeat_until is not None
                        and region_annotations.assessment_parent is not None
                        else current_hints
                    ),
                )
                for index in range(start, len(items)):
                    items[index] = _with_annotations(items[index], region_annotations)
                return result

            def emit_leaf(
                request: LeafRequest,
                current_step: StepDefinition = step,
                current_path: str = path,
                current_scope: PlanningScope = scope,
                current_ancestors: tuple[str, ...] = ancestors,
                current_action_hints: ExecutionHints = action_hints,
                current_child_template: bool = child_template,
                current_annotations: ItemAnnotations = step_annotations,
            ) -> tuple[str, ...]:
                return self._append_handler(
                    items,
                    workflow,
                    current_step,
                    current_path,
                    parent,
                    "step",
                    "step",
                    request.reference,
                    current_scope.available_values,
                    child_template=current_child_template,
                    ancestors=current_ancestors,
                    boundary_hints=current_action_hints,
                    action_override=request.action,
                    annotations=_merge_annotations(
                        current_annotations, request.annotations
                    ),
                )

            context = _CompilerPlanningContext(
                scope,
                compile_nested,
                compile_region,
                emit_leaf,
            )
            work_step = (
                replace(
                    step,
                    assessment_question=None,
                    assessment_outcomes=(),
                    repeat_until=None,
                )
                if step.assessment_attached
                else step
            )
            work_start = len(items)
            expansion = self.construct_planners.expand(
                self.construct_normalizer(work_step), context
            )
            if step.assessment_attached:
                assessment_values = (
                    expansion.available_values
                    if expansion.available_values is not None
                    else (*values, *expansion.outputs)
                )
                assessment_prompt = self.actions._interpolate(
                    step.assessment_question or "",
                    {
                        *CORE_VARIABLE_NAMES,
                        *assessment_values,
                        *(value.name for value in step.provide),
                        *self._namespace_variables,
                        *(
                            f"{DOCUMENTS_PREFIX}{document.name}"
                            for document in self.configuration.documents
                        ),
                        *(
                            self._child_variables
                            if step_annotations.child_stage is not None
                            else ()
                        ),
                    },
                )
                validate_item_references(
                    assessment_prompt, step_annotations.item_context
                )
                # Reuse the final agent action in this logical step so its
                # description and assessment share one assignment/session.
                # Commands and groups need a final agent decision of their own.
                if (
                    len(items) == work_start
                    or items[-1].step != path
                    or items[-1].owner != "agent"
                ):
                    assessment = HandlerDefinition(
                        name=step.name,
                        description=step.assessment_question or "",
                        action=DefinedAction(
                            "prompt", Prompt(step.assessment_question or "")
                        ),
                    )
                    self._append_handler(
                        items,
                        workflow,
                        step,
                        path,
                        parent,
                        "step",
                        "assessment",
                        assessment,
                        assessment_values,
                        child_template=child_template,
                        ancestors=ancestors,
                        boundary_hints=step_hints,
                        annotations=step_annotations,
                    )
                items[-1] = replace(
                    items[-1],
                    assessment_question=assessment_prompt,
                    assessment_attached=True,
                    repeat_until=step.repeat_until,
                    assessment_outcomes=tuple(
                        outcome.name for outcome in step.assessment_outcomes
                    ),
                    assessment_stops=tuple(
                        outcome.name
                        for outcome in step.assessment_outcomes
                        if outcome.stop_workflow
                    ),
                )
                outcome_scope = replace(
                    context.derive_scope(parent=path, parent_ancestors=ancestors),
                    available_values=(
                        *assessment_values,
                        *(value.name for value in step.provide),
                    ),
                )
                for outcome in step.assessment_outcomes:
                    if not outcome.runs_nothing:
                        context.compile_scoped_region(
                            (outcome,),
                            outcome_scope,
                            ItemAnnotations(
                                assessment_parent=path, assessment_outcome=outcome.name
                            ),
                        )
            expanded_values = (
                expansion.available_values
                if expansion.available_values is not None
                else (*values, *expansion.outputs)
            )
            available_after = (
                *expanded_values,
                *(item.name for item in step.provide),
            )
            available_after = (
                *available_after,
                *self._append_hooks(
                    items,
                    workflow,
                    step,
                    path,
                    parent,
                    "before_complete",
                    (),
                    available_after,
                    child_template=child_template,
                    ancestors=ancestors,
                    boundary_hints=step_hints,
                    annotations=step_annotations,
                ),
            )
            if step.select_rules_for:
                self._append_rule_selection(
                    items,
                    workflow,
                    step,
                    path,
                    parent,
                    available_after,
                    ancestors=ancestors,
                    boundary_hints=step_hints,
                    annotations=step_annotations,
                )
            available_after = (
                *available_after,
                *self._append_hooks(
                    items,
                    workflow,
                    step,
                    path,
                    parent,
                    "after_complete",
                    (),
                    available_after,
                    child_template=child_template,
                    ancestors=ancestors,
                    boundary_hints=step_hints,
                    annotations=step_annotations,
                ),
            )
            if step.items is not None or (step.child_steps and step.update_item):
                boundary = StepDefinition(
                    name=step.name,
                    description="Complete the collection bookkeeping.",
                    artifact=False,
                    update_item=step.update_item if step.child_steps else (),
                )
                self._append_handler(
                    items,
                    workflow,
                    boundary,
                    path,
                    parent,
                    "after_complete",
                    "items-boundary",
                    boundary,
                    available_after,
                    child_template=child_template,
                    ancestors=ancestors,
                    boundary_hints=step_hints,
                    annotations=replace(
                        step_annotations,
                        item_operation=(
                            "complete_collection"
                            if step.items is not None
                            else "save_fields"
                        ),
                    ),
                )
            if step.rules and (workflow.name, path) not in self._checked_steps:
                raise ConfigurationError(
                    f"step {step.name!r} in workflow {workflow.name!r} declares "
                    "rules, but has no agent work of its own to deliver them to"
                )
            values = available_after
        return values

    def _append_rule_selection(
        self,
        items: list[PlanItem],
        workflow: WorkflowDefinition,
        step: StepDefinition,
        step_path: str,
        parent: str | None,
        available_variables: tuple[str, ...],
        *,
        ancestors: tuple[str, ...],
        boundary_hints: ExecutionHints,
        annotations: ItemAnnotations,
    ) -> None:
        """The item in which the step's worker, its own work done, chooses the
        rules of the steps its ``select_rules_for`` names, and in a readonly
        run the files they check.

        It follows the step's ``before_complete`` hooks with the step's own
        worker settings, so the same assignment carries on into it. Its
        ``selects_rules_for`` holds the names until the plan is complete,
        when ``_resolve_rule_selections`` turns them into the steps they name.
        """
        label = f"{workflow.name}/{step_path}.select_rules_for"
        if (workflow.name, step_path) not in self._checked_steps:
            raise ConfigurationError(
                f"{label}: the step has no agent work of its own to choose with"
            )
        if workflow.readonly:
            text = (
                f"Choose the rules that {_step_names(step.select_rules_for)} "
                "will check: this run is readonly, so each checks only the "
                "rules you select, checked ones included, and reports what "
                "breaks them. They apply to the branch's changes, committed "
                "and uncommitted; to check existing files instead, each "
                "whole, add one `--select-files <step>=<glob>,<glob>` per step "
                "naming them. List the candidates with `{{ww.executable}} "
                "rules candidates {{ww.task.id}}`; read one in full with "
                "`{{ww.executable}} rule {{ww.task.id}} <id>`. Complete with "
                "one `--select-rules` per step and, as the artifact, a line "
                "on why."
            )
        else:
            text = (
                f"Choose the rules that {_step_names(step.select_rules_for)} "
                "will get: each is given, and verified against, only the rules "
                "you select, checked ones included, so keep every rule its "
                "work could touch. A left-out rule without a check whose files "
                "the change still reaches is judged anyway. List the "
                "candidates with `{{ww.executable}} rules candidates "
                "{{ww.task.id}}`; read one in full with `{{ww.executable}} rule "
                "{{ww.task.id}} <id>`. Complete with one `--select-rules` per "
                "step and, as the artifact, a line on why."
            )
        self._append_handler(
            items,
            workflow,
            step,
            step_path,
            parent,
            "after_complete",
            "select-rules",
            HandlerDefinition(
                "select-rules",
                description=text,
                action=DefinedAction("prompt", Prompt(text)),
            ),
            available_variables,
            ancestors=ancestors,
            boundary_hints=boundary_hints,
            annotations=annotations,
        )
        items[-1] = replace(items[-1], selects_rules_for=step.select_rules_for)

    def _append_hooks(
        self,
        items: list[PlanItem],
        workflow: WorkflowDefinition,
        step: StepDefinition,
        step_path: str,
        parent: str | None,
        phase: HookPhase,
        before_variables: tuple[str, ...],
        after_variables: tuple[str, ...] = (),
        child_template: bool = False,
        ancestors: tuple[str, ...] = (),
        boundary_hints: ExecutionHints | None = None,
        annotations: ItemAnnotations = EMPTY_ITEM_ANNOTATIONS,
    ) -> tuple[str, ...]:
        available = (
            before_variables
            if phase in {"before_start_workflow", "before_start"}
            else after_variables
        )
        hooks = (
            *(hook for hook in self.configuration.global_hooks if hook.phase == phase),
            *(hook for hook in workflow.hooks if hook.phase == phase),
            *(hook for hook in step.hooks if hook.phase == phase),
        )
        hook_annotations = _merge_annotations(annotations, step_annotations(step))
        produced: list[str] = []
        for hook in self._expanded_hooks(hooks):
            applies = hook.applies_in(
                workflow,
                step.name,
                step_path,
                _logical_step_paths(workflow.steps),
            )
            if (
                applies
                and hook.on_failure == "fix"
                and (workflow.name, step_path) in self._checked_steps
            ):
                # Compiled into the step's checks instead.
                continue
            if applies:
                output_names = self._append_handler(
                    items,
                    workflow,
                    step,
                    step_path,
                    parent,
                    phase,
                    hook.scope,
                    replace(hook.handler, on_failure=hook.on_failure),
                    (*available, *produced),
                    child_template=child_template,
                    ancestors=ancestors,
                    boundary_hints=boundary_hints,
                    annotations=hook_annotations,
                )
                produced.extend(output_names)
        return tuple(produced)

    def _append_handler(
        self,
        items: list[PlanItem],
        workflow: WorkflowDefinition,
        step: StepDefinition,
        step_path: str,
        parent: str | None,
        phase: PlanItemPhase,
        source: str,
        reference: HandlerDefinition,
        available_variables: tuple[str, ...],
        summary: bool = False,
        child_template: bool = False,
        ancestors: tuple[str, ...] = (),
        boundary_hints: ExecutionHints | None = None,
        action_override: DefinedAction | None = None,
        annotations: ItemAnnotations = EMPTY_ITEM_ANNOTATIONS,
    ) -> tuple[str, ...]:
        handler, registered_name, definition = self.actions._handler(
            reference,
            resolve_reference=(
                phase != "step" or is_extension_reference(reference.name)
            ),
        )
        if workflow.readonly and self._writes(handler):
            if phase == "step":
                raise ConfigurationError(
                    f"workflow {workflow.name!r} is readonly, but its step "
                    f"{step_path!r} runs {reference.name!r}, which writes"
                )
            # A readonly run changes nothing: a hook that would create a
            # branch or a worktree, or commit, is left out of its plan.
            return ()
        if handler.handlers:
            produced: list[str] = []
            for member in self.actions.automatic_members(handler):
                member_hints = (
                    boundary_hints
                    or ExecutionHints(self.agent).overlay(workflow).overlay(step)
                ).overlay(member)
                produced.extend(
                    self._append_handler(
                        items,
                        workflow,
                        step,
                        step_path,
                        parent,
                        phase,
                        source,
                        member,
                        (*available_variables, *produced),
                        summary=summary,
                        child_template=child_template,
                        ancestors=ancestors,
                        boundary_hints=member_hints,
                        annotations=annotations,
                    )
                )
            return tuple(produced)
        hints = boundary_hints or ExecutionHints(self.agent).overlay(workflow).overlay(
            step
        )
        if phase != "step" and definition is not None:
            hints = hints.overlay(definition)
        if phase != "step":
            hints = hints.overlay(reference)
        profile, profile_instruction, profile_path = (
            self._resolve_profile(hints.profile, hints.profile_description)
            if source in {"step", "assessment"} and step.name != INIT_STEP_NAME
            else (None, None, None)
        )
        # A step inherits its directory along the step chain; a hook works in
        # the one it or the handler it names declares, else the task's.
        workdir: Workdir = (
            hints.workdir
            if phase == "step"
            else reference.workdir
            or (definition.workdir if definition is not None else None)
            or "task"
        )
        # A hook of a step the manager performs is the manager's too, and the
        # manager launches a parallel group's branches.
        role: StepRole = (
            "manager"
            if hints.role == "manager"
            or (phase == "step" and (step.interactive or step.parallel))
            else "worker"
        )
        parallel = phase == "step" and source == "step" and step.parallel
        if parallel and not hints.subagents:
            raise ConfigurationError(
                f"step {step_path!r} in workflow {workflow.name!r} is parallel, "
                "but subagents: false forbids the subagents its branches run in"
            )
        # The branches inherit the group's worker shape, not the manager's.
        # The step's own worker shape, before a manager's step drops it.
        branch_hints = hints
        local = phase == "step" and role == "manager"
        if local:
            # An explicitly local step, or a conversation with the operator
            # that only the talking session can hold, has no worker shape;
            # whether its performer may spawn subagents still holds.
            hints = ExecutionHints(self.agent, subagents=hints.subagents)
            profile, profile_instruction, profile_path = (None, None, None)
        operation = handler.operation
        action: DefinedAction | None = None
        owner: PlanItemOwner
        execution: ExecutionKind
        if operation is not None:
            if action_override is not None:
                raise ConfigurationError(
                    "a plan item cannot combine action and core operation"
                )
            kind, owner, execution = (
                operation.kind,
                operation.owner,
                operation.execution,
            )
        else:
            kind, owner, action = self.actions._resolve(handler)
            if action_override is not None:
                kind = action_override.identifier
                owner = actions.get(kind).owner
                action = action_override
            execution = _execution_kind(kind)
        if (
            phase == "step"
            and step.role is not None
            and owner != "agent"
            and not step.assessment_attached
        ):
            raise ConfigurationError(
                f"step {step.name!r} sets role, but ww runs it: role applies to "
                "agent steps only"
            )
        if handler.save_metadata and owner != "agent" and kind != "cli":
            raise ConfigurationError(
                f"handler {handler.name!r} can save metadata only when agent-owned "
                "or using a shell or argv handler"
            )
        if handler.update_document and owner != "agent":
            raise ConfigurationError(
                f"handler {handler.name!r} can update documents only when agent-owned"
            )
        if handler.update_item and owner != "agent" and kind != "cli":
            raise ConfigurationError(
                f"handler {handler.name!r} can save item fields only when "
                "agent-owned or using a shell or argv handler"
            )
        allowed = {
            *CORE_VARIABLE_NAMES,
            *available_variables,
            *(item.name for item in handler.provide),
            *(
                f"{DOCUMENTS_PREFIX}{document.name}"
                for document in self.configuration.documents
            ),
            *self._namespace_variables,
            *(self._child_variables if annotations.child_stage is not None else ()),
        }
        choice_value = json.dumps(
            [choice.label for choice in step.choices], ensure_ascii=False
        )
        provided = tuple(
            replace(
                value,
                description=interpolate(value.description, {CHOICES: choice_value}),
            )
            for value in handler.provide
        )
        if isinstance(operation, WorkflowHandoff):
            operation = WorkflowHandoff(
                self.actions._interpolate(operation.target, allowed)
            )
        prompt_texts: tuple[str, ...] = (
            handler.description,
            handler.on_failure_instruction or "",
            profile_instruction or "",
        )
        if profile_path is not None:
            prompt_texts += ((self.root / profile_path).read_text(),)
        for text in prompt_texts:
            validate_item_references(text, annotations.item_context)
        if action is not None:
            for text in actions.get(action.identifier).templates(action.payload):
                validate_item_references(
                    text, annotations.item_context, machine=owner == "ww"
                )
        if operation is not None and isinstance(operation, WorkflowHandoff):
            validate_item_references(
                operation.target, annotations.item_context, machine=True
            )
        compiled_operation: PlanOperation
        if operation is not None:
            compiled_operation = operation
        else:
            assert action is not None
            planned_payload = self.actions.plan_action(action, allowed, workdir)
            compiled_operation = PlannedAction(kind, planned_payload)
        if (
            handler.on_failure == "fix" or handler.on_failure_instruction is not None
        ) and kind != "cli":
            raise ConfigurationError(
                f"handler {handler.name!r}: on_failure repair requires "
                "a command handler using shell/argv"
            )
        failure_instruction = (
            self.actions._interpolate(handler.on_failure_instruction, allowed)
            if handler.on_failure_instruction is not None
            else None
        )
        description = (
            self.actions._interpolate(handler.description, allowed)
            if handler.description
            else ""
        )
        branches = (
            self._parallel_branches(step, branch_hints, allowed) if parallel else ()
        )
        dependency_names = tuple(
            dict.fromkeys(
                name
                for value in (
                    *(branch.description for branch in step.child_steps if parallel),
                    *(
                        actions.get(action.identifier).templates(action.payload)
                        if action is not None
                        else ()
                    ),
                    *(
                        (operation.target,)
                        if isinstance(operation, WorkflowHandoff)
                        else ()
                    ),
                    handler.description,
                    handler.on_failure_instruction,
                    *prompt_texts,
                )
                if value is not None
                for name in dependencies(value)
            )
        )
        self._check_child_values(handler, dependency_names, step_path, annotations)
        rules: tuple[PlannedRule, ...] = ()
        checks: tuple[PlannedCheck, ...] = ()
        modes: tuple[PlannedMode, ...] = ()
        if (
            phase == "step"
            and owner == "agent"
            and not summary
            and step.name != INIT_STEP_NAME
        ):
            rules, checks = self._step_rules(
                workflow, step, step_path, allowed, workdir
            )
            modes = self._step_modes(workflow, step, step_path)
            self._checked_steps.add((workflow.name, step_path))
            # A mode's text is part of the step's prompt, so what it reads is
            # one of the step's dependencies.
            dependency_names = tuple(
                dict.fromkeys(
                    (
                        *dependency_names,
                        *(
                            name
                            for mode in modes
                            for text in mode.description
                            for name in dependencies(text)
                        ),
                    )
                )
            )
        for check in checks:
            for text in actions.get("cli").templates(check.command):
                validate_item_references(text, annotations.item_context, machine=True)
        for mode in modes:
            for text in mode.description:
                validate_item_references(text, annotations.item_context)
        ordinal = (
            sum(
                1
                for item in items
                if item.workflow == workflow.name
                and item.step == step_path
                and item.phase == phase
                and item.source == source
            )
            + 1
        )
        if (
            step.ui
            and phase == "step"
            and (
                annotations.item_context is None
                or annotations.item_operation == "collect"
            )
        ):
            raise ConfigurationError(
                f"{workflow.name}/{step_path}: interactive: page answers the "
                "records of an items context; declare it inside items.steps"
            )
        item_id = f"{workflow.name}:{step_path}:{phase}:{source}:{ordinal}"
        items.append(
            PlanItem(
                id=item_id,
                position=len(items) + 1,
                name=handler.name,
                description=description,
                operation=compiled_operation,
                on_failure=handler.on_failure or "operator",
                on_failure_instruction=failure_instruction,
                max_handler_fixes=self.project_config.limits.fixes,
                owner=owner,
                execution=execution,
                requires_agent_input=execution == "automatic" and bool(provided),
                workflow=workflow.name,
                step=step_path,
                parent=parent,
                phase=phase,
                source=source,
                registered_handler=registered_name,
                provide=provided,
                save_metadata=handler.save_metadata,
                update_document=handler.update_document,
                update_item=handler.update_item,
                outputs=handler.outputs,
                dependencies=dependency_names,
                requested_agent=hints.agent if not local else None,
                requested_model=hints.model if not local else None,
                requested_reasoning=hints.reasoning if not local else None,
                requested_run=self._requested_run(
                    branch_hints,
                    handler.run,
                    f"{workflow.name}/{step_path}",
                    applicable=phase == "step"
                    and owner == "agent"
                    and not local
                    and not step.interactive,
                ),
                role=role,
                subagents=hints.subagents,
                interactive=step.interactive and phase == "step",
                explicit=step.explicit is True and phase == "step",
                learnable=step.learnable and phase == "step",
                read_feature_maps=step.read_feature_maps and phase == "step",
                write_feature_maps=step.write_feature_maps and phase == "step",
                choices=step.choices if phase == "step" else (),
                ui=step.ui and phase == "step",
                # Explicit retained aliases for plan schemas <= 3.
                model=hints.model if not local else None,
                reasoning=hints.reasoning if not local else None,
                profile=profile,
                profile_instruction=profile_instruction,
                profile_path=profile_path,
                workdir=workdir,
                summary=summary,
                item_operation=annotations.item_operation,
                child_template=child_template,
                item_context=annotations.item_context,
                split_instruction=annotations.split_instruction,
                shared_items=annotations.shared_items,
                item_identity=annotations.item_identity,
                item_unique=annotations.item_unique,
                artifact=step.artifact,
                child_operation=annotations.child_operation,
                child_stage=annotations.child_stage,
                ancestors=ancestors,
                artifact_dependencies=(
                    tuple(
                        _artifact_dependency_path(name, ancestors, items)
                        for name in step.artifact_dependencies
                    )
                    if phase == "step"
                    else ()
                ),
                assessment_question=annotations.assessment_question,
                repeat_until=annotations.repeat_until,
                assessment_outcomes=annotations.assessment_outcomes,
                assessment_stops=annotations.assessment_stops,
                assessment_parent=annotations.assessment_parent,
                assessment_outcome=annotations.assessment_outcome,
                rules=rules,
                checks=checks,
                modes=modes,
                parallel_branches=branches,
            )
        )
        if handler.update_item and owner == "ww":
            automatic = items[-1]
            items.append(
                replace(
                    automatic,
                    id=automatic.id + ":item-fields",
                    position=len(items) + 1,
                    name=automatic.name + "-item-fields",
                    description="Record required item fields.",
                    operation=PlannedAction(
                        "prompt", Prompt("Record required item fields.")
                    ),
                    owner="agent",
                    execution="agent_instruction",
                    item_operation="save_fields",
                    source="items-input",
                    provide=(),
                    save_metadata=(),
                    outputs=(),
                    dependencies=(),
                    requires_agent_input=False,
                    artifact=False,
                    checks=(),
                    rules=(),
                    interactive=False,
                )
            )
        return (
            *(item.name for item in handler.provide),
            *handler.outputs,
        )

    def _parallel_branches(
        self, group: StepDefinition, hints: ExecutionHints, allowed: set[str]
    ) -> tuple[ParallelBranch, ...]:
        """Each branch's prompt and the worker shape it inherits from ``group``."""
        result = []
        for branch in group.child_steps:
            shape = hints.overlay(branch)
            profile, instruction, profile_path = self._resolve_profile(
                shape.profile, shape.profile_description
            )
            result.append(
                ParallelBranch(
                    name=branch.name,
                    description=self.actions._interpolate(branch.description, allowed),
                    requested_agent=shape.agent,
                    requested_model=shape.model,
                    requested_reasoning=shape.reasoning,
                    profile=profile,
                    profile_instruction=instruction,
                    profile_path=profile_path,
                    requested_run=self._requested_run(
                        shape,
                        branch.run,
                        f"{group.name}.{branch.name}",
                        applicable=True,
                    ),
                )
            )
        return tuple(result)

    def _requested_run(
        self,
        hints: ExecutionHints,
        declared: Transport | None,
        where: str,
        *,
        applicable: bool,
    ) -> Transport:
        """How the item's agent runs, checked where ww starts it itself.

        Only a worker's agent step can run headless.  Elsewhere a headless
        agent the entry itself names is an error, and one it inherits, such
        as from its workflow, runs in a session.
        """
        if hints.run != "headless":
            return hints.run
        if not applicable:
            if declared == "headless":
                raise ConfigurationError(
                    f"{where}: run: headless needs a step a worker agent performs; "
                    "a manager's or interactive step, a hook, and a step ww runs "
                    "itself cannot run headless"
                )
            return "session"
        agent = self.registry.resolve(hints.agent)
        launcher = agent.launcher("headless")
        if not isinstance(launcher, HeadlessLauncher):
            raise ConfigurationError(
                f"{where}: ww cannot run agent {hints.agent!r} headless; "
                "choose one that runs headless (see `ww agents`) or run: session"
            )
        settings = self.project_config.headless_settings(agent.name)
        errors = [
            finding.message
            for finding in (
                *launcher.selection_findings(
                    hints.model, hints.reasoning, None, settings
                ),
                *launcher.settings_findings(settings),
            )
            if finding.level == "error"
        ]
        if errors:
            raise ConfigurationError(
                f"{where} ({agent.name}, headless): " + "; ".join(errors)
            )
        return "headless"

    def _resolve_modes(self, names: tuple[str, ...]) -> tuple[PlannedMode, ...]:
        """The selected modes by name, with their descriptions frozen."""
        catalog = {mode.name: mode for mode in self.configuration.modes}
        resolved = []
        for name in dict.fromkeys(names):
            mode = catalog.get(name)
            if (
                mode is None
                and self.extensions is not None
                and is_extension_reference(name)
            ):
                mode = self.extensions.mode(name)
            if mode is None:
                raise ConfigurationError(f"unknown mode(s): {name}")
            resolved.append(PlannedMode(mode.name, mode.description))
        return tuple(resolved)

    def _step_modes(
        self, workflow: WorkflowDefinition, step: StepDefinition, step_path: str
    ) -> tuple[PlannedMode, ...]:
        """The modes delivered to one agent step.

        The run's selected modes come first, in their order, then every
        automatic mode whose filters admit the step, in declaration order; a
        mode both selected and automatic is listed once, as selected.
        """
        precise = _logical_step_paths(workflow.steps)
        selected = {mode.name for mode in self._selected_modes}
        automatic = tuple(
            PlannedMode(mode.name, mode.description, automatic=True)
            for mode in self.configuration.modes
            if mode.name not in selected
            and mode.applies_to(workflow.name, step.name, step_path, precise)
        )
        return (*self._selected_modes, *automatic)

    def _step_rules(
        self,
        workflow: WorkflowDefinition,
        step: StepDefinition,
        step_path: str,
        allowed: set[str],
        workdir: Workdir,
    ) -> tuple[tuple[PlannedRule, ...], tuple[PlannedCheck, ...]]:
        """The rules delivered to one agent step and the checks ww runs for it.

        Root groups whose filters admit the step come first, in declaration
        order, then the step's own entries; a group the step names applies
        regardless of its filters. In a readonly workflow, whose rules are
        what it is asked to check, filters admit no group: a step gets only
        the rules it names. The first occurrence of a rule ID wins. Rule
        checks come in rule order, followed by the step's ``fix`` hooks.
        """
        precise = _logical_step_paths(workflow.steps)
        collected: list[RuleDefinition] = [
            rule
            for group in self.configuration.rule_groups
            if not workflow.readonly
            and group.applies_to(workflow.name, step.name, step_path, precise)
            for rule in group.rules
        ]
        for entry in step.rules:
            if isinstance(entry, RuleGroupRef):
                collected.extend(
                    rule
                    for group in self.configuration.referenced_groups(entry)
                    for rule in group.rules
                )
            elif isinstance(entry, RuleDefinition):
                collected.append(entry)
            else:  # pragma: no cover - the parser resolves every entry
                raise AssertionError(f"unresolved step rule {entry.value!r}")
        unique: dict[str, RuleDefinition] = {}
        for rule in collected:
            unique.setdefault(rule.id, rule)
        default_fixes = self.project_config.limits.fixes
        rules = tuple(
            PlannedRule(
                id=rule.id,
                summary=rule.summary,
                text=rule.text,
                text_hash=rule.text_hash,
                paths=rule.paths,
                contains_in_file=rule.contains_in_file,
                contains_in_diff=rule.contains_in_diff,
                has_command=rule.check is not None,
                max_fixes=rule.max_fixes or default_fixes,
                hints=rule.hints,
                source=rule_source(rule.source, self.root),
            )
            for rule in unique.values()
        )
        checks = [
            PlannedCheck(
                id=rule.id,
                source="rule",
                summary=rule.summary,
                command=self._plan_check(rule.check, allowed, workdir, rule.id),
                paths=rule.paths,
                contains_in_file=rule.contains_in_file,
                contains_in_diff=rule.contains_in_diff,
                max_fixes=rule.max_fixes or default_fixes,
                files=rule.check_files,
            )
            for rule in unique.values()
            if rule.check is not None
        ]
        taken = {check.id for check in checks}
        for hook in self._fix_hooks(workflow, step, step_path, precise):
            handler, _, _ = self.actions._handler(hook.handler, resolve_reference=True)
            action = handler.action
            if action is None or action.identifier != "cli" or handler.provide:
                raise ConfigurationError(
                    f"{hook.path or 'hook'}: on_failure: fix requires a command "
                    "handler that asks the agent for no values"
                )
            check_id = _unique_check_id(f"{step.name}/{_hook_label(handler)}", taken)
            taken.add(check_id)
            assert isinstance(action.payload, Commands)
            checks.append(
                PlannedCheck(
                    id=check_id,
                    source="hook",
                    summary=handler.description or handler.name,
                    command=self._plan_check(
                        action.payload, allowed, workdir, check_id
                    ),
                    max_fixes=default_fixes,
                    on_failure_instruction=(
                        self.actions._interpolate(
                            handler.on_failure_instruction, allowed
                        )
                        if handler.on_failure_instruction is not None
                        else None
                    ),
                )
            )
        return rules, tuple(checks)

    def _expanded_hooks(
        self, hooks: tuple[HookDefinition, ...]
    ) -> tuple[HookDefinition, ...]:
        result = []
        for hook in hooks:
            catalog = self.configuration.handlers_by_name.get(hook.handler.name)
            if not hook.handler.handlers and not (
                hook.handler.is_reference and catalog is not None and catalog.handlers
            ):
                result.append(hook)
                continue
            handler, _, _ = self.actions._handler(hook.handler, resolve_reference=True)
            if not handler.handlers:
                result.append(hook)
                continue
            handler = replace(
                handler,
                on_failure=hook.on_failure,
                on_failure_instruction=hook.handler.on_failure_instruction
                or handler.on_failure_instruction,
            )
            result.extend(
                replace(
                    hook, handler=member, on_failure=member.on_failure or "operator"
                )
                for member in self.actions.automatic_members(handler)
            )
        return tuple(result)

    def _writes(self, handler: HandlerDefinition) -> bool:
        """Whether ``handler`` runs an extension handler declared to write."""
        action = handler.action
        if (
            self.extensions is None
            or action is None
            or not isinstance(action.payload, Extension)
        ):
            return False
        return self.extensions.handler(action.payload.reference).writes

    def _fix_hooks(
        self,
        workflow: WorkflowDefinition,
        step: StepDefinition,
        step_path: str,
        precise: frozenset[str],
    ) -> tuple[HookDefinition, ...]:
        """The ``before_complete`` hooks with ``on_failure: fix`` for one step."""
        return tuple(
            hook
            for hook in self._expanded_hooks(
                (
                    *self.configuration.global_hooks,
                    *workflow.hooks,
                    *step.hooks,
                )
            )
            if hook.phase == "before_complete"
            and hook.on_failure == "fix"
            and hook.applies_in(workflow, step.name, step_path, precise)
        )

    def _plan_check(
        self, command: Commands, allowed: set[str], workdir: Workdir, check_id: str
    ) -> Commands:
        try:
            planned = self.actions.plan_action(
                DefinedAction("cli", command), allowed, workdir
            )
        except ConfigurationError as error:
            raise ConfigurationError(f"check {check_id!r}: {error}") from error
        assert isinstance(planned, Commands)
        return planned

    def _resolve_profile(
        self, name: str | None, description: str | None
    ) -> tuple[str | None, str | None, str | None]:
        """Return the profile name, its configured text, and its file.

        A project-local profile file is recorded relative to the project root,
        so a plan compiled on one filesystem prints the right path on another.
        """
        if name is not None:
            profile_path = self.discovery.profile(name)
            if profile_path is not None:
                return name, None, relative_workspace(self.root, profile_path)
        configured = self.configuration.profiles_by_name.get(name) if name else None
        text = description or (configured.description if configured else None)
        if text:
            return name, text, None
        if name:
            return name, f"Use the `{name}` profile.", None
        return None, None, None


def compile_workflow_plan(
    configuration: WorkflowConfiguration,
    root: Path,
    workflow: str,
    agent: str,
    task_id: str | None = None,
    extensions: ExtensionRegistry | None = None,
    options: PlanCompilationOptions | None = None,
    project_config: ProjectConfig | None = None,
) -> WorkflowPlan:
    return WorkflowPlanCompiler(
        configuration, root, agent, task_id, extensions, options, project_config
    ).compile(workflow)


def compile_for_any_agent(
    configuration: WorkflowConfiguration,
    root: Path,
    workflow: str,
    extensions: ExtensionRegistry | None = None,
    project_config: ProjectConfig | None = None,
) -> WorkflowPlan:
    """Compile ``workflow``'s plan as ``start`` would, for no agent in particular.

    A skill may exist for one agent only: the workflow compiles when it
    compiles for any agent the project names, and otherwise fails with the
    first agent's error.
    """
    errors: list[ConfigurationError] = []
    agents = AgentRegistry(
        (project_config or ProjectConfig()).agents, extensions
    ).known()
    for agent in (agent.name for agent in agents):
        try:
            return compile_workflow_plan(
                configuration,
                root,
                workflow,
                agent,
                None,
                extensions,
                PlanCompilationOptions(),
                project_config,
            )
        except ConfigurationError as error:
            errors.append(error)
    raise errors[0]


def _execution_kind(kind: PlanItemKind) -> ExecutionKind:
    return actions.get(kind).execution


def _step_names(names: tuple[str, ...]) -> str:
    return ", ".join(f"`{name}`" for name in names)


def _resolve_rule_selections(items: list[PlanItem]) -> list[PlanItem]:
    """Turn each rule-selection item's step names into plan item IDs.

    A name is a later agent step of the workflow, matched by its path or its
    own name, outside children. A name of a step with substeps
    stands for the agent steps inside it, at any depth, that carry a judged
    rule. Each name must name exactly one step, and the item's text then
    names the steps it chooses for.
    """
    resolved = list(items)
    for index, item in enumerate(items):
        if not item.selects_rules_for:
            continue
        targets = [
            target
            for name in item.selects_rules_for
            for target in rule_selection_targets(items, index, name)
        ]
        label = f"{item.workflow}/{item.step}.select_rules_for"
        if len({target.id for target in targets}) != len(targets):
            raise ConfigurationError(f"{label} names one step twice")
        leaves = tuple(target.step.rsplit("/", 1)[-1] for target in targets)
        if len(set(leaves)) != len(leaves):
            raise ConfigurationError(
                f"{label} chooses for two steps of the same name ("
                + ", ".join(target.step for target in targets)
                + "); name them apart"
            )
        before = _step_names(item.selects_rules_for)
        after = _step_names(leaves)
        operation = item.operation
        if isinstance(operation, PlannedAction) and isinstance(
            operation.payload, Prompt
        ):
            operation = PlannedAction(
                operation.identifier,
                Prompt(operation.payload.text.replace(before, after, 1)),
            )
        resolved[index] = replace(
            item,
            description=item.description.replace(before, after, 1),
            operation=operation,
            selects_rules_for=tuple(target.id for target in targets),
        )
    return resolved


def rule_selection_targets(
    items: list[PlanItem], index: int, name: str
) -> tuple[PlanItem, ...]:
    """The steps one ``select_rules_for`` name of ``items[index]`` stands for.

    A later agent step matched by its path or its own name, or else the agent
    steps with a rule inside the one later step with substeps so named.
    """
    item = items[index]
    label = f"{item.workflow}/{item.step}.select_rules_for"
    later = [
        entry
        for entry in items[index + 1 :]
        if entry.phase == "step"
        and entry.owner == "agent"
        and not entry.summary
        and entry.verifies is None
        and entry.step != item.step
    ]
    found = [entry for entry in later if name in _names_of(entry.step)]
    # A step with an attached assessment also holds its outcomes' steps;
    # its name stands for the step itself, not for them as well.
    parents = {
        path
        for entry in later
        for path in _container_paths(entry.step)
        if name in _names_of(path)
    } - {entry.step for entry in found}
    if len(found) + len(parents) > 1:
        raise ConfigurationError(
            f"{label}: {name!r} names several steps ("
            + ", ".join([entry.step for entry in found] + sorted(parents))
            + "); give its path"
        )
    if parents:
        (parent,) = parents
        found = [
            entry
            for entry in later
            if entry.step.startswith(f"{parent}/") and entry.rules
        ]
        if not found:
            raise ConfigurationError(
                f"{label}: no step inside {name!r} has a rule to choose"
            )
    if not found:
        raise ConfigurationError(
            f"{label}: {name!r} is not a later agent step of the workflow"
        )
    for target in found:
        if target.child_stage is not None:
            raise ConfigurationError(
                f"{label}: {name!r} is inside children, which cannot take a "
                "rule selection"
            )
    return tuple(found)


def _names_of(path: str) -> set[str]:
    """What a step at ``path`` answers to: its path and its own name."""
    return {path, path.rsplit("/", 1)[-1]}


def _container_paths(path: str) -> tuple[str, ...]:
    """The paths of the steps containing the step at ``path``."""
    parts = path.split("/")
    return tuple("/".join(parts[:end]) for end in range(1, len(parts)))


def _merge_annotations(
    inherited: ItemAnnotations, emitted: ItemAnnotations
) -> ItemAnnotations:
    """Apply a construct's local choices without losing scoped outcome tags."""
    return ItemAnnotations(
        item_operation=(
            emitted.item_operation
            if emitted.item_operation is not None
            else inherited.item_operation
        ),
        child_operation=(
            emitted.child_operation
            if emitted.child_operation is not None
            else inherited.child_operation
        ),
        assessment_question=(
            emitted.assessment_question
            if emitted.assessment_question is not None
            else inherited.assessment_question
        ),
        repeat_until=emitted.repeat_until,
        assessment_outcomes=(
            emitted.assessment_outcomes
            if emitted.assessment_outcomes
            else inherited.assessment_outcomes
        ),
        assessment_stops=(
            emitted.assessment_stops
            if emitted.assessment_outcomes
            else inherited.assessment_stops
        ),
        assessment_parent=(
            emitted.assessment_parent
            if emitted.assessment_parent is not None
            else inherited.assessment_parent
        ),
        assessment_outcome=(
            emitted.assessment_outcome
            if emitted.assessment_outcome is not None
            else inherited.assessment_outcome
        ),
        item_context=(
            emitted.item_context
            if emitted.item_context is not None
            else inherited.item_context
        ),
        child_stage=(
            emitted.child_stage
            if emitted.child_stage is not None
            else inherited.child_stage
        ),
        child_before_run=(
            emitted.child_before_run
            if emitted.child_stage is not None
            else inherited.child_before_run
        ),
        split_instruction=emitted.split_instruction,
        shared_items=emitted.shared_items,
        item_identity=emitted.item_identity,
        item_unique=emitted.item_unique,
    )


def _with_annotations(item: PlanItem, annotations: ItemAnnotations) -> PlanItem:
    """``item`` with the assessment annotations of its scoped region.

    An item of an assessment nested in the region keeps its own: it belongs to
    that assessment's outcome, and through it to the region's.
    """
    if item.assessment_parent is not None:
        return item
    return replace(
        item,
        assessment_parent=annotations.assessment_parent,
        assessment_outcome=annotations.assessment_outcome,
    )


def _artifact_dependency_path(
    name: str, ancestors: tuple[str, ...], items: list[PlanItem]
) -> str:
    """Return the plan path of the nearest earlier step named ``name``.

    Validation has already chosen the step: an earlier sibling, else an
    earlier step of the nearest enclosing level.  The same search over the
    already-compiled items gives its path. A group emits no item of its own, so
    it is found as the ancestor of an earlier item, never as one enclosing
    the dependent step.
    """
    earlier = {item.step: item for item in items if item.phase == "step"}
    groups = {
        ancestor
        for item in items
        if item.phase == "step"
        for ancestor in item.ancestors
        if ancestor not in ancestors
    }
    for container in (*reversed(ancestors), None):
        path = f"{container}/{name}" if container else name
        found = earlier.get(path)
        if found is not None:
            return path
        if found is None and path in groups:
            return path
    return name


def _logical_step_paths(steps: tuple[StepDefinition, ...]) -> frozenset[str]:
    return frozenset(path for _, path in step_paths(steps))


def _hook_label(handler: HandlerDefinition) -> str:
    """A readable check name for a hook: its name, or the program it runs."""
    if not handler.name.startswith("inline-"):
        return handler.name
    assert handler.action is not None and isinstance(handler.action.payload, Commands)
    command = handler.action.payload.commands[0]
    if command.shell is not None:
        return "shell"
    return Path(command.argv[0]).name or "command"


def _unique_check_id(candidate: str, taken: set[str]) -> str:
    if candidate not in taken:
        return candidate
    ordinal = 2
    while f"{candidate}-{ordinal}" in taken:
        ordinal += 1
    return f"{candidate}-{ordinal}"
