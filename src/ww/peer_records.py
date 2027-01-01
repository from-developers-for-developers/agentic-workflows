# SPDX-License-Identifier: GPL-3.0-or-later
"""Another side's usage, reports, feedback and documents, read-only.

What ``ww usage``, ``ww debug``, ``ww workflow-feedback`` and ``ww documents``
show of a peer's store, read through :class:`ww.peer_store.PeerStore` alone.
Every record is the peer's own data, labelled with its side: it is shown to
the operator and never counted, reviewed, converted or learned from here. A
store that cannot be read is named, a record that does not parse is left out
and counted, and neither ever fails the command.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Generic, TypeVar

from ww.debug_reports import DIRECTORY as DEBUG_DIRECTORY
from ww.debug_reports import DebugReport, parse_report
from ww.documents import DOCUMENTS_DIRECTORY, JOURNAL_FILE, DocumentUpdateRecord
from ww.errors import StateError
from ww.peer_store import PeerStore, PeerUnreadableError, printable
from ww.peer_tasks import TASKS_DIRECTORY, read_peer_task
from ww.project_config import UsagePrice
from ww.run_reports import ReportKind, parse_record, render_record
from ww.sides import Peer
from ww.task_ids import natural_order
from ww.usage import PeerUsage, TaskUsage, peer_usage, summed_usage
from ww.usage.store import USAGE_DIRECTORY, Stretch

# How deep a child task's usage file nests, at most.
_MAX_DEPTH = 6
_Record = TypeVar("_Record")


@dataclass(frozen=True)
class PeerRecords(Generic[_Record]):
    """One kind of a peer's records: the readable ones, and what was not."""

    side: str
    records: tuple[_Record, ...] = ()
    skipped: int = 0
    unreadable: str | None = None

    def note(self) -> str | None:
        """What the reader should know beside the records, if anything."""
        if self.unreadable:
            return f"{self.side}: its store cannot be read: {self.unreadable}"
        if self.skipped:
            return f"{self.side}: {self.skipped} record(s) could not be read"
        return None


# Usage ---------------------------------------------------------------------


def read_peer_usage(peer: Peer, prices: Mapping[str, UsagePrice]) -> PeerUsage:
    """Every task's tokens in ``peer``'s store, and those outside tasks."""
    store = PeerStore(peer)
    try:
        # An empty store has no usage yet; one that cannot be opened says so.
        present = {entry.name for entry in store.entries()}
        if USAGE_DIRECTORY not in present:
            return peer_usage(peer.side, {}, [], prices)
        tasks = {
            task_id: _stretches(store, USAGE_DIRECTORY, "tasks", *parts)
            for task_id, parts in _usage_files(store)
        }
        outside = _stretches(store, USAGE_DIRECTORY, "outside.jsonl")
    except PeerUnreadableError as error:
        return peer_usage(peer.side, {}, [], prices, unreadable=str(error))
    return peer_usage(
        peer.side,
        {task_id: tasks[task_id] for task_id in sorted(tasks, key=natural_order)},
        outside,
        prices,
    )


def read_peer_task_usage(
    peer: Peer, task_id: str, prices: Mapping[str, UsagePrice]
) -> TaskUsage:
    """One of ``peer``'s tasks by run, step, role and model."""
    task = read_peer_task(peer, task_id)
    *parents, name = task_id.split("/")
    stretches = _stretches(
        PeerStore(peer), USAGE_DIRECTORY, "tasks", *parents, f"{name}.jsonl"
    )
    return summed_usage(task.reference, stretches, prices)


def _usage_files(store: PeerStore) -> list[tuple[str, tuple[str, ...]]]:
    """Each task with a usage file, and the file's path below ``tasks``."""
    found: list[tuple[str, tuple[str, ...]]] = []
    pending: list[tuple[str, ...]] = [()]
    while pending:
        parts = pending.pop()
        try:
            entries = store.entries(USAGE_DIRECTORY, "tasks", *parts)
        except PeerUnreadableError:
            continue
        for entry in entries:
            path = (*parts, entry.name)
            if entry.kind == "directory" and len(path) < _MAX_DEPTH:
                pending.append(path)
            elif entry.kind == "file" and entry.name.endswith(".jsonl"):
                found.append(("/".join(path).removesuffix(".jsonl"), path))
    return found


def _stretches(store: PeerStore, *parts: str) -> list[Stretch]:
    try:
        return [Stretch.from_dict(each) for each in store.read_json_lines(*parts)]
    except PeerUnreadableError:
        return []


# Debug reports and run feedback ----------------------------------------------


