# SPDX-License-Identifier: GPL-3.0-or-later
"""When gathered feedback is due for review, and how a review resets it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ww.errors import StateError
from ww.reviews import (
    SNOOZE_RUNS,
    THRESHOLD,
    MemoryReviewStore,
    ReviewStore,
    render_status,
)
from ww.storage import Storage


def _store(root: Path, entries: dict[str, list[str]]) -> ReviewStore:
    return ReviewStore(
        Storage(root), {kind: (lambda kind=kind: entries[kind]) for kind in entries}
    )


def _due(store: ReviewStore) -> list[str]:
    return [suggestion.kind for suggestion in store.suggestions("./ww")]


def test_a_kind_is_due_at_the_threshold_of_unreviewed_entries(tmp_path: Path) -> None:
    entries = {"debug": [f"d{index}" for index in range(THRESHOLD - 1)]}
    store = _store(tmp_path, entries)
    assert _due(store) == []
    entries["debug"].append("last")
    (suggestion,) = store.suggestions("./ww")
    assert suggestion.kind == "debug"
    assert suggestion.skill == "ww-debug-report"
    assert suggestion.unreviewed == THRESHOLD
    assert suggestion.decline_command == "./ww review decline debug"


def test_marking_a_kind_reviewed_resets_its_count(tmp_path: Path) -> None:
    entries = {
        "workflow-feedback": [f"f{index}" for index in range(THRESHOLD)],
        "feedback-candidates": [f"c{index}" for index in range(THRESHOLD)],
    }
    store = _store(tmp_path, entries)
    assert _due(store) == ["workflow-feedback", "feedback-candidates"]
    status = store.mark_reviewed("workflow-feedback")
    assert status["kinds"][0]["unreviewed"] == 0
    assert status["kinds"][0]["reviewed_at"]
    assert _due(store) == ["feedback-candidates"]
    # Only entries gathered after the review count again.
    entries["workflow-feedback"].extend(f"new{index}" for index in range(THRESHOLD))
    assert _due(store) == ["workflow-feedback", "feedback-candidates"]


def test_a_declined_review_is_snoozed_for_the_next_completed_runs(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path, {"debug": [f"d{index}" for index in range(THRESHOLD)]})
    store.complete_run("TASK-1", "01-task")
    store.decline("debug")
    assert _due(store) == []
    for index in range(SNOOZE_RUNS):
        assert _due(store) == []
        store.complete_run(f"TASK-{index + 2}", "01-task")
    # The fifth run's own page is still quiet; the one after is not.
    assert _due(store) == []
    store.complete_run("TASK-99", "01-task")
    assert _due(store) == ["debug"]


def test_a_run_committed_twice_as_completed_counts_once(tmp_path: Path) -> None:
    store = _store(tmp_path, {})
    store.complete_run("TASK-1", "01-task")
    store.complete_run("TASK-1", "01-task")
    store.complete_run("TASK-1", "02-express")
    assert store.status()["completed_runs"] == 2


def test_a_review_ends_the_snooze(tmp_path: Path) -> None:
    entries = {"debug": [f"d{index}" for index in range(THRESHOLD)]}
    store = _store(tmp_path, entries)
    store.decline("debug")
    store.mark_reviewed("debug")
    entries["debug"].extend(f"n{index}" for index in range(THRESHOLD))
    assert _due(store) == ["debug"]


def test_unknown_kinds_and_damaged_state_are_refused(tmp_path: Path) -> None:
    store = _store(tmp_path, {})
    with pytest.raises(StateError, match="unknown review kind"):
        store.decline("rules")
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps({"schema": 1, "completed_runs": "x"}))
    with pytest.raises(StateError, match="invalid review state"):
        store.status()


def test_the_status_names_each_kind_and_its_skill(tmp_path: Path) -> None:
    store = _store(tmp_path, {"debug": [f"d{index}" for index in range(THRESHOLD)]})
    store.decline("workflow-feedback")
    text = render_status(store.status())
    assert "`debug` (`ww-debug-report`): 5 unreviewed debug reports" in text
    assert "review due" in text
    assert f"snoozed for {SNOOZE_RUNS} more completed runs" in text
    assert "`feedback-candidates` (`ww-feedback-rules`)" in text


def test_the_memory_store_keeps_its_state_off_disk(tmp_path: Path) -> None:
    store = MemoryReviewStore(Storage(tmp_path), {"debug": lambda: ["d1"]})
    store.complete_run("TASK-1", "01-task")
    store.decline("debug")
    assert store.status()["completed_runs"] == 1
    assert not store.path.exists()
