# SPDX-License-Identifier: GPL-3.0-or-later
"""``ww export-skills``: one generated ``ww-start-<workflow>`` skill per workflow."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from ww.cli import main
from ww.errors import StateError
from ww.skill_export import (
    GENERATED_MARKER,
    ExportedWorkflow,
    SkillDirectory,
    export_skills,
    skill_name,
)

WORKFLOWS = """workflows:
  - name: feature
    description: Implement a feature, from research to a tested commit.
    steps:
      - build: Build it.
  - name: hotfix
    description: Fix a bug in main.
    steps:
      - name: fix
        description: Fix it.
        model: opus
  - name: by-hand
    manual: true
    steps:
      - work: Work.
"""


def _project(root: Path, *directories: str) -> None:
    """A project whose ``init`` installed ww's skills into ``directories``."""
    (root / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (root / ".ww").mkdir()
    (root / ".ww/init-choices.json").write_text(
        json.dumps({"agents": dict.fromkeys(directories, True)}), encoding="utf-8"
    )


def _export(root: Path, capsys: pytest.CaptureFixture[str]) -> str:
    assert main(["--root", str(root), "export-skills"]) == 0
    return capsys.readouterr().out


def _skill(path: Path) -> tuple[dict[str, str], str]:
    _, front, body = path.read_text(encoding="utf-8").split("---\n", 2)
    return yaml.safe_load(front), body


def test_each_listed_workflow_becomes_a_skill_that_starts_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, ".claude", ".agents")

    out = _export(tmp_path, capsys)

    assert "Wrote .claude/skills/ww-start-feature/SKILL.md" in out
    assert "Wrote .agents/skills/ww-start-hotfix/SKILL.md" in out
    # A manual workflow and ww's own are not listed by discover: no skill.
    assert not list(tmp_path.glob("*/skills/ww-start-by-hand"))
    assert not list(tmp_path.glob("*/skills/ww-start-ww-*"))

    front, body = _skill(tmp_path / ".claude/skills/ww-start-feature/SKILL.md")
    assert front["name"] == "ww-start-feature"
    assert (
        "Implement a feature, from research to a tested commit."
        in (front["description"])
    )
    assert GENERATED_MARKER in body
    assert "not intended for manual modification" in body
    assert "start [<task-id>] --workflow feature \\\n  --agent claudecode" in body
    assert "--runtime auto" not in body
    # The shared directory leaves the agent to its reader; a workflow that
    # requests a specific worker is started in the auto runtime.
    _, shared = _skill(tmp_path / ".agents/skills/ww-start-hotfix/SKILL.md")
    assert "--agent <agent>" in shared
    assert "`<agent>` is the agent you are:" in shared
    assert "--runtime auto" in shared


def test_a_rerun_keeps_hand_written_skills_and_drops_stale_generated_ones(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, ".claude")
    _export(tmp_path, capsys)
    assert "Unchanged .claude/skills/ww-start-feature/SKILL.md" in _export(
        tmp_path, capsys
    )

    # The operator's own skill under a generated name is never overwritten.
    own = tmp_path / ".claude/skills/ww-start-hotfix/SKILL.md"
    own.write_text("---\nname: ww-start-hotfix\n---\nMine.\n", encoding="utf-8")
    # A workflow removed since the last export loses its generated skill.
    (tmp_path / "ww.yaml").write_text(
        WORKFLOWS.replace("name: feature", "name: release"), encoding="utf-8"
    )

    out = _export(tmp_path, capsys)
    assert "Wrote .claude/skills/ww-start-release/SKILL.md" in out
    assert "Removed .claude/skills/ww-start-feature/SKILL.md" in out
    assert "Kept .claude/skills/ww-start-hotfix/SKILL.md (not generated" in out
    assert not (tmp_path / ".claude/skills/ww-start-feature").exists()
    assert own.read_text(encoding="utf-8").endswith("Mine.\n")


def test_without_skills_installed_init_comes_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    assert main(["--root", str(tmp_path), "export-skills"]) == 1
    assert "run `ww init` first" in capsys.readouterr().err


def test_skill_names_and_collisions(tmp_path: Path) -> None:
    assert skill_name("Merge_to Dev") == "ww-start-merge-to-dev"
    with pytest.raises(StateError, match="same skill name"):
        export_skills(
            tmp_path,
            (SkillDirectory(".claude", "claudecode"),),
            (ExportedWorkflow("a_b", ""), ExportedWorkflow("a-b", "")),
            ("claudecode",),
            command="./ww",
            explicit_task_id=True,
        )
