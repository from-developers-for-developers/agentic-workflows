# SPDX-License-Identifier: GPL-3.0-or-later
"""The workflows ww ships with, composed below every configuration level.

Each file in ``ww/assets/workflows/`` is ordinary ``ww.yaml``
notation holding one or more workflows, and optionally the root ``documents``
and ``modes`` that belong to them. Together they form a built-in level beneath
the user, repo and local levels:

- a workflow, document or mode that any configuration level defines under the
  same name replaces the built-in one;
- ``ww.json`` switches a built-in workflow off with
  ``"workflows": {"<name>": {"enabled": false}}``; a file whose workflows are
  all switched off contributes nothing, its documents and modes included.

The built-in level is added after composition and parsing, when the
configuration is validated, so a level's ``extends: false`` never removes it
and the project's own files are parsed exactly as they are written.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from ww.errors import ConfigurationError
from ww.workflow_config import (
    DocumentDefinition,
    ModeDefinition,
    WorkflowConfiguration,
    WorkflowDefinition,
)

if TYPE_CHECKING:
    from importlib.abc import Traversable

    from ww.project_config import ProjectConfig

# The root keys a built-in file may declare.
BUILTIN_KEYS = frozenset({"workflows", "documents", "modes"})
# Where the built-in files live; tests point it at a directory of their own.
BUILTIN_DIRECTORY: Traversable | Path = files("ww.assets").joinpath("workflows")


@dataclass(frozen=True)
class BuiltinFile:
    """One built-in YAML file: its workflows and what belongs to them."""

    name: str
    workflows: tuple[WorkflowDefinition, ...]
    documents: tuple[DocumentDefinition, ...] = ()
    modes: tuple[ModeDefinition, ...] = ()


_parsed: dict[str, tuple[BuiltinFile, ...]] = {}


def builtin_files() -> tuple[BuiltinFile, ...]:
    """Every built-in file, parsed once per directory, in file-name order."""
    directory = BUILTIN_DIRECTORY
    key = str(directory)
    if key not in _parsed:
        _parsed[key] = tuple(
            _parse_file(entry)
            for entry in sorted(directory.iterdir(), key=lambda item: item.name)
            if entry.name.endswith(".yaml") and entry.is_file()
        )
    return _parsed[key]


def builtin_workflows() -> tuple[WorkflowDefinition, ...]:
    return tuple(
        workflow for builtin in builtin_files() for workflow in builtin.workflows
    )


def builtin_workflow_names() -> frozenset[str]:
    return frozenset(workflow.name for workflow in builtin_workflows())


def builtin_workflow_text(name: str) -> tuple[str, str] | None:
    """The built-in workflow ``name`` as its shipped file has it: the file's
    name and the entry's text, comments included."""
    # ww.config imports this module; read the entry with it only when asked.
    from ww.config.composition import entry_text

    for entry in sorted(BUILTIN_DIRECTORY.iterdir(), key=lambda item: item.name):
        if not (entry.name.endswith(".yaml") and entry.is_file()):
            continue
        text = entry_text(entry.read_text(encoding="utf-8"), "workflows", name)
        if text is not None:
            return entry.name, text
    return None


def builtin_workflow(name: str) -> WorkflowDefinition:
    """The built-in workflow ``name``, as ww ships it."""
    for workflow in builtin_workflows():
        if workflow.name == name:
            return workflow
    raise KeyError(name)


def is_builtin(workflow: WorkflowDefinition) -> bool:
    """Whether ``workflow`` is a built-in one, not a configured replacement.

    A built-in whose recommended workflow is switched off loses the
    recommendation and is still the built-in.
    """
    return any(
        replace(
            workflow,
            recommended_next_workflow=builtin.recommended_next_workflow,
            hooks_from=builtin.hooks_from,
            readonly_except=builtin.readonly_except,
        )
        == builtin
        for builtin in builtin_workflows()
    )


def missing_lane(workflow: WorkflowDefinition) -> str | None:
    """Why ``workflow`` cannot run: it needs ``hooks_from`` and has none.

    ``None`` when it can. The lane is set in the workflow's ``ww.yaml`` definition.
    """
    if not workflow.needs_hooks_from or workflow.hooks_from is not None:
        return None
    name = workflow.name
    where = (
        "name that lane with hooks_from in its definition in ww.yaml "
        'first, for example "hooks_from: task"'
    )
    return (
        f"workflow {name!r} runs with a project lane's branch, worktree and "
        f"commit handling; {where}"
    )


def require_lane(workflow: WorkflowDefinition) -> None:
    """Refuse to run ``workflow`` while it needs ``hooks_from`` and has none."""
    reason = missing_lane(workflow)
    if reason is not None:
        raise ConfigurationError(reason)


def with_builtin_workflows(
    configuration: WorkflowConfiguration, project_config: ProjectConfig
) -> WorkflowConfiguration:
    """Add each enabled built-in the configuration does not define itself.

    The built-in workflows follow the configured ones. A built-in file's
    documents and modes come along while any of its workflows is enabled,
    unless the configuration declares one of the same name. A built-in's
    ``recommended_next_workflow`` is dropped while that workflow is off.
    """
    workflows = {workflow.name for workflow in configuration.workflows}
    documents = {document.name for document in configuration.documents}
    modes = {mode.name for mode in configuration.modes}
    exceptions = dict(project_config.readonly_exceptions)
    added_workflows: list[WorkflowDefinition] = []
    added_documents: list[DocumentDefinition] = []
    added_modes: list[ModeDefinition] = []
    for builtin in builtin_files():
        enabled = [
            workflow
            for workflow in builtin.workflows
            if project_config.workflow_enabled(workflow.name)
        ]
        if not enabled:
            continue
        added_workflows.extend(
            replace(
                workflow,
                readonly_except=exceptions.get(workflow.name, workflow.readonly_except),
            )
            for workflow in enabled
            if workflow.name not in workflows
        )
        for document in builtin.documents:
            if document.name not in documents:
                documents.add(document.name)
                added_documents.append(document)
        for mode in builtin.modes:
            if mode.name not in modes:
                modes.add(mode.name)
                added_modes.append(mode)
    if not (added_workflows or added_documents or added_modes):
        return configuration
    # A built-in recommending one that is switched off recommends nothing.
    present = workflows | {workflow.name for workflow in added_workflows}
    added_workflows = [
        workflow
        if workflow.recommended_next_workflow in (None, *present)
        else replace(workflow, recommended_next_workflow=None)
        for workflow in added_workflows
    ]
    return replace(
        configuration,
        workflows=(*configuration.workflows, *added_workflows),
        documents=(*configuration.documents, *added_documents),
        modes=(*configuration.modes, *added_modes),
    )


def _parse_file(entry: Traversable | Path) -> BuiltinFile:
    # The notation frontend validates through this module, so it is imported
    # only once a built-in file is first read.
    from ww.config import parse_yaml_text

    label = f"built-in {entry.name}"
    text = entry.read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{label} must contain a mapping")
    unknown = set(raw) - BUILTIN_KEYS
    if unknown:
        raise ConfigurationError(
            f"{label} declares {', '.join(sorted(unknown))}; a built-in file "
            "holds only " + ", ".join(sorted(BUILTIN_KEYS))
        )
    parsed = parse_yaml_text(text, label)
    return BuiltinFile(
        entry.name.removesuffix(".yaml"),
        parsed.workflows,
        parsed.documents,
        parsed.modes,
    )
