# SPDX-License-Identifier: GPL-3.0-or-later
"""The project configuration file, ``ww.json``.

ww's settings file, separate from ``ww.yaml``. The YAML
describes what a workflow *does*, while this describes how the tools around
it behave. It
contains ww-wide settings, built-in execution hints, and extension settings.

```json
{
  "enabled": true,
  "runtime": "single",
  "update_check": true,
  "executable": "ww-agentic-workflows-dev",
  "limits": {"fixes": 3},
  "pages": {"worker_requirements": "pointer"},
  "workflows": {"ww-suggest": {"enabled": false}},
  "projects": [
    {"name": "backend", "path": "./backend", "description": "Python API service."}
  ],
  "extensions": {
    "ww/git": {"base_branches": {"default": "main"}, "separate_branch": true}
  }
}
```

``enabled`` is ``true`` (agents use ww for project work), ``false`` (they
never do), or ``"on_request"`` (ww is available, but agents use it only when
the user explicitly asks for it).

``limits`` holds the positive integer ``fixes`` and the non-negative
``auto_retries``. ``fixes`` is how many
times a step's completion may be rejected for a failed check before ww stops
for the operator, unless a rule sets its own ``max_fixes``. ``auto_retries``
(default 0) is how many times ww retries a failed automatic step itself,
recording each failure on the step, before the step's own failure handling (a
repair assignment, or the operator) applies. ``gotos`` (default 5) is how many
times a run may take one goto edge before ww stops for the operator.
``assessments`` (default 5) bounds completed nonterminal rounds of one
repeating assessment, including the initial round.

``pages`` tunes what pages print. ``worker_requirements`` is ``full`` (the
default: the first page of every delegated worker assignment prints the task
requirements in full) or ``pointer`` (it carries the pointer to ``ww
requirements`` instead); the manager's pages are unaffected. ``init`` writes the
key only once it is set.

``workflows`` switches off the workflows ww provides to every project, such
as ``ww-suggest``; each is on unless its entry says ``"enabled": false``. An
entry for ``catchall``, a workflow ww no longer provides, is ignored and
``lint`` warns about it.

``projects`` are the directories, usually repositories, a task may work in.
They are optional and machine-specific, which is why they live here rather than
in ``ww.yaml``: the same workflows can run in checkouts laid out
differently on each machine.

An extension's settings are handed to it untouched. ww validates the shape of
the file — that ``extensions`` is a mapping of mappings — and nothing about what
is inside a section, because it cannot know a third party's schema. Each
extension validates its own settings and reports its own errors.

``config_ref`` names the Git ref, usually the integration branch, whose
committed configuration tasks read (see :mod:`ww.config_snapshots`); it
defaults to the ww/git ``base_branches.default``, and ``false`` reads the
configuration from the checkout instead. It is read from the checkout's own
settings files, never from a snapshot, since it says where snapshots come from.

``agents`` declares simple agents ww has no adapter for, by name, with data
only: their title, project directory, instruction file, skill prefix, and
question tool (see :mod:`ww.agents.generic`). A declared agent is then
addressed by its bare name in ``--agent`` and in a step's ``agent:``.  A
built-in agent's entry takes only ``headless``: how ww runs it headless
(see :func:`ww.agents.launch.parse_headless_settings`).

``peers`` lists the state stores of other sides, such as an agbox
sandbox, that ww may read but never write. :func:`ww.sides.configured_peers`
reads and validates it, before any configuration loads; here it is only
accepted, and only from ``ww.local.json``: the other files reach a checkout
from commits or from other projects.

``task_format`` is the generated task ID format: a template over the
``{{timestamp}}``, ``{{digit}}``, and ``{{uuid}}`` placeholders, or ``explicit`` to
require an ID for every task. It is a setting of the checkout and of the
tracker a repository uses, not of what a workflow does, so it lives here.

A configured project may carry its own ``ww.json`` and
``ww.local.json``. Of those files ww reads only the keys in
``PROJECT_FILE_KEYS``, ``extensions`` applied over the root's and
``task_format`` replacing it, for work done in that project; every other key
describes the project as a ww root of its own, and the workspace root owns
those.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from ww.agents.generic import DeclaredAgent, parse_agent_settings
from ww.agents.launch import HeadlessSettings
from ww.agents.registry import BUILTIN_NAMES as BUILTIN_AGENT_NAMES
from ww.builtin_workflows import builtin_workflow, builtin_workflow_names
from ww.config_files import (
    LOCAL_SETTINGS_FILE,
    SETTINGS_FILE,
    ConfigurationLevel,
    configuration_file_exists,
    display_path,
    project_settings_levels,
    read_configuration_file,
    settings_levels,
)
from ww.errors import ConfigurationError
from ww.migrations.config import migrate_loaded, ww_migrations
from ww.runtimes import DEFAULT_RUNTIME, RUNTIME_INSTRUCTIONS
from ww.sides import PEERS_KEY, SANDBOX_KEY
from ww.validation import expect_normalized_name, is_positive_int, is_strict_int
from ww.workflow_config import parse_readonly

FILE_NAME = SETTINGS_FILE
BUILTIN_NAMES = frozenset({"init", "workflow_summary"})
# Workflows ww once provided; a ``workflows`` entry for one is ignored, with a
# warning from ``lint``, rather than refused.
RETIRED_WORKFLOWS = frozenset({"catchall"})
# ``init`` only restates requirements; the workflow summary is what people
# read, so it follows the run's ordinary worker selection.
BUILTIN_DEFAULTS: dict[str, dict[str, str]] = {
    "init": {"model": "cheapest", "reasoning": "low"},
    "workflow_summary": {"model": "auto", "reasoning": "auto"},
}
DEFAULT_FIXES = 3
# How often one run may take the same goto edge.
DEFAULT_GOTOS = 5
DEFAULT_ASSESSMENTS = 5
# A ``task_format`` that forbids generated IDs: every task is started with an
# explicit ID, or binds one in its workflow's first step.
EXPLICIT_TASK_FORMAT = "explicit"
TASK_FORMAT_PLACEHOLDERS = frozenset({"{{digit}}", "{{timestamp}}", "{{uuid}}"})
# A placeholder in double braces, e.g. "{{digit}}" in "TASK-{{digit}}".
_TASK_FORMAT_TOKEN = re.compile(r"\{\{[^{}]*\}\}")
# The keys ww takes from a configured project's own settings files. Anything
# else in such a file describes the project as a ww root of its own.
PROJECT_FILE_KEYS = ("extensions", "task_format")
# ``enabled``: ww is used by default (``true``), never (``false``), or only
# when the user explicitly asks for it (``"on_request"``).
ON_REQUEST: Literal["on_request"] = "on_request"
Enabled = bool | Literal["on_request"]


@dataclass(frozen=True)
class ProjectDefinition:
    """One directory, usually a repository, a task may work in.

    Without projects every task works in the project root, which is also
    where ww keeps its configuration and state.
    """

    name: str
    path: str
    description: str = ""

    def directory(self, root: Path) -> Path:
        """The project's directory, resolved against ``root`` when relative."""
        return (root / self.path).resolve()

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "path": self.path, "description": self.description}


