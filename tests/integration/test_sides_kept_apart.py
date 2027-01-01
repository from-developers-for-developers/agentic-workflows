# SPDX-License-Identifier: GPL-3.0-or-later
"""Each side sees everything and runs only its own, unaltered, tasks.

With a peer configured, usage, debug reports, workflow feedback and
documents of the other side are shown labelled and read-only, in both
directions; a task the other side owns is refused by name; and a task whose
state was changed outside ww stops every command that would act on it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ww.cli import main
from ww.config_files import user_directory
from ww.errors import AlteredTaskError, StateError
from ww.run_reports import FEEDBACK
from ww.state_seals import BASELINE_FILE, SEALS_DIRECTORY
from ww.storage import Storage
from ww.storage_adapters.base import TaskMetadata
from ww.storage_adapters.filesystem import FileTaskStorageAdapter

WORKFLOWS = """workflows:
  - name: task
    steps:
      - name: check
        argv: [echo, original]
      - work: Work.
"""
SIDE = "agbox:shop"


@pytest.fixture(autouse=True)
def own_user_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WW_USER_CONFIG_DIR", str(tmp_path / "user"))


def _project(root: Path) -> Path:
    root.mkdir(parents=True)
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (root / "ww.json").write_text("{}", encoding="utf-8")
    return root


def _run(
    root: Path, capsys: pytest.CaptureFixture[str], *args: str
) -> tuple[int, str, str]:
    code = main(["--root", str(root), *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _ok(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> str:
    code, out, err = _run(root, capsys, *args)
    assert code == 0, err
    return out


def _fails(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> str:
    code, out, err = _run(root, capsys, *args)
    assert code == 1, out
    return err


def _start(root: Path, capsys: pytest.CaptureFixture[str], task: str) -> None:
    _ok(
        root,
        capsys,
        "start",
        task,
        "--workflow",
        "task",
        "--agent",
        "codex",
        "--requirements",
        "Do it.",
        "--description",
        "Do it",
    )


def _usage(root: Path, task: str, tokens: int) -> None:
    path = root / ".ww" / "usage" / "tasks" / f"{task}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "task": task,
        "run": "01-task",
        "step": "work",
        "role": "worker",
        "agent": "codex",
        "session": "s",
        "model": "m",
        "input": tokens,
    }
    path.write_text(json.dumps(record) + "\nnot json\n", encoding="utf-8")


@pytest.fixture
def sides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """A host and a sandbox project, the host reading the sandbox's store."""
    sandbox = _project(tmp_path / "sandbox")
    monkeypatch.setenv("WW_SIDE", SIDE)
    _start(sandbox, capsys, "T1")
    _ok(sandbox, capsys, "codename", "T1", "Atlas")
    monkeypatch.delenv("WW_SIDE")
    host = _project(tmp_path / "host")
    _start(host, capsys, "H1")
    _ok(host, capsys, "peer", "add", SIDE, str(sandbox / ".ww"))
    return host, sandbox


def _plan_file(root: Path, task: str) -> Path:
    (path,) = (root / ".ww" / "tasks" / task / "runs" / "01-task").glob("state.*.json")
    return path


def _tamper(root: Path, task: str) -> None:
    path = _plan_file(root, task)
    text = path.read_text(encoding="utf-8")
    assert "original" in text
    path.write_text(text.replace("original", "planted"), encoding="utf-8")


# Views -----------------------------------------------------------------------


