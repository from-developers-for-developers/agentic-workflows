# SPDX-License-Identifier: GPL-3.0-or-later
"""Another side's tasks are shown on this side, labelled and read-only.

A sandbox's store is made by running ww there with ``WW_SIDE`` set; the
host then lists it in ``ww tasks``, shows it in ``ww status <side>/<task>``
and in ``ww visualize``, and acts on none of it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ww.cli import main
from ww.storage import Storage
from ww.visualize.project import Project
from ww.visualize.server import page_html
from ww.visualize.tasks import artifact_text, peer_task_list, task_detail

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


def _ok(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> str:
    code = main(["--root", str(root), *args])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    return captured.out


def _start(
    root: Path, capsys: pytest.CaptureFixture[str], task: str, description: str
) -> None:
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
        description,
    )


@pytest.fixture
def sides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """A host project and a sandbox project whose store the host reads."""
    sandbox = _project(tmp_path / "sandbox")
    monkeypatch.setenv("WW_SIDE", SIDE)
    _start(sandbox, capsys, "T1", "Sandbox <b>work</b>")
    monkeypatch.delenv("WW_SIDE")
    host = _project(tmp_path / "host")
    _start(host, capsys, "H1", "Host work")
    _ok(host, capsys, "peer", "add", SIDE, str(sandbox / ".ww"))
    return host, sandbox


def test_ww_tasks_lists_peer_tasks_labelled_with_their_side(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, _ = sides

    text = _ok(host, capsys, "tasks")
    listed = json.loads(_ok(host, capsys, "tasks", "--json"))

    assert "H1" in text and f"{SIDE}/T1" in text
    assert "another side's, read from its store and shown read-only" in text
    rows = {row["task_id"]: row for row in listed["tasks"]}
    assert "side" not in rows["H1"]
    assert rows[f"{SIDE}/T1"]["side"] == SIDE
    assert rows[f"{SIDE}/T1"]["description"] == "Sandbox <b>work</b>"
    assert listed["peers"] == [{"side": SIDE, "slug": "agbox-shop", "unreadable": None}]


def test_without_peers_ww_tasks_is_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    host = _project(tmp_path / "host")
    _start(host, capsys, "H1", "Host work")

    listed = json.loads(_ok(host, capsys, "tasks", "--json"))

    assert set(listed) == {"tasks"}
    assert "side" not in listed["tasks"][0]
    assert "another side's" not in _ok(host, capsys, "tasks")


def test_status_shows_a_peer_task_read_only_and_acts_on_nothing(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    before = {
        path: path.read_bytes()
        for path in (sandbox / ".ww").rglob("*")
        if path.is_file()
    }

    text = _ok(host, capsys, "status", f"{SIDE}/T1")
    shown = json.loads(_ok(host, capsys, "status", f"{SIDE}/T1", "--json"))
    run = shown["runs"][0]["run"]
    narrowed = json.loads(
        _ok(host, capsys, "status", f"{SIDE}/T1", "--run", run, "--json")
    )

    assert f"# {SIDE}/T1 · read-only" in text
    assert "never acts on it here" in text
    assert f"description ({SIDE}): Sandbox <b>work</b>" in text
    assert shown["read_only"] is True and shown["side"] == SIDE
    assert shown["runs"][0]["reference"] == f"{SIDE}/T1/{run}"
    assert [each["run"] for each in narrowed["runs"]] == [run]
    after = {
        path: path.read_bytes()
        for path in (sandbox / ".ww").rglob("*")
        if path.is_file()
    }
    assert after == before

    code = main(["--root", str(host), "next", f"{SIDE}/T1"])
    assert code == 1
    assert "read-only here" in capsys.readouterr().err


def test_a_peer_headless_launch_is_shown_as_recorded_never_probed(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    runs = sandbox / ".ww" / "tasks" / "T1" / "runs"
    run = next(path.name for path in runs.iterdir() if path.is_dir())
    record = runs / run / "headless" / "L1.json"
    record.parent.mkdir(parents=True)
    content = json.dumps(
        {
            "id": "L1",
            "task_id": "T1",
            "run_id": run,
            "step": "work",
            "agent": "codex",
            "status": "running",
            "started_at": "2026-12-15T10:00:00Z",
            "supervisor_pid": 999999,
        }
    )
    record.write_text(content, encoding="utf-8")

    text = _ok(host, capsys, "status", f"{SIDE}/T1")

    assert "headless L1: work by codex, running" in text
    assert record.read_text(encoding="utf-8") == content


def test_an_unreadable_peer_store_never_stops_the_listing(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    host, sandbox = sides
    tasks = sandbox / ".ww" / "tasks"
    tasks.rename(sandbox / ".ww" / "moved")
    tasks.symlink_to(tmp_path / "host" / ".ww" / "tasks", target_is_directory=True)

    text = _ok(host, capsys, "tasks")

    assert "H1" in text
    assert f"{SIDE}: its store cannot be read" in text
    assert f"{SIDE}/H1" not in text


def test_a_malformed_peer_task_is_listed_as_unreadable(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    (sandbox / ".ww" / "tasks" / "T1" / "state.json").write_text(
        "{broken", encoding="utf-8"
    )

    rows = {
        row["task_id"]: row
        for row in json.loads(_ok(host, capsys, "tasks", "--json"))["tasks"]
    }

    assert rows[f"{SIDE}/T1"]["status"] == "unreadable"
    assert "not valid JSON" in rows[f"{SIDE}/T1"]["unreadable"]


def test_an_external_id_on_both_sides_is_one_task(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = {"task_format": "explicit"}
    sandbox = _project(tmp_path / "sandbox", settings)
    monkeypatch.setenv("WW_SIDE", SIDE)
    _start(sandbox, capsys, "SHOP-12", "Sandbox part")
    monkeypatch.delenv("WW_SIDE")
    host = _project(tmp_path / "host", settings)
    _start(host, capsys, "SHOP-12", "Host part")
    _start(host, capsys, "SHOP-99", "Later")
    _ok(host, capsys, "peer", "add", SIDE, str(sandbox / ".ww"))

    order = [
        row["task_id"]
        for row in json.loads(_ok(host, capsys, "tasks", "--json"))["tasks"]
    ]

    assert order == ["SHOP-12", f"{SIDE}/SHOP-12", "SHOP-99"]


def test_a_peer_codename_never_names_a_task_here(
    sides: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host, sandbox = sides
    monkeypatch.setenv("WW_SIDE", SIDE)
    _ok(sandbox, capsys, "codename", "T1", "Atlas")
    monkeypatch.delenv("WW_SIDE")

    rows = {
        row["task_id"]: row
        for row in json.loads(_ok(host, capsys, "tasks", "--json"))["tasks"]
    }

    assert rows[f"{SIDE}/T1"]["codename"] == f"{SIDE}/Atlas"
    code = main(["--root", str(host), "status", "Atlas"])
    assert code == 1
    capsys.readouterr()


def test_visualize_shows_peer_tasks_reduced_and_escapes_their_text(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    runs = sandbox / ".ww" / "tasks" / "T1" / "runs"
    run = next(path.name for path in runs.iterdir() if path.is_dir())
    steps = runs / run / "steps"
    steps.mkdir(exist_ok=True)
    (steps / "work.md").write_text("<script>alert(1)</script>\n", encoding="utf-8")
    project = Project.load(Storage(host))

    listed = peer_task_list(project)
    detail = task_detail(project, f"{SIDE}/T1")

    summary = listed["tasks"][0]
    assert summary["id"] == f"{SIDE}/T1"
    assert summary["reduced"]["kind"] == "peer"
    assert summary["reduced"]["badge"] == f"{SIDE} · read-only"
    assert {"ref": "work.md", "path": "work.md"} in detail["runs"][0]["artifacts"]
    assert (
        artifact_text(project, f"{SIDE}/T1", run, "work.md")
        == "<script>alert(1)</script>\n"
    )
    with pytest.raises(Exception, match="not an artifact"):
        artifact_text(project, f"{SIDE}/T1", run, "../state.json")
    # The page renders a task's words only through its escaping helper.
    page = page_html()
    assert "${esc(t.description)}" in page
    assert 'x.kind === "peer"' in page


def test_shared_external_ids_keep_children_with_their_task(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = {"task_format": "explicit"}
    sandbox = _project(tmp_path / "sandbox", settings)
    host = _project(tmp_path / "host", settings)
    monkeypatch.setenv("WW_SIDE", SIDE)
    _start(sandbox, capsys, "SHOP-12", "Sandbox part")
    monkeypatch.delenv("WW_SIDE")
    _start(host, capsys, "SHOP-12", "Host part")
    _start(host, capsys, "SHOP-13", "Next")
    _ok(host, capsys, "peer", "add", SIDE, str(sandbox / ".ww"))
    # A child task with direct work only, on both sides under the same ID.
    for store in (sandbox, host):
        child = store / ".ww" / "tasks" / "SHOP-12" / "api"
        child.mkdir(parents=True, exist_ok=True)
        (child / "direct-work.json").write_text("[]", encoding="utf-8")

    order = [
        row["task_id"]
        for row in json.loads(_ok(host, capsys, "tasks", "--json"))["tasks"]
    ]

    assert order == [
        "SHOP-12",
        "SHOP-12/api",
        f"{SIDE}/SHOP-12",
        f"{SIDE}/SHOP-12/api",
        "SHOP-13",
    ]


def test_peer_tasks_read_like_this_sides_tasks(
    sides: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    host, sandbox = sides
    tasks = sandbox / ".ww" / "tasks"
    for name in ("T10", "T2"):
        (tasks / name).mkdir()
        (tasks / name / "direct-work.json").write_text("[]", encoding="utf-8")

    rows = [
        row
        for row in json.loads(_ok(host, capsys, "tasks", "--json"))["tasks"]
        if row.get("side")
    ]

    assert [row["task_id"] for row in rows] == [
        f"{SIDE}/T1",
        f"{SIDE}/T2",
        f"{SIDE}/T10",
    ]
    assert {row["task_id"]: row["status"] for row in rows}[f"{SIDE}/T2"] == "direct"
