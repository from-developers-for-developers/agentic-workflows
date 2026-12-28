# SPDX-License-Identifier: GPL-3.0-or-later
"""A readonly run leaves the repository as it was: files, ignored files and
git state, but for ww's own files and the ``readonly.except`` globs."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from ww.config import parse_yaml_text
from ww.errors import ConfigurationError, StateError
from ww.project_config import load_project_config
from ww.service import WorkflowService
from ww.storage import Storage

WORKFLOWS = """workflows:
  - name: triage
    readonly: true
    steps:
      - name: look
        description: Look.
      - name: report
        description: Report.
"""
EXCEPTING = WORKFLOWS.replace(
    "    readonly: true\n",
    '    readonly:\n      except: ["cache/**", "*.log"]\n',
)
SECRET = "hunter2-secret"


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def _project(root: Path, workflows: str = WORKFLOWS) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "ww.yaml").write_text(workflows, encoding="utf-8")
    (root / "ww.json").write_text("{}", encoding="utf-8")
    (root / "file.txt").write_text("one\n", encoding="utf-8")
    (root / ".gitignore").write_text(".ww/\n.env\ncache/\n*.log\n", "utf-8")
    _git(root, "init", "-q", "-b", "main", ".")
    _git(root, "config", "user.email", "t@e.st")
    _git(root, "config", "user.name", "Test")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "seed")
    (root / ".env").write_text(f"{SECRET}\n", encoding="utf-8")
    return root


def _start(root: Path) -> WorkflowService:
    service = WorkflowService(Storage(root))
    service.start(
        "triage", "R-1", agent="codex", workflow_runtime="single", init_artifact="Do."
    )
    service.next("R-1")
    return service


def _complete(service: WorkflowService) -> str:
    return service.complete("R-1", artifact="Seen.", summary_for_next="Seen.").item_name


def _write(name: str, text: str = "changed\n") -> Callable[[Path], None]:
    def change(root: Path) -> None:
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")

    return change


def _commands(*commands: str) -> Callable[[Path], None]:
    def change(root: Path) -> None:
        for command in commands:
            subprocess.run(command, shell=True, cwd=root, check=True)

    return change


CHANGES = {
    "edit": (_write("file.txt"), "file file.txt"),
    "new file": (_write("new.txt"), "file new.txt"),
    "deletion": (_commands("rm file.txt"), "file file.txt"),
    "ignored file": (_write(".env", "other\n"), "file .env"),
    "commit": (_commands("git commit -q --allow-empty -m x"), "HEAD moved"),
    "branch switch": (_commands("git checkout -qb other"), "current branch changed"),
    "branch": (_commands("git branch other"), "ref refs/heads/other"),
    "tag": (_commands("git tag v1"), "ref refs/tags/v1"),
    "staged": (
        _commands("echo two > file.txt", "git add file.txt"),
        "index entry file.txt",
    ),
    "stash": (_commands("echo two > file.txt", "git stash -q"), "the stash"),
    "config": (_commands("git config alias.x status"), "the git config"),
    "hook": (_write(".git/hooks/pre-push"), "git hook pre-push"),
}


@pytest.mark.parametrize("name", CHANGES)
def test_a_change_refuses_the_completion(tmp_path: Path, name: str) -> None:
    root = _project(tmp_path)
    service = _start(root)
    change, expected = CHANGES[name]
    change(root)

    with pytest.raises(StateError, match=expected) as refused:
        _complete(service)

    assert SECRET not in str(refused.value)


def test_ww_files_a_fetch_and_another_worktree_pass(tmp_path: Path) -> None:
    origin = _project(tmp_path / "origin")
    root = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(root)], check=True)
    _git(root, "config", "user.email", "t@e.st")
    _git(root, "config", "user.name", "Test")
    _git(root, "worktree", "add", "-q", "-b", "parallel", str(tmp_path / "other"))
    service = _start(root)

    (root / ".ww" / "note").write_text("x\n", encoding="utf-8")
    (root / "ww.yaml").write_text(WORKFLOWS + "\n", encoding="utf-8")
    (root / "ww-rule-automation.json").write_text("{}", encoding="utf-8")
    skill = root / ".claude/skills/ww-start-task/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("x\n", encoding="utf-8")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "upstream")
    _git(root, "fetch", "-q")
    _git(tmp_path / "other", "commit", "-q", "--allow-empty", "-m", "parallel")

    assert _complete(service) == "report"


def test_excepted_files_may_change_but_not_their_git_state(tmp_path: Path) -> None:
    root = _project(tmp_path, EXCEPTING)
    service = _start(root)
    _write("cache/result")(root)
    _write("run.log")(root)
    assert _complete(service) == "report"
    service.next("R-1")

    _git(root, "add", "-f", "cache/result")
    with pytest.raises(StateError, match="index entry cache/result"):
        _complete(service)


def test_a_change_between_two_items_is_caught(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _start(root)
    _complete(service)
    _write("file.txt")(root)

    # The next step does not take the change as its starting point.
    state, _ = service.load("R-1")
    if state.status == "failed":
        assert "file file.txt" in (state.last_error or "")
    else:
        with pytest.raises(StateError, match="file file.txt"):
            _complete(service)


@pytest.mark.parametrize("on_failure", ["", "        on_failure: fix\n"])
def test_a_command_that_changes_a_file_stops_the_run(
    tmp_path: Path, on_failure: str
) -> None:
    command = (
        f'      - name: run\n        argv: [sh, -c, "echo x > made"]\n{on_failure}'
    )
    root = _project(
        tmp_path,
        WORKFLOWS.replace("      - name: report\n", f"{command}      - name: report\n"),
    )
    service = _start(root)

    _complete(service)
    service.next("R-1")

    state, snapshot = service.load("R-1")
    assert state.status == "failed"
    assert snapshot.plan.items[state.cursor].name == "run"
    assert "file made" in (state.last_error or "")
    assert not any(item.repair_of for item in snapshot.plan.items)


def test_no_ignored_content_reaches_git_or_ww(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service = _start(root)
    _complete(service)

    digest = _git(root, "hash-object", ".env").strip()
    assert subprocess.run(["git", "cat-file", "-e", digest], cwd=root).returncode
    for path in (root / ".ww").rglob("*"):
        if path.is_file():
            assert SECRET not in path.read_text(encoding="utf-8", errors="replace")


def test_starting_without_git_is_refused(tmp_path: Path) -> None:
    (tmp_path / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (tmp_path / "ww.json").write_text("{}", encoding="utf-8")

    with pytest.raises(StateError, match="needs a git repository"):
        _start(tmp_path)
    assert not (tmp_path / ".ww/tasks/R-1/runs").exists()


@pytest.mark.parametrize(
    "value",
    [
        "yes please",
        "{}",
        "{except: []}",
        '{except: [""]}',
        "{except: [/etc/x]}",
        '{except: ["a/../b"]}',
        "{except: [a], other: 1}",
    ],
)
def test_invalid_notation_is_refused_naming_the_path(
    tmp_path: Path, value: str
) -> None:
    text = WORKFLOWS.replace("readonly: true", f"readonly: {value}")

    with pytest.raises(ConfigurationError, match=r"workflows\[0\]\.readonly"):
        parse_yaml_text(text, tmp_path / "ww.yaml")


def test_exceptions_are_inherited_and_frozen_with_the_plan(tmp_path: Path) -> None:
    text = EXCEPTING + "  - name: again\n    inherit: triage\n"
    parsed = parse_yaml_text(text, tmp_path / "ww.yaml")
    assert parsed.workflows[1].readonly_except == ("cache/**", "*.log")

    service = _start(_project(tmp_path, EXCEPTING))
    _, snapshot = service.load("R-1")
    assert snapshot.plan.readonly_except == ("cache/**", "*.log")


@pytest.mark.usefixtures("shipped_builtins")
def test_a_project_excepts_files_for_a_shipped_workflow(tmp_path: Path) -> None:
    settings = {
        "workflows": {"ww-check-rules": {"readonly": {"except": [".mypy_cache/**"]}}}
    }
    (tmp_path / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (tmp_path / "ww.json").write_text(json.dumps(settings), encoding="utf-8")
    config = load_project_config(tmp_path / "ww.json")
    assert config.readonly_exceptions == (("ww-check-rules", (".mypy_cache/**",)),)
    loaded = WorkflowService(Storage(tmp_path))._load_configuration()
    shipped = loaded.workflows_by_name["ww-check-rules"]
    assert shipped.readonly_except == (".mypy_cache/**",)


@pytest.mark.parametrize("changed", ["api/file.txt", "web/file.txt", "file.txt"])
def test_every_projects_repository_is_compared(tmp_path: Path, changed: str) -> None:
    root = _project(tmp_path)
    (root / ".gitignore").write_text(".ww/\napi/\nweb/\n", encoding="utf-8")
    projects = [{"name": name, "path": name} for name in ("api", "web")]
    (root / "ww.json").write_text(json.dumps({"projects": projects}), "utf-8")
    _git(root, "commit", "-qam", "projects")
    for name in ("api", "web"):
        _project(root / name)
    service = WorkflowService(Storage(root))
    service.start(
        "triage",
        "R-1",
        agent="codex",
        workflow_runtime="single",
        init_artifact="Do.",
        project="api",
    )
    service.next("R-1")
    _write(changed)(root)

    with pytest.raises(StateError, match="file file.txt"):
        _complete(service)
