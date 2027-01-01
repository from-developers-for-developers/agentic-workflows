# SPDX-License-Identifier: GPL-3.0-or-later
"""Debug reports: what the operator agreed to keep about ww's own behaviour.

With ``debug.collect`` on in ``ww.json``, the end of every run, completed or
abandoned, has the session that drove it look back for anything about ww
itself worth reporting: an error, a bug, a blocker, an inconvenience, or an
event ww observed (a ``fail``, a forced ``next``, a dispute, a stop for the
operator). Only when there is something does the agent ask the operator, in
a sentence or two, whether to write a report, and only a yes writes one:
ww writes nothing on its own. A report is one Markdown file under
``.ww/debug/`` that names the project's workflows, steps, handlers, rules and
modes only by placeholders (``workflow-a``, ``step-1``, ``handler-1``, ...),
used consistently within it; ww's redaction stays as a safety net. It never
leaves the machine by ww's doing: ``ww debug show`` prints it for the
operator to hand to ww's developers however they choose.

Under the ``auto`` runtime a written report waits for its sensitivity check,
the built-in ``ww-check-debug-report`` workflow, whose cheap worker reviews
it and records a warning with ``ww debug flag`` when something in it may not
be shared. The ``single`` runtime has no such check.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ww import __version__
from ww.actions import DefinedAction, Prompt
from ww.errors import StateError
from ww.executable import ww_command
from ww.project_config import ProjectConfig, load_project_config
from ww.run_reports import (
    ABANDON_FEEDBACK_ITEM,
    DEBUG_ITEM,
    OWN_ITEMS,
    abandon_feedback_item,
    now_text,
    read_record,
    redact,
    task_digest,
    workflow_shape,
)
from ww.state_directory import state_label
from ww.variables import task_slug
from ww.workflow_config import HandlerDefinition, ProvidedVariable

if TYPE_CHECKING:
    from ww.plan.models import PlanItem, WorkflowPlan
    from ww.storage import Storage

DIRECTORY = "debug"
REPORT_SCHEMA = 1
# The value the agent supplies: ``none``, or the report as a JSON object.
REPORT_VARIABLE = "debug_report"
NO_REPORT = "none"
# The built-in workflow that checks a report for what may not be shared.
CHECK_WORKFLOW = "ww-check-debug-report"
# Where a report stands with that check.
CHECK_PENDING = "pending"
CHECK_PASSED = "passed"
CHECK_FLAGGED = "flagged"
CHECK_NOT_RUN = "not-run"
# Who recorded an event: ww observing the run, or the operator noting it.
EVENT_SOURCES = ("ww", "operator")
# Events recorded before the run ends wait here, one file per task or
# request, until the run's report takes them or the operator declines one.
PENDING_DIRECTORY = "pending"
# The first line of a report file: its metadata, as an HTML comment, which a
# Markdown viewer hides and ``debug show`` leaves out.
_METADATA = re.compile(r"\A<!-- ww-debug-report (\{.*\}) -->\n?")
_REPORT_KEYS = frozenset(
    {"title", "errors", "commands", "actual", "expected", "details"}
)
_OPERATOR_NOTES = "## Operator notes"

NO_PROJECT_DATA_RULE = (
    "**Never reveal the project.** A report is meant for ww's developers, "
    "outside this project, so it must not contain anything from the project: "
    "no real workflow, step, handler, rule, mode or task name, no "
    "description, requirement, prompt, path, code, commit message, ticket key "
    "or person. Name each of them only by its placeholder from the list "
    "below (`workflow-a`, `step-1`, `handler-1`, `rule-1`, ...), the same one "
    "for the same name throughout, and describe the bug only in those terms; "
    "ww's own names (`./ww` commands, `ww-…` workflows, `init`, `assess-ww`, "
    "`update-workflow-summary`) may stay. ww replaces and redacts what slips "
    "through, but only as a safety net."
)

PROMPT = (
    "Look back over this whole run for anything about ww itself worth "
    "reporting to ww's developers: a ww command that errored or was refused "
    "although it should have passed, a page that misled you or lacked a "
    "command you needed, a crash, a handler ww mishandled, a blocker, an "
    "inconvenience, or one of the events ww observed, listed below (a fail, a "
    "forced next, a dispute, a stop for the operator). Only ww the tool "
    "counts, not the project's code.\n"
    "- Nothing worth reporting: supply `debug_report=none` without asking.\n"
    "- Otherwise ask the operator whether to write a debug report, saying in "
    "one or two sentences what it would cover, and wait for the answer (with "
    "the host's choice tool when there is one). Only a yes writes a report: "
    "after a no, a dismissal or no answer, supply `debug_report=none`.\n"
    "- On a yes, supply `debug_report` as the JSON object described below. "
    "ww keeps it on this machine, in its state folder; the operator hands it "
    "on themselves, if they want, with `ww debug show`.\n\n" + NO_PROJECT_DATA_RULE
)

VARIABLE_DESCRIPTION = (
    "`none` when nothing is worth reporting or the operator did not say yes; "
    "otherwise a JSON object: `title` (one line naming the problem), `errors` "
    "(an array of the exact ww error messages seen), `commands` (an array of "
    "the ww commands and operations that led to it, in order), `actual` (what "
    "happened), `expected` (what should have happened) and optionally "
    "`details` (anything else that helps reproduce it). Placeholders only: "
    "never a name or text from the project."
)


def reports_path() -> str:
    """The folder of the reports, as text names it."""
    return f"{state_label()}/{DIRECTORY}/"


def report_id(task_id: str, run_id: str) -> str:
    """A report's ID and file stem: the task's digest and the run's number.

    The run ID's workflow name stays out, since it is the project's; a report
    an earlier ww wrote keeps the ID it had.
    """
    return f"{task_digest(task_id)}--{run_id.split('-', 1)[0]}"


def debug_item(config: ProjectConfig, workflow: str) -> HandlerDefinition | None:
    """The item that asks for a debug report, when debug info is collected.

    It is compiled right before the workflow summary and performed by the
    session that drove the run, the manager under ``auto``, so the answer
    comes from whoever met ww's pages and commands. Its page lists the
    placeholders and the events ww observed (:meth:`DebugReportStore.notice`).
    The sensitivity check's own runs are not asked.
    """
    if not config.debug.collect or workflow == CHECK_WORKFLOW:
        return None
    return HandlerDefinition(
        DEBUG_ITEM,
        description="Ask the operator whether ww itself is worth a debug report.",
        action=DefinedAction("prompt", Prompt(PROMPT)),
        provide=(ProvidedVariable(REPORT_VARIABLE, VARIABLE_DESCRIPTION),),
    )


def abandon_report_items(
    config: ProjectConfig, workflow: str
) -> tuple[HandlerDefinition, ...]:
    """What a run being abandoned asks, as a finished run would: none when off."""
    return tuple(
        item
        for item in (debug_item(config, workflow), abandon_feedback_item(config))
        if item is not None
    )


def check_command(identifier: str, agent: str) -> str:
    """The command that starts the sensitivity check of report ``identifier``."""
    return (
        f"{ww_command()} start --workflow {CHECK_WORKFLOW} --agent {agent} "
        f'--runtime auto --requirements "Check the debug report {identifier} for '
        f'sensitive or project-identifying content." --description "Check debug '
        f'report {identifier}" --role manager'
    )


def asks_for_reports(item: PlanItem) -> bool:
    """Whether completing ``item`` supplies report values to validate."""
    return item.summary or item.name in {DEBUG_ITEM, ABANDON_FEEDBACK_ITEM}


def parse_report_value(value: str) -> dict[str, Any] | None:
    """The report the agent supplied, or ``None`` for ``none``; refuse a bad one."""
    if value.strip().lower() == NO_REPORT:
        return None
    try:
        report = json.loads(value)
    except json.JSONDecodeError as error:
        raise StateError(
            f"{REPORT_VARIABLE} must be `none` or a JSON object: {error}"
        ) from error
    if report is None:
        return None
    if not isinstance(report, dict):
        raise StateError(f"{REPORT_VARIABLE} must be `none` or a JSON object")
    unknown = set(report) - _REPORT_KEYS
    if unknown:
        raise StateError(
            f"{REPORT_VARIABLE} has unknown key(s): " + ", ".join(sorted(unknown))
        )
    parsed: dict[str, Any] = {}
    for key in ("title", "actual", "expected"):
        text = report.get(key)
        if not isinstance(text, str) or not text.strip():
            raise StateError(f"{REPORT_VARIABLE}.{key} must be a non-empty string")
        parsed[key] = text.strip()
    if "\n" in parsed["title"]:
        raise StateError(f"{REPORT_VARIABLE}.title must be one line")
    for key in ("errors", "commands"):
        entries = report.get(key, [])
        if not isinstance(entries, list) or not all(
            isinstance(entry, str) for entry in entries
        ):
            raise StateError(f"{REPORT_VARIABLE}.{key} must be an array of strings")
        parsed[key] = [entry.strip() for entry in entries if entry.strip()]
    details = report.get("details")
    if details is not None and not isinstance(details, str):
        raise StateError(f"{REPORT_VARIABLE}.details must be a string")
    parsed["details"] = (details or "").strip()
    return parsed


def validate_report_value(supplied: Mapping[str, str]) -> None:
    """Refuse a malformed ``debug_report`` among ``supplied``."""
    if REPORT_VARIABLE in supplied:
        parse_report_value(supplied[REPORT_VARIABLE])


# A judged rule's verifier: the step's own name, then ww's suffix.
_VERIFIER = re.compile(r"(.+)(-verify-\d+)")


def _own(name: str) -> bool:
    return name.startswith(("ww-", "ww/")) or name in OWN_ITEMS


class Placeholders:
    """The project's names and the neutral placeholders a report uses instead.

    Workflows become ``workflow-a``, ``workflow-b``…; steps ``step-1``…;
    hooks and handlers ``handler-1``…; rules ``rule-1``…; modes ``mode-1``….
    ww's own names stay. The same name always gets the same placeholder.
    """

    _PREFIXES = {
        "workflow": "workflow-",
        "step": "step-",
        "handler": "handler-",
        "rule": "rule-",
        "mode": "mode-",
    }

    def __init__(self) -> None:
        self.names: dict[str, str] = {}
        self._counts: dict[str, int] = {}

    def add(self, name: str | None, category: str) -> None:
        if not name or not name.strip() or _own(name) or name in self.names:
            return
        verifier = _VERIFIER.fullmatch(name)
        if verifier is not None:
            self.add(verifier.group(1), category)
            self.names[name] = self.get(verifier.group(1)) + verifier.group(2)
            return
        count = self._counts.get(category, 0) + 1
        self._counts[category] = count
        suffix = _letters(count) if category == "workflow" else str(count)
        self.names[name] = self._PREFIXES[category] + suffix

    def get(self, name: str) -> str:
        """``name``'s placeholder, ``name`` itself when it is ww's own."""
        if _own(name):
            return name
        if name in self.names:
            return self.names[name]
        if "/" in name:
            return "/".join(self.get(part) for part in name.split("/"))
        return self.names.get(name, name)

    def apply(self, text: str) -> str:
        """``text`` with every known project name replaced by its placeholder."""
        for name in sorted(self.names, key=len, reverse=True):
            text = re.sub(
                rf"(?<![\w-]){re.escape(name)}(?![\w-])", self.names[name], text
            )
        return text

    @classmethod
    def of_plan(cls, plan: WorkflowPlan) -> Placeholders:
        placeholders = cls()
        placeholders.add(plan.workflow, "workflow")
        for item in plan.items:
            placeholders.add(item.workflow, "workflow")
        for mode in plan.modes:
            placeholders.add(mode, "mode")
        for item in plan.items:
            for path in (*item.ancestors, item.step):
                for part in path.split("/"):
                    placeholders.add(part, "step")
            placeholders.add(item.name, "step" if item.phase == "step" else "handler")
            placeholders.add(item.registered_handler, "handler")
        for item in plan.items:
            for rule in item.rules:
                placeholders.add(rule.id, "rule")
        return placeholders

    @classmethod
    def of_shape(cls, shape: Mapping[str, Any] | None) -> Placeholders:
        """The placeholders of a structural shape, as an older record kept it."""
        placeholders = cls()
        if not isinstance(shape, Mapping):
            return placeholders
        if isinstance(shape.get("workflow"), str):
            placeholders.add(shape["workflow"], "workflow")
        items = [item for item in shape.get("items") or [] if isinstance(item, Mapping)]
        for item in items:
            if isinstance(item.get("step"), str):
                for part in item["step"].split("/"):
                    placeholders.add(part, "step")
            if isinstance(item.get("name"), str):
                placeholders.add(
                    item["name"], "step" if item.get("phase") == "step" else "handler"
                )
            if isinstance(item.get("handler"), str):
                placeholders.add(item["handler"], "handler")
        return placeholders

    def lines(self) -> list[str]:
        return [
            f"`{name}` → `{placeholder}`" for name, placeholder in self.names.items()
        ]


def _letters(count: int) -> str:
    letters = ""
    while count:
        count, remainder = divmod(count - 1, 26)
        letters = chr(ord("a") + remainder) + letters
    return letters


def hidden_shape(
    shape: Mapping[str, Any], placeholders: Placeholders
) -> dict[str, Any]:
    """``shape`` with every project name replaced by its placeholder."""
    hidden = dict(shape)
    if isinstance(shape.get("workflow"), str):
        hidden["workflow"] = placeholders.get(shape["workflow"])
    hidden["items"] = [
        {
            **item,
            **{
                key: placeholders.get(item[key])
                for key in ("name", "step", "handler")
                if isinstance(item.get(key), str)
            },
        }
        for item in shape.get("items") or []
        if isinstance(item, Mapping)
    ]
    return hidden


@dataclass(frozen=True)
class DebugReport:
    """One report file: its metadata and its Markdown."""

    id: str
    recorded_at: str
    title: str
    check: str
    warning: str | None
    body: str
    path: Path

    def to_dict(self, *, body: bool = True) -> dict[str, object]:
        data: dict[str, object] = {
            "id": self.id,
            "recorded_at": self.recorded_at,
            "title": self.title,
            "check": self.check,
            "warning": self.warning,
            "path": str(self.path),
        }
        if body:
            data["markdown"] = self.markdown()
        return data

    def markdown(self) -> str:
        """The report as ``debug show`` prints it: its warning first, if any."""
        if self.check == CHECK_FLAGGED and self.warning:
            return (
                "> **Warning: this report may not be safe to share.** "
                f"{self.warning}\n\n" + self.body
            )
        return self.body

    def check_label(self) -> str:
        return {
            CHECK_PENDING: "sensitivity check pending",
            CHECK_PASSED: "sensitivity check passed",
            CHECK_FLAGGED: f"WARNING: {self.warning}",
            CHECK_NOT_RUN: "no sensitivity check",
        }.get(self.check, self.check)


class DebugReportStore:
    """``.ww/debug/``: one Markdown file per report, and the pending events."""

    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self.directory = storage.runtime_path / DIRECTORY

    def _lock(self) -> AbstractContextManager[None]:
        return self.storage.locks.lock(self.directory, purpose="debug reports")

    def collecting(self) -> bool:
        """Whether the project collects debug info now."""
        return load_project_config(self.storage.project_config_path).debug.collect

    def path(self, identifier: str) -> Path:
        return self.directory / f"{identifier}.md"

    # Reports -----------------------------------------------------------------

    def record_run(
        self,
        *,
        task_id: str,
        run_id: str,
        plan: WorkflowPlan,
        runtime: str | None,
        outcome: str,
        value: str,
        request_id: str | None = None,
        now: str | None = None,
    ) -> DebugReport | None:
        """Write the run's report from the agent's value; none for ``none``.

        The pending events of the task and of ``request_id``, the bootstrap
        request the run was bound from, go into the report, or are dropped
        when the operator wanted none. A run that already has its report keeps
        it, since a completed run is committed more than once under ``auto``.
        """
        report = parse_report_value(value)
        identifier = report_id(task_id, run_id)
        with self._lock():
            if self.path(identifier).is_file():
                return self._read(self.path(identifier))
            owners = [task_id] + ([request_id] if request_id else [])
            events = self._take_pending(owners)
            if report is None:
                return None
            placeholders = Placeholders.of_plan(plan)
            title = _clean(report["title"], placeholders, task_id, run_id)
            body = _render_report(
                report,
                title=title,
                placeholders=placeholders,
                shape=hidden_shape(workflow_shape(plan), placeholders),
                events=events,
                facts={
                    "ww version": __version__,
                    "Runtime": runtime or "single",
                    "Agent": plan.agent,
                    "Run outcome": outcome,
                    "Modes": ", ".join(placeholders.get(mode) for mode in plan.modes)
                    or "none",
                    **_schemas(),
                },
                task_id=task_id,
                run_id=run_id,
            )
            written = DebugReport(
                id=identifier,
                recorded_at=now or now_text(),
                title=title,
                check=CHECK_PENDING if runtime == "auto" else CHECK_NOT_RUN,
                warning=None,
                body=body,
                path=self.path(identifier),
            )
            self._save(written)
        return written

    def reports(self) -> list[DebugReport]:
        """Every report, oldest first; an older JSON record is converted first."""
        if not self.directory.is_dir():
            return []
        with self._lock():
            for legacy in sorted(self.directory.glob("*.json")):
                self._convert(legacy)
        found = [self._read(path) for path in sorted(self.directory.glob("*.md"))]
        found.sort(key=lambda report: report.recorded_at)
        return found

    def get(self, identifier: str) -> DebugReport:
        if not self.directory.is_dir():
            # Nothing to read, and no lock file to create for it.
            return self._get(identifier)
        with self._lock():
            return self._get(identifier)

    def _get(self, identifier: str) -> DebugReport:
        """The report ``identifier``, converting an older record; under the lock."""
        identifier = identifier.removesuffix(".md")
        if "/" in identifier or "\\" in identifier:
            raise StateError(
                f"unknown debug report {identifier!r}; debug list names them"
            )
        legacy = self.directory / f"{identifier}.json"
        if legacy.is_file():
            self._convert(legacy)
        path = self.path(identifier)
        if not path.is_file():
            raise StateError(
                f"unknown debug report {identifier!r}; debug list names them"
            )
        return self._read(path)

    def latest_for(self, task_id: str) -> DebugReport | None:
        """The task's latest report, if one of its runs wrote one."""
        prefix = f"{task_digest(task_id)}--"
        reports = [report for report in self.reports() if report.id.startswith(prefix)]
        return reports[-1] if reports else None

    def flag(self, identifier: str, warning: str | None) -> DebugReport:
        """Record the sensitivity check's verdict: a warning, or none (passed)."""
        if warning is not None and not warning.strip():
            raise StateError("debug flag --warning needs the text of the warning")
        with self._lock():
            report = self._get(identifier)
            flagged = replace(
                report,
                check=CHECK_FLAGGED if warning else CHECK_PASSED,
                warning=" ".join(warning.split()) if warning else None,
            )
            self._save(flagged)
        return flagged

    def add_note(
        self,
        identifier: str,
        *,
        summary: str,
        detail: str | None = None,
        task_id: str | None = None,
        now: str | None = None,
    ) -> DebugReport:
        """Append the operator's note, redacted, to the report ``identifier``."""
        if not summary.strip():
            raise StateError("a note needs a non-empty summary")
        with self._lock():
            report = self._get(identifier)
            line = _event_line(_event("operator", summary, detail, now), task_id, None)
            body = report.body.rstrip("\n")
            if _OPERATOR_NOTES not in body:
                body += f"\n\n{_OPERATOR_NOTES}\n"
            noted = replace(report, body=f"{body}\n{line}\n")
            self._save(noted)
        return noted

    def _read(self, path: Path) -> DebugReport:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            raise StateError(f"invalid debug report {path}: {error}") from error
        return parse_report(text, path)

    def _save(self, report: DebugReport) -> None:
        metadata = {
            "schema": REPORT_SCHEMA,
            "written_by": __version__,
            "id": report.id,
            "recorded_at": report.recorded_at,
            "title": report.title,
            "check": report.check,
            "warning": report.warning,
        }
        self.storage.locks.atomic_write(
            report.path,
            f"<!-- ww-debug-report {json.dumps(metadata)} -->\n" + report.body,
        )

    def _convert(self, legacy: Path) -> None:
        """Turn an older JSON debug record into a report file, then remove it.

        Its names become placeholders by its own shape, and it had no
        sensitivity check; an unreadable record is left where it is.
        """
        target = legacy.with_suffix(".md")
        if not target.is_file():
            try:
                record = read_record(legacy, ())
            except (OSError, ValueError):
                return
            self._save(_converted(record, target))
        legacy.unlink(missing_ok=True)

    # Events ------------------------------------------------------------------

    def note(
        self,
        owner: str,
        *,
        source: str,
        summary: str,
        detail: str | None = None,
        once: bool = False,
        now: str | None = None,
    ) -> dict[str, Any] | None:
        """Keep one event for ``owner``, a task or request, until its run ends.

        ``ww`` events are kept only while debug info is collected; the
        operator's notes always are. ``once`` drops an event ``ww`` already
        recorded with the same words, so one stop is noted once, not on every
        transition that leaves the run stopped. The event, or ``None`` when
        nothing was kept.
        """
        if source not in EVENT_SOURCES:
            raise StateError(f"unknown event source {source!r}")
        if not summary.strip():
            raise StateError("an event needs a non-empty summary")
        if source == "ww" and not self.collecting():
            return None
        event = _event(source, summary, detail, now)
        with self._lock():
            pending = self.pending(owner)
            if once and any(
                (kept["source"], kept["summary"], kept.get("detail"))
                == (event["source"], event["summary"], event.get("detail"))
                for kept in pending
            ):
                return None
            path = self._pending_path(owner)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event) + "\n")
        return event

    def notice(self, owner: str, plan: WorkflowPlan) -> str:
        """What the page asking for a report says: placeholders and events.

        The page is local, so it names the project's names beside their
        placeholders; the report itself uses the placeholders only.
        """
        placeholders = Placeholders.of_plan(plan)
        names = "; ".join(placeholders.lines()) or "none: every name here is ww's own"
        pending = self.pending(owner)
        if pending:
            listed = "; ".join(
                f"{event.get('at')} ({event.get('source')}) {event['summary']}"
                + (f": {event['detail']}" if event.get("detail") else "")
                for event in pending
            )
            events = (
                "ww observed these events during this run; a report includes "
                f"them, with the same placeholders: {listed}"
            )
        else:
            events = "ww observed no events of its own during this run."
        return f"Placeholders for this run's names: {names}. {events}"

    def _pending_path(self, owner: str) -> Path:
        return self.directory / PENDING_DIRECTORY / f"{task_slug(owner)}.jsonl"

    def pending(self, owner: str) -> list[dict[str, Any]]:
        """The events kept for ``owner``; a line that cannot be read is skipped."""
        path = self._pending_path(owner)
        if not path.is_file():
            return []
        events = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and isinstance(event.get("summary"), str):
                events.append(event)
        return events

    def _take_pending(self, owners: Iterable[str]) -> list[dict[str, Any]]:
        """Collect and remove the owners' pending events, oldest first."""
        owners = list(owners)
        events = [event for owner in owners for event in self.pending(owner)]
        events.sort(key=lambda event: str(event.get("at", "")))
        for owner in owners:
            self._pending_path(owner).unlink(missing_ok=True)
        return events


