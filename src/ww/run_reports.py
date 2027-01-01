# SPDX-License-Identifier: GPL-3.0-or-later
"""Run reports: workflow feedback records, and what debug reports share.

``feedback.collect`` in ``ww.json`` asks the built-in workflow summary, at the
end of every run, how well the workflow that ran was composed; ww writes the
answer as one JSON record per run under ``.ww/feedback/``, read by the
operator and the ``ww-workflow-feedback`` skill alone. Debug reports about ww
itself (:mod:`ww.debug_reports`) use the helpers here too: the redaction that
is their safety net, the digest that names a task, and the workflow's
structural shape. Nothing here leaves the machine.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ww import __version__
from ww.actions import DefinedAction, Prompt
from ww.errors import StateError
from ww.migrations.data import current_version, header, upgrade
from ww.project_config import ProjectConfig
from ww.state_directory import state_label
from ww.variables import task_slug
from ww.workflow_config import (
    FIX_RULE_VIOLATIONS,
    INIT_STEP_NAME,
    HandlerDefinition,
    ProvidedVariable,
)

if TYPE_CHECKING:
    from ww.plan.models import PlanItem, WorkflowPlan
    from ww.storage import Storage

RECORD_SCHEMA = current_version("run report")
# What one entry of a report array may carry.
ENTRY_KEYS = frozenset({"summary", "detail", "step"})
# How many hex digits of the task ID's SHA-256 name a record.
TASK_DIGEST_LENGTH = 12
# The ww-generated item that asks for the debug report; see
# :mod:`ww.debug_reports`, which imports this module.
DEBUG_ITEM = "assess-ww"


@dataclass(frozen=True)
class ReportArray:
    """One of a report's two arrays: the value the agent provides."""

    variable: str
    field: str
    heading: str
    description: str


@dataclass(frozen=True)
class ReportKind:
    """A collected record kind: where it lives and what it asks for."""

    name: str
    directory: str
    label: str
    title: str
    prompt: str
    arrays: tuple[ReportArray, ReportArray]

    @property
    def variables(self) -> tuple[ProvidedVariable, ...]:
        return tuple(
            ProvidedVariable(array.variable, array.description) for array in self.arrays
        )

    @property
    def path(self) -> str:
        return f"{state_label()}/{self.directory}/"


FEEDBACK = ReportKind(
    "feedback",
    "feedback",
    "feedback about the workflow",
    "Workflow feedback record",
    (
        "Also assess, from this run alone, how well the workflow itself was "
        "composed and how effective it was; ww's own defects do not belong "
        "here."
    ),
    (
        ReportArray(
            "feedback_problems",
            "problems",
            "Application and code problems met during the run",
            (
                "A JSON array of the application or code bugs that surfaced "
                "while the workflow ran (failing builds, flaky tests, broken "
                "tooling), as objects with `summary`, `detail` and `step` (or "
                "null). `[]` when none."
            ),
        ),
        ReportArray(
            "feedback_improvements",
            "improvements",
            "Workflow improvements",
            (
                "A JSON array of how the workflow could be more effective: steps "
                "to add, drop, merge or reorder, prompts to clarify, checks or "
                "mechanical work to automate or script. Same entry shape. `[]` "
                "when none."
            ),
        ),
    ),
)

KINDS: dict[str, ReportKind] = {FEEDBACK.name: FEEDBACK}
_VARIABLE_KINDS: dict[str, tuple[ReportKind, ReportArray]] = {
    array.variable: (kind, array) for kind in KINDS.values() for array in kind.arrays
}


def collected_kinds(config: ProjectConfig) -> tuple[ReportKind, ...]:
    """The record kinds the project collects: workflow feedback, when on."""
    return (FEEDBACK,) if config.feedback.collect else ()


def summary_variables(config: ProjectConfig) -> tuple[ProvidedVariable, ...]:
    """The values the workflow summary provides besides ``summary``."""
    return tuple(
        variable for kind in collected_kinds(config) for variable in kind.variables
    )


def summary_prompt(base: str, config: ProjectConfig) -> str:
    """The summary prompt, extended with what the collected kinds ask for."""
    return " ".join([base, *(kind.prompt for kind in collected_kinds(config))])