@dataclass(frozen=True)
class ExtensionSections:
    """The ``extensions`` section of one settings source, keyed by extension.

    ``source`` names the file or files in messages, so a section that applies
    to nothing is reported where it was written: at the root or in a project.
    """

    sections: dict[str, dict[str, Any]] = field(default_factory=dict)
    source: str = SETTINGS_FILE

    def settings_for(self, identifier: str) -> dict[str, Any]:
        """Return one extension's settings, addressed by id or by bare name.

        ``"ww/git"`` is the canonical key, because two vendors may each ship an
        extension called ``git``. A bare ``"git"`` also resolves, as long as it
        is unambiguous for the extension being asked about.
        """
        key = self.key_for(identifier)
        return deepcopy(self.sections[key]) if key is not None else {}

    def key_for(self, identifier: str) -> str | None:
        """The key whose section is the extension's: its id, else its bare name."""
        if identifier in self.sections:
            return identifier
        _, _, name = identifier.partition("/")
        return next(
            (key for key in self.sections if "/" not in key and key == name), None
        )

    def lists(self, identifier: str) -> bool:
        """Whether a section names the extension, even an empty one."""
        _, _, name = identifier.partition("/")
        return identifier in self.sections or name in self.sections

    def validate_against(self, identifiers: tuple[str, ...]) -> None:
        """Reject sections that name no installed extension, or name two.

        A settings block that silently applies to nothing is worse than an
        error: the file looks configured and the behaviour never changes.
        """
        for key in sorted(self.sections):
            if "/" in key:
                if key not in identifiers:
                    raise ConfigurationError(
                        f"{self.source} configures unknown extension {key!r}; "
                        + _available(identifiers)
                    )
                continue
            matches = [
                identifier
                for identifier in identifiers
                if identifier.partition("/")[2] == key
            ]
            if not matches:
                raise ConfigurationError(
                    f"{self.source} configures unknown extension {key!r}; "
                    + _available(identifiers)
                )
            if len(matches) > 1:
                raise ConfigurationError(
                    f"{self.source} key {key!r} is ambiguous; use the full "
                    "identifier: " + ", ".join(sorted(matches))
                )


