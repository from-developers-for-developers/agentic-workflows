# SPDX-License-Identifier: GPL-3.0-or-later
"""When the gathered feedback data is due for the operator's review.

ww gathers three kinds of data a skill reviews with the operator: debug
reports (``ww-debug-report``), workflow feedback records
(``ww-workflow-feedback``) and learned feedback candidates
(``ww-feedback-rules``). This store counts, per kind, the entries gathered
since the kind's last review, and the completed workflow runs, so the
completed-workflow page can suggest a review once :data:`THRESHOLD` entries
have piled up: neither never nor on every run. A review the operator
declines snoozes that kind's suggestion for the next :data:`SNOOZE_RUNS`
completed runs. Both numbers are fixed, not settings.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ww.errors import StateError
from ww.migrations.data import current_version, header, upgrade
from ww.storage import Storage

STORE_SCHEMA = current_version("review state")
STATE_FILE = "reviews.json"
# Unreviewed entries of one kind that make its review worth suggesting.
THRESHOLD = 5
# Completed runs a declined suggestion stays quiet for.
SNOOZE_RUNS = 5
# How many recent completed runs are remembered, so a run committed more
# than once as completed is counted once.
_REMEMBERED_RUNS = 100


@dataclass(frozen=True)
class ReviewKind:
    """One kind of gathered data and the skill that reviews it."""

    name: str
    skill: str
    entries: str


DEBUG = ReviewKind("debug", "ww-debug-report", "debug reports")
WORKFLOW_FEEDBACK = ReviewKind(
    "workflow-feedback", "ww-workflow-feedback", "workflow feedback records"
)
FEEDBACK_CANDIDATES = ReviewKind(
    "feedback-candidates", "ww-feedback-rules", "learned feedback candidates"
)
KINDS: dict[str, ReviewKind] = {
    kind.name: kind for kind in (DEBUG, WORKFLOW_FEEDBACK, FEEDBACK_CANDIDATES)
}


@dataclass(frozen=True)
class ReviewSuggestion:
    """A kind whose review the completed-workflow page suggests."""

    kind: str
    skill: str
    entries: str
    unreviewed: int
    decline_command: str

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "skill": self.skill,
            "entries": self.entries,
            "unreviewed": self.unreviewed,
            "decline_command": self.decline_command,
        }


# The IDs of a kind's current entries, read from the store that keeps them.
EntrySource = Callable[[], Iterable[str]]


def kind_named(name: str) -> ReviewKind:
    try:
        return KINDS[name]
    except KeyError:
        raise StateError(
            f"unknown review kind {name!r}; expected one of: " + ", ".join(KINDS)
        ) from None


class ReviewStore:
    """Project-scoped review state, shared by tasks and their worktrees.

    An entry counts as reviewed when it existed at its kind's last review, so
    an entry is never counted twice and one removed since drops out.
    """

    def __init__(self, storage: Storage, sources: Mapping[str, EntrySource]) -> None:
        self.storage = storage
        self.sources = dict(sources)
        self.path = storage.runtime_path / STATE_FILE

    def _lock(self) -> AbstractContextManager[None]:
        return self.storage.locks.lock(self.path, purpose="feedback reviews")

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "schema": STORE_SCHEMA,
                "completed_runs": 0,
                "runs": [],
                "kinds": {},
            }
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("the review state must be an object")
            data = upgrade("review state", data)
            if type(data.get("completed_runs")) is not int:
                raise ValueError("completed_runs must be an integer")
            if not isinstance(data.get("runs"), list) or any(
                not isinstance(run, str) for run in data["runs"]
            ):
                raise ValueError("runs must be a list of run keys")
            if not isinstance(data.get("kinds"), dict):
                raise ValueError("kinds must be an object")
            for state in data["kinds"].values():
                if not isinstance(state, dict):
                    raise ValueError("a kind's review state must be an object")
                reviewed = state.setdefault("reviewed", [])
                if not isinstance(reviewed, list) or any(
                    not isinstance(entry, str) for entry in reviewed
                ):
                    raise ValueError("reviewed must be a list of entry IDs")
                snoozed = state.setdefault("snoozed_until_run", None)
                if snoozed is not None and type(snoozed) is not int:
                    raise ValueError("snoozed_until_run must be an integer or null")
            return dict(data)
        except (OSError, ValueError) as error:
            raise StateError(f"invalid review state {self.path}: {error}") from error

    def _save(self, data: dict[str, Any]) -> None:
        document = {**data, **header("review state")}
        self.storage.locks.atomic_write(
            self.path, json.dumps(document, indent=2) + "\n"
        )

    def _entries(self, kind: ReviewKind) -> list[str]:
        source = self.sources.get(kind.name)
        return list(dict.fromkeys(source())) if source else []

    def complete_run(self, task_id: str, run_id: str) -> None:
        """Count one completed workflow run, once however often it is committed."""
        key = f"{task_id}/{run_id}"
        with self._lock():
            data = self._load()
            if key in data["runs"]:
                return
            data["completed_runs"] += 1
            data["runs"] = [*data["runs"], key][-_REMEMBERED_RUNS:]
            self._save(data)

    def mark_reviewed(self, name: str, *, now: str | None = None) -> dict[str, object]:
        """Record that ``name``'s skill reviewed every entry kept now."""
        kind = kind_named(name)
        entries = self._entries(kind)
        with self._lock():
            data = self._load()
            state = data["kinds"].setdefault(kind.name, {})
            state["reviewed"] = entries
            state["reviewed_at"] = now or _now()
            state["snoozed_until_run"] = None
            self._save(data)
        return self.status(kind.name)

    def decline(self, name: str, *, now: str | None = None) -> dict[str, object]:
        """Snooze ``name``'s suggestion for the next :data:`SNOOZE_RUNS` runs."""
        kind = kind_named(name)
        with self._lock():
            data = self._load()
            state = data["kinds"].setdefault(kind.name, {"reviewed": []})
            state["snoozed_until_run"] = data["completed_runs"] + SNOOZE_RUNS
            state["declined_at"] = now or _now()
            self._save(data)
        return self.status(kind.name)

    def status(self, name: str | None = None) -> dict[str, object]:
        """Every kind's unreviewed count, snooze and whether a review is due."""
        data = self._load()
        kinds = [kind_named(name)] if name else list(KINDS.values())
        listed = []
        for kind in kinds:
            state = data["kinds"].get(kind.name, {})
            reviewed = set(state.get("reviewed", []))
            unreviewed = sum(
                1 for entry in self._entries(kind) if entry not in reviewed
            )
            snoozed = state.get("snoozed_until_run")
            runs_left = (
                max(snoozed - data["completed_runs"], 0) if snoozed is not None else 0
            )
            listed.append(
                {
                    "kind": kind.name,
                    "skill": kind.skill,
                    "entries": kind.entries,
                    "unreviewed": unreviewed,
                    "reviewed_at": state.get("reviewed_at"),
                    "declined_at": state.get("declined_at"),
                    "snoozed_runs_left": runs_left,
                    "due": unreviewed >= THRESHOLD
                    and (snoozed is None or data["completed_runs"] > snoozed),
                }
            )
        return {
            "threshold": THRESHOLD,
            "snooze_runs": SNOOZE_RUNS,
            "completed_runs": data["completed_runs"],
            "kinds": listed,
        }

    def suggestions(self, command: str) -> tuple[ReviewSuggestion, ...]:
        """The reviews the completed-workflow page suggests; ``command`` runs ww."""
        kinds = self.status()["kinds"]
        assert isinstance(kinds, list)
        return tuple(
            ReviewSuggestion(
                kind=entry["kind"],
                skill=entry["skill"],
                entries=entry["entries"],
                unreviewed=entry["unreviewed"],
                decline_command=f"{command} review decline {entry['kind']}",
            )
            for entry in kinds
            if entry["due"]
        )