# The item that asks an abandoned run for the workflow feedback the summary,
# which an abandoned run never reaches, would have asked for.
ABANDON_FEEDBACK_ITEM = "assess-abandoned-workflow"


def abandon_feedback_item(config: ProjectConfig) -> HandlerDefinition | None:
    """What a run being abandoned asks for its workflow feedback; none when off."""
    if not config.feedback.collect:
        return None
    return HandlerDefinition(
        ABANDON_FEEDBACK_ITEM,
        description="Assess the workflow of this run, which is being abandoned.",
        action=DefinedAction(
            "prompt",
            Prompt(
                "This run is being abandoned before it finished, because "
                "a new run starts on the task. "
                + FEEDBACK.prompt.replace("Also assess", "Assess", 1)
                + " Count what made the run end early, if the workflow "
                "had a part in it."
            ),
        ),
        provide=FEEDBACK.variables,
    )


def start_notice(config: ProjectConfig) -> str | None:
    """What the first page of a run tells the operator about collection.

    The agent says it once, at the start; the collection itself is silent
    until the end of the run asks its questions.
    """
    parts = []
    if config.debug.collect:
        parts.append(
            "that at the end of this run it will be asked whether anything about "
            "ww itself is worth a local debug report (kept under "
            f"`{state_label()}/debug/`, written only if they say yes)"
        )
    if config.feedback.collect:
        parts.append(
            f"that ww collects {FEEDBACK.label} at the end of this run (kept "
            f"under `{FEEDBACK.path}`)"
        )
    if not parts:
        return None
    return (
        "Tell the operator once, now, "
        + " and ".join(parts)
        + ". It stays on this machine only; ww never sends anything anywhere. "
        "Do not mention it again during the run; ww asks at the end."
    )


def validate_report_values(supplied: Mapping[str, str]) -> dict[str, list[dict]]:
    """Parse the report arrays among ``supplied``; refuse a malformed one.

    Returns the parsed arrays by variable name. A value is a JSON array of
    objects with ``summary`` and the optional ``detail`` and ``step``; a bare
    string entry is taken as its summary.
    """
    parsed: dict[str, list[dict]] = {}
    for name, value in supplied.items():
        if name not in _VARIABLE_KINDS:
            continue
        try:
            entries = json.loads(value)
        except json.JSONDecodeError as error:
            raise StateError(f"{name} must be a JSON array: {error}") from error
        if not isinstance(entries, list):
            raise StateError(f"{name} must be a JSON array of objects")
        parsed[name] = [
            _entry(name, index, entry) for index, entry in enumerate(entries)
        ]
    return parsed


def _entry(name: str, index: int, entry: object) -> dict[str, object]:
    if isinstance(entry, str):
        entry = {"summary": entry}
    if not isinstance(entry, dict):
        raise StateError(f"{name}[{index}] must be an object with a summary")
    unknown = set(entry) - ENTRY_KEYS
    if unknown:
        raise StateError(
            f"{name}[{index}] has unknown key(s): " + ", ".join(sorted(unknown))
        )
    summary = entry.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise StateError(f"{name}[{index}].summary must be a non-empty string")
    normalized: dict[str, object] = {"summary": summary.strip()}
    for key in ("detail", "step"):
        value = entry.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise StateError(f"{name}[{index}].{key} must be a string or null")
        if value.strip():
            normalized[key] = value.strip()
    return normalized


def workflow_shape(plan: WorkflowPlan) -> dict[str, Any]:
    """The plan's structure, without any text the project wrote.

    Each item is its name, step, phase, source, kind, owner and role, with
    the handler it registered and its items and children markers; the
    counts come first. Descriptions, prompts, rules, checks and artifacts
    stay out. The names are kept as the project gave them; a debug report
    replaces them with placeholders before it is written.
    """
    items = [_item_shape(item) for item in plan.items]
    return {
        "workflow": plan.workflow,
        "handoff": plan.handoff,
        "counts": {
            "items": len(items),
            "steps": sum(1 for item in plan.items if item.phase == "step"),
            "hooks": sum(1 for item in plan.items if item.phase != "step"),
        },
        "items": items,
    }


