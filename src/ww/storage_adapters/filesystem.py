# SPDX-License-Identifier: GPL-3.0-or-later
"""Filesystem implementation of task persistence."""

from __future__ import annotations

import contextlib
import json
import shutil
from collections.abc import Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ww.amendments import Amendment
from ww.contracts import BOOTSTRAP_REQUEST_PREFIX
from ww.direct_work import DirectWork
from ww.errors import AlteredTaskError, StateError, UnreadableTaskError
from ww.execution_models import TaskRunAggregate, validate_task_runs
from ww.items import WorkItem
from ww.locking import FileLocks
from ww.migrations.data import FORMATS, WRITTEN_BY
from ww.migrations.removals import RemovedConstructError
from ww.state_directory import resolve_reference, state_directory, state_reference
from ww.state_seals import StateSeals
from ww.storage_adapters.base import (
    ArtifactAddress,
    CommandOutputAddress,
    TaskMetadata,
    TaskStorageAdapter,
    flatten_metadata,
)
from ww.storage_adapters.task_document import (
    check_active_run,
    decode_run_document,
    decode_task_index,
    encode_run_document,
    encode_task_index,
)

# What the lock serializing codename changes is named after; never a file.
CODENAMES_LOCK = ".codenames"


@dataclass(frozen=True)
class _StoredTask:
    """A decoded task record and the run documents it was read from."""

    runs: tuple[TaskRunAggregate, ...]
    handoff: str | None
    revision: int
    ledger: dict[str, list[dict[str, object]]]
    documents: dict[str, dict[str, object]]


def _same_run(stored: dict[str, object], encoded: dict[str, object]) -> bool:
    """Whether two run documents differ only in the revision they carry.

    The ww version that wrote them is not compared either: a run nothing
    changed keeps its document and the ``written_by`` it was written with.
    """
    ignored = {"revision": None, WRITTEN_BY: None}
    return _canonical({**stored, **ignored}) == _canonical({**encoded, **ignored})


def _revision_number(text: str) -> int | None:
    return int(text) if text.isdecimal() else None


def _canonical(document: dict[str, object]) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


