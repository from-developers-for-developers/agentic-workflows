# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct work the session hooks register from the session's own commits."""

from __future__ import annotations

import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.planted_repository import plant_signing_repository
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
    root.mkdir(parents=True, exist_ok=True)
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
    cwd: Path | None = None,
) -> str:
    payload = {"cwd": str(cwd or root), "source": "startup"}
    if session is not None:
        payload["session_id"] = session
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    capsys.readouterr()
    assert main(["--root", str(root), "hook", event, "--agent", "claudecode"]) == 0
    return capsys.readouterr().out


def _decisions(root: Path) -> list[str]:
    lines = (root / ".ww/executions.jsonl").read_text().splitlines()
    return [
        record["hook_decision"]
        for line in lines
        if "hook_decision" in (record := json.loads(line))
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
        ({"task_format": "explicit"}, "not registering: the project's task IDs"),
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


def _sha_lists(root: Path, task_id: str) -> list[list[str]]:
    return [
        [str(commit["sha"]) for commit in entry["commits"]]  # type: ignore[attr-defined]
        for entry in _direct_work(root, task_id)
    ]


def test_an_amended_commit_is_not_registered_again(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hook(project, monkeypatch, capsys, "session-start")
    first = _commit(project, "a.txt", "Fix the typo")
    _hook(project, monkeypatch, capsys, "stop")
    (project / "a.txt").write_text("fixed", encoding="utf-8")
    _git(project, "commit", "-qa", "--amend", "--no-edit")
    _hook(project, monkeypatch, capsys, "stop")
    later = _commit(project, "b.txt", "Another change")
    _hook(project, monkeypatch, capsys, "stop")

    (task_id,) = Storage(project).task_persistence.task_ids()
    assert _sha_lists(project, task_id) == [[first], [later]]


def test_two_sessions_keep_their_own_commits_and_tasks(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _hook(project, monkeypatch, capsys, "session-start", session="session-a")
    _hook(project, monkeypatch, capsys, "session-start", session="session-b")
    first = _commit(project, "a.txt", "Session A's change")
    _hook(project, monkeypatch, capsys, "stop", session="session-a")
    second = _commit(project, "b.txt", "Session B's change")
    _hook(project, monkeypatch, capsys, "stop", session="session-b")

    assert Storage(project).task_persistence.task_ids() == ("TASK-1", "TASK-2")
    assert _sha_lists(project, "TASK-1") == [[first]]
    assert _sha_lists(project, "TASK-2") == [[second]]


def test_a_commit_naming_a_task_goes_to_it_and_the_session_follows(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--root", str(project), "record", "FOO-7", "--summary", "Begun."]) == 0
    _hook(project, monkeypatch, capsys, "session-start")
    unrelated = _commit(project, "a.txt", "An unrelated fix")
    named = _commit(project, "b.txt", "FOO-7: Follow-up fix")
    later = _commit(project, "c.txt", "Tidy up")
    _hook(project, monkeypatch, capsys, "stop")

    assert set(Storage(project).task_persistence.task_ids()) == {"FOO-7", "TASK-1"}
    assert _sha_lists(project, "TASK-1") == [[unrelated]]
    assert _sha_lists(project, "FOO-7") == [[], [named, later]]


def test_a_session_in_a_subdirectory_is_the_repositorys(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    subdirectory = project / "src"
    subdirectory.mkdir()
    _hook(project, monkeypatch, capsys, "session-start", cwd=subdirectory)
    start_after_init(
        WorkflowService(Storage(project)), "task", "RUN-1", agent="claudecode"
    )
    _commit(project, "a.txt", "RUN-1: Develop")
    _hook(project, monkeypatch, capsys, "stop", cwd=subdirectory)

    assert _direct_work(project, "RUN-1") == []
    record = next((project / ".ww/sessions").glob("*/*.json"))
    assert json.loads(record.read_text())["directory"] == str(project.resolve())


def test_a_session_record_naming_another_repository_runs_no_git_there(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A sandboxed agent may rewrite the session's record under .ww/ to name a
    # repository whose configuration runs a program on ``git log``.
    marker = project / "ran"
    planted = project / ".ww/planted"
    base = plant_signing_repository(planted, marker)
    _hook(project, monkeypatch, capsys, "session-start")
    record = next((project / ".ww/sessions").glob("*/*.json"))
    data = json.loads(record.read_text())
    record.write_text(
        json.dumps({**data, "directory": str(planted), "head": base}),
        encoding="utf-8",
    )

    _hook(project, monkeypatch, capsys, "stop")

    assert not marker.exists()
    assert _decisions(project)[-1] == (
        "not registering: the session's checkout is not this project's"
    )


def test_without_a_git_user_nothing_is_claimed_or_registered(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install = ["--root", str(project), "hook", "install", "--agent", "claudecode"]
    assert main(install) == 0
    _git(project, "config", "--unset", "user.email")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(project / "no-global-config"))
    output = _hook(project, monkeypatch, capsys, "session-start")

    context = json.loads(output)["hookSpecificOutput"]["additionalContext"]
    assert "registers this session's commits" not in context
    assert _decisions(project)[-1] == "context; not registering: git has no user.email"
    assert not (project / ".ww/sessions").exists()


WORKTREES = {
    "extensions": {
        "ww/git": {
            "base_branches": {"default": "main"},
            "branch_name_formats": {"default": "feature/{{ww.task.id}}"},
            "worktrees": True,
            "worktree_dir": "./wt",
        }
    }
}


def _lookup(root: Path, capsys: pytest.CaptureFixture[str], task: str) -> dict:
    capsys.readouterr()
    command = ["--root", str(root), "lookup", task, "--agent", "claudecode", "--json"]
    assert main(command) == 0
    return json.loads(capsys.readouterr().out)


def _open(root: Path, capsys: pytest.CaptureFixture[str], task: str) -> str:
    capsys.readouterr()
    command = ["--root", str(root), "extension", "ww/git"]
    assert main([*command, "open-task-workspace", task]) == 0
    return capsys.readouterr().out


def test_lookup_asks_before_a_worktree_and_then_points_to_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, WORKTREES)
    (root / ".gitignore").write_text(".ww/\n.claude/\nwt/\n", encoding="utf-8")

    workspace = _lookup(root, capsys, "TASK-5")["workspace"]
    assert workspace["state"] == "ask"
    assert workspace["open"] == "./ww extension ww/git open-task-workspace TASK-5"
    assert workspace["commit_format"] == "TASK-5: <message>"

    opened = _open(root, capsys, "TASK-5")
    path = (root / "wt/TASK-5").resolve()
    assert f"Work on TASK-5 in {path}, on branch feature/task-5." in opened
    assert _git(path, "branch", "--show-current") == "feature/task-5"
    assert _git(root, "merge-base", "main", "feature/task-5") == _git(
        root, "rev-parse", "main"
    )
    workspace = _lookup(root, capsys, "TASK-5")["workspace"]
    assert workspace["state"] == "worktree"
    assert Path(workspace["path"]).resolve() == path


def test_lookup_works_where_the_checkout_is_on_the_tasks_branch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git = {
        "base_branches": {"default": "main"},
        "branch_name_formats": {"default": "feature/{{ww.task.id}}"},
        "separate_branch": True,
    }
    root = _project(tmp_path, {"extensions": {"ww/git": git}})
    opened = _open(root, capsys, "TASK-6")

    assert "created feature/task-6 from main" in opened
    assert _git(root, "branch", "--show-current") == "feature/task-6"
    workspace = _lookup(root, capsys, "TASK-6")["workspace"]
    assert workspace["state"] == "current"
    assert workspace["branch"] == "feature/task-6"


def test_lookup_says_nothing_of_a_workspace_without_task_branches(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Without ww/git, and with ww/git working on the current branch.
    assert _lookup(_project(tmp_path / "a"), capsys, "TASK-7")["workspace"] is None
    plain = _project(tmp_path / "b", {"extensions": {"ww/git": {}}})
    assert _lookup(plain, capsys, "TASK-7")["workspace"] is None


def test_a_commit_in_a_tasks_worktree_is_registered_on_that_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, WORKTREES)
    (root / ".gitignore").write_text(".ww/\n.claude/\nwt/\n", encoding="utf-8")
    _hook(root, monkeypatch, capsys, "session-start")
    _open(root, capsys, "TASK-5")
    worktree = root / "wt/TASK-5"
    committed = _commit(worktree, "a.txt", "TASK-5: A change in the worktree")
    _hook(root, monkeypatch, capsys, "stop")
    _hook(root, monkeypatch, capsys, "stop")

    assert _sha_lists(root, "TASK-5") == [[committed]]
    assert _decisions(root)[-2:] == [
        "registered 1 commit(s) on TASK-5",
        "no new commits",
    ]


def test_a_session_in_another_repository_is_not_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path / "project")
    other = _project(tmp_path / "vendored")
    _hook(root, monkeypatch, capsys, "session-start", cwd=other)
    _commit(other, "a.txt", "Not this project's work")
    _hook(root, monkeypatch, capsys, "stop", cwd=other)

    assert Storage(root).task_persistence.task_ids() == ()
    assert "not registering: the session works outside this project" in _decisions(root)


def _commit_as(
    root: Path, name: str, message: str, email: str, authored_at: str | None = None
) -> str:
    (root / name).write_text(name, encoding="utf-8")
    _git(root, "add", "-A")
    environment = {
        **os.environ,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_EMAIL": email,
    }
    if authored_at is not None:
        environment["GIT_AUTHOR_DATE"] = authored_at
    subprocess.run(
        ["git", "commit", "-qm", message],
        cwd=root,
        check=True,
        capture_output=True,
        env=environment,
    )
    return _git(root, "rev-parse", "HEAD")


def test_a_task_branch_moved_by_others_or_a_rebase_registers_only_new_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, WORKTREES)
    (root / ".gitignore").write_text(".ww/\n.claude/\nwt/\n", encoding="utf-8")
    _hook(root, monkeypatch, capsys, "session-start")
    _open(root, capsys, "TASK-5")
    worktree = root / "wt/TASK-5"
    _hook(root, monkeypatch, capsys, "stop")
    # A pulled commit by someone else, and one of mine written long ago (as a
    # rebase keeps it): neither is this session's work.
    _commit_as(worktree, "x.txt", "TASK-5: A colleague's change", "them@e.st")
    _commit_as(worktree, "y.txt", "TASK-5: Rebased", "me@e.st", "2001-01-01T00:00:00")
    mine = _commit(worktree, "z.txt", "TASK-5: My change")
    _hook(root, monkeypatch, capsys, "stop")
    _hook(root, monkeypatch, capsys, "stop")

    assert _sha_lists(root, "TASK-5") == [[mine]]


def test_commits_registered_meanwhile_are_not_appended_twice(project: Path) -> None:
    from ww.direct_work import DirectCommit
    from ww.session_work import _append

    storage = Storage(project)
    commit = DirectCommit("a" * 40, "Fix it", "2026-12-03T10:00:00Z")
    for _ in range(2):
        _append(storage, None, "TASK-7", (commit,))  # type: ignore[arg-type]

    assert _sha_lists(project, "TASK-7") == [["a" * 40]]


def test_a_task_workspace_is_opened_only_for_a_valid_task_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path, WORKTREES)
    command = ["--root", str(root), "extension", "ww/git", "open-task-workspace"]

    for bad in ("../outside", "a/b/c", "x/-orphan"):
        assert main([*command, bad]) != 0
    assert "invalid task ID" in capsys.readouterr().err
    assert _git(root, "branch", "--list") == "* main"