@dataclass(frozen=True)
class ProjectSettings:
    """What a configured project's own settings files contribute.

    Exactly the keys in ``PROJECT_FILE_KEYS``: the project's extension
    sections, and its task ID format when it sets one (``None`` means the
    root's applies).
    """

    project: str
    sections: ExtensionSections
    task_format: str | None = None
    # The files read, repo level then local; empty when the project has none.
    sources: tuple[Path, ...] = ()
    # Each file's own section, in the same order, so a section that applies
    # to nothing is reported in the file that holds it.
    levels: tuple[ExtensionSections, ...] = ()
    # Deprecated settings those files hold, migrated in memory.
    notices: tuple[str, ...] = ()

    def validate_against(self, identifiers: tuple[str, ...]) -> None:
        """Reject sections that name no installed extension, file by file."""
        for level in self.levels:
            level.validate_against(identifiers)


@dataclass(frozen=True)
class Limits:
    """The ``limits`` setting: how far ww goes before the operator decides."""

    # Rejected completions a check allows when its rule sets no ``max_fixes``.
    fixes: int = DEFAULT_FIXES
    # How often ww itself retries a failed automatic step before the step's
    # failure handling (a repair assignment, or the operator) applies.
    auto_retries: int = 0
    # How often one run may take the same goto edge before ww stops for the
    # operator.
    gotos: int = DEFAULT_GOTOS
    # Completed rounds of one repeating assessment before the operator decides.
    assessments: int = DEFAULT_ASSESSMENTS

    def to_dict(self) -> dict[str, int]:
        # The retries and gotos appear once set, so a default file stays as
        # ``init`` wrote it.
        return {
            "fixes": self.fixes,
            **({"auto_retries": self.auto_retries} if self.auto_retries else {}),
            **({"gotos": self.gotos} if self.gotos != DEFAULT_GOTOS else {}),
            **(
                {"assessments": self.assessments}
                if self.assessments != DEFAULT_ASSESSMENTS
                else {}
            ),
        }


WORKER_REQUIREMENTS = ("full", "pointer")


@dataclass(frozen=True)
class Pages:
    """The ``pages`` setting: what the pages ww prints carry."""

    # ``full`` prints the task requirements on a delegated worker assignment's
    # first page; ``pointer`` names the command that prints them instead.
    worker_requirements: Literal["full", "pointer"] = "full"

    def to_dict(self) -> dict[str, str]:
        # Written once set, so a default file stays as ``init`` wrote it.
        return (
            {"worker_requirements": self.worker_requirements}
            if self.worker_requirements != "full"
            else {}
        )


@dataclass(frozen=True)
class DebugSettings:
    """``debug`` in ``ww.json``: local debug reports about ww itself.

    ``collect`` has the end of every run look for anything about ww worth
    reporting and, only when the operator says yes, write a report under
    ``.ww/debug/`` that names the project by placeholders alone. Off by
    default; nothing is ever sent anywhere. The former ``report`` switch is
    removed by a configuration migration.
    """

    collect: bool = False

    def to_dict(self) -> dict[str, bool]:
        return {"collect": self.collect}


@dataclass(frozen=True)
class FeedbackSettings:
    """``feedback`` in ``ww.json``: the agent's assessment of the workflow.

    ``collect`` asks the agent, at the end of every run, how well the workflow
    that ran was composed and keeps the answer under ``.ww/feedback/``, for
    the operator's own review; it is never sent anywhere. Off by default.
    """

    collect: bool = False

    def to_dict(self) -> dict[str, bool]:
        return {"collect": self.collect}


@dataclass(frozen=True)
class UsagePrice:
    """What one model costs, in US dollars per million tokens of each kind."""

    input: float
    output: float
    cache_read: float
    cache_write: float

    def to_dict(self) -> dict[str, float]:
        return {
            "input": self.input,
            "output": self.output,
            "cache_read": self.cache_read,
            "cache_write": self.cache_write,
        }


@dataclass(frozen=True)
class UsageSettings:
    """``usage`` in ``ww.json``: reading agents' session logs for token usage.

    ``enabled: false`` (or ``"usage": false``) keeps ww out of the agents'
    own directories and stops collecting.  ``log_roots`` adds directories to
    look for logs in, such as an agent home mounted from a container.
    ``prices`` gives each model's price, keyed by the model name its logs
    report; without one ww shows tokens only.
    """

    enabled: bool = True
    log_roots: tuple[str, ...] = ()
    prices: dict[str, UsagePrice] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "log_roots": list(self.log_roots),
            "prices": {model: price.to_dict() for model, price in self.prices.items()},
        }


