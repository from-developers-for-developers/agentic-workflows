# SPDX-License-Identifier: GPL-3.0-or-later
"""``ww rules run``: apply rule groups now, outside any workflow."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from ww.cli import main

WORKFLOWS = """rules:
  style:
    rules: [rules/style/]
  docs:
    rules: [rules/docs/]
workflows:
  - name: task
    steps:
      - build: Build it.
"""
NO_TODO = """---
check:
  shell: grep -nH TODO $WW_STEP_CHANGED_FILES || true
  assert: [empty]
---
Leave no TODO in a file you change.
"""
NAMES = """---
paths: ["*.py"]
---
Name functions after what they return.
"""
PROSE = "Write documentation in the present tense.\n"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _project(root: Path) -> Path:
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (root / "rules/style").mkdir(parents=True)
    (root / "rules/style/no-todo.md").write_text(NO_TODO, encoding="utf-8")
    (root / "rules/style/names.md").write_text(NAMES, encoding="utf-8")
    (root / "rules/docs").mkdir(parents=True)
    (root / "rules/docs/prose.md").write_text(PROSE, encoding="utf-8")
    (root / "old.py").write_text("x = 1  # TODO: tidy\n", encoding="utf-8")
    (root / ".gitignore").write_text(".ww/\n", encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@e.st")
    _git(root, "config", "user.name", "Test")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "seed")
    return root


@pytest.fixture(autouse=True)
def _shipped(shipped_builtins: None) -> None:
    """``rules run`` plans its rules as ww's shipped ``ww-check-rules``."""


def _run(
    root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *arguments: str,
) -> tuple[int, str]:
    monkeypatch.chdir(root)
    code = main(["--root", str(root), "rules", "run", *arguments])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_a_run_reports_failed_checks_and_rules_to_judge_and_changes_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)
    (root / "new.py").write_text("def total():\n    pass  # TODO\n", encoding="utf-8")
    (root / "notes.txt").write_text("plain\n", encoding="utf-8")

    code, out = _run(root, capsys, monkeypatch, "style")

    assert code == 1
    # Only the uncommitted work: ``old.py``'s committed TODO is not in scope.
    assert "- `new.py`" in out and "- `notes.txt`" in out
    assert "old.py" not in out
    assert "`style/no-todo` — failed" in out
    assert "new.py:2:    pass  # TODO" in out
    # The judged rule applies to ``*.py`` only, and is the agent's to judge.
    assert "## Rules for you to judge" in out
    judged = out.split("### `style/names`", 1)[1]
    assert "Name functions after what they return." in judged
    assert "- `new.py`" in judged and "notes.txt" not in judged
    # Another group's rules are not applied.
    assert "docs/prose" not in out
    assert "1 check failed; 1 rule to judge. Nothing was changed" in out
    assert (root / "new.py").read_text(encoding="utf-8").endswith("# TODO\n")


def test_files_are_checked_whole_and_json_lists_every_outcome(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)

    code, out = _run(root, capsys, monkeypatch, "--files", "*.py", "--json")

    assert code == 1
    report = json.loads(out)
    assert report["subject"] == "files"
    assert report["files"] == ["old.py"]
    assert {check["id"]: check["status"] for check in report["checks"]} == {
        "style/no-todo": "failed"
    }
    # Every group when none is named: ``docs/prose`` is unscoped.
    assert {entry["id"] for entry in report["judged"]} == {
        "style/names",
        "docs/prose",
    }


def test_a_project_that_switched_ww_check_rules_off_can_still_run_rules(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)
    (root / "ww.json").write_text(
        json.dumps({"workflows": {"ww-check-rules": {"enabled": False}}}),
        encoding="utf-8",
    )
    code, out = _run(root, capsys, monkeypatch, "style", "--files", "*.py")
    assert code == 1
    assert "`style/no-todo` — failed" in out


def test_nothing_in_scope_and_unknown_groups(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)

    code, out = _run(root, capsys, monkeypatch, "style")
    assert code == 0
    assert "Nothing to check: no file is in scope." in out

    code, out = _run(root, capsys, monkeypatch, "nope")
    assert code == 1
    assert "no rule group 'nope'; the groups are: docs, style" in out