def parse_report(text: str, path: Path) -> DebugReport:
    """The report a file at ``path`` holds as ``text``; nothing is read."""
    metadata: dict[str, Any] = {}
    match = _METADATA.match(text)
    if match is not None:
        try:
            loaded = json.loads(match.group(1))
        except json.JSONDecodeError:
            loaded = {}
        metadata = loaded if isinstance(loaded, dict) else {}
        text = text[match.end() :]
    title = metadata.get("title")
    if not isinstance(title, str) or not title:
        title = next(
            (line[2:].strip() for line in text.splitlines() if line.startswith("# ")),
            path.stem,
        )
    warning = metadata.get("warning")
    return DebugReport(
        id=path.stem,
        recorded_at=str(metadata.get("recorded_at") or ""),
        title=title,
        check=str(metadata.get("check") or CHECK_NOT_RUN),
        warning=warning if isinstance(warning, str) and warning else None,
        body=text,
        path=path,
    )


def _schemas() -> dict[str, str]:
    # The plan compiler imports this module, so the schema versions are read
    # when a report is written, not at import.
    from ww.execution_models.runs import PLAN_SCHEMA_VERSION
    from ww.storage_adapters.task_document import TASK_STATE_SCHEMA_VERSION

    return {
        "Plan schema": str(PLAN_SCHEMA_VERSION),
        "Task state schema": str(TASK_STATE_SCHEMA_VERSION),
    }


