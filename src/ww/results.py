# SPDX-License-Identifier: GPL-3.0-or-later
"""Small service-result contracts shared with output adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ww.agents import ClaudeCode
from ww.direct_work import DirectWork
from ww.executable import DEFAULT_EXECUTABLE, PROJECT_LAUNCHER_COMMAND
from ww.items import WorkItem


@dataclass(frozen=True)
class ResetResult:
    task_id: str
    removed: bool
    # A child's identity request was reset, not a task with runs.
    identity_request: bool = False
    # Headless runs ww would not signal, with what to stop by hand.
    by_hand: tuple[str, ...] = ()


# Note added by init when ww.yaml defines no workflow.
NO_WORKFLOWS_ACTION = "Define at least one workflow in ww.yaml."
# What init suggests while feature maps are on and none exist yet.
MAP_FEATURES_ACTION = (
    "Feature maps are on and none exist yet: run the ww-map-features workflow "
    "to map the project's features, or let tasks map what they touch."
)
# What every init ends with: the skill that sets ww up for the people using it.
INITIALIZATION_NEXT_STEP = "Run the ww-setup skill to set ww up for this project."


@dataclass(frozen=True)
class InitializationResult:
    root: str
    created: tuple[str, ...] = ()
    preserved: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    # The operator has not been shown the agent-permission notice yet.
    permission_notice: bool = True
    # The ww binary the project is configured to run.
    executable: str = DEFAULT_EXECUTABLE
    # How the commands ww prints for the project invoke it: the launcher, or
    # a binary the project names.
    command: str = PROJECT_LAUNCHER_COMMAND
    # The command prefixes an agent must allow to run ww without asking.
    commands: tuple[str, ...] = ()
    # For each set-up agent whose permission format ww knows: the agent, its
    # permissions file, and the JSON to merge into that file.
    permissions: tuple[tuple[str, str, str], ...] = ()
    # The set-up agents whose permission format ww does not know.
    other_agents: tuple[str, ...] = ()
    # The agent the summary's examples name, the first set up in the project,
    # and how the operator runs ww's skills there.
    example_agent: str = ClaudeCode.title
    setup_command: str = ClaudeCode().skill_command("ww-setup")
    start_example: str = ClaudeCode().skill_command(
        "ww", "implement a user sign-in page"
    )


@dataclass(frozen=True)
class CleanupResult:
    removed_locks: int


@dataclass(frozen=True)
class ConfigRefresh:
    """A task moved to the configuration its ref holds now."""

    task_id: str
    previous: str | None
    commit: str
    ref: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "previous": self.previous,
            "commit": self.commit,
            "ref": self.ref,
        }


@dataclass(frozen=True)
class ItemUpdateResult:
    item: WorkItem


# The step state of a task that has direct work and has never run a workflow.
DIRECT_WORK_ONLY = "direct work only"


@dataclass(frozen=True)
class TaskStatus:
    """Compact, current-state view for a workflow task."""

    task_id: str
    workflow: str
    step: str | None
    step_state: str
    runtime: str
    agent: str | None
    model: str
    reasoning: str
    # What the operator asked to change during the run's latest step that
    # recorded any, and that step, as its worker reported them; shown only
    # when there is something.
    adjustments: str | None = None
    adjustments_step: str | None = None
    # The task's direct work, oldest first; shown only when there is some.
    direct_work: tuple[DirectWork, ...] = ()
    # The configuration the run reads, as one line, when it is a commit's.
    config: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "task_id": self.task_id,
            "workflow": self.workflow,
            "step": self.step,
            "step_state": self.step_state,
            "runtime": self.runtime,
            "agent": self.agent,
            "model": self.model,
            "reasoning": self.reasoning,
        }
        if self.adjustments is not None:
            data["adjustments"] = self.adjustments
            data["adjustments_step"] = self.adjustments_step
        if self.config is not None:
            data["config"] = self.config
        if self.direct_work:
            data["direct_work"] = [entry.to_dict() for entry in self.direct_work]
        return data