def test_usage_counts_each_side_and_all_of_them(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    _usage(host, "H1", 10)
    _usage(sandbox, "T1", 100)

    data = json.loads(_ok(host, capsys, "usage", "--json"))

    assert [row["task"] for row in data["tasks"]] == ["H1"]
    (peer,) = data["peers"]
    assert peer["side"] == SIDE and peer["read_only"] is True
    assert [row["task"] for row in peer["tasks"]] == [f"{SIDE}/T1"]
    assert (data["total"]["total"], peer["total"]["total"]) == (10, 100)
    assert data["combined"]["total"] == 110
    text = _ok(host, capsys, "usage")
    assert f"total on {SIDE}" in text and "total on all sides" in text
    one = json.loads(_ok(host, capsys, "usage", f"{SIDE}/T1", "--json"))
    assert one["side"] == SIDE and one["total"]["total"] == 100
    rows = json.loads(_ok(host, capsys, "tasks", "--json"))["tasks"]
    assert {row["task_id"]: row["tokens"] for row in rows}[f"{SIDE}/T1"] == 100


def test_without_peers_usage_names_no_sides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    host = _project(tmp_path / "alone")

    assert set(json.loads(_ok(host, capsys, "usage", "--json"))) == {
        "tasks",
        "outside",
        "waiting",
    }
    text = _ok(host, capsys, "usage")
    assert "total on" not in text and "all sides" not in text


def test_a_peers_debug_reports_are_shown_and_never_changed(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    report = sandbox / ".ww" / "debug" / "abc.md"
    report.parent.mkdir()
    metadata = json.dumps({"title": "Bad \x1b[31mthing", "recorded_at": "2026-12-30"})
    report.write_text(f"<!-- ww-debug-report {metadata} -->\n# x\nBody\n", "utf-8")
    before = report.read_bytes()

    listed = _ok(host, capsys, "debug")

    assert f"`{SIDE}/abc`" in listed and "\x1b" not in listed
    assert "Body" in _ok(host, capsys, "debug", "show", f"{SIDE}/abc")
    peers = json.loads(_ok(host, capsys, "debug", "--json"))["peers"]
    assert peers[0]["records"][0]["id"] == "abc"
    error = _fails(host, capsys, "debug", "flag", f"{SIDE}/abc", "--clean")
    assert f"belongs to {SIDE}" in error
    assert report.read_bytes() == before


def test_a_peers_feedback_is_shown_apart_and_malformed_records_counted(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    directory = sandbox / ".ww" / FEEDBACK.directory
    directory.mkdir()
    from ww.migrations.data import header

    record = {
        **header("run report"),
        "id": "r1",
        "workflow": "task",
        "recorded_at": "2026-12-30T00:00:00Z",
        **{array.field: [{"summary": "Fine"}] for array in FEEDBACK.arrays},
    }
    (directory / "r1.json").write_text(json.dumps(record), encoding="utf-8")
    bad = {**record, FEEDBACK.arrays[0].field: ["no mapping"]}
    (directory / "r2.json").write_text(json.dumps(bad), encoding="utf-8")

    data = json.loads(_ok(host, capsys, "workflow-feedback", "--json"))

    assert data["total"] == 0 and data["records"] == []
    assert [each["id"] for each in data["peers"][0]["records"]] == ["r1"]
    assert data["peers"][0]["skipped"] == 1
    text = _ok(host, capsys, "workflow-feedback")
    assert f"`{SIDE}/r1`" in text and "1 record(s) could not be read" in text
    assert "Fine" in _ok(host, capsys, "workflow-feedback", "show", f"{SIDE}/r1")


def test_a_peers_documents_are_listed_for_the_project_and_a_task(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    for directory in (sandbox / ".ww", sandbox / ".ww" / "tasks" / "T1"):
        (directory / "documents").mkdir()
        (directory / "documents" / "notes.md").write_text("x", encoding="utf-8")

    (shared,) = json.loads(_ok(host, capsys, "documents"))
    (own,) = json.loads(_ok(host, capsys, "documents", f"{SIDE}/T1"))

    assert (shared["side"], shared["scope"], shared["read_only"]) == (
        SIDE,
        "project",
        True,
    )
    assert own["scope"] == "task" and Path(own["path"]).read_text() == "x"


def test_an_unreadable_store_is_named_and_fails_nothing(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    (sandbox / ".ww").rename(sandbox / "gone")

    for command in ("usage", "debug", "workflow-feedback"):
        assert f"{SIDE}: its store cannot be read" in _ok(host, capsys, command)
    assert json.loads(_ok(host, capsys, "documents"))[0]["side"] == SIDE


# Ownership -------------------------------------------------------------------


@pytest.mark.parametrize("name", ["T1", "t1", "atlas", f"{SIDE}/T1"])
def test_a_task_of_the_sandbox_is_refused_by_name(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str], name: str
) -> None:
    host, sandbox = sides
    before = _plan_file(sandbox, "T1").read_bytes()

    error = _fails(host, capsys, "next", name)

    assert f"belongs to {SIDE}" in error and "view-only" in error
    assert "`ww status " in error and "`ww adopt " in error
    assert _plan_file(sandbox, "T1").read_bytes() == before


def test_an_unknown_task_is_still_unknown(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert "belongs to" not in _fails(sides[0], capsys, "next", "T9")


def test_the_same_holds_from_the_sandbox(
    sides: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, sandbox = sides
    monkeypatch.setenv("WW_SIDE", SIDE)
    _ok(sandbox, capsys, "peer", "add", "host", str(host / ".ww"))

    assert "host/H1" in _ok(sandbox, capsys, "tasks")
    assert "belongs to host" in _fails(sandbox, capsys, "next", "H1")
    _ok(sandbox, capsys, "next", "T1")


def test_nothing_runs_from_a_store_of_another_side(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / "project")
    monkeypatch.setenv("WW_SIDE", SIDE)
    _start(root, capsys, "T1")
    monkeypatch.delenv("WW_SIDE")

    assert f"belongs to side '{SIDE}'" in _fails(root, capsys, "next", "T1")
    assert "T1" in _ok(root, capsys, "tasks")
    # Taking the store over holds its open runs for the operator.
    _ok(root, capsys, "peer", "isolate")
    assert "ww peer trust T1" in _fails(root, capsys, "next", "T1")
    _ok(root, capsys, "peer", "trust", "T1", "--yes")
    _ok(root, capsys, "next", "T1")


# Integrity -------------------------------------------------------------------


def test_an_altered_plan_stops_acting_and_warns_when_viewed(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _ = sides
    _tamper(host, "H1")
    found = _plan_file(host, "H1").read_bytes()

    for command in (["next", "H1"], ["instruction", "H1"]):
        error = _fails(host, capsys, *command)
        assert "H1 is not as ww left it" in error
        assert "was changed since ww last wrote it" in error
        assert "`ww peer trust H1 --yes`" in error
    assert _plan_file(host, "H1").read_bytes() == found
    for view in (["status", "H1"], ["tasks"]):
        code, out, err = _run(host, capsys, *view)
        assert code == 0 and "H1" in out
        assert "ww warning: H1 is not as ww left it" in err

    _ok(host, capsys, "peer", "trust", "H1", "--yes")

    code, _, err = _run(host, capsys, "next", "H1")
    assert code == 0 and "not as ww left it" not in err


def test_an_altered_task_can_be_reset_and_started_again(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _ = sides
    _tamper(host, "H1")

    _ok(host, capsys, "reset", "H1", "--yes")
    _start(host, capsys, "H1")

    _ok(host, capsys, "next", "H1")


def test_an_older_state_put_back_is_refused(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _ = sides
    index = host / ".ww" / "tasks" / "H1" / "state.json"
    plan = _plan_file(host, "H1")
    old = {path: path.read_bytes() for path in (index, plan)}
    _ok(host, capsys, "next", "H1")
    for path, content in old.items():
        path.write_bytes(content)

    assert "not as ww left it" in _fails(host, capsys, "next", "H1")


def test_a_planted_task_is_refused(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    import shutil

    host, sandbox = sides
    tasks = host / ".ww" / "tasks"
    shutil.copytree(sandbox / ".ww" / "tasks" / "T1", tasks / "T1")

    error = _fails(host, capsys, "next", "T1")

    assert "was not written by ww on this side" in error


def test_altered_metadata_is_refused_too(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _ = sides
    path = host / ".ww" / "tasks" / "H1" / "metadata.json"
    path.write_text(
        json.dumps({"task_id": "H1", "metadata": {"a": "$(planted)"}}), "utf-8"
    )

    assert "metadata.json was changed" in _fails(host, capsys, "next", "H1")
    tasks = FileTaskStorageAdapter(host)
    with pytest.raises(AlteredTaskError):
        tasks.write_task_metadata(TaskMetadata("H1", (("b", "c"),)))


def test_an_interrupted_write_leaves_the_task_usable(
    sides: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    host, _ = sides
    tasks = Storage(host).task_persistence
    assert isinstance(tasks, FileTaskStorageAdapter)
    tasks.refuse_altered = True
    write = tasks.locks.atomic_write
    stop_at = "before"

    def interrupted(target: Path, content: str) -> None:
        if target.name == "metadata.json":
            if stop_at == "after":
                write(target, content)
            raise KeyboardInterrupt
        write(target, content)

    for stop_at in ("before", "after"):
        monkeypatch.setattr(tasks.locks, "atomic_write", interrupted)
        with pytest.raises(KeyboardInterrupt):
            tasks.write_task_metadata(TaskMetadata("H1", (("at", stop_at),)))
        monkeypatch.setattr(tasks.locks, "atomic_write", write)
        assert tasks.altered_state("H1") is None
        tasks.write_task_metadata(TaskMetadata("H1", (("at", "whole"),)))


def test_checksums_are_kept_only_with_peers_and_outside_the_checkout(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _ = sides
    seals = user_directory() / SEALS_DIRECTORY
    assert len(list(seals.glob(f"*/{BASELINE_FILE}"))) == 1

    _ok(host, capsys, "peer", "remove", SIDE)

    assert not list(seals.glob("*/*.json"))
    _tamper(host, "H1")
    _ok(host, capsys, "next", "H1")


def test_state_is_not_written_when_its_checksum_cannot_be(
    sides: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    host, _ = sides
    tasks = FileTaskStorageAdapter(host)
    runs, handoff, revision = tasks.read_task_record("H1")
    index = (host / ".ww" / "tasks" / "H1" / "state.json").read_bytes()
    write = tasks.locks.atomic_write

    def refused(target: Path, content: str) -> None:
        if SEALS_DIRECTORY in target.parts:
            raise PermissionError(13, "Permission denied")
        write(target, content)

    monkeypatch.setattr(tasks.locks, "atomic_write", refused)
    with pytest.raises(StateError, match="cannot record the task state's checksum"):
        tasks.commit_task_aggregate("H1", runs, handoff, revision)
    assert (host / ".ww" / "tasks" / "H1" / "state.json").read_bytes() == index
