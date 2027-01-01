# SPDX-License-Identifier: GPL-3.0-or-later
"""Checksums of this side's task state, kept where another side cannot write.

A run's saved plan holds the commands ww runs for it. With peers configured
another side works on the same project, so ww records a SHA-256 checksum, a
*seal*, of every task file it acts on: the task index, the run documents,
the task's metadata, shared items and amendments. Seals live in the user's
ww configuration directory, outside the checkout and outside ``.ww``:

    <user directory>/state-seals/<checkout>/baseline.json
    <user directory>/state-seals/<checkout>/<task>.json

``baseline.json`` is written once every task already there was sealed as it
was found, the first time ww acts with peers configured. From then on a task
file without a seal was not written by this side's ww. Without peers nothing
is sealed, and the next write drops the checkout's seals, so configuring
peers again starts from a new baseline.

A write records the new checksum beside the old one before it replaces the
file, and drops the old one after: an interruption between the two leaves a
file that still matches. A reader reads the file before the seal and, on a
mismatch, reads it again, so another command's write is never mistaken for
an edit. Seals show that a file is as ww left it; they neither protect it
from being deleted nor vouch for the text of artifacts.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ww.config_files import user_directory
from ww.errors import StateError
from ww.locking import FileLocks
from ww.sides import configured_peers
from ww.state_directory import STATE_NAME

SEALS_DIRECTORY = "state-seals"
BASELINE_FILE = "baseline.json"
# The files of a task's directory that are sealed, besides its run documents.
SEALED_FILES = ("state.json", "metadata.json", "items.json", "amendments.json")
# How often a file that does not match is read again before it counts.
_READS = 3


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class StateSeals:
    """The seals of one checkout's task files."""

    def __init__(self, root: Path, tasks_path: Path, locks: FileLocks) -> None:
        self.root = root
        self.tasks_path = tasks_path
        self.locks = locks
        self._active: bool | None = None

    @property
    def directory(self) -> Path:
        # A moved state folder is another store, with a baseline of its own.
        store = self.tasks_path.parent
        name = str(self.root.resolve())
        if store != self.root / STATE_NAME:
            name += f"\0{store.resolve()}"
        key = hashlib.sha256(name.encode("utf-8")).hexdigest()
        return user_directory() / SEALS_DIRECTORY / key[:16]

    @property
    def active(self) -> bool:
        """Whether task files are sealed: another side is configured."""
        if self._active is None:
            self._active = bool(configured_peers(self.root))
        return self._active

    def follow_peers(self) -> None:
        """Start or stop sealing, after the configured peers changed."""
        self._active = None
        if self.active:
            self.ensure_baseline()
        else:
            self._forget_checkout()

    def _baseline_path(self) -> Path:
        return self.directory / BASELINE_FILE

    def _task_path(self, task_id: str) -> Path:
        # A task ID may nest and differ from another in letter case only.
        return self.directory / f"{_digest(task_id.encode('utf-8'))[:32]}.json"

    def read(self, task_id: str, path: Path) -> tuple[bytes, str | None]:
        """The file's bytes, and why they are not what this ww left, if so."""
        content = path.read_bytes()
        if not self.active or not self._baseline_path().is_file():
            return content, None
        problem = None
        for _ in range(_READS):
            problem = self._problem(task_id, path, content)
            if problem is None:
                return content, None
            again = path.read_bytes()
            if again == content:
                break
            content = again
        return content, problem

    def _problem(self, task_id: str, path: Path, content: bytes) -> str | None:
        name = self._name(task_id, path)
        accepted = self._load(task_id).get(name)
        if accepted is None:
            return f"{name} was not written by ww on this side"
        if _digest(content) not in accepted:
            return f"{name} was changed since ww last wrote it"
        return None

    def _name(self, task_id: str, path: Path) -> str:
        return path.relative_to(self.tasks_path / task_id).as_posix()

    @contextmanager
    def writing(self, task_id: str, contents: Mapping[Path, str]) -> Iterator[None]:
        """Seal ``contents`` around the block that writes them."""
        if not self.active:
            self._forget_checkout()
            yield
            return
        self.ensure_baseline()
        fresh = {
            self._name(task_id, path): _digest(text.encode("utf-8"))
            for path, text in contents.items()
        }
        with self._changing(task_id) as seals:
            for name, digest in fresh.items():
                seals[name] = list(dict.fromkeys((*seals.get(name, ()), digest)))
        yield
        with self._changing(task_id) as seals:
            for name, digest in fresh.items():
                seals[name] = [digest]

    def forget(self, task_id: str, paths: list[Path]) -> None:
        """Drop the seals of files ww deleted."""
        if not paths or not self.active:
            return
        with self._changing(task_id) as seals:
            for path in paths:
                seals.pop(self._name(task_id, path), None)

    def forget_task(self, task_id: str) -> None:
        """Drop a task's seals: ww removed the task."""
        self._task_path(task_id).unlink(missing_ok=True)

    def accept(self, task_id: str) -> None:
        """Seal the task's files as they are now: the operator accepts them."""
        contents = self._contents(task_id)
        with self._changing(task_id) as seals:
            seals.clear()
            seals.update(contents)

    def ensure_baseline(self) -> None:
        """Seal every task as it is found, once per checkout."""
        if not self.active or self._baseline_path().is_file():
            return
        with self.locks.lock(self._baseline_path(), purpose="state checksums"):
            if self._baseline_path().is_file():
                return
            for task_id in self._stored_tasks():
                self._save(task_id, self._contents(task_id))
            self._write(
                self._baseline_path(),
                {
                    "root": str(self.root.resolve()),
                    "sealed_at": datetime.now(timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    ),
                },
            )

    def _stored_tasks(self) -> Iterator[str]:
        """Every directory that may hold a task; links are never followed."""
        pending = [self.tasks_path]
        while pending:
            directory = pending.pop()
            if not directory.is_dir():
                continue
            for entry in directory.iterdir():
                if entry.is_symlink() or not entry.is_dir() or entry.name == "runs":
                    continue
                pending.append(entry)
                if any((entry / name).is_file() for name in SEALED_FILES):
                    yield entry.relative_to(self.tasks_path).as_posix()

    def _contents(self, task_id: str) -> dict[str, list[str]]:
        """The checksum of each of the task's sealed files, as they are."""
        directory = self.tasks_path / task_id
        paths = [directory / name for name in SEALED_FILES]
        paths.extend(sorted(directory.glob("runs/*/state.*.json")))
        found = {}
        for path in paths:
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                found[self._name(task_id, path)] = [_digest(path.read_bytes())]
            except FileNotFoundError:
                continue  # replaced meanwhile by a commit, which seals it
        return found

    @contextmanager
    def _changing(self, task_id: str) -> Iterator[dict[str, list[str]]]:
        path = self._task_path(task_id)
        with self.locks.lock(path, purpose=f"state checksums of {task_id!r}"):
            seals = self._load(task_id)
            yield seals
            self._save(task_id, seals)

    def _load(self, task_id: str) -> dict[str, list[str]]:
        path = self._task_path(task_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            raise StateError(f"cannot read the checksums {path}: {error}") from error
        files = data.get("files") if isinstance(data, dict) else None
        if not isinstance(files, dict):
            raise StateError(f"{path} holds no checksums")
        return {
            name: [each for each in digests if isinstance(each, str)]
            for name, digests in files.items()
            if isinstance(digests, list)
        }

    def _save(self, task_id: str, seals: dict[str, list[str]]) -> None:
        self._write(self._task_path(task_id), {"task_id": task_id, "files": seals})

    def _write(self, path: Path, data: dict[str, Any]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.locks.atomic_write(path, json.dumps(data, indent=2) + "\n")
        except OSError as error:
            raise StateError(
                f"cannot record the task state's checksum in {path.parent}: "
                f"{error.strerror or error}. With peers configured ww writes no "
                "task state without one; let this process write that directory"
            ) from error

    def _forget_checkout(self) -> None:
        """Without peers, drop old seals: they would go stale unseen."""
        if not self._baseline_path().is_file():
            return
        # The baseline first: without it the other files count for nothing.
        self._baseline_path().unlink(missing_ok=True)
        for path in self.directory.glob("*.json"):
            path.unlink(missing_ok=True)
