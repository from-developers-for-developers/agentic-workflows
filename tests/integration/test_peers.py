# SPDX-License-Identifier: GPL-3.0-or-later
"""Peers: other sides' stores ww reads, never acts on, and refs it trusts.

A sandbox's ww state must never decide what ww runs on the host. These tests
cover the setting that lists peers, the refusal of every task command that
names a peer's task, the side each store records, the ww command pages print
once peers exist, and the branch a bare configured name resolves to.
"""

from __future__ import annotations

import json
import stat
import subprocess
import sys
from importlib import util
from pathlib import Path

import pytest

from ww.cli import main
from ww.config_snapshots import ConfigSnapshots
from ww.errors import ConfigurationError
from ww.executable import PROJECT_LAUNCHER_COMMAND, installed_command
from ww.extensions import ExtensionContext, ExtensionStore
from ww.project_config import load_project_config
from ww.sides import SIDE_RECORD

WORKFLOWS = """workflows:
  - name: task
    steps:
      - work: Work.
"""
SIDE = "agbox:shop"


def _git(*arguments: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (root / "ww.json").write_text("{}", encoding="utf-8")
    return root


def _peer_store(tmp_path: Path) -> Path:
    store = tmp_path / "agbox-state"
    store.mkdir()
    return store


def _run(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> str:
    code = main(["--root", str(root), *args])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    return captured.out


def _fails(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> str:
    code = main(["--root", str(root), *args])
    captured = capsys.readouterr()
    assert code == 1, captured.out
    return captured.err


def test_peers_are_added_listed_and_removed_in_the_local_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    (root / "ww.local.json").write_text('{"runtime": "single"}', encoding="utf-8")
    store = _peer_store(tmp_path)

    added = _run(root, capsys, "peer", "add", SIDE, str(store))

    assert f"reads the state of {SIDE}" in added
    local = json.loads((root / "ww.local.json").read_text(encoding="utf-8"))
    assert local == {
        "runtime": "single",
        "peers": [{"side": SIDE, "state": str(store)}],
    }
    assert "agbox:shop (agbox-shop)" in _run(root, capsys, "peer", "list")
    listed = json.loads(_run(root, capsys, "peer", "list", "--json"))
    assert listed["peers"][0]["slug"] == "agbox-shop"

    _run(root, capsys, "peer", "remove", SIDE)

    assert json.loads((root / "ww.local.json").read_text(encoding="utf-8")) == {
        "runtime": "single"
    }
    assert "No peers" in _run(root, capsys, "peer", "list")


def test_a_peer_store_must_be_a_directory_apart_from_this_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    (root / ".ww").mkdir()

    assert "not a directory" in _fails(
        root, capsys, "peer", "add", SIDE, str(tmp_path / "missing")
    )
    assert "overlaps" in _fails(root, capsys, "peer", "add", SIDE, str(root / ".ww"))
    assert "this side" in _fails(root, capsys, "peer", "add", "host", str(tmp_path))
    assert not (root / "ww.local.json").exists()


@pytest.mark.parametrize("level", ["ww.json", "user"])
def test_only_the_local_file_may_list_peers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, level: str
) -> None:
    root = _project(tmp_path / "project")
    peers = {"peers": [{"side": SIDE, "state": str(tmp_path / "store")}]}
    if level == "user":
        user = tmp_path / "user"
        user.mkdir()
        monkeypatch.setenv("WW_USER_CONFIG_DIR", str(user))
        (user / "ww.json").write_text(json.dumps(peers), encoding="utf-8")
    else:
        (root / "ww.json").write_text(json.dumps(peers), encoding="utf-8")

    with pytest.raises(ConfigurationError, match="only this machine may set"):
        load_project_config(root / "ww.json")


def test_the_local_file_lists_peers_in_the_settings(tmp_path: Path) -> None:
    root = _project(tmp_path / "project")
    store = _peer_store(tmp_path)
    (root / "ww.local.json").write_text(
        json.dumps({"peers": [{"side": SIDE, "state": str(store)}]}),
        encoding="utf-8",
    )

    assert [peer.side for peer in load_project_config(root / "ww.json").peers] == [SIDE]


@pytest.mark.parametrize(
    "command",
    [
        [
            "start",
            f"{SIDE}/T1",
            "--workflow",
            "task",
            "--agent",
            "codex",
            "--requirements",
            "x",
            "--description",
            "x",
        ],
        ["next", f"{SIDE}/T1"],
        ["complete", f"{SIDE}/T1", "--artifact", "x", "--summary", "x"],
        ["fail", f"{SIDE}/T1", "--error", "x"],
        ["reset", f"{SIDE}/T1", "--yes"],
        ["check", f"{SIDE}/T1"],
        ["status", f"{SIDE}/T1"],
        ["instruction", f"{SIDE}/T1"],
        ["record", f"{SIDE}/T1", "--summary", "x"],
        ["config", "refresh", f"{SIDE}/T1"],
        ["lookup", f"{SIDE}/T1", "--agent", "codex"],
        ["next", "agbox-shop/T1/01-task"],
    ],
)
def test_every_task_command_refuses_a_peer_task(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str]
) -> None:
    root = _project(tmp_path / "project")
    store = _peer_store(tmp_path)
    _run(root, capsys, "peer", "add", SIDE, str(store))
    before = sorted(path.name for path in store.iterdir())

    error = _fails(root, capsys, *command)

    assert f"runs in {SIDE}, read-only here; `ww adopt` to take it over" in error
    assert sorted(path.name for path in store.iterdir()) == before
    assert not (root / ".ww" / "tasks").exists()


def test_without_peers_a_side_prefix_is_an_ordinary_reference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")

    error = _fails(root, capsys, "next", f"{SIDE}/T1")

    assert "read-only here" not in error


def test_a_store_records_the_side_that_writes_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / "project")
    monkeypatch.setenv("WW_SIDE", SIDE)
    _run(
        root,
        capsys,
        "start",
        "T1",
        "--workflow",
        "task",
        "--agent",
        "codex",
        "--requirements",
        "Do it.",
        "--description",
        "Do it",
    )
    assert json.loads((root / ".ww" / SIDE_RECORD).read_text())["side"] == SIDE

    monkeypatch.delenv("WW_SIDE")
    code = main(["--root", str(root), "next", "T1"])
    captured = capsys.readouterr()

    assert code == 0, captured.err
    assert f"was created by side '{SIDE}'" in captured.err