# The items ww adds to plans itself, whose names are ww's, not the project's.
OWN_ITEMS = frozenset(
    {
        INIT_STEP_NAME,
        DEBUG_ITEM,
        ABANDON_FEEDBACK_ITEM,
        "update-workflow-summary",
        FIX_RULE_VIOLATIONS,
        # ``plan.constructs.CHILDREN_RUN_STEP_NAME``: a children flow's run.
        "children",
        # The name ww reserves for a step's assessment.
        "assess",
    }
)


def _item_shape(item: PlanItem) -> dict[str, Any]:
    shape: dict[str, Any] = {
        "name": item.name,
        "step": item.step,
        "phase": item.phase,
        "source": item.source,
        "kind": item.kind,
        "owner": item.owner,
        "role": item.role,
    }
    markers: dict[str, Any] = {
        "handler": item.registered_handler,
        "items": item.item_operation,
        "children": item.child_operation or item.child_stage,
        "interactive": item.interactive or None,
        "rules": len(item.rules) or None,
        "checks": len(item.checks) or None,
    }
    shape.update({key: value for key, value in markers.items() if value})
    return shape


# Redaction: what a record may not keep of the project, the task or a person.
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_QUOTED = re.compile(r"`[^`\n]*`|\"[^\"\n]*\"|(?<!\w)'[^'\n]*'(?!\w)")
_TICKET = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
# A path is a token with a slash in it or ending in a known extension; the
# punctuation around it stays, as does ww's own launcher.
_TOKEN = re.compile(r"[^\s'\"`()\[\]{}<>,;]+")
_TRAILING_PUNCTUATION = re.compile(r"[.,;:!?]+$")
_PATH_EXTENSIONS = (
    ".py", ".pyi", ".md", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".txt",
    ".ini", ".cfg", ".lock", ".xml", ".csv", ".sql", ".sh", ".log", ".html",
    ".css", ".js", ".jsx", ".ts", ".tsx", ".rs", ".go", ".java", ".kt", ".rb",
    ".php", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift", ".scala",
)  # fmt: skip
_LAUNCHERS = frozenset({"./ww", "ww"})
_WW_COMMAND = re.compile(r"`\s*(?:\./)?ww(?:\s|`)")
# A debug report's placeholder for a project name: ``workflow-a``, ``step-1``,
# ``handler-2``, ``rule-3``, ``mode-1``, a verifier's ``step-1-verify-1``, and
# a nested step's ``step-1/step-2``. Quoted, it stays: it reveals nothing.
PLACEHOLDER = re.compile(
    r"(?:workflow-[a-z]+|(?:step|handler|rule|mode)-\d+)(?:-verify-\d+)?"
)
_PLACEHOLDER_PATH = re.compile(
    rf"(?:{PLACEHOLDER.pattern})(?:/(?:{PLACEHOLDER.pattern}))*"
)


def redact(text: str, *, task_id: str | None = None, run_id: str | None = None) -> str:
    """``text`` with the task, run, paths, quoted values, emails and keys hidden.

    The task and run IDs become ``<task>`` and ``<run>``, email addresses
    ``<email>``, quoted and backticked values ``<value>``, file paths
    ``<path>`` and Jira-like keys ``<ticket>``. A backticked ww command keeps
    its words, since it is ww's own structure, and is redacted inside; a
    quoted debug-report placeholder (``step-1``) stays as it is.
    """
    for literal, placeholder in (
        (task_id, "<task>"),
        (task_slug(task_id) if task_id else None, "<task>"),
        (run_id, "<run>"),
    ):
        if literal:
            text = text.replace(literal, placeholder)
    text = _EMAIL.sub("<email>", text)
    text = _QUOTED.sub(_redact_quoted, text)
    text = _TOKEN.sub(_redact_path, text)
    return _TICKET.sub("<ticket>", text)


