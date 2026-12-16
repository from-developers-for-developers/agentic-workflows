# SPDX-License-Identifier: GPL-3.0-or-later
"""The edges of keeping sides apart: versions, snapshots, shared checkouts.

Peer tasks in another state schema say so; with peers, a configuration
snapshot that does not match its commit is written again; runs open while
the checkout was shared stay untouched until the operator accepts them; and
a checkout still shared with a sandbox warns, or refuses to run anything.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from ww.cli import main
from ww.config_snapshots import ConfigSnapshots
from ww.errors import ConfigurationError
from ww.project_config import load_project_config
from ww.sides import SIDE_RECORD, SharedMode, shared_mode
from ww.storage_adapters.task_document import TASK_STATE_SCHEMA_VERSION

WORKFLOWS = """workflows:
  - name: task
    steps:
      - work: Work.
"""
SIDE = "agbox:shop"


def _project(root: Path, settings: dict[str, object] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (root / "ww.json").write_text(json.dumps(settings or {}), encoding="utf-8")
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


def _local(root: Path, settings: dict[str, object]) -> None:
    (root / "ww.local.json").write_text(json.dumps(settings), encoding="utf-8")


def test_a_peer_task_in_another_schema_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox = _project(tmp_path / "sandbox")
    monkeypatch.setenv("WW_SIDE", SIDE)
    _start(sandbox, capsys, "T1")
    monkeypatch.delenv("WW_SIDE")
    index = sandbox / ".ww" / "tasks" / "T1" / "state.json"
    data = json.loads(index.read_text(encoding="utf-8"))
    data["schema_version"] = TASK_STATE_SCHEMA_VERSION + 7
    data["written_by"] = "9.9.9"
    index.write_text(json.dumps(data), encoding="utf-8")
    host = _project(tmp_path / "host")
    _ok(host, capsys, "peer", "add", SIDE, str(sandbox / ".ww"))

    text = _ok(host, capsys, "tasks")
    rows = json.loads(_ok(host, capsys, "tasks", "--json"))["tasks"]
    status = _ok(host, capsys, "status", f"{SIDE}/T1")

    assert rows[0]["schema_version"] == TASK_STATE_SCHEMA_VERSION + 7
    assert rows[0]["written_by"] == "9.9.9"
    assert (
        f"was written in task schema {TASK_STATE_SCHEMA_VERSION + 7} by ww 9.9.9"
        in text
    )
    assert f"schema: {TASK_STATE_SCHEMA_VERSION + 7}, written by ww 9.9.9" in status


def test_a_side_record_names_its_schema(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    _start(root, capsys, "T1")

    record = json.loads((root / ".ww" / SIDE_RECORD).read_text(encoding="utf-8"))

    assert record["schema"] == TASK_STATE_SCHEMA_VERSION


def _git(*arguments: str, cwd: Path) -> None:
    subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True)


def _repository(tmp_path: Path) -> Path:
    root = _project(tmp_path / "repo", {"config_ref": "main"})
    (root / ".gitignore").write_text(".ww/*\n*.local.json\n", encoding="utf-8")
    _git("init", "-q", "-b", "main", ".", cwd=root)
    _git("config", "user.email", "t@e.st", cwd=root)
    _git("config", "user.name", "Test", cwd=root)
    _git("add", "-A", cwd=root)
    _git("commit", "-qm", "seed", cwd=root)
    return root


def _writable(directory: Path) -> None:
    for current, _folders, files in os.walk(directory):
        Path(current).chmod(0o755)
        for name in files:
            path = Path(current, name)
            path.chmod(path.stat().st_mode | stat.S_IWUSR)


@pytest.mark.parametrize("tamper", ["edit", "extra", "remove"])
def test_with_peers_a_snapshot_unlike_its_commit_is_written_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tamper: str
) -> None:
    root = _repository(tmp_path)
    snapshot = ConfigSnapshots(root).current().directory
    _writable(snapshot)
    if tamper == "edit":
        (snapshot / "ww.yaml").write_text("workflows: []\n", encoding="utf-8")
    elif tamper == "extra":
        (snapshot / "planted.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    else:
        (snapshot / "ww.json").unlink()
    store = tmp_path / "peer"
    store.mkdir()
    _local(root, {"peers": [{"side": SIDE, "state": str(store)}]})

    rebuilt = ConfigSnapshots(root).current().directory

    assert "did not match its commit; it was written again" in capsys.readouterr().err
    assert (rebuilt / "ww.yaml").read_text(encoding="utf-8") == WORKFLOWS
    assert (rebuilt / "ww.json").is_file()
    assert not (rebuilt / "planted.sh").exists()


def test_an_honest_snapshot_is_reused_and_without_peers_nothing_is_checked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repository(tmp_path)
    snapshot = ConfigSnapshots(root).current().directory
    store = tmp_path / "peer"
    store.mkdir()
    _local(root, {"peers": [{"side": SIDE, "state": str(store)}]})

    assert ConfigSnapshots(root).current().directory == snapshot
    assert "did not match" not in capsys.readouterr().err

    (root / "ww.local.json").unlink()
    _writable(snapshot)
    (snapshot / "planted.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    assert ConfigSnapshots(root).current().directory == snapshot
    assert (snapshot / "planted.sh").exists()


def test_runs_open_while_shared_wait_for_the_operator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    _start(root, capsys, "T1")
    _local(root, {"sandbox": "shared", "runtime": "single"})

    isolated = _ok(root, capsys, "peer", "isolate")

    assert "- T1 run 01-task" in isolated
    assert json.loads((root / "ww.local.json").read_text(encoding="utf-8")) == {
        "runtime": "single"
    }
    code, _, err = _run(root, capsys, "next", "T1")
    assert code == 1
    assert "accept it with `ww peer trust T1 --yes`" in err
    assert "T1" in _ok(root, capsys, "status", "T1")
    code, _, err = _run(root, capsys, "peer", "trust", "T1")
    assert code == 1
    assert "needs the operator's confirmation" in err

    _ok(root, capsys, "peer", "trust", "T1", "--yes")

    _ok(root, capsys, "next", "T1")
    assert not (root / ".ww" / "untrusted-runs.json").exists()


def test_a_shared_checkout_warns_and_may_refuse_actions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    _start(root, capsys, "T1")
    _local(root, {"sandbox": "shared"})

    code, _, err = _run(root, capsys, "status", "T1")
    assert code == 0
    assert "this checkout is shared with a sandbox" in err

    _local(root, {"sandbox": {"mode": "shared", "refuse_actions": True}})
    code, _, err = _run(root, capsys, "next", "T1")
    assert code == 1
    assert "sets sandbox.refuse_actions" in err
    assert _run(root, capsys, "status", "T1")[0] == 0


@pytest.mark.parametrize(
    "command",
    [
        ("run", "task"),
        ("rules", "run"),
        ("wait", "T1"),
        ("agents", "--check"),
        ("extension", "ww/git", "branches"),
    ],
)
def test_a_refusing_shared_checkout_runs_no_workflow_or_rule_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: tuple[str, ...]
) -> None:
    root = _project(tmp_path / "project")
    _local(root, {"sandbox": {"mode": "shared", "refuse_actions": True}})

    code, _, err = _run(root, capsys, *command)

    assert code == 1
    assert "sets sandbox.refuse_actions" in err
    assert not (root / ".ww" / "tasks").exists()
    assert _run(root, capsys, "rules")[0] == 0


@pytest.mark.parametrize(
    "value", ["yes", {"mode": "isolated"}, {"mode": "shared", "x": 1}]
)
def test_an_invalid_sandbox_setting_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], value: object
) -> None:
    root = _project(tmp_path / "project")
    _local(root, {"sandbox": value})

    code, _, err = _run(root, capsys, "tasks")

    assert code == 1
    assert "sandbox must be" in err


def test_only_the_local_file_may_say_the_checkout_is_shared(tmp_path: Path) -> None:
    root = _project(tmp_path / "project", {"sandbox": "shared"})

    with pytest.raises(ConfigurationError, match="only this machine may set"):
        load_project_config(root / "ww.json")


def test_without_any_of_it_nothing_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    _start(root, capsys, "T1")

    code, _, err = _run(root, capsys, "next", "T1")

    assert code == 0
    assert "shared with a sandbox" not in err
    assert "untrusted" not in err


def test_reset_discards_an_untrusted_run_for_good(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    _start(root, capsys, "T1")
    _ok(root, capsys, "peer", "isolate")

    _ok(root, capsys, "reset", "T1", "--yes")
    _start(root, capsys, "T1")

    _ok(root, capsys, "next", "T1")
    assert not (root / ".ww" / "untrusted-runs.json").exists()


def test_a_checkout_stays_shared_until_isolated(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    _local(root, {"sandbox": {"mode": "shared", "refuse_actions": True}})
    assert _run(root, capsys, "tasks")[0] == 0

    (root / "ww.local.json").unlink()
    code, _, err = _run(root, capsys, "run", "task")
    assert code == 1
    assert "this checkout is shared with a sandbox" in err
    assert "sets sandbox.refuse_actions" in err
    _local(root, {"sandbox": "shared"})
    assert shared_mode(root) == SharedMode(refuse_actions=True)

    _ok(root, capsys, "peer", "isolate")

    assert shared_mode(root) is None
    _start(root, capsys, "T1")


def test_a_refusing_shared_checkout_imports_no_project_extension(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project", {"extensions": {"acme/demo": {}}})
    extension = root / "ext" / "acme" / "demo"
    extension.mkdir(parents=True)
    (extension / "extension.py").write_text(
        "from pathlib import Path\n"
        "Path(__file__).with_name('IMPORTED').write_text('x')\n",
        encoding="utf-8",
    )
    _local(root, {"sandbox": {"mode": "shared", "refuse_actions": True}})

    assert _run(root, capsys, "tasks")[0] == 0
    assert not (extension / "IMPORTED").exists()


def test_a_task_behind_a_link_is_never_acted_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    _start(root, capsys, "T1")
    tasks = root / ".ww" / "tasks"
    hidden = root / ".ww" / "hidden"
    hidden.mkdir()
    (tasks / "T1").rename(hidden / "T1")
    (tasks / "T1").symlink_to(hidden / "T1")

    isolated = _ok(root, capsys, "peer", "isolate")
    code, _, err = _run(root, capsys, "next", "T1")

    assert "no run was open" in isolated
    assert code == 1
    assert "is a symbolic link" in err


def test_isolating_drops_every_snapshot_without_following_links(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repository(tmp_path)
    snapshot = ConfigSnapshots(root).current().directory
    outside = tmp_path / "outside"
    (outside / "inner").mkdir(parents=True)
    (outside / "inner").chmod(0o500)
    (snapshot.parent / "planted").symlink_to(outside)

    _ok(root, capsys, "peer", "isolate")

    assert not snapshot.exists()
    assert not (snapshot.parent / "planted").exists()
    assert stat.S_IMODE((outside / "inner").stat().st_mode) == 0o500
    assert ConfigSnapshots(root).current().directory == snapshot
    (outside / "inner").chmod(0o700)