def _fake_binary(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / "ww-agentic-workflows"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    return binary


def test_with_peers_pages_print_the_installed_ww(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / "project")
    launcher = root / "ww"
    launcher.write_text("#!/bin/sh\n", encoding="utf-8")
    launcher.chmod(0o755)
    binary = _fake_binary(tmp_path / "bin")
    monkeypatch.setattr(sys, "argv", [str(binary)])
    start = ["start", "T1", "--workflow", "task", "--agent", "codex"]
    start += ["--requirements", "Do it.", "--description", "Do it"]

    page = _run(root, capsys, *start)
    assert f"{PROJECT_LAUNCHER_COMMAND} next T1" in page

    _run(root, capsys, "peer", "add", SIDE, str(_peer_store(tmp_path)))
    page = _run(root, capsys, "instruction", "T1", "--role", "manager")

    assert f"{binary} next T1" in page
    assert f"{PROJECT_LAUNCHER_COMMAND} next" not in page


def test_the_installed_ww_is_never_a_script_in_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path / "project")
    inside = _fake_binary(root / "tools")
    outside = _fake_binary(tmp_path / "bin")
    monkeypatch.setattr(sys, "argv", [str(inside)])
    monkeypatch.setenv("PATH", str(outside.parent))

    assert installed_command(None, root) == str(outside)
    assert installed_command(str(inside), root) == str(outside)
    monkeypatch.setenv("PATH", "")
    assert installed_command(None, root) == "ww-agentic-workflows"


def _repository(root: Path) -> None:
    _git("init", "-q", "-b", "main", ".", cwd=root)
    _git("config", "user.email", "t@e.st", cwd=root)
    _git("config", "user.name", "Test", cwd=root)
    (root / ".gitignore").write_text(".ww/*\n*.local.json\n", encoding="utf-8")


def _commit(root: Path, message: str) -> str:
    _git("add", "-A", cwd=root)
    _git("commit", "-qm", message, cwd=root)
    return _git("rev-parse", "HEAD", cwd=root)


def test_a_tag_named_like_the_config_branch_never_stands_in_for_it(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path / "project")
    (root / "ww.json").write_text('{"config_ref": "main"}', encoding="utf-8")
    _repository(root)
    branch = _commit(root, "seed")
    (root / "ww.yaml").write_text(WORKFLOWS + "# planted\n", encoding="utf-8")
    planted = _commit(root, "planted")
    _git("reset", "-q", "--hard", branch, cwd=root)
    _git("tag", "main", planted, cwd=root)

    source = ConfigSnapshots(root).current()

    assert source.commit == branch


def test_with_peers_a_bare_config_ref_must_be_a_local_branch(tmp_path: Path) -> None:
    root = _project(tmp_path / "project")
    (root / "ww.json").write_text('{"config_ref": "release"}', encoding="utf-8")
    _repository(root)
    commit = _commit(root, "seed")
    _git("tag", "release", commit, cwd=root)

    assert ConfigSnapshots(root).current().commit == commit

    store = _peer_store(tmp_path)
    (root / "ww.local.json").write_text(
        json.dumps({"peers": [{"side": SIDE, "state": str(store)}]}),
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="names no local branch"):
        ConfigSnapshots(root).current()

    (root / "ww.json").write_text(
        '{"config_ref": "refs/tags/release"}', encoding="utf-8"
    )
    assert ConfigSnapshots(root).current().commit == commit


def _git_extension():
    source = Path(__file__).parents[2] / "ext/ww/git/extension.py"
    spec = util.spec_from_file_location("ww_git_peers_under_test", source)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_a_task_branch_starts_from_the_base_branch_not_a_same_named_tag(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path / "project")
    _repository(root)
    branch = _commit(root, "seed")
    (root / "planted.txt").write_text("planted\n", encoding="utf-8")
    planted = _commit(root, "planted")
    _git("reset", "-q", "--hard", branch, cwd=root)
    _git("switch", "-qc", "dev", cwd=root)
    _git("switch", "-q", "main", cwd=root)
    _git("tag", "dev", planted, cwd=root)
    extension = _git_extension()
    config = {
        "separate_branch": True,
        "base_branches": {"default": "dev"},
        "branch_name_formats": {"default": "feature/{{ww.task.id}}"},
    }
    context = ExtensionContext(
        root=root,
        store=ExtensionStore(root, "ww/git"),
        config=config,
        task_id="TASK-1",
        run_id="01-task",
        workflow="task",
    )

    result = extension.EXTENSION.handlers_by_name["start-task-branch"].run(context)

    assert result.ok, result.error
    assert _git("rev-parse", "feature/task-1", cwd=root) == branch
    assert not (root / "planted.txt").exists()
