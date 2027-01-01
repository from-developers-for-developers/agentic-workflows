# SPDX-License-Identifier: GPL-3.0-or-later
"""Handing a task to a sandbox, and adopting a sandbox run at a reviewed commit.

The host writes task cards a sandbox starts from; adopting a sandbox run
starts a new run here on a branch at exactly the commit the operator
reviewed, from this side's configuration, copying only the run's words.
"""

from __future__ import annotations

import json
import subprocess
import sys
from importlib import util
from pathlib import Path

import pytest

from ww.agents.claude_code import ClaudeCodeHooks
from ww.cli import main
from ww.executable import printed_executable
from ww.extensions import ExtensionContext, ExtensionStore

WORKFLOWS = """workflows:
  - name: task
    steps:
      - work: Work.
"""
SIDE = "agbox:shop"
GIT = {
    "separate_branch": True,
    "base_branches": {"default": "main"},
    "branch_name_formats": {"default": "feature/{{ww.task.id}}"},
    "branch_sources": ["agbox"],
}


def _git(*arguments: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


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


def _start(root: Path, capsys: pytest.CaptureFixture[str], task: str) -> str:
    return _ok(
        root,
        capsys,
        "start",
        task,
        "--workflow",
        "task",
        "--agent",
        "codex",
        "--requirements",
        f"Build {task} well.",
        "--description",
        f"Build {task}",
    )


@pytest.fixture
def sides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, str]:
    """A host Git project reading config from main, a sandbox store with run
    01-task of T1, and the sandbox's branch here as agbox/feature/t1."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    (sandbox / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (sandbox / "ww.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("WW_SIDE", SIDE)
    _start(sandbox, capsys, "T1")
    monkeypatch.delenv("WW_SIDE")
    records = sandbox / ".ww" / "ext" / "ww" / "git"
    records.mkdir(parents=True)
    (records / "branches.jsonl").write_text(
        json.dumps({"task_id": "T1", "run_id": "01-task", "branch": "feature/t1"})
        + "\n",
        encoding="utf-8",
    )

    host = tmp_path / "host"
    host.mkdir()
    (host / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (host / "ww.json").write_text(
        json.dumps({"config_ref": "main", "extensions": {"ww/git": GIT}}),
        encoding="utf-8",
    )
    (host / ".gitignore").write_text(".ww/*\n*.local.json\nww\n", encoding="utf-8")
    _git("init", "-q", "-b", "main", ".", cwd=host)
    _git("config", "user.email", "t@e.st", cwd=host)
    _git("config", "user.name", "Test", cwd=host)
    _git("add", "-A", cwd=host)
    _git("commit", "-qm", "seed", cwd=host)
    _git("switch", "-qc", "scratch", cwd=host)
    (host / "sandbox-work.txt").write_text("from the sandbox\n", encoding="utf-8")
    _git("add", "-A", cwd=host)
    _git("commit", "-qm", "sandbox work", cwd=host)
    sha = _git("rev-parse", "HEAD", cwd=host)
    _git("update-ref", "refs/remotes/agbox/feature/t1", sha, cwd=host)
    _git("switch", "-q", "main", cwd=host)
    _git("branch", "-qD", "scratch", cwd=host)
    cards = tmp_path / "cards"
    cards.mkdir()
    _ok(host, capsys, "peer", "add", SIDE, str(sandbox / ".ww"), "--cards", str(cards))
    return host, sandbox, sha


def _adopt(
    host: Path, capsys: pytest.CaptureFixture[str], sha: str, *extra: str
) -> tuple[int, str, str]:
    return _run(
        host,
        capsys,
        "adopt",
        f"{SIDE}/T1/01-task",
        "--commit",
        sha,
        "--agent",
        "codex",
        *extra,
    )


def test_adopting_starts_a_run_here_at_the_reviewed_commit(
    sides: tuple[Path, Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _, sha = sides

    code, out, err = _adopt(host, capsys, sha, "--yes")

    assert code == 0, err
    assert "this side then runs that code" in err
    assert "with workflow 'task'" in err
    assert f"Adopted {SIDE}/T1/01-task at {sha[:12]}" in out
    assert "wrote artifacts for: init" in out
    assert _git("rev-parse", "feature/t1", cwd=host) == sha
    requirements = _ok(host, capsys, "requirements", "T1")
    assert f"Adopted from {SIDE}/T1/01-task" in requirements
    assert "Build T1 well." in requirements
    copied = host / ".ww/tasks/T1/documents/adopted/agbox-shop/01-task/01-init.md"
    assert "Build T1 well." in copied.read_text(encoding="utf-8")
    metadata = json.loads(_ok(host, capsys, "metadata", "T1"))
    assert metadata["adopted_from"] == f"{SIDE}/T1/01-task"
    assert metadata["adopted_commit"] == sha


def test_adopting_needs_the_operators_confirmation(
    sides: tuple[Path, Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _, sha = sides

    code, _, err = _adopt(host, capsys, sha)

    assert code == 1
    assert "needs the operator's confirmation" in err
    assert not (host / ".ww/tasks/T1").exists()
    branches = _git("branch", "--list", "feature/t1", cwd=host)
    assert branches == ""


def test_a_branch_moved_past_the_reviewed_commit_is_refused(
    sides: tuple[Path, Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _, _ = sides
    reviewed = _git("rev-parse", "main", cwd=host)

    code, _, err = _adopt(host, capsys, reviewed, "--yes")

    assert code == 1
    assert "not the reviewed commit" in err


def test_a_local_branch_is_never_reset(
    sides: tuple[Path, Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _, sha = sides
    _git("branch", "feature/t1", "main", cwd=host)
    before = _git("rev-parse", "feature/t1", cwd=host)

    code, _, err = _adopt(host, capsys, sha, "--yes")

    assert code == 1
    assert "ww never resets it" in err
    assert _git("rev-parse", "feature/t1", cwd=host) == before


def test_an_open_run_here_blocks_adoption(
    sides: tuple[Path, Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _, sha = sides
    _start(host, capsys, "T1")

    code, _, err = _adopt(host, capsys, sha, "--yes")

    assert code == 1
    assert "already has an open run here" in err


def test_a_missing_run_is_refused(
    sides: tuple[Path, Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _, sha = sides

    code, _, err = _run(
        host, capsys, "adopt", f"{SIDE}/T1/09-task", "--commit", sha, "--agent", "codex"
    )

    assert code == 1
    assert "has no run '09-task'" in err


def test_adopting_needs_configuration_from_a_commit(
    sides: tuple[Path, Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _, sha = sides
    settings = json.loads((host / "ww.json").read_text(encoding="utf-8"))
    (host / "ww.json").write_text(
        json.dumps({**settings, "config_ref": False}), encoding="utf-8"
    )

    code, _, err = _adopt(host, capsys, sha, "--yes")

    assert code == 1
    assert "needs the configuration read from a commit" in err


def test_a_task_card_carries_a_task_to_the_sandbox(
    sides: tuple[Path, Path, str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    host, sandbox, _ = sides
    _start(host, capsys, "H1")

    sent = _ok(host, capsys, "peer", "send", "H1", SIDE)

    card = tmp_path / "cards" / "H1.json"
    assert str(card) in sent
    data = json.loads(card.read_text(encoding="utf-8"))
    assert data["task_id"] == "H1"
    assert data["requirements"] == "Build H1 well."
    assert data["description"] == "Build H1"
    assert data["sent_by"] == "host"
    monkeypatch.setenv("WW_SIDE", SIDE)
    _ok(
        sandbox,
        capsys,
        "start",
        "--card",
        str(card),
        "--workflow",
        "task",
        "--agent",
        "codex",
    )
    assert _ok(sandbox, capsys, "requirements", "H1").count("Build H1 well.") == 1
    assert json.loads(_ok(sandbox, capsys, "metadata", "H1"))["card_from"] == "host"


def test_a_linked_card_is_refused(
    sides: tuple[Path, Path, str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _, sandbox, _ = sides
    monkeypatch.setenv("WW_SIDE", SIDE)
    secret = tmp_path / "secret.json"
    secret.write_text("{}", encoding="utf-8")
    link = tmp_path / "linked.json"
    link.symlink_to(secret)

    code, _, err = _run(
        sandbox,
        capsys,
        "start",
        "--card",
        str(link),
        "--workflow",
        "task",
        "--agent",
        "codex",
    )

    assert code == 1
    assert "cannot read the task card" in err


def test_start_without_a_card_still_needs_requirements_and_description(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")

    with pytest.raises(SystemExit) as raised:
        main(
            [
                "--root",
                str(tmp_path),
                "start",
                "T1",
                "--workflow",
                "task",
                "--agent",
                "codex",
            ]
        )

    assert raised.value.code == 2
    assert "requires --requirements and --description" in capsys.readouterr().err


def test_with_peers_hooks_name_the_installed_ww() -> None:
    hooks = ClaudeCodeHooks()
    plain = hooks.hook_command("claudecode", "session-start")
    with printed_executable("/opt/ww/bin/ww-agentic-workflows", installed=True):
        installed = hooks.hook_command("claudecode", "session-start")

    assert plain == hooks.command("claudecode", "session-start")
    assert installed == (
        "/opt/ww/bin/ww-agentic-workflows hook session-start --agent claudecode"
    )
    assert hooks.owns("claudecode", installed)
    assert hooks.owns("claudecode", plain)


def _git_extension():
    source = Path(__file__).parents[2] / "ext/ww/git/extension.py"
    spec = util.spec_from_file_location("ww_git_adoption_under_test", source)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("peers", [False, True])
def test_with_peers_a_new_worktree_gets_no_launcher(
    tmp_path: Path, peers: bool
) -> None:
    repository = tmp_path / "repo"
    repository.mkdir()
    _git("init", "-q", "-b", "main", ".", cwd=repository)
    _git("config", "user.email", "t@e.st", cwd=repository)
    _git("config", "user.name", "Test", cwd=repository)
    (repository / ".gitignore").write_text(".ww/\nww\n*.local.json\n", encoding="utf-8")
    _git("add", "-A", cwd=repository)
    _git("commit", "-qm", "seed", cwd=repository)
    launcher = repository / "ww"
    launcher.write_text("#!/bin/sh\n", encoding="utf-8")
    launcher.chmod(0o755)
    if peers:
        store = tmp_path / "peer-state"
        store.mkdir()
        (repository / "ww.local.json").write_text(
            json.dumps({"peers": [{"side": SIDE, "state": str(store)}]}),
            encoding="utf-8",
        )
    extension = _git_extension()
    context = ExtensionContext(
        root=repository,
        store=ExtensionStore(repository, "ww/git"),
        config={
            **GIT,
            "worktrees": True,
            "worktree_dir": str(tmp_path / "worktrees"),
        },
        task_id="TASK-1",
        run_id="01-task",
        workflow="task",
    )
    for name in ("start-task-branch", "create-worktree"):
        result = extension.EXTENSION.handlers_by_name[name].run(context)
        assert result.ok, result.error

    worktree = tmp_path / "worktrees" / "TASK-1"
    assert worktree.is_dir()
    assert (worktree / "ww").exists() is not peers