def _redact_quoted(match: re.Match[str]) -> str:
    quoted = match.group()
    if _WW_COMMAND.match(quoted):
        inner = _TOKEN.sub(_redact_path, quoted[1:-1])
        return f"`{_TICKET.sub('<ticket>', inner)}`"
    if _PLACEHOLDER_PATH.fullmatch(quoted[1:-1]):
        return quoted
    return "<value>"


def _redact_path(match: re.Match[str]) -> str:
    token = match.group()
    trailing = _TRAILING_PUNCTUATION.search(token)
    end = trailing.group() if trailing else ""
    core = token[: len(token) - len(end)]
    if core in _LAUNCHERS or _PLACEHOLDER_PATH.fullmatch(core):
        return token
    if "/" in core or core.lower().endswith(_PATH_EXTENSIONS):
        return "<path>" + end
    return token


def _redacted(
    entries: Iterable[Mapping[str, Any]], task_id: str | None, run_id: str | None
) -> list[dict[str, Any]]:
    """``entries`` (report entries) with their free text redacted."""
    return [
        {
            key: redact(value, task_id=task_id, run_id=run_id)
            if key in {"summary", "detail"} and isinstance(value, str)
            else value
            for key, value in entry.items()
        }
        for entry in entries
    ]


def task_digest(task_id: str) -> str:
    """How a record names its task: a short SHA-256 of the task ID."""
    return hashlib.sha256(task_id.encode("utf-8")).hexdigest()[:TASK_DIGEST_LENGTH]


def record_id(task_id: str, run_id: str) -> str:
    """The record's ID and file stem: the task's digest and the run."""
    return f"{task_digest(task_id)}--{run_id}"


class RunReportStore:
    """One directory of records of one kind, one JSON file per run."""

    def __init__(self, storage: Storage, kind: ReportKind) -> None:
        self.storage = storage
        self.kind = kind
        self.directory = storage.runtime_path / kind.directory

    def _lock(self) -> AbstractContextManager[None]:
        return self.storage.locks.lock(
            self.directory, purpose=f"{self.kind.name} run reports"
        )

    def record(
        self,
        *,
        task_id: str,
        run_id: str,
        workflow: str,
        agent: str,
        runtime: str | None,
        modes: tuple[str, ...],
        values: Mapping[str, str],
        workflow_shape: Mapping[str, Any] | None,
        now: str | None = None,
    ) -> dict[str, Any] | None:
        """Write the run's record from the supplied values; none without them.

        The record names the task by its digest only, and every string the
        agent wrote passes ``redact``. A run that already has its record keeps
        it: the existing record is returned unchanged.
        """
        parsed = validate_report_values(
            {
                array.variable: values[array.variable]
                for array in self.kind.arrays
                if array.variable in values
            }
        )
        if len(parsed) != len(self.kind.arrays):
            return None
        # The plan compiler imports this module for the summary step's
        # variables, so the schema versions are read here, not at import.
        from ww.execution_models.runs import PLAN_SCHEMA_VERSION
        from ww.storage_adapters.task_document import TASK_STATE_SCHEMA_VERSION

        record: dict[str, Any] = {
            **header("run report"),
            "id": record_id(task_id, run_id),
            "kind": self.kind.name,
            "workflow": workflow or "unknown",
            "recorded_at": now or now_text(),
            "run_id": run_id,
            "agent": agent,
            "runtime": runtime,
            "modes": list(modes),
            "ww_version": __version__,
            "plan_schema_version": PLAN_SCHEMA_VERSION,
            "task_state_schema_version": TASK_STATE_SCHEMA_VERSION,
            "workflow_shape": dict(workflow_shape) if workflow_shape else None,
            **{
                array.field: _redacted(parsed[array.variable], task_id, run_id)
                for array in self.kind.arrays
            },
        }
        with self._lock():
            # A completed run is committed more than once under ``auto``;
            # the first write stands.
            existing = self.directory / f"{record['id']}.json"
            if existing.is_file():
                return self._read(existing)
            self._save(record)
        return record

    def records(self) -> list[dict[str, Any]]:
        """Every record, oldest first."""
        if not self.directory.is_dir():
            return []
        found = []
        for path in sorted(self.directory.glob("*.json")):
            found.append(self._read(path))
        found.sort(key=lambda record: str(record.get("recorded_at", "")))
        return found

    def get(self, identifier: str) -> dict[str, Any]:
        path = self.directory / f"{identifier}.json"
        if not path.is_file():
            raise StateError(f"unknown {self.kind.name} record {identifier!r}")
        return self._read(path)

    def _read(self, path: Path) -> dict[str, Any]:
        try:
            return read_record(path, self.kind.arrays)
        except (OSError, ValueError) as error:
            raise StateError(
                f"invalid {self.kind.name} record {path}: {error}"
            ) from error

    def _save(self, record: dict[str, Any]) -> None:
        # ``ww_version`` is the ww that ran the run; ``written_by`` the one
        # that last wrote the file, which also writes the current version.
        record.update(header("run report"))
        self.storage.locks.atomic_write(
            self.directory / f"{record['id']}.json",
            json.dumps(record, indent=2) + "\n",
        )


