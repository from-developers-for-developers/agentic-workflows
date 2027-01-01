# SPDX-License-Identifier: GPL-3.0-or-later
"""``WW_STATE_DIR`` moves everything ww keeps, and nothing of the project."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from ww.changes import all_files, project_files
from ww.cli import main
from ww.config_files import checkout_directory
from ww.config_snapshots import ConfigSnapshots
from ww.features.maps import load_feature_maps
from ww.state_directory import (
    IGNORE_FILE,
    IGNORE_TEXT,
    prepare_state_directory,
    resolve_reference,
    state_directory,
    state_reference,
)
from ww.state_seals import StateSeals
from ww.storage import Storage

WORKFLOWS = """workflows:
  - name: task
    steps:
      - work: Work.
      - name: check
        argv: [echo, checked]
      - more: More.
  - name: look
    readonly: true
    steps:
      - look: Look.
      - again: Look again.
"""
MOVED = ".shared/.ww"


@pytest.fixture(autouse=True)
def own_user_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WW_USER_CONFIG_DIR", str(tmp_path / "user"))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A repository whose ``.gitignore`` knows nothing of a moved folder."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (root / "ww.json").write_text('{"config_ref": "main"}', encoding="utf-8")
    (root / ".gitignore").write_text(".ww/*\nww.local.json\n", encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _commit(root)
    return root


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    )
    return result.stdout


def _commit(root: Path) -> None:
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")


def _ww(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _ok(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[str, str]:
    code, out, err = _ww(capsys, *args)
    assert code == 0, err
    return out, err


def _start(
    capsys: pytest.CaptureFixture[str], task: str, workflow: str = "task"
) -> str:
    args = ("--workflow", workflow, "--agent", "codex", "--requirements", "Do it.")
    return _ok(capsys, "start", task, *args, "--description", "Do it")[1]


def _complete(capsys: pytest.CaptureFixture[str], task: str) -> None:
    _ok(capsys, "next", task)
    _ok(capsys, "complete", task, "--artifact", "Result.", "--summary", "Done.")


@pytest.mark.parametrize("setting", [None, "", "  ", ".ww", "./.ww/"])
def test_the_default_folder_stays_as_it_was(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    setting: str | None,
) -> None:
    if setting is not None:
        monkeypatch.setenv("WW_STATE_DIR", setting)
    monkeypatch.chdir(project)

    _start(capsys, "T1")

    assert state_directory(project) == project / ".ww"
    assert (project / ".ww/tasks/T1/state.json").is_file()
    assert not (project / ".ww" / IGNORE_FILE).exists()


@pytest.mark.parametrize("kind", ["relative", "absolute"])
def test_a_task_runs_from_a_moved_folder(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    store = project / MOVED if kind == "relative" else tmp_path / "state"
    monkeypatch.setenv("WW_STATE_DIR", MOVED if kind == "relative" else str(store))
    monkeypatch.chdir(project)

    _start(capsys, "T1")
    _complete(capsys, "T1")
    _ok(capsys, "next", "T1")
    artifacts = json.loads(_ok(capsys, "artifacts", "T1")[0])

    assert not (project / ".ww").exists()
    for name in ("tasks", "locks", "config", "usage", "side.json"):
        assert (store / name).exists(), name
    work = next(entry for entry in artifacts if entry["step"] == "work")
    assert work["artifact"].startswith(".ww/tasks/T1/")
    assert Path(work["path"]).is_relative_to(store)
    assert Path(work["path"]).read_text(encoding="utf-8").endswith("Result.\n")
    # Git sees nothing of it, though the project ignores only ``.ww``.
    assert _git(project, "status", "--porcelain", "--untracked-files=all") == ""
    assert (store / IGNORE_FILE).read_text(encoding="utf-8") == IGNORE_TEXT


def test_a_worktree_and_a_subdirectory_use_the_projects_folder(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WW_STATE_DIR", MOVED)
    monkeypatch.chdir(project)
    _start(capsys, "T1")
    worktree = tmp_path / "worktree"
    _git(project, "worktree", "add", "-q", str(worktree))

    monkeypatch.chdir(worktree)
    _complete(capsys, "T1")

    assert "T1" in _ok(capsys, "tasks")[0]
    assert not (worktree / ".shared").exists()


def test_a_project_without_git_is_found_by_its_relative_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "plain"
    (root / "deep").mkdir(parents=True)
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    monkeypatch.setenv("WW_STATE_DIR", MOVED)
    monkeypatch.chdir(root)
    _start(capsys, "T1")
    (root / "ww.yaml").unlink()

    monkeypatch.chdir(root / "deep")

    assert "T1" in _ok(capsys, "tasks")[0]
    assert not [path for path in all_files(root) if path.startswith(".shared")]


def test_a_readonly_run_ignores_the_folder_but_not_the_project(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WW_STATE_DIR", MOVED)
    monkeypatch.chdir(project)
    _start(capsys, "T1", "look")

    _complete(capsys, "T1")
    _ok(capsys, "next", "T1")
    (project / "new.txt").write_text("x", encoding="utf-8")
    code, _, err = _ww(
        capsys, "complete", "T1", "--artifact", "Result.", "--summary", "Done."
    )

    assert code == 1
    assert "new.txt" in err
    assert ".shared" not in err


def test_committed_feature_maps_stay_in_the_repository(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    features = project / ".ww" / "features"
    features.mkdir(parents=True)
    (features / "export.yaml").write_text(
        "name: export\nsummary: Exports.\nentry: ww.yaml\n", encoding="utf-8"
    )
    monkeypatch.setenv("WW_STATE_DIR", MOVED)

    maps = load_feature_maps(project).maps

    assert [feature.name for feature in maps] == ["export"]


def test_a_peer_reads_the_moved_folder(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandbox = tmp_path / "sandbox"
    _git(tmp_path, "clone", "-q", str(project), str(sandbox))
    with monkeypatch.context() as inside:
        inside.setenv("WW_SIDE", "sandbox")
        inside.setenv("WW_STATE_DIR", MOVED)
        inside.chdir(sandbox)
        _start(capsys, "T1")
        _complete(capsys, "T1")
    (project / ".shared").mkdir()
    (sandbox / MOVED).rename(project / MOVED)

    monkeypatch.chdir(project)
    _ok(capsys, "peer", "add", "sandbox", MOVED)

    assert "sandbox/T1" in _ok(capsys, "tasks")[0]
    assert "02-work.md" in _ok(capsys, "status", "sandbox/T1")[0]
    code, _, err = _ww(capsys, "next", "sandbox/T1")
    assert code == 1
    assert "belongs to sandbox" in err
    # The folder git ignores by itself is as invisible on this side.
    assert _git(project, "status", "--porcelain") == ""
    # It is another side's: this one neither uses it nor runs from it.
    monkeypatch.setenv("WW_STATE_DIR", MOVED)
    code, _, err = _ww(capsys, "tasks")
    assert code == 1
    assert "overlaps" in err
    (project / "ww.local.json").unlink()
    code, _, err = _ww(capsys, "next", "T1")
    assert code == 1
    assert "belongs to side 'sandbox'" in err


def test_folders_that_cannot_hold_state_are_refused(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "src").mkdir()
    (project / "src" / "code.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(project)
    for setting, reason in {
        ".": "is the project root or holds it",
        "..": "is the project root or holds it",
        "/": "is the project root or holds it",
        ".git": "lies inside a .git directory",
        ".git/ww": "lies inside a .git directory",
        "ww.yaml": "is a file",
        "ww.yaml/state": "is a file",
        "src": "holds files that are not ww's state",
    }.items():
        monkeypatch.setenv("WW_STATE_DIR", setting)
        code, _, err = _ww(capsys, "tasks")
        assert code == 1, setting
        assert "WW_STATE_DIR" in err
        assert reason in err
    assert sorted(path.name for path in (project / "src").iterdir()) == ["code.py"]


def test_an_empty_folder_a_file_manager_opened_is_accepted(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / MOVED).mkdir(parents=True)
    (project / MOVED / ".DS_Store").write_text("", encoding="utf-8")
    monkeypatch.setenv("WW_STATE_DIR", MOVED)
    monkeypatch.chdir(project)

    _start(capsys, "T1")


def test_state_left_in_the_default_folder_is_named_once_and_kept(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(project)
    _start(capsys, "OLD")
    monkeypatch.setenv("WW_STATE_DIR", MOVED)

    out, first = _ok(capsys, "tasks")
    _, second = _ok(capsys, "tasks")

    assert "OLD" not in out
    assert f"the tasks in {project / '.ww'} stay there unread" in first
    assert "unread" not in second
    assert (project / ".ww/tasks/OLD/state.json").is_file()


def test_files_the_project_tracks_in_the_folder_are_warned_about(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WW_STATE_DIR", MOVED)
    monkeypatch.chdir(project)
    _start(capsys, "T1")
    _git(project, "add", "-f", f"{MOVED}/side.json")

    _, err = _ok(capsys, "tasks")

    assert "git does not ignore every file in the state folder" in err


def test_a_snapshot_in_a_moved_folder_names_its_checkout(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WW_STATE_DIR", MOVED)
    prepare_state_directory(project)
    source = ConfigSnapshots(project).current()

    assert source.directory.is_relative_to(project / MOVED / "config")
    assert checkout_directory(source.directory) == project
    assert not [path for path in project_files(project) if path.startswith(MOVED)]


def test_references_follow_a_store_that_was_moved(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written = project / ".ww/tasks/T1/runs/01/steps/01.md"
    reference = state_reference(project, written)
    monkeypatch.setenv("WW_STATE_DIR", MOVED)

    assert reference == ".ww/tasks/T1/runs/01/steps/01.md"
    assert resolve_reference(project, reference) == (
        project / MOVED / "tasks/T1/runs/01/steps/01.md"
    )
    assert resolve_reference(project, "documentation/a.md") == (
        project / "documentation/a.md"
    )


def test_each_folder_has_checksums_of_its_own(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def seals() -> StateSeals:
        storage = Storage(project)
        return StateSeals(project, storage.runtime_path / "tasks", storage.locks)

    default = seals().directory
    monkeypatch.setenv("WW_STATE_DIR", MOVED)

    assert seals().directory != default


def test_only_its_owner_spells_the_state_folder() -> None:
    """Code that writes ``root / ".ww"`` itself would ignore the setting."""
    source = Path(__file__).resolve().parents[2] / "src" / "ww"
    spelled = re.compile(r"""/ f?["']\.ww["'/]|Path\(f?["']\.ww["'/]""")
    found = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if spelled.search(path.read_text(encoding="utf-8"))
    }
    # The committed feature maps, which never move.
    assert found == {"config_files.py"}