def _clean(
    text: str, placeholders: Placeholders, task_id: str | None, run_id: str | None
) -> str:
    """``text`` as a report may hold it: names replaced, then redacted."""
    return redact(placeholders.apply(text), task_id=task_id, run_id=run_id)


def _event(
    source: str, summary: str, detail: str | None, now: str | None
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "at": now or now_text(),
        "source": source,
        "summary": summary.strip(),
    }
    if detail is not None and detail.strip():
        event["detail"] = detail.strip()
    return event


def _event_line(
    event: Mapping[str, Any],
    task_id: str | None,
    run_id: str | None,
    placeholders: Placeholders | None = None,
) -> str:
    placeholders = placeholders or Placeholders()
    summary = _clean(str(event["summary"]), placeholders, task_id, run_id)
    detail = event.get("detail")
    text = f"- {event.get('at')} ({event.get('source')}) {summary}"
    if isinstance(detail, str) and detail:
        text += ": " + _clean(detail, placeholders, task_id, run_id)
    return text


def _render_report(
    report: Mapping[str, Any],
    *,
    title: str,
    placeholders: Placeholders,
    shape: Mapping[str, Any] | None,
    events: list[dict[str, Any]],
    facts: Mapping[str, str],
    task_id: str | None,
    run_id: str | None,
) -> str:
    def clean(text: str) -> str:
        return _clean(text, placeholders, task_id, run_id)

    lines = [f"# {title}", "", "| Fact | Value |", "| --- | --- |"]
    lines.extend(f"| {name} | {value} |" for name, value in facts.items())
    lines.extend(["", "## Errors seen", ""])
    errors = [clean(error) for error in report.get("errors") or []]
    if errors:
        lines.extend(["```text", *errors, "```"])
    else:
        lines.append("None.")
    lines.extend(["", "## ww commands and operations, in order", ""])
    commands = [clean(command) for command in report.get("commands") or []]
    lines.extend(
        [f"{number}. {command}" for number, command in enumerate(commands, 1)]
        or ["None recorded."]
    )
    for heading, key in (("Actual result", "actual"), ("Expected result", "expected")):
        lines.extend(
            ["", f"## {heading}", "", clean(str(report.get(key) or "")) or "—"]
        )
    lines.extend(["", "## Workflow structure", ""])
    lines.extend(_structure_lines(shape))
    lines.extend(["", "## Events ww observed", ""])
    lines.extend(
        [_event_line(event, task_id, run_id, placeholders) for event in events]
        or ["None."]
    )
    details = clean(str(report.get("details") or ""))
    if details:
        lines.extend(["", "## Other details", "", details])
    lines.extend(
        [
            "",
            "---",
            "",
            "_Written locally by ww's debug collection, on the operator's yes. "
            "The project's workflows, steps, handlers, rules and modes appear "
            "only as placeholders (`workflow-a`, `step-1`, `handler-1`, ...); "
            "paths, quoted values, emails and ticket keys are redacted._",
        ]
    )
    return "\n".join(lines) + "\n"


