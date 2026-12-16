# SPDX-License-Identifier: GPL-3.0-or-later
"""ww/git keys branches by run and takes task branches from other sides' remotes.

Branch records name the run that made them, and an older record without one
belongs to the task's current run. A missing task branch may come from a
remote listed in ``branch_sources``; an existing local branch is never reset
to a remote one, which is imported under ``<branch>-<side slug>`` instead.
"""

from __future__ import annotations

import json
import subprocess
import sys
from importlib import util
from pathlib import Path

import pytest

from ww.config_snapshots import ConfigSnapshots
from ww.errors import ConfigurationError, StateError
from ww.extensions import ExtensionContext, ExtensionStore

SOURCE = Path(__file__).parents[2] / "ext/ww/git/extension.py"
CONFIG = {
    "separate_branch": True,
    "base_branches": {"default": "main"},
    "branch_name_formats": {"default": "feature/{{ww.task.id}}"},
}


def _extension_module():
    spec = util.spec_from_file_location("ww_git_runs_under_test", SOURCE)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


git_extension = _extension_module()


def _git(*arguments: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    _git("init", "-q", "-b", "main", ".", cwd=tmp_path)
    _git("config", "user.email", "t@e.st", cwd=tmp_path)
    _git("config", "user.name", "Test", cwd=tmp_path)
    (tmp_path / ".gitignore").write_text(".ww/\n*.local.json\n", encoding="utf-8")
    (tmp_path / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git("add", "-A", cwd=tmp_path)
    _git("commit", "-qm", "seed", cwd=tmp_path)
    return tmp_path


def _context(
    root: Path,
    config: dict[str, object] | None = None,
    *,
    task_id: str = "TASK-1",
    run_id: str = "01-task",
) -> ExtensionContext:
    return ExtensionContext(
        root=root,
        store=ExtensionStore(root, "ww/git"),
        config=config if config is not None else CONFIG,
        task_id=task_id,
        run_id=run_id,
        workflow="task",
    )


def _start(context: ExtensionContext):
    return git_extension.EXTENSION.handlers_by_name["start-task-branch"].run(context)


def _records(root: Path) -> list[dict[str, object]]:
    store = ExtensionStore(root, "ww/git")
    return [json.loads(line) for line in store.read_lines("branches.jsonl") if line]


def _sandbox_branch(root: Path, remote: str, branch: str) -> str:
    """A commit made elsewhere, present here only as a remote-tracking ref."""
    _git("switch", "-qc", "scratch", cwd=root)
    (root / "sandbox.txt").write_text(f"{remote}\n", encoding="utf-8")
    _git("add", "-A", cwd=root)
    _git("commit", "-qm", f"work in {remote}", cwd=root)
    sha = _git("rev-parse", "HEAD", cwd=root)
    _git("update-ref", f"refs/remotes/{remote}/{branch}", sha, cwd=root)
    _git("switch", "-q", "main", cwd=root)
    _git("branch", "-qD", "scratch", cwd=root)
    return sha


def test_the_only_run_keeps_the_task_branch_and_records_its_run(
    repository: Path,
) -> None:
    result = _start(_context(repository))

    assert result.ok, result.error
    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=repository) == "feature/task-1"
    (record,) = _records(repository)
    assert record["branch"] == "feature/task-1"
    assert record["run_id"] == "01-task"


def test_a_record_without_a_run_belongs_to_the_current_run(repository: Path) -> None:
    store = ExtensionStore(repository, "ww/git")
    store.append_line(
        "branches.jsonl",
        json.dumps({"task_id": "TASK-1", "branch": "feature/task-1", "base": "main"}),
    )
    store.append_line(
        "branches.jsonl",
        json.dumps(
            {
                "task_id": "TASK-1",
                "run_id": "02-task",
                "branch": "feature/task-1-02-task",
                "base": "main",
            }
        ),
    )

    first = git_extension._own_record(_context(repository, run_id="01-task"))
    second = git_extension._own_record(_context(repository, run_id="02-task"))

    # Run 01 has no record of its own: the task's latest one stands for it.
    assert first is not None and first["branch"] == "feature/task-1-02-task"
    assert second is not None and second["run_id"] == "02-task"
    store.append_line(
        "branches.jsonl",
        json.dumps(
            {
                "task_id": "TASK-1",
                "run_id": "01-task",
                "branch": "feature/task-1",
                "base": "main",
            }
        ),
    )
    assert git_extension._recorded_branch(
        _context(repository), "TASK-1", "02-task"
    ) == {
        "task_id": "TASK-1",
        "run_id": "02-task",
        "branch": "feature/task-1-02-task",
        "base": "main",
    }


@pytest.mark.parametrize(
    ("side", "only_run", "name"),
    [
        (None, True, "feature/task-1"),
        ("host", True, "feature/task-1"),
        ("agbox:Shop", True, "feature/task-1-agbox-shop"),
        (None, False, "feature/task-1-02-task"),
        ("agbox:shop", False, "feature/task-1-agbox-shop-02-task"),
    ],
)
def test_a_run_other_than_the_only_one_gets_its_own_name(
    side: str | None, only_run: bool, name: str
) -> None:
    assert (
        git_extension.run_branch_name(
            "feature/task-1", "02-task", side=side, only_run=only_run
        )
        == name
    )


def test_a_missing_task_branch_comes_from_the_first_source_that_has_it(
    repository: Path,
) -> None:
    sha = _sandbox_branch(repository, "agbox", "feature/task-1")
    _sandbox_branch(repository, "origin", "feature/task-1")
    config = {**CONFIG, "branch_sources": ["agbox", "origin"]}

    result = _start(_context(repository, config))

    assert result.ok, result.error
    assert result.output == "created feature/task-1 from agbox/feature/task-1"
    assert _git("rev-parse", "feature/task-1", cwd=repository) == sha
    assert _records(repository)[-1]["source"] == "agbox"
    # Not tracking the remote: a later fetch never moves the task branch.
    upstream = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "feature/task-1@{upstream}"],
        cwd=repository,
        capture_output=True,
        text=True,
    )
    assert upstream.returncode != 0