class FileTaskStorageAdapter(TaskStorageAdapter):
    """Store task state and artifacts beneath a project's ``.ww/tasks/`` directory.

    Every write goes through :mod:`ww.locking`. Mutating methods do not lock:
    `lock_task` is the boundary and `WorkflowService` holds it around the whole
    command, which is the span that actually needs protecting.
    """

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root
        self.tasks_path = state_directory(root) / "tasks"
        self.locks = FileLocks(root)
        self.seals = StateSeals(root, self.tasks_path, self.locks)

    def outside_directories(self) -> tuple[Path, ...]:
        if not self.seals.active:
            return ()
        self.seals.ensure_baseline()
        return (self.seals.directory,)

    def peers_changed(self) -> None:
        self.seals.follow_peers()

    def accept_altered(self, task_id: str) -> None:
        self.seals.accept(task_id)
        super().accept_altered(task_id)

    def _read_sealed(self, task_id: str, path: Path, *, refuse: bool = False) -> str:
        """The file's text, checked against the checksum ww kept of it."""
        content, problem = self.seals.read(task_id, path)
        if problem is not None:
            if refuse or self.refuse_altered:
                raise AlteredTaskError(
                    f"{task_id} is not as ww left it: {problem}. Something else "
                    "wrote it, and it says which commands ww runs, so ww acts on "
                    f"none of it. Look at it (`ww status {task_id}`), then accept "
                    f"it as it is with `ww peer trust {task_id} --yes`, or discard "
                    f"it with `ww reset {task_id} --yes`"
                )
            self.altered.setdefault(task_id, problem)
        return content.decode("utf-8")

    def _write_sealed(self, task_id: str, path: Path, content: str) -> None:
        """Replace a task file, never one that is not as ww left it."""
        if path.is_file():
            self._read_sealed(task_id, path, refuse=True)
        with self.seals.writing(task_id, {path: content}):
            self.locks.atomic_write(path, content)

    @contextmanager
    def lock_task(self, task_id: str) -> Iterator[None]:
        """Lock a task and its parent, so parent reset excludes child writes."""
        parent = task_id.rsplit("/", 1)[0] if "/" in task_id else None
        with ExitStack() as stack:
            if parent is not None:
                stack.enter_context(
                    self.locks.lock(
                        self.tasks_path / parent, purpose=f"task {parent!r}"
                    )
                )
            stack.enter_context(
                self.locks.lock(self.tasks_path / task_id, purpose=f"task {task_id!r}")
            )
            yield

    def read_task_record(
        self, task_id: str
    ) -> tuple[tuple[TaskRunAggregate, ...], str | None, int]:
        stored = self._read_task_document(task_id)
        return stored.runs, stored.handoff, stored.revision

    def task_written_at(self, task_id: str) -> datetime | None:
        # Every commit replaces the task index, so its modification time is
        # the last commit's.
        try:
            modified = self._state_path(task_id).stat().st_mtime
        except OSError:
            return None
        return datetime.fromtimestamp(modified, timezone.utc)

    def _read_task_document(
        self, task_id: str, *, refuse_altered: bool = False
    ) -> _StoredTask:
        """Read the index and the run documents it names.

        A commit publishes run documents under revision-named files and then
        the index, so the index only ever names files that are complete.
        """
        if not self._state_path(task_id).exists():
            return _StoredTask((), None, 0, {}, {})
        path = self._state_path(task_id)
        self._refuse_links(path)
        try:
            index = decode_task_index(
                json.loads(self._read_sealed(task_id, path, refuse=refuse_altered)),
                task_id,
            )
        except (OSError, json.JSONDecodeError, ValueError) as error:
            raise UnreadableTaskError(f"invalid task state {path}: {error}") from error
        runs: list[TaskRunAggregate] = []
        documents: dict[str, dict[str, object]] = {}
        for run_id, revision in index.run_revisions:
            run_path = self._run_state_path(task_id, run_id, revision)
            self._refuse_links(run_path)
            try:
                document = json.loads(
                    self._read_sealed(task_id, run_path, refuse=refuse_altered)
                )
                if not isinstance(document, dict):
                    raise ValueError("run state must be a mapping")
                runs.append(decode_run_document(document, task_id, run_id, revision))
            except (AlteredTaskError, RemovedConstructError):
                # Its message names the task, the run and how to finish it.
                raise
            except (OSError, json.JSONDecodeError, StateError, ValueError) as error:
                raise UnreadableTaskError(
                    f"invalid task state {run_path}: {error}"
                ) from error
            documents[run_id] = document
        try:
            check_active_run(index, tuple(runs))
            ledger = self._validate_ledger(index.ledger)
            validate_task_runs(task_id, tuple(runs))
        except (StateError, ValueError) as error:
            raise UnreadableTaskError(f"invalid task state {path}: {error}") from error
        return _StoredTask(
            tuple(runs), index.handoff, index.revision, ledger, documents
        )

    def _refuse_links(self, path: Path) -> None:
        """Refuse a task state file reached through a symbolic link.

        A link can hide a task from the listings that ``ww peer isolate``
        marks while still serving its plan to the commands that run it, so
        state is read only from ww's own directories below ``tasks``.
        """
        current = self.tasks_path
        for part in path.relative_to(self.tasks_path).parts:
            current = current / part
            if current.is_symlink():
                raise UnreadableTaskError(
                    f"invalid task state {path}: {current} is a symbolic link; "
                    "ww reads task state only from its own directories"
                )

    @staticmethod
    def _load_json(path: Path) -> object:
        return json.loads(path.read_text(encoding="utf-8"))

    def task_state_files(self, task_id: str) -> tuple[Path, ...]:
        """The task's index and the run documents it names; none without state."""
        path = self._state_path(task_id)
        if not path.exists():
            return ()
        try:
            index = decode_task_index(self._load_json(path), task_id)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            raise UnreadableTaskError(f"invalid task state {path}: {error}") from error
        return (
            path,
            *(
                self._run_state_path(task_id, run_id, revision)
                for run_id, revision in index.run_revisions
            ),
        )

    def outdated_task_files(self, task_id: str) -> tuple[Path, ...]:
        """The task's state documents a commit would now write differently.

        The index is outdated when it records an older schema version; a run
        document when the current writer encodes its run differently, as it
        does when the document, its plan snapshot or its execution state is
        at an older version. ``written_by`` alone never makes one outdated.
        Raises :class:`StateError` when the task does not read.
        """
        path = self._state_path(task_id)
        if not path.exists():
            return ()
        stored = self._read_task_document(task_id)
        index = self._load_json(path)
        data_format = FORMATS["task state"]
        outdated: list[Path] = []
        if (
            not isinstance(index, dict)
            or index.get(data_format.version_key) != data_format.current
        ):
            outdated.append(path)
        for run in stored.runs:
            document = stored.documents[run.run_id]
            revision = document.get("revision")
            if not isinstance(revision, int):
                raise UnreadableTaskError(
                    f"run {run.run_id!r} of task {task_id!r} has no revision"
                )
            if not _same_run(document, encode_run_document(task_id, run, revision)):
                outdated.append(self._run_state_path(task_id, run.run_id, revision))
        return tuple(outdated)

    def commit_task_aggregate(
        self,
        task_id: str,
        runs: tuple[TaskRunAggregate, ...],
        handoff: str | None = None,
        expected_revision: int | None = None,
    ) -> int:
        # The service normally already holds the task lock.  This separate
        # aggregate lock also makes direct storage-adapter callers safe: the revision
        # check and replacement cannot race another storage-adapter commit, while the
        # lock ordering remains task -> aggregate everywhere in the service.
        with self.locks.lock(
            self._state_path(task_id), purpose=f"task state {task_id!r}"
        ):
            return self._commit_task_aggregate(
                task_id, runs, handoff, expected_revision
            )

    def _commit_task_aggregate(
        self,
        task_id: str,
        runs: tuple[TaskRunAggregate, ...],
        handoff: str | None = None,
        expected_revision: int | None = None,
    ) -> int:
        stored = self._read_task_document(task_id, refuse_altered=True)
        previous, revision, ledger = stored.runs, stored.revision, stored.ledger
        if revision and expected_revision is None:
            raise StateError("existing task aggregate requires expected_revision")
        if expected_revision is not None and revision != expected_revision:
            raise StateError(
                "task aggregate revision conflict: "
                f"expected {expected_revision}, got {revision}"
            )
        validate_task_runs(task_id, runs)
        previous_ids = {run.run_id for run in previous}
        previous_status = {run.run_id: run.state.status for run in previous}
        for run in runs:
            changed = run.run_id not in previous_ids or (
                previous_status.get(run.run_id) != run.state.status
                and not (
                    previous_status.get(run.run_id) == "in_progress"
                    and run.state.status == "pending"
                )
            )
            if changed:
                if (
                    ledger.get(run.run_id)
                    and ledger[run.run_id][-1].get("status") == run.state.status
                ):
                    continue
                ledger.setdefault(run.run_id, []).append(
                    {
                        "workflow": run.workflow,
                        "status": run.state.status,
                        "summary": dict(run.state.workflow_values).get("summary")
                        if run.state.status == "completed"
                        else None,
                    }
                )
        ledger = self._validate_ledger(ledger)
        new_revision = revision + 1
        # Only runs whose encoding changed are rewritten; the rest keep the
        # revision their document was written at.
        run_revisions: dict[str, int] = {}
        documents = dict(stored.documents)
        changed_documents: dict[str, dict[str, object]] = {}
        try:
            for run in runs:
                document = encode_run_document(task_id, run, new_revision)
                current = stored.documents.get(run.run_id)
                if current is not None and _same_run(current, document):
                    run_revisions[run.run_id] = current["revision"]  # type: ignore[assignment]
                    continue
                run_revisions[run.run_id] = new_revision
                documents[run.run_id] = changed_documents[run.run_id] = document
            index = encode_task_index(
                task_id, runs, run_revisions, handoff, new_revision, ledger
            )
            # Validate the exact compact representation before publishing it.
            decoded_index = decode_task_index(index, task_id)
            decoded = tuple(
                decode_run_document(documents[run_id], task_id, run_id, written)
                for run_id, written in decoded_index.run_revisions
            )
            check_active_run(decoded_index, decoded)
        except ValueError as error:
            raise StateError(
                f"task {task_id!r} aggregate cannot be encoded: {error}"
            ) from error
        validate_task_runs(task_id, decoded)
        if not self._metadata_path(task_id).exists():
            self._write_task_metadata_payload(TaskMetadata(task_id))
        # Run documents go to revision-named files and the index last, so a
        # crash before the index leaves the previous revision fully readable.
        contents = {
            self._run_state_path(task_id, run_id, new_revision): json.dumps(
                document, indent=2
            )
            + "\n"
            for run_id, document in changed_documents.items()
        }
        contents[self._state_path(task_id)] = json.dumps(index, indent=2) + "\n"
        with self.seals.writing(task_id, contents):
            for path, content in contents.items():
                self.locks.atomic_write(path, content)
        self._remove_unnamed_run_documents(task_id, run_revisions)
        return new_revision

    def _remove_unnamed_run_documents(
        self, task_id: str, named: dict[str, int]
    ) -> None:
        """Delete run documents the published index no longer names."""
        runs_path = self.tasks_path / task_id / "runs"
        if not runs_path.is_dir():
            return
        removed = []
        for path in runs_path.glob("*/state.*.json"):
            revision = path.name.removeprefix("state.").removesuffix(".json")
            if named.get(path.parent.name) != _revision_number(revision):
                path.unlink(missing_ok=True)
                removed.append(path)
        self.seals.forget(task_id, removed)

    def write_command_output(self, address: CommandOutputAddress, content: str) -> str:
        path = self._run_path(address.task_id, address.run_id).joinpath(
            "command-output", *address.segments()
        )
        self.locks.atomic_write(path, content)
        return state_reference(self.root, path)

    def read_command_output(self, reference: str) -> str:
        return self._read_task_file(reference, "command output")

    def _read_task_file(self, reference: str, kind: str) -> str:
        path = resolve_reference(self.root, reference).resolve()
        task_root = self.tasks_path.resolve()
        if not path.is_relative_to(task_root):
            raise StateError(f"invalid {kind} reference: {reference!r}")
        try:
            return path.read_text(encoding="utf-8")
        except OSError as error:
            raise StateError(f"cannot read {kind} {reference!r}: {error}") from error

    def task_ids(self) -> tuple[str, ...]:
        if not self.tasks_path.is_dir():
            return ()
        return tuple(
            sorted(
                path.name
                for path in self.tasks_path.iterdir()
                if path.is_dir()
                and not path.is_symlink()
                and not path.name.startswith(BOOTSTRAP_REQUEST_PREFIX)
            )
        )

    def task_exists(self, task_id: str) -> bool:
        # Any task directory claims the ID, even one holding only artifacts or
        # a child task, so a generated ID never adopts a partially written task.
        return (self.tasks_path / task_id).exists()

    def read_task_metadata(self, task_id: str) -> TaskMetadata | None:
        path = self._metadata_path(task_id)
        if path.exists():
            return self._read_task_metadata_path(path, task_id)
        return None

    def _read_task_metadata_path(self, path: Path, task_id: str) -> TaskMetadata:
        try:
            raw = json.loads(self._read_sealed(task_id, path))
            if not isinstance(raw, dict) or raw.get("task_id") != task_id:
                raise ValueError("task metadata has a mismatched task ID")
            values = flatten_metadata(raw.get("metadata", {}), "task metadata")
            return TaskMetadata(task_id, values)
        except (OSError, json.JSONDecodeError, ValueError) as error:
            raise StateError(f"invalid task metadata {path}: {error}") from error

    def write_task_metadata(self, metadata: TaskMetadata) -> None:
        self._write_task_metadata_payload(metadata)

    def read_shared_items(self, task_id: str) -> tuple[WorkItem, ...]:
        path = self._shared_items_path(task_id)
        if not path.exists():
            return ()
        try:
            raw = json.loads(self._read_sealed(task_id, path))
            if not isinstance(raw, dict) or raw.get("task_id") != task_id:
                raise ValueError("shared items have a mismatched task ID")
            entries = raw.get("items", [])
            if not isinstance(entries, list):
                raise ValueError("shared items must be a list")
            return tuple(WorkItem.from_dict(entry) for entry in entries)
        except (OSError, ValueError) as error:
            raise StateError(
                f"cannot read shared items of {task_id!r}: {error}"
            ) from error

    def write_shared_items(self, task_id: str, items: tuple[WorkItem, ...]) -> None:
        payload = {"task_id": task_id, "items": [item.to_dict() for item in items]}
        self._write_sealed(
            task_id,
            self._shared_items_path(task_id),
            json.dumps(payload, indent=2) + "\n",
        )

    def read_amendments(self, task_id: str) -> tuple[Amendment, ...]:
        path = self._amendments_path(task_id)
        if not path.exists():
            return ()
        try:
            raw = json.loads(self._read_sealed(task_id, path))
            if not isinstance(raw, dict) or raw.get("task_id") != task_id:
                raise ValueError("amendments have a mismatched task ID")
            entries = raw.get("amendments", [])
            if not isinstance(entries, list):
                raise ValueError("amendments must be a list")
            return tuple(Amendment.from_dict(entry) for entry in entries)
        except (OSError, ValueError) as error:
            raise StateError(
                f"cannot read amendments of {task_id!r}: {error}"
            ) from error

    def append_amendment(self, task_id: str, amendment: Amendment) -> None:
        amendments = (*self.read_amendments(task_id), amendment)
        payload = {
            "task_id": task_id,
            "amendments": [entry.to_dict() for entry in amendments],
        }
        self._write_sealed(
            task_id,
            self._amendments_path(task_id),
            json.dumps(payload, indent=2) + "\n",
        )

    def read_direct_work(self, task_id: str) -> tuple[DirectWork, ...]:
        path = self._direct_work_path(task_id)
        if not path.exists():
            return ()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                raise ValueError("direct work must be a list")
            return tuple(DirectWork.from_dict(entry) for entry in raw)
        except (OSError, ValueError) as error:
            raise StateError(
                f"cannot read direct work of {task_id!r}: {error}"
            ) from error

    def append_direct_work(self, task_id: str, entry: DirectWork) -> None:
        entries = (*self.read_direct_work(task_id), entry)
        self.locks.atomic_write(
            self._direct_work_path(task_id),
            json.dumps([item.to_dict() for item in entries], indent=2) + "\n",
        )

    def lock_codenames(self) -> AbstractContextManager[None]:
        return self.locks.lock(self.tasks_path / CODENAMES_LOCK, purpose="codenames")

    def read_codename(self, task_id: str) -> str | None:
        path = self._codename_path(task_id)
        if not path.exists():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            codename = raw.get("codename") if isinstance(raw, dict) else None
            if not isinstance(codename, str) or not codename:
                raise ValueError("codename must be a non-empty string")
        except (OSError, ValueError) as error:
            raise StateError(f"cannot read codename of {task_id!r}: {error}") from error
        return codename

    def write_codename(self, task_id: str, codename: str | None) -> None:
        path = self._codename_path(task_id)
        if codename is None:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
            return
        self.locks.atomic_write(
            path,
            json.dumps({"task_id": task_id, "codename": codename}, indent=2) + "\n",
        )

    def _write_task_metadata_payload(self, metadata: TaskMetadata) -> None:
        payload: dict[str, object] = {"task_id": metadata.task_id}
        if metadata.values:
            payload["metadata"] = metadata.to_dict()
        self._write_sealed(
            metadata.task_id,
            self._metadata_path(metadata.task_id),
            json.dumps(payload, indent=2) + "\n",
        )

    def remove_task(self, task_id: str) -> bool:
        path = self.tasks_path / task_id
        if not path.exists():
            return False
        if path.is_symlink() or not path.is_dir():
            raise StateError(f"task path is not a removable directory: {path}")
        # Do not recursively remove nested task directories.  Service-level
        # reset rejects them; direct storage-adapter callers still get exact ownership.
        owned_paths = (
            self._state_path(task_id),
            self._metadata_path(task_id),
            self._shared_items_path(task_id),
            self._amendments_path(task_id),
            self._direct_work_path(task_id),
            self._codename_path(task_id),
        )
        for owned in owned_paths:
            if owned.exists() and not owned.is_symlink() and owned.is_file():
                owned.unlink()
        runs = path / "runs"
        if runs.exists() and not runs.is_symlink() and runs.is_dir():
            shutil.rmtree(runs)
        # A child task or unrecognized file may remain; it stays intact.
        with contextlib.suppress(OSError):
            path.rmdir()
        self.seals.forget_task(task_id)
        return True

    def child_task_ids(self, task_id: str) -> tuple[str, ...]:
        path = self.tasks_path / task_id
        if not path.is_dir() or path.is_symlink():
            return ()
        descendants = []
        # A child that was only recorded, never run, has no state file.  A
        # task's own ``runs`` directory holds run documents, not children.
        pending = [path]
        while pending:
            directory = pending.pop()
            for entry in directory.iterdir():
                if entry.is_dir() and not entry.is_symlink() and entry.name != "runs":
                    pending.append(entry)
            if directory != path and any(
                (directory / name).is_file()
                for name in ("state.json", "direct-work.json")
            ):
                descendants.append(directory.relative_to(self.tasks_path).as_posix())
        return tuple(sorted(descendants))

    def write_execution_artifact(self, address: ArtifactAddress, content: str) -> str:
        path = self._run_path(address.task_id, address.run_namespace).joinpath(
            "steps", *address.segments()
        )
        self.locks.atomic_write(path, content)
        return state_reference(self.root, path)

    def _run_path(self, task_id: str, run_id: str) -> Path:
        return self.tasks_path / task_id / "runs" / run_id

    def read_execution_artifact(self, reference: str) -> str:
        return self._read_task_file(reference, "execution artifact")

    def _state_path(self, task_id: str) -> Path:
        return self.tasks_path / task_id / "state.json"

    def _run_state_path(self, task_id: str, run_id: str, revision: int) -> Path:
        return self._run_path(task_id, run_id) / f"state.{revision}.json"

    def _metadata_path(self, task_id: str) -> Path:
        return self.tasks_path / task_id / "metadata.json"

    def _amendments_path(self, task_id: str) -> Path:
        return self.tasks_path / task_id / "amendments.json"

    def _direct_work_path(self, task_id: str) -> Path:
        return self.tasks_path / task_id / "direct-work.json"

    def _codename_path(self, task_id: str) -> Path:
        return self.tasks_path / task_id / "codename.json"

    def _shared_items_path(self, task_id: str) -> Path:
        return self.tasks_path / task_id / "items.json"

    @staticmethod
    def _validate_ledger(value: object) -> dict[str, list[dict[str, object]]]:
        if not isinstance(value, dict):
            raise StateError("task aggregate ledger must be a mapping")
        if any(
            not isinstance(run_id, str)
            or not isinstance(events, list)
            or not events
            or any(
                not isinstance(event, dict)
                or not isinstance(event.get("workflow"), str)
                or not isinstance(event.get("status"), str)
                or event.get("summary") is not None
                and not isinstance(event.get("summary"), str)
                for event in events
            )
            for run_id, events in value.items()
        ):
            raise StateError("task aggregate ledger entries are invalid")
        return value