@dataclass(frozen=True)
class ProjectConfig:
    """Settings that apply to a project rather than to one workflow."""

    extensions: dict[str, dict[str, Any]] = field(default_factory=dict)
    builtins: dict[str, dict[str, str]] = field(default_factory=dict)
    limits: Limits = Limits()
    pages: Pages = Pages()
    # ``false`` tells agents not to use ww in this project; ``start`` refuses.
    # ``"on_request"`` keeps ww available, but agents use it only when the
    # user explicitly asks for it.
    enabled: Enabled = True
    # ``rules.check_guidance``: the operator's own words for the commands
    # ``ww-scriptize-rules`` builds, which it reads from ``ww rules --json``.
    rule_check_guidance: str | None = None
    projects: tuple[ProjectDefinition, ...] = ()
    # The runtime ``start`` uses when ``--runtime`` is omitted.
    runtime: str = DEFAULT_RUNTIME
    # ``false`` silences the notice that the ww checkout is behind its remote.
    update_check: bool = True
    # Analyse operator feedback into candidates, never automatic rules.
    feedback_learning: bool = True
    # Feature maps under ``.ww/features``; set only in the repo file, so
    # everyone working on the project keeps them the same way.
    feature_maps: bool = False
    # Local collection of ww's self-assessment and of workflow feedback.
    debug: DebugSettings = DebugSettings()
    feedback: FeedbackSettings = FeedbackSettings()
    # Token usage read from the agents' session logs.
    usage: UsageSettings = UsageSettings()
    # Built-in workflows switched off for this project.
    disabled_workflows: frozenset[str] = frozenset()
    # ``workflows.<name>.readonly.except``: the files a built-in readonly
    # workflow may change in this project.
    readonly_exceptions: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # Names under ``workflows`` of workflows ww no longer provides; ignored.
    retired_workflows: tuple[str, ...] = ()
    # The ww binary this project runs: a command on PATH or a path. ``None``
    # means the project launcher, ``./ww``, which falls back to the standard
    # name.
    executable: str | None = None
    # The generated task ID format; ``None`` keeps ww's ``TASK-{{timestamp}}``.
    task_format: str | None = None
    # The Git ref whose committed configuration tasks read: ``None`` falls
    # back to the ww/git default base branch, ``False`` reads the checkout.
    config_ref: str | Literal[False] | None = None
    # Agents the project describes with data, addressed by their bare names.
    agents: tuple[DeclaredAgent, ...] = ()
    # How each agent runs headless, by name: ``agents.<name>.headless``.
    headless: Mapping[str, HeadlessSettings] = field(default_factory=dict)
    # Each settings file's own extension sections, user to local, so an
    # extension's settings migrations run file by file. Empty for a
    # configuration made in memory, whose ``extensions`` is then the one level.
    levels: tuple[ExtensionSections, ...] = field(default=(), compare=False)
    # Deprecated settings the files hold, migrated in memory as they were read.
    notices: tuple[str, ...] = field(default=(), compare=False)

    @property
    def projects_by_name(self) -> dict[str, ProjectDefinition]:
        return {project.name: project for project in self.projects}

    @property
    def disabled(self) -> bool:
        """Whether agents must not use ww here at all."""
        return self.enabled is False

    @property
    def on_request(self) -> bool:
        """Whether agents use ww only when the user explicitly asks for it."""
        return self.enabled == ON_REQUEST

    def workflow_enabled(self, name: str) -> bool:
        """Whether a built-in workflow is offered in this project."""
        return name not in self.disabled_workflows

    def headless_settings(self, agent: str) -> HeadlessSettings:
        """How ``agent`` runs headless: its settings, else every default."""
        return self.headless.get(agent) or HeadlessSettings()

    def builtin_settings(self, name: str) -> dict[str, str]:
        """Return a built-in's complete model/reasoning request."""
        return {**BUILTIN_DEFAULTS[name], **self.builtins.get(name, {})}

    @property
    def sections(self) -> ExtensionSections:
        return ExtensionSections(self.extensions, FILE_NAME)

    def settings_for(self, identifier: str) -> dict[str, Any]:
        """Return one extension's settings, addressed by id or by bare name."""
        return self.sections.settings_for(identifier)

    def validate_against(self, identifiers: tuple[str, ...]) -> None:
        """Reject sections that name no installed extension, or name two."""
        self.sections.validate_against(identifiers)

    def unknown_project(self, project: str) -> str:
        """The message for a ``--project`` value no entry of ``projects`` has."""
        configured = ", ".join(entry.name for entry in self.projects)
        return f"unknown project {project!r}; " + (
            f"configured projects: {configured}"
            if configured
            else f"no projects are configured in {FILE_NAME}"
        )

    def project_settings(self, root: Path, project: str) -> ProjectSettings:
        """Load what the configured ``project``'s own settings files contribute."""
        definition = self.projects_by_name.get(project)
        if definition is None:
            raise ConfigurationError(self.unknown_project(project))
        return load_project_settings(root, definition)


def load_project_config(path: Path) -> ProjectConfig:
    """Load the settings levels around the repo file ``path``, deep-merged.

    The user, repo, and local files apply in that order, each optional;
    without any of them the defaults apply. Each file is migrated to the
    current shape as it is read (see :mod:`ww.migrations.config`).
    """
    files = _read_levels(settings_levels(path))
    if not files:
        return ProjectConfig()
    config = _parse_settings(
        _merged(files), " + ".join(str(file.path) for file in files)
    )
    return replace(
        config,
        levels=tuple(
            ExtensionSections(_sections(file.raw), file.label) for file in files
        ),
        notices=tuple(notice for file in files for notice in file.notices),
    )


