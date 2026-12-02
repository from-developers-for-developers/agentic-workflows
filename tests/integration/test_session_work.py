# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct work the session hooks register from the session's own commits."""

from __future__ import annotations

import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.workflow_helpers import start_after_init
from ww.cli import main
from ww.service import WorkflowService
from ww.storage import Storage

WORKFLOWS = "workflows:\n  - name: task\n    steps:\n      - develop: Develop.\n"
SESSION = "3f2a9c1e-session"


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(root: Path, name: str, message: str, email: str | None = None) -> str:
    (root / name).write_text(name, encoding="utf-8")
    _git(root, "add", "-A")
    environment = (
        {**os.environ, "GIT_COMMITTER_EMAIL": email, "GIT_AUTHOR_EMAIL": email}
        if email
        else None
    )
    subprocess.run(
        ["git", "commit", "-qm", message],
        cwd=root,
        check=True,
        capture_output=True,
        env=environment,
    )
    return _git(root, "rev-parse", "HEAD")


def _project(root: Path, settings: dict[str, object] | None = None) -> Path:
    _git(root, "init", "-q", "-b", "main", ".")
    _git(root, "config", "user.email", "me@e.st")
    _git(root, "config", "user.name", "Me")
    (root / ".gitignore").write_text(".ww/\n.claude/\n", encoding="utf-8")
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (root / "ww.json").write_text(
        json.dumps({"task_format": "TASK-{{digit}}", **(settings or {})}),
        encoding="utf-8",
    )
    _commit(root, "seed.txt", "seed")
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _project(tmp_path)


def _hook(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    event: str,
    session: str | None = SESSION,
) -> str:
    payload = {"cwd": str(root), "source": "startup"}
    if session is not None:
        payload["session_id"] = session
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    capsys.readouterr()
    assert main(["--root", str(root), "hook", event, "--agent", "claudecode"]) == 0
    return capsys.readouterr().out


def _decisions(root: Path) -> list[str]:
    lines = (root / ".ww/executions.jsonl").read_text().splitlines()
    return [
        json.loads(line)["hook_decision"]
        for line in lines
        if json.loads(line).get("command") == "hook"
    ]


def _direct_work(root: Path, task_id: str) -> list[dict[str, object]]:
    return [
        entry.to_dict()
        for entry in Storage(root).task_persistence.read_direct_work(task_id)
    ]


def test_the_sessions_commits_become_direct_work_on_one_task(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hook(project, monkeypatch, capsys, "session-start")
    _hook(project, monkeypatch, capsys, "stop")
    first = _commit(project, "a.txt", "Fix the login typo")
    _hook(project, monkeypatch, capsys, "stop")
    second = _commit(project, "b.txt", "Rename the config key")
    third = _commit(project, "c.txt", "Update the README")
    _hook(project, monkeypatch, capsys, "stop")
    _hook(project, monkeypatch, capsys, "stop")

    tasks = Storage(project).task_persistence.task_ids()
    assert len(tasks) == 1
    entries = _direct_work(project, tasks[0])
    assert [entry["source"] for entry in entries] == ["session", "session"]
    assert [[c["sha"] for c in entry["commits"]] for entry in entries] == [
        [first],
        [second, third],
    ]
    assert entries[1]["summary"] == "Rename the config key; Update the README"
    assert _decisions(project)[-4:] == [
        "no new commits",
        f"registered 1 commit(s) on {tasks[0]}",
        f"registered 2 commit(s) on {tasks[0]}",
        "no new commits",
    ]


def test_only_the_local_users_commits_count(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hook(project, monkeypatch, capsys, "session-start")
    _commit(project, "theirs.txt", "A teammate's change", email="them@e.st")
    _hook(project, monkeypatch, capsys, "stop")

    assert Storage(project).task_persistence.task_ids() == ()
    assert _decisions(project)[-1] == "no new commits of the session's"


def test_a_commit_the_agent_recorded_names_the_sessions_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # ``record`` finds a commit naming its task on the base branch.
    project = _project(
        tmp_path, {"extensions": {"ww/git": {"base_branches": {"default": "main"}}}}
    )
    _hook(project, monkeypatch, capsys, "session-start")
    recorded = _commit(project, "a.txt", "FOO-12: Fix the parser")
    assert (
        main(["--root", str(project), "record", "FOO-12", "--summary", "Parser fix."])
        == 0
    )
    later = _commit(project, "b.txt", "Tidy the parser tests")
    _hook(project, monkeypatch, capsys, "stop")

    assert Storage(project).task_persistence.task_ids() == ("FOO-12",)
    entries = _direct_work(project, "FOO-12")
    assert [entry["source"] for entry in entries] == ["agent", "session"]
    assert [c["sha"] for c in entries[0]["commits"]] == [recorded]
    assert [c["sha"] for c in entries[1]["commits"]] == [later]


def test_a_commit_made_while_a_run_works_in_the_directory_is_the_runs(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hook(project, monkeypatch, capsys, "session-start")
    start_after_init(
        WorkflowService(Storage(project)), "task", "RUN-1", agent="claudecode"
    )
    _commit(project, "a.txt", "RUN-1: Develop")
    _hook(project, monkeypatch, capsys, "stop")

    assert Storage(project).task_persistence.task_ids() == ("RUN-1",)
    assert _direct_work(project, "RUN-1") == []


def test_a_session_ww_had_not_seen_registers_from_its_first_stop(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _commit(project, "before.txt", "Made before the hooks were installed")
    _hook(project, monkeypatch, capsys, "stop")
    after = _commit(project, "after.txt", "Made after")
    _hook(project, monkeypatch, capsys, "stop")

    (task_id,) = Storage(project).task_persistence.task_ids()
    entries = _direct_work(project, task_id)
    assert [[c["sha"] for c in entry["commits"]] for entry in entries] == [[after]]


@pytest.mark.parametrize(
    ("settings", "decision"),
    [
        ({"enabled": "on_request"}, "nothing to answer"),
        ({"task_format": "explicit"}, "no task ID to assign"),
    ],
)
def test_nothing_is_registered_where_ww_cannot_name_or_use_the_task(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    settings: dict[str, object],
    decision: str,
) -> None:
    root = _project(tmp_path, settings)
    _hook(root, monkeypatch, capsys, "session-start")
    _commit(root, "a.txt", "A change")
    _hook(root, monkeypatch, capsys, "stop")

    assert Storage(root).task_persistence.task_ids() == ()
    assert _decisions(root)[-1].startswith(decision)


def test_the_session_line_says_so_only_once_the_stop_hook_is_installed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def context() -> str:
        output = _hook(project, monkeypatch, capsys, "session-start")
        return str(json.loads(output)["hookSpecificOutput"]["additionalContext"])

    assert "registers this session's commits" not in context()
    install = ["--root", str(project), "hook", "install", "--agent", "claudecode"]
    assert main(install) == 0
    assert context().endswith(
        "ww registers this session's commits as direct work by itself."
    )