class MemoryReviewStore(ReviewStore):
    """Review state kept in memory, for embedded services without disk writes."""

    def __init__(self, storage: Storage, sources: Mapping[str, EntrySource]) -> None:
        super().__init__(storage, sources)
        self.data: dict[str, Any] | None = None
        self.guard = threading.RLock()

    @contextmanager
    def _lock(self) -> Iterator[None]:
        with self.guard:
            yield

    def _load(self) -> dict[str, Any]:
        with self.guard:
            return _empty() if self.data is None else deepcopy(self.data)

    def _save(self, data: dict[str, Any]) -> None:
        self.data = deepcopy(data)


def render_status(status: Mapping[str, Any]) -> str:
    lines = [
        "# Feedback reviews",
        "",
        f"A review is suggested at {status['threshold']} unreviewed entries; a "
        f"declined one stays quiet for {status['snooze_runs']} completed runs. "
        f"Completed runs counted: {status['completed_runs']}.",
        "",
    ]
    for entry in status["kinds"]:
        state = (
            "review due"
            if entry["due"]
            else f"snoozed for {entry['snoozed_runs_left']} more completed runs"
            if entry["snoozed_runs_left"]
            else "not due"
        )
        reviewed = entry["reviewed_at"] or "never"
        lines.append(
            f"- `{entry['kind']}` (`{entry['skill']}`): {entry['unreviewed']} "
            f"unreviewed {entry['entries']}; last reviewed {reviewed}; {state}"
        )
    return "\n".join(lines) + "\n"


def _empty() -> dict[str, Any]:
    return {"schema": STORE_SCHEMA, "completed_runs": 0, "runs": [], "kinds": {}}


def _now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