def compose_settings(path: Path) -> tuple[dict[str, Any], tuple[Path, ...]]:
    """Deep-merge the settings levels around ``path`` and name the files read.

    Nested objects merge key by key; any other value, lists included, replaces
    the one above it.
    """
    files = _read_levels(settings_levels(path))
    return _merged(files), tuple(file.path for file in files)


def load_project_settings(root: Path, project: ProjectDefinition) -> ProjectSettings:
    """Read the keys in ``PROJECT_FILE_KEYS`` from a project's own settings files.

    The project's repo and local files apply in that order, each optional:
    extension sections merge key by key and a later ``task_format`` replaces
    an earlier one. Every other key describes the project as a ww root of its
    own and is left alone. Errors name the project so a mistake is found in
    the right directory.
    """
    sources: list[Path] = []
    levels: list[ExtensionSections] = []
    notices: list[str] = []
    merged: dict[str, dict[str, Any]] = {}
    task_format: str | None = None
    for level in project_settings_levels(project.directory(root)):
        label = f"{display_path(level.path, root)} (project {project.name!r})"
        file = _read_level(level, label)
        if file is None:
            continue
        sections = ExtensionSections(_parse_extensions(file.raw, label), label)
        _deep_merge(merged, sections.sections)
        if "task_format" in file.raw:
            task_format = _parse_task_format(file.raw["task_format"], label)
        sources.append(level.path)
        levels.append(sections)
        notices.extend(file.notices)
    source = " + ".join(display_path(path, root) for path in sources)
    return ProjectSettings(
        project.name,
        ExtensionSections(merged, f"{source} (project {project.name!r})"),
        task_format,
        tuple(sources),
        tuple(levels),
        tuple(notices),
    )