def peer_debug_reports(peer: Peer) -> PeerRecords[DebugReport]:
    """``peer``'s debug reports, oldest first."""

    def read(store: PeerStore, name: str) -> DebugReport:
        report = parse_report(
            store.read_text(DEBUG_DIRECTORY, name),
            store.location(DEBUG_DIRECTORY, name),
        )
        # Its metadata is JSON, whose escapes may spell control characters.
        return replace(
            report,
            recorded_at=printable(report.recorded_at),
            title=printable(report.title),
            check=printable(report.check),
            warning=printable(report.warning) if report.warning else None,
        )

    return _records(
        peer, DEBUG_DIRECTORY, ".md", read, lambda report: report.recorded_at
    )


def peer_debug_report(peer: Peer, identifier: str) -> DebugReport:
    name = identifier.removesuffix(".md")
    for report in peer_debug_reports(peer).records:
        if report.id == name:
            return report
    raise StateError(f"{peer.side} has no debug report {identifier!r}")


def peer_feedback(peer: Peer, kind: ReportKind) -> PeerRecords[dict[str, Any]]:
    """``peer``'s records of ``kind``, oldest first."""

    def read(store: PeerStore, name: str) -> dict[str, Any]:
        record = parse_record(
            store.read_json(kind.directory, name),
            name.removesuffix(".json"),
            kind.arrays,
        )
        if not all(
            isinstance(record.get(key), str) for key in ("id", "workflow")
        ) or not isinstance(record.get("recorded_at"), str):
            raise ValueError("the record names no workflow or time")
        # Whatever renders here renders later too: a malformed entry is
        # found while the record can still be left out.
        render_record(record, kind)
        return record

    return _records(
        peer, kind.directory, ".json", read, lambda record: record["recorded_at"]
    )


def peer_feedback_record(
    peer: Peer, kind: ReportKind, identifier: str
) -> dict[str, Any]:
    for record in peer_feedback(peer, kind).records:
        if record["id"] == identifier:
            return record
    raise StateError(f"{peer.side} has no {kind.name} record {identifier!r}")


def _records(
    peer: Peer,
    directory: str,
    suffix: str,
    read: Callable[[PeerStore, str], _Record],
    order: Callable[[_Record], str],
) -> PeerRecords[_Record]:
    store = PeerStore(peer)
    try:
        if directory not in {entry.name for entry in store.entries()}:
            return PeerRecords(peer.side)
        entries = store.entries(directory)
    except PeerUnreadableError as error:
        return PeerRecords(peer.side, unreadable=str(error))
    found: list[_Record] = []
    skipped = 0
    for entry in entries:
        if entry.kind != "file" or not entry.name.endswith(suffix):
            continue
        try:
            found.append(read(store, entry.name))
        except (
            PeerUnreadableError,
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
        ):
            skipped += 1
    return PeerRecords(peer.side, tuple(sorted(found, key=order)), skipped)


# Documents -------------------------------------------------------------------


def peer_documents(peer: Peer, task_id: str | None = None) -> list[dict[str, object]]:
    """The documents kept in ``peer``'s store: a task's, or the project's.

    A document declared with a path of its own lives in the repository and
    reaches this side through Git, so it is not listed.
    """
    parts: tuple[str, ...] = ()
    if task_id is not None:
        read_peer_task(peer, task_id)
        parts = (TASKS_DIRECTORY, *task_id.split("/"))
    store = PeerStore(peer)
    try:
        if DOCUMENTS_DIRECTORY not in {entry.name for entry in store.entries(*parts)}:
            return []
        names = [
            entry.name
            for entry in store.entries(*parts, DOCUMENTS_DIRECTORY)
            if entry.kind == "file" and entry.name.endswith(".md")
        ]
    except PeerUnreadableError as error:
        return [{"side": peer.side, "unreadable": str(error)}]
    journal = store.load_json(*parts, JOURNAL_FILE)
    return [
        {
            "side": peer.side,
            "read_only": True,
            "name": name.removesuffix(".md"),
            "scope": "project" if task_id is None else "task",
            "path": str(store.location(*parts, DOCUMENTS_DIRECTORY, name)),
            "exists": True,
            "last_update": _last_update(journal, name.removesuffix(".md")),
        }
        for name in names
    ]


def _last_update(journal: object, name: str) -> dict[str, str | None] | None:
    entry = journal.get(name) if isinstance(journal, dict) else None
    try:
        return DocumentUpdateRecord.from_dict(entry, name).to_dict()
    except (StateError, ValueError):
        return None


def notes(found: Iterable[PeerRecords]) -> str:
    """The lines under a listing about peers' stores, if any."""
    lines = [note for each in found if (note := each.note()) is not None]
    return "\n".join(lines)


def records_json(
    found: Iterable[PeerRecords], show: Callable[[Any], object]
) -> list[dict[str, object]]:
    """Peers' records for ``--json``, apart from this side's own."""
    return [
        {
            "side": each.side,
            "read_only": True,
            "unreadable": each.unreadable,
            "skipped": each.skipped,
            "records": [show(record) for record in each.records],
        }
        for each in found
    ]