def test_without_a_matching_source_the_branch_starts_from_the_base(
    repository: Path,
) -> None:
    main = _git("rev-parse", "main", cwd=repository)
    config = {**CONFIG, "branch_sources": ["agbox"]}

    result = _start(_context(repository, config))

    assert result.ok, result.error
    assert result.output == "created feature/task-1 from main"
    assert _git("rev-parse", "feature/task-1", cwd=repository) == main


def test_an_existing_local_branch_is_never_taken_from_a_source(
    repository: Path,
) -> None:
    _git("branch", "feature/task-1", cwd=repository)
    local = _git("rev-parse", "feature/task-1", cwd=repository)
    _sandbox_branch(repository, "agbox", "feature/task-1")
    config = {**CONFIG, "branch_sources": ["agbox"]}

    result = _start(_context(repository, config))

    assert result.ok, result.error
    assert _git("rev-parse", "feature/task-1", cwd=repository) == local


def test_a_source_branch_with_an_invalid_name_is_refused(repository: Path) -> None:
    config = {
        **CONFIG,
        "branch_sources": ["agbox"],
        "branch_name_formats": {"default": "bad..{{ww.task.id}}"},
    }

    result = _start(_context(repository, config))

    assert not result.ok
    assert "not a valid branch name" in (result.error or "")


def test_a_taken_name_is_imported_under_the_side_slug(repository: Path) -> None:
    _git("branch", "feature/task-1", cwd=repository)
    local = _git("rev-parse", "feature/task-1", cwd=repository)
    sha = _sandbox_branch(repository, "agbox", "feature/task-1")
    store = repository / "peer-state"
    store.mkdir()
    (repository / "ww.local.json").write_text(
        json.dumps({"peers": [{"side": "agbox", "state": str(store)}]}),
        encoding="utf-8",
    )
    context = _context(repository)

    name, error = git_extension.import_branch(context, "agbox", "feature/task-1")

    assert error is None
    assert name == "feature/task-1-agbox"
    assert _git("rev-parse", "feature/task-1-agbox", cwd=repository) == sha
    assert _git("rev-parse", "feature/task-1", cwd=repository) == local

    again, refused = git_extension.import_branch(context, "agbox", "feature/task-1")
    assert again is None and "does not reset it" in (refused or "")
    missing, absent = git_extension.import_branch(context, "agbox", "feature/none")
    assert missing is None and "does not exist here" in (absent or "")


@pytest.mark.parametrize("value", ["agbox", [""], ["a/b"], [3]])
def test_branch_sources_must_be_remote_names(value: object) -> None:
    with pytest.raises(ConfigurationError, match="branch_sources"):
        git_extension.settings_from({"branch_sources": value})


def test_without_branch_sources_the_settings_are_unchanged() -> None:
    settings = git_extension.settings_from(CONFIG)

    assert settings.branch_sources == ()
    assert "branch_sources" not in settings.to_dict()
    assert git_extension.settings_from(
        {**CONFIG, "branch_sources": ["agbox"]}
    ).to_dict()["branch_sources"] == ["agbox"]


def test_with_peers_a_pinned_commit_must_be_in_the_repository(
    repository: Path,
) -> None:
    missing = "0123456789abcdef0123456789abcdef01234567"
    planted = repository / ".ww" / "config" / missing
    planted.mkdir(parents=True)
    (planted / ".ww-reached-files.json").write_text("{}", encoding="utf-8")
    (planted / "ww.yaml").write_text("workflows: []\n", encoding="utf-8")
    snapshots = ConfigSnapshots(repository)

    # Without peers, an existing snapshot folder is read as before.
    assert snapshots.pinned(missing, "main").directory == planted

    store = repository / "peer-state"
    store.mkdir()
    (repository / "ww.local.json").write_text(
        json.dumps({"peers": [{"side": "agbox:shop", "state": str(store)}]}),
        encoding="utf-8",
    )
    with pytest.raises(StateError, match="isn't in this repository; fetch it"):
        ConfigSnapshots(repository).pinned(missing, "main")