def overlay_settings(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Apply one extension's project settings over its root settings.

    The same rule as between configuration levels: nested objects merge key
    by key, any other value replaces the one above it, so a project states
    only what differs.
    """
    merged = deepcopy(base)
    _deep_merge(merged, overlay)
    return merged


@dataclass(frozen=True)
class _SettingsFile:
    """One settings file read, in the current shape, with its notices."""

    path: Path
    label: str
    raw: dict[str, Any]
    notices: tuple[str, ...] = ()


# Settings that apply to everyone working on the project alike, so only the
# repo file may hold them.
REPO_ONLY_SETTINGS = ("feature_maps",)
# Settings only this machine may set, so only the local file may hold them.
LOCAL_ONLY_SETTINGS = (PEERS_KEY, SANDBOX_KEY)


def _read_levels(levels: tuple[ConfigurationLevel, ...]) -> tuple[_SettingsFile, ...]:
    """The settings files of ``levels`` that exist, named from the repo level's."""
    repo = next(level.path for level in levels if level.name == "repo")
    files = tuple(
        (level, file)
        for level in levels
        if (file := _read_level(level, display_path(level.path, repo.parent)))
        is not None
    )
    for level, file in files:
        held = [key for key in REPO_ONLY_SETTINGS if key in file.raw]
        if level.name != "repo" and held:
            raise ConfigurationError(
                f"{file.label} sets {', '.join(held)}, which applies to everyone "
                f"working on the project: set it in {repo.name} instead"
            )
        local_only = [key for key in LOCAL_ONLY_SETTINGS if key in file.raw]
        if level.name != "local" and local_only:
            raise ConfigurationError(
                f"{file.label} sets {', '.join(local_only)}, which only this "
                f"machine may set: set it in {LOCAL_SETTINGS_FILE} instead"
            )
    return tuple(file for _, file in files)


def _merged(files: tuple[_SettingsFile, ...]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for file in files:
        _deep_merge(merged, file.raw)
    return merged


def _read_level(level: ConfigurationLevel, label: str) -> _SettingsFile | None:
    """The JSON object one settings file holds, or ``None`` when it is absent.

    It is migrated to the current shape; ``label`` names it in notices.
    """
    if not configuration_file_exists(level.path):
        return None
    try:
        text = read_configuration_file(level.path)
        raw = json.loads(text)
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigurationError(f"invalid {level.path}: {error}") from error
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{level.path} must contain a JSON object")
    migrated = migrate_loaded(raw, label, (ww_migrations("settings"),), text=text)
    return _SettingsFile(level.path, label, migrated.data, migrated.notices)


def _sections(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """One file's extension sections, those that are mappings.

    The merged file is validated as a whole; a level is only read for where
    each extension's section came from.
    """
    extensions = raw.get("extensions")
    if not isinstance(extensions, dict):
        return {}
    return {key: value for key, value in extensions.items() if isinstance(value, dict)}


def _deep_merge(target: dict[str, Any], overlay: dict[str, Any]) -> None:
    for key, value in overlay.items():
        current = target.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            _deep_merge(current, value)
        else:
            target[key] = deepcopy(value)


def _parse_extensions(raw: dict[str, Any], path: str) -> dict[str, dict[str, Any]]:
    extensions = raw.get("extensions", {})
    if not isinstance(extensions, dict):
        raise ConfigurationError(f"{path}.extensions must be an object")
    for key, value in extensions.items():
        if not isinstance(value, dict):
            raise ConfigurationError(
                f"{path}.extensions[{key!r}] must be an object of settings"
            )
    return dict(extensions)


def _parse_switches(
    raw: object, path: str, key: str, names: tuple[str, ...]
) -> dict[str, bool]:
    """An object of boolean switches, each defaulting to ``false``."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{path}.{key} must be an object")
    unknown = set(raw) - set(names)
    if unknown:
        raise ConfigurationError(
            f"{path}.{key} has unknown key(s): " + ", ".join(sorted(unknown))
        )
    for name, value in raw.items():
        if not isinstance(value, bool):
            raise ConfigurationError(f"{path}.{key}.{name} must be true or false")
    return {name: bool(value) for name, value in raw.items()}


def _parse_debug(raw: object, path: str) -> DebugSettings:
    return DebugSettings(**_parse_switches(raw, path, "debug", ("collect",)))


def _parse_feedback(raw: object, path: str) -> FeedbackSettings:
    return FeedbackSettings(**_parse_switches(raw, path, "feedback", ("collect",)))


def _parse_usage(raw: object, path: str) -> UsageSettings:
    if raw is None or isinstance(raw, bool):
        return UsageSettings(enabled=raw is not False)
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{path}.usage must be true, false or an object")
    unknown = set(raw) - {"enabled", "log_roots", "prices"}
    if unknown:
        raise ConfigurationError(
            f"{path}.usage has unknown key(s): " + ", ".join(sorted(unknown))
        )
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ConfigurationError(f"{path}.usage.enabled must be true or false")
    roots = raw.get("log_roots", [])
    if not isinstance(roots, list) or not all(
        isinstance(root, str) and root.strip() for root in roots
    ):
        raise ConfigurationError(
            f"{path}.usage.log_roots must be a list of directory paths"
        )
    prices = raw.get("prices", {})
    if not isinstance(prices, dict):
        raise ConfigurationError(f"{path}.usage.prices must be an object")
    return UsageSettings(
        enabled=enabled,
        log_roots=tuple(roots),
        prices={
            model: _parse_price(price, f"{path}.usage.prices.{model}")
            for model, price in prices.items()
        },
    )


def _parse_price(raw: object, path: str) -> UsagePrice:
    names = ("input", "output", "cache_read", "cache_write")
    if not isinstance(raw, dict) or set(raw) != set(names):
        raise ConfigurationError(
            f"{path} must be an object with exactly: " + ", ".join(names)
        )
    for name in names:
        value = raw[name]
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise ConfigurationError(
                f"{path}.{name} must be a non-negative number of dollars "
                "per million tokens"
            )
    return UsagePrice(**{name: float(raw[name]) for name in names})


def _parse_settings(raw: dict[str, Any], path: str) -> ProjectConfig:
    unknown = set(raw) - {
        "enabled",
        "runtime",
        "extensions",
        "builtins",
        "limits",
        "pages",
        "projects",
        "update_check",
        "feedback_learning",
        "feature_maps",
        "debug",
        "feedback",
        "workflows",
        "executable",
        "task_format",
        "rules",
        "config_ref",
        "agents",
        "usage",
        PEERS_KEY,
        SANDBOX_KEY,
    }
    if unknown:
        raise ConfigurationError(
            f"{path} has unknown key(s): {', '.join(sorted(unknown))}"
        )
    extensions = _parse_extensions(raw, path)
    enabled = _parse_enabled(raw.get("enabled", True), path)
    update_check = raw.get("update_check", True)
    if not isinstance(update_check, bool):
        raise ConfigurationError(f"{path}.update_check must be true or false")
    feedback_learning = raw.get("feedback_learning", True)
    if not isinstance(feedback_learning, bool):
        raise ConfigurationError(f"{path}.feedback_learning must be true or false")
    feature_maps = raw.get("feature_maps", False)
    if not isinstance(feature_maps, bool):
        raise ConfigurationError(f"{path}.feature_maps must be true or false")
    debug = _parse_debug(raw.get("debug"), path)
    feedback = _parse_feedback(raw.get("feedback"), path)
    runtime = raw.get("runtime", DEFAULT_RUNTIME)
    if runtime not in RUNTIME_INSTRUCTIONS:
        raise ConfigurationError(
            f"{path}.runtime must be one of: " + ", ".join(RUNTIME_INSTRUCTIONS)
        )
    disabled_workflows, retired_workflows, readonly_exceptions = _parse_workflows(
        raw.get("workflows"), path
    )
    builtins = raw.get("builtins", {})
    if not isinstance(builtins, dict):
        raise ConfigurationError(f"{path}.builtins must be an object")
    unknown_builtins = set(builtins) - BUILTIN_NAMES
    if unknown_builtins:
        raise ConfigurationError(
            f"{path}.builtins has unknown name(s): "
            + ", ".join(sorted(unknown_builtins))
        )
    normalized: dict[str, dict[str, str]] = {}
    for name, value in builtins.items():
        if not isinstance(value, dict):
            raise ConfigurationError(f"{path}.builtins.{name} must be an object")
        unknown_fields = set(value) - {"model", "reasoning"}
        if unknown_fields:
            raise ConfigurationError(
                f"{path}.builtins.{name} has unknown key(s): "
                + ", ".join(sorted(unknown_fields))
            )
        for hint_name, hint in value.items():
            if not isinstance(hint, str) or not hint.strip():
                raise ConfigurationError(
                    f"{path}.builtins.{name}.{hint_name} must be a non-empty string"
                )
        normalized[name] = dict(value)
    declared, headless = parse_agent_settings(
        raw.get("agents"), path, BUILTIN_AGENT_NAMES
    )
    return ProjectConfig(
        extensions=extensions,
        builtins=normalized,
        limits=_parse_limits(raw.get("limits"), path),
        pages=_parse_pages(raw.get("pages"), path),
        enabled=enabled,
        projects=_parse_projects(raw.get("projects"), path),
        runtime=runtime,
        update_check=update_check,
        feedback_learning=feedback_learning,
        feature_maps=feature_maps,
        debug=debug,
        feedback=feedback,
        usage=_parse_usage(raw.get("usage"), path),
        disabled_workflows=disabled_workflows,
        retired_workflows=retired_workflows,
        readonly_exceptions=readonly_exceptions,
        executable=_parse_executable(raw.get("executable"), path),
        task_format=_parse_task_format(raw.get("task_format"), path),
        config_ref=_parse_config_ref(raw.get("config_ref"), path),
        agents=declared,
        headless=headless,
        **_parse_rules(raw.get("rules"), path),
    )


def _parse_limits(data: Any, path: str) -> Limits:
    """Positive check, goto and assessment limits, and automatic retry count."""
    if data is None:
        return Limits()
    if not isinstance(data, dict):
        raise ConfigurationError(f"{path}.limits must be an object")
    unknown = set(data) - {"fixes", "auto_retries", "gotos", "assessments"}
    if unknown:
        raise ConfigurationError(
            f"{path}.limits has unknown key(s): {', '.join(sorted(unknown))}"
        )
    for key, value in data.items():
        if key == "auto_retries":
            if not is_strict_int(value) or value < 0:
                raise ConfigurationError(
                    f"{path}.limits.auto_retries must be a non-negative integer"
                )
        elif not is_positive_int(value):
            raise ConfigurationError(f"{path}.limits.{key} must be a positive integer")
    return Limits(**data)


def _parse_pages(data: Any, path: str) -> Pages:
    """``pages``: an optional ``worker_requirements``, ``full`` or ``pointer``."""
    if data is None:
        return Pages()
    if not isinstance(data, dict):
        raise ConfigurationError(f"{path}.pages must be an object")
    unknown = set(data) - {"worker_requirements"}
    if unknown:
        raise ConfigurationError(
            f"{path}.pages has unknown key(s): {', '.join(sorted(unknown))}"
        )
    value = data.get("worker_requirements", "full")
    if value not in WORKER_REQUIREMENTS:
        raise ConfigurationError(
            f"{path}.pages.worker_requirements must be one of: "
            + ", ".join(WORKER_REQUIREMENTS)
        )
    return Pages(**data)


def _parse_rules(data: Any, path: str) -> dict[str, Any]:
    """``rules``: an optional ``check_guidance`` text."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigurationError(f"{path}.rules must be an object")
    unknown = set(data) - {"check_guidance"}
    if unknown:
        raise ConfigurationError(
            f"{path}.rules has unknown key(s): {', '.join(sorted(unknown))}"
        )
    guidance = data.get("check_guidance")
    if guidance is not None and not isinstance(guidance, str):
        raise ConfigurationError(f"{path}.rules.check_guidance must be a string")
    return {
        # Blank text means unset.
        "rule_check_guidance": (guidance or "").strip() or None,
    }


def _parse_enabled(data: Any, path: str) -> Enabled:
    if isinstance(data, bool):
        return data
    if data == ON_REQUEST:
        return ON_REQUEST
    raise ConfigurationError(f'{path}.enabled must be true, false, or "{ON_REQUEST}"')


def _parse_task_format(data: Any, path: str) -> str | None:
    if data is None:
        return None
    if not isinstance(data, str) or not data:
        raise ConfigurationError(f"{path}.task_format must be a non-empty string")
    if data == EXPLICIT_TASK_FORMAT:
        return data
    tokens = _TASK_FORMAT_TOKEN.findall(data)
    rest = _TASK_FORMAT_TOKEN.sub("", data)
    if "{" in rest or "}" in rest:
        raise ConfigurationError(f"{path}.task_format has invalid placeholders")
    unknown = set(tokens) - TASK_FORMAT_PLACEHOLDERS
    if unknown:
        raise ConfigurationError(
            f"{path}.task_format has unknown placeholder(s): "
            + ", ".join(sorted(unknown))
        )
    return data


def _parse_config_ref(data: Any, path: str) -> str | Literal[False] | None:
    if data is None or data is False:
        return data
    if not isinstance(data, str) or not data.strip():
        raise ConfigurationError(
            f"{path}.config_ref must be a Git ref, such as a branch name, or false"
        )
    return data.strip()


def _parse_executable(data: Any, path: str) -> str | None:
    if data is None:
        return None
    if not isinstance(data, str) or not data.strip():
        raise ConfigurationError(
            f"{path}.executable must be a command name or a path to the ww binary"
        )
    return data.strip()


def _parse_workflows(
    data: Any, path: str
) -> tuple[frozenset[str], tuple[str, ...], tuple[tuple[str, tuple[str, ...]], ...]]:
    """The built-ins switched off by ``enabled: false``, the retired names and
    the built-ins' ``readonly.except`` globs."""
    if data is None:
        return frozenset(), (), ()
    if not isinstance(data, dict):
        raise ConfigurationError(f"{path}.workflows must be an object")
    known = builtin_workflow_names()
    retired = tuple(sorted(set(data) & RETIRED_WORKFLOWS))
    unknown = set(data) - known - RETIRED_WORKFLOWS
    if unknown:
        raise ConfigurationError(
            f"{path}.workflows has unknown name(s): {', '.join(sorted(unknown))}; "
            "built-in workflows: " + ", ".join(sorted(known))
        )
    disabled: set[str] = set()
    exceptions: list[tuple[str, tuple[str, ...]]] = []
    for name, value in data.items():
        context = f"{path}.workflows.{name}"
        if not isinstance(value, dict):
            raise ConfigurationError(f"{context} must be an object")
        unknown_keys = set(value) - {"enabled", "readonly"}
        if unknown_keys:
            raise ConfigurationError(
                f"{context} has unknown key(s): {', '.join(sorted(unknown_keys))}"
            )
        if "readonly" in value and name not in RETIRED_WORKFLOWS:
            exceptions.append((name, _readonly_exceptions(name, value, context)))
        enabled = value.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigurationError(f"{context}.enabled must be true or false")
        if not enabled and name not in RETIRED_WORKFLOWS:
            disabled.add(name)
    return frozenset(disabled), retired, tuple(exceptions)


def _readonly_exceptions(
    name: str, value: dict[str, Any], context: str
) -> tuple[str, ...]:
    """A built-in's ``readonly.except``: all a project may say of its readonly."""
    path = f"{context}.readonly"
    if not builtin_workflow(name).readonly:
        raise ConfigurationError(f"{path}: {name} is not a readonly workflow")
    if not isinstance(value["readonly"], dict):
        raise ConfigurationError(f'{path} must be {{"except": [<glob>, ...]}}')
    return parse_readonly(value["readonly"], path)[1]


def _parse_projects(data: Any, path: str) -> tuple[ProjectDefinition, ...]:
    if data is None:
        return ()
    if not isinstance(data, list):
        raise ConfigurationError(f"{path}.projects must be a list")
    result: list[ProjectDefinition] = []
    for index, item in enumerate(data):
        context = f"{path}.projects[{index}]"
        if not isinstance(item, dict):
            raise ConfigurationError(f"{context} must be an object")
        unknown_keys = set(item) - {"name", "path", "description"}
        if unknown_keys:
            raise ConfigurationError(
                f"{context} has unknown key(s): {', '.join(sorted(unknown_keys))}"
            )
        name = expect_normalized_name(
            item.get("name"), f"{context}.name", error=ConfigurationError
        )
        if any(project.name == name for project in result):
            raise ConfigurationError(f"{path}.projects has duplicate name {name!r}")
        location = item.get("path")
        if not isinstance(location, str) or not location.strip():
            raise ConfigurationError(f"{context}.path must be a non-empty string")
        description = item.get("description", "")
        if not isinstance(description, str):
            raise ConfigurationError(f"{context}.description must be a string")
        result.append(ProjectDefinition(name, location.strip(), description))
    return tuple(result)


def _available(identifiers: tuple[str, ...]) -> str:
    names = ", ".join(sorted(identifiers))
    return f"installed: {names}" if names else "no extensions are installed"