def _structure_lines(shape: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(shape, Mapping) or not isinstance(shape.get("items"), list):
        return ["Not recorded."]
    counts = shape.get("counts") if isinstance(shape.get("counts"), Mapping) else {}
    assert isinstance(counts, Mapping)
    lines = [
        f"Workflow `{shape.get('workflow')}`"
        + (", a handoff workflow" if shape.get("handoff") else "")
        + f": {counts.get('items', len(shape['items']))} items, "
        f"{counts.get('steps', '?')} steps, {counts.get('hooks', '?')} hooks.",
        "",
    ]
    for number, item in enumerate(shape["items"], 1):
        if not isinstance(item, Mapping):
            continue
        facts = [
            str(item.get(key))
            for key in ("phase", "kind", "owner", "role")
            if item.get(key)
        ]
        if item.get("step") and item.get("step") != item.get("name"):
            facts.insert(0, f"in `{item['step']}`")
        if item.get("handler"):
            facts.append(f"handler `{item['handler']}`")
        for key in ("items", "children"):
            if item.get(key):
                facts.append(f"{key}: {item[key]}")
        if item.get("interactive"):
            facts.append("interactive")
        for key in ("rules", "checks"):
            if item.get(key):
                facts.append(f"{item[key]} {key}")
        lines.append(f"{number}. `{item.get('name')}` — " + ", ".join(facts))
    return lines


def _converted(record: Mapping[str, Any], path: Path) -> DebugReport:
    """An older JSON debug record as a report, its names made placeholders."""
    placeholders = Placeholders.of_shape(record.get("workflow_shape"))
    if isinstance(record.get("workflow"), str) and record["workflow"] != "unknown":
        placeholders.add(record["workflow"], "workflow")
    errors = [
        entry for entry in record.get("errors") or [] if isinstance(entry, Mapping)
    ]
    inconveniences = [
        entry
        for entry in record.get("inconveniences") or []
        if isinstance(entry, Mapping)
    ]

    def entry_text(entry: Mapping[str, Any]) -> str:
        step = (
            f" (in `{placeholders.get(entry['step'])}`)"
            if isinstance(entry.get("step"), str)
            else ""
        )
        detail = f": {entry['detail']}" if entry.get("detail") else ""
        return f"{entry.get('summary')}{step}{detail}"

    first = next(iter(errors or inconveniences), None)
    title = _clean(
        str(first.get("summary")) if first else "Debug record of an earlier ww",
        placeholders,
        None,
        None,
    ).splitlines()[0]
    details = []
    if inconveniences:
        details.append(
            "Inconveniences: "
            + "; ".join(entry_text(entry) for entry in inconveniences)
        )
    reported = record.get("reported")
    if isinstance(reported, Mapping):
        details.append(f"Reported earlier, at {reported.get('at')}.")
    workflow = record.get("workflow")
    shape = record.get("workflow_shape")
    body = _render_report(
        {
            "errors": [entry_text(entry) for entry in errors],
            "commands": [],
            "actual": "Converted from an earlier ww's debug record; see the errors.",
            "expected": "Not recorded.",
            "details": " ".join(details),
        },
        title=title,
        placeholders=placeholders,
        shape=hidden_shape(shape, placeholders) if isinstance(shape, Mapping) else None,
        events=[
            event for event in record.get("events") or [] if isinstance(event, dict)
        ],
        facts={
            "ww version": str(record.get("ww_version")),
            "Runtime": str(record.get("runtime") or "single"),
            "Agent": str(record.get("agent")),
            "Workflow": f"`{placeholders.get(workflow)}`"
            if isinstance(workflow, str)
            else "unknown",
            "Plan schema": str(record.get("plan_schema_version")),
            "Task state schema": str(record.get("task_state_schema_version")),
        },
        task_id=None,
        run_id=None,
    )
    return DebugReport(
        id=path.stem,
        recorded_at=str(record.get("recorded_at") or ""),
        title=title,
        check=CHECK_NOT_RUN,
        warning=None,
        body=body,
        path=path,
    )