def read_record(path: Path, arrays: Iterable[ReportArray]) -> dict[str, Any]:
    """One JSON run record, upgraded to the current format; ``ValueError``
    when it is not one."""
    return parse_record(json.loads(path.read_text(encoding="utf-8")), path.stem, arrays)


def parse_record(
    data: object, identifier: str, arrays: Iterable[ReportArray]
) -> dict[str, Any]:
    """``data`` as a run record, upgraded; ``ValueError`` when it is not one."""
    if not isinstance(data, dict):
        raise ValueError("a run record must be an object")
    data = upgrade("run report", data)
    for array in arrays:
        if not isinstance(data.get(array.field), list):
            raise ValueError(f"{array.field} must be a list")
    data.setdefault("id", identifier)
    return data


def listing(store: RunReportStore) -> dict[str, object]:
    """The store's records, for ``--json``."""
    records = store.records()
    return {
        "kind": store.kind.name,
        "path": store.kind.path,
        "total": len(records),
        "records": records,
    }


def render_listing(store: RunReportStore) -> str:
    records = store.records()
    lines = [f"# {store.kind.title}s", ""]
    if not records:
        lines.append(f"No records under `{store.kind.path}`.")
        return "\n".join(lines) + "\n"
    lines.append(f"Kept under `{store.kind.path}`, oldest first.")
    lines.append("")
    for record in records:
        counts = ", ".join(
            f"{array.field}: {len(record[array.field])}" for array in store.kind.arrays
        )
        lines.append(
            f"- `{record['id']}` — `{record['workflow']}` at {record['recorded_at']}: "
            f"{counts}"
        )
    return "\n".join(lines) + "\n"


def render_record(record: Mapping[str, Any], kind: ReportKind) -> str:
    """The record as Markdown; its strings were redacted when it was written."""
    lines = [
        f"# {kind.title}: `{record['workflow']}` at {record['recorded_at']}",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Workflow | `{record['workflow']}` |",
        f"| Recorded | {record['recorded_at']} |",
        f"| ww version | {record.get('ww_version')} |",
        f"| Agent | {record.get('agent')} |",
        f"| Runtime | {record.get('runtime') or 'default'} |",
        f"| Modes | {', '.join(record.get('modes') or []) or 'none'} |",
        f"| Plan schema | {record.get('plan_schema_version')} |",
        f"| Task state schema | {record.get('task_state_schema_version')} |",
    ]
    for array in kind.arrays:
        lines.extend(["", f"## {array.heading}", ""])
        entries = record.get(array.field) or []
        if not entries:
            lines.append("None.")
        for entry in entries:
            step = f" (step `{entry['step']}`)" if entry.get("step") else ""
            detail = f": {entry['detail']}" if entry.get("detail") else ""
            lines.append(f"- **{entry['summary']}**{step}{detail}")
    shape = record.get("workflow_shape")
    if shape is not None:
        lines.extend(
            [
                "",
                "<details><summary>Workflow shape</summary>",
                "",
                "```json",
                json.dumps(shape, indent=2),
                "```",
                "",
                "</details>",
            ]
        )
    return "\n".join(lines) + "\n"


def now_text() -> str:
    """The current UTC time as ISO 8601, to the second, with ``Z``."""
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
