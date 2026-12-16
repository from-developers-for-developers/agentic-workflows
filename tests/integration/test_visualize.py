# SPDX-License-Identifier: GPL-3.0-or-later
"""``ww visualize``: the Tasks data, the artifacts it serves, and the server."""

from __future__ import annotations

import importlib
import json
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.planted_repository import plant_signing_repository
from ww.agents import TokenCounts
from ww.direct_work import BRANCHES_FILE, COMMITS_FILE, GIT_EXTENSION
from ww.errors import StateError
from ww.extensions.store import ExtensionStore
from ww.service import WorkflowService
from ww.storage import Storage
from ww.task_envelope import read_task_envelope
from ww.usage import Stretch, UsageStore
from ww.visualize.project import Project
from ww.visualize.server import VisualizerServer
from ww.visualize.tasks import artifact_text, document_text, task_detail, task_list
from ww.visualize.watch import Watcher

# A task as an older ww stored it: schema 2, every run inline in the index.
OLDER_TASKS = Path(__file__).parents[1] / "fixtures/visualize/older-task"

# A judged rule, a checked rule scoped to Markdown, and a ``fix`` hook.
WORKFLOWS = """rules:
  docs: [rules/docs/]
workflows:
  - name: task
    steps:
      - name: develop
        description: Develop it.
        rules:
          - Keep the public CLI unchanged.
        hooks:
          before_complete:
            - argv: [sh, -c, "test ! -e broken"]
              on_failure: fix
      - check: Check it.
"""

HEADER_RULE = """---
paths: ["*.md"]
check:
  shell: grep -L foo $WW_STEP_CHANGED_FILES || true
  assert: [empty]
---
Include "foo" in every Markdown file you change.
"""


def _git(*arguments: str, cwd: Path) -> None:
    subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True)


@pytest.fixture(name="root")
def _root(tmp_path: Path) -> Path:
    rules = tmp_path / "rules/docs"
    rules.mkdir(parents=True)
    (rules / "header.md").write_text(HEADER_RULE, encoding="utf-8")
    (tmp_path / "ww.yaml").write_text(WORKFLOWS, encoding="utf-8")
    (tmp_path / "README.md").write_text("foo seed\n", encoding="utf-8")
    _git("init", "-q", "-b", "main", ".", cwd=tmp_path)
    _git("config", "user.email", "t@e.st", cwd=tmp_path)
    _git("config", "user.name", "Test", cwd=tmp_path)
    (tmp_path / ".gitignore").write_text(".ww/\n", encoding="utf-8")
    _git("add", "-A", cwd=tmp_path)
    _git("commit", "-qm", "seed", cwd=tmp_path)
    return tmp_path


def _developed_once_rejected(root: Path) -> WorkflowService:
    """Develop is rejected once, fixed, verified and accepted."""
    service = WorkflowService(Storage(root))
    service.start("task", "TASK-1", agent="codex", init_artifact="Do it.")
    assert service.next("TASK-1").item_name == "develop"
    (root / "notes.md").write_text("no marker here\n", encoding="utf-8")
    (root / "broken").write_text("", encoding="utf-8")
    service.complete("TASK-1", artifact="First try.", summary_for_next="Done.")
    (root / "notes.md").write_text("foo now\n", encoding="utf-8")
    (root / "broken").unlink()
    held = service.complete("TASK-1", artifact="Fixed.", summary_for_next="Done.")
    assert held.item_name == "develop-verify-1"
    service.complete(
        "TASK-1",
        artifact="Verified.",
        rule_results=(
            json.dumps(
                {
                    "id": "develop/1",
                    "status": "judged",
                    "verdict": "pass",
                    "checked": "c",
                }
            ),
        ),
    )
    return service


def _develop(detail: dict[str, Any]) -> dict[str, Any]:
    return next(
        item
        for item in detail["runs"][0]["items"]
        if item["name"] == "develop" and item["phase"] == "step"
    )


def test_a_finished_step_shows_how_each_rule_worked(root: Path) -> None:
    _developed_once_rejected(root)

    detail = task_detail(Project.load(Storage(root)), "TASK-1")

    rules = _develop(detail)["rules"]
    assert [entry["id"] for entry in rules["applied"]] == [
        "docs/header",
        "develop/1",
        "develop/sh",
    ]
    assert [(entry["id"], entry["status"]) for entry in rules["outcomes"]] == [
        ("docs/header", "passed"),
        ("develop/1", "verified pass"),
        ("develop/sh", "passed"),
    ]
    assert rules["fix_attempts"] == 1
    assert [bool(report["results"]) for report in rules["reports"]] == [True, True]
    failed = [
        result["id"]
        for result in rules["reports"][0]["results"]
        if result["status"] == "failed"
    ]
    assert failed == ["docs/header", "develop/sh"]
    # The verifier is part of the step it verifies, not a row of its own.
    assert all(item["kind"] != "verification" for item in detail["runs"][0]["items"])
    (verifier,) = _develop(detail)["verifiers"]
    assert (verifier["verifies"], verifier["status"]) == ("develop", "completed")
    assert [rule["id"] for rule in verifier["rules"]["verifies"]] == ["develop/1"]
    assert verifier["artifact"]
    json.dumps(detail)


def test_the_list_names_the_task_its_status_and_current_step(root: Path) -> None:
    _developed_once_rejected(root)

    listed = task_list(Project.load(Storage(root)))["tasks"]

    assert [
        (entry["id"], entry["status"], entry["workflows"], entry["current_step"])
        for entry in listed
    ] == [("TASK-1", "in_progress", ["task"], "check")]


def test_the_list_and_the_task_show_its_description_and_codename(root: Path) -> None:
    service = WorkflowService(Storage(root))
    service.start(
        "task",
        "TASK-1",
        agent="codex",
        init_artifact="Do it, in detail.",
        description="Add a --quiet flag to greet",
        codename="Atlas",
    )
    project = Project.load(Storage(root))

    (listed,) = task_list(project)["tasks"]

    assert listed["description"] == "Add a --quiet flag to greet"
    assert listed["codename"] == "Atlas"
    detail = task_detail(project, "TASK-1")
    assert (detail["description"], detail["codename"]) == (
        listed["description"],
        "Atlas",
    )


def test_an_unreadable_task_is_listed_with_its_reason(root: Path) -> None:
    _developed_once_rejected(root)
    broken = root / ".ww/tasks/TASK-2"
    broken.mkdir(parents=True)
    (broken / "state.json").write_text('{"schema_version": 99}', encoding="utf-8")

    project = Project.load(Storage(root))
    listed = {entry["id"]: entry for entry in task_list(project)["tasks"]}

    assert listed["TASK-2"]["status"] == "unreadable"
    assert listed["TASK-2"]["summary"]
    assert listed["TASK-2"]["reduced"]["badge"] == "reduced view"
    detail = task_detail(project, "TASK-2")
    assert detail["status"] == "unreadable"
    assert detail["reduced"]["reason"] == listed["TASK-2"]["summary"]
    assert detail["runs"] == []


def _older_task(root: Path) -> Project:
    """The project with a task an older ww wrote and a commit ww made for it."""
    shutil.copytree(OLDER_TASKS, root / ".ww/tasks", dirs_exist_ok=True)
    ExtensionStore(root, GIT_EXTENSION).append_line(
        COMMITS_FILE,
        json.dumps(
            {
                "task_id": "TASK-9",
                "sha": "a" * 40,
                "message": "TASK-9: Write readable YAML\n\nBlock style.",
                "committed_at": "2026-10-02T10:28:00Z",
            }
        ),
    )
    return Project.load(Storage(root))


def test_an_older_task_is_listed_from_its_envelope(root: Path) -> None:
    _developed_once_rejected(root)
    project = _older_task(root)

    listed = {entry["id"]: entry for entry in task_list(project)["tasks"]}

    older = listed["TASK-9"]
    assert older["status"] == "completed"
    assert older["workflows"] == ["bugfix", "merge-to-dev"]
    assert older["updated_at"] == "2026-10-02T10:33:10Z"
    assert older["reduced"]["badge"] == "older format (schema 2): reduced view"
    assert older["reduced"]["kind"] == "older"
    assert older["reduced"]["reason"]
    assert older["summary"] == ""
    assert older["description"] == ""
    # The task this ww reads is listed in full beside it.
    assert "reduced" not in listed["TASK-1"]
    json.dumps(older)


def test_an_older_task_opens_with_its_runs_artifacts_and_commits(root: Path) -> None:
    project = _older_task(root)

    detail = task_detail(project, "TASK-9")

    assert detail["status"] == "completed"
    assert detail["reduced"]["schema_version"] == 2
    assert [
        (run["id"], run["workflow"], run["status"], run["created_at"])
        for run in detail["runs"]
    ] == [
        ("01-bugfix", "bugfix", "completed", "2026-10-02T10:20:55Z"),
        ("02-merge-to-dev", "merge-to-dev", "completed", "2026-10-02T10:30:53Z"),
    ]
    assert [artifact["path"] for artifact in detail["runs"][0]["artifacts"]] == [
        "01-init.md",
        "02-investigate.md",
        "03-check.md",
        "03-check/iteration-01/01-run.md",
        "04-test.md",
        "04-test/.hooks/before_complete_workflow/05-update-changelog.md",
    ]
    assert detail["runs"][1]["artifacts"][0] == {
        "path": "01-init.md",
        "ref": ".ww/tasks/TASK-9/runs/02-merge-to-dev/steps/01-init.md",
    }
    assert [commit["subject"] for commit in detail["commits"]] == [
        "TASK-9: Write readable YAML"
    ]
    # What needs the full record is left out, not guessed.
    assert detail["values"] == {}
    assert all("items" not in run for run in detail["runs"])
    json.dumps(detail)


def test_a_worktree_the_repository_does_not_list_is_never_asked_for_commits(
    root: Path,
) -> None:
    # A sandboxed agent may write anything under .ww/, a repository whose
    # configuration runs a program on ``git log`` and a branch record naming
    # it as the task's worktree among them.
    _developed_once_rejected(root)
    marker = root / "ran"
    base = plant_signing_repository(root / ".ww/planted", marker)
    ExtensionStore(root, GIT_EXTENSION).append_line(
        BRANCHES_FILE,
        json.dumps(
            {
                "task_id": "TASK-1",
                "branch": "master",
                "base": base,
                "worktree": str(root / ".ww/planted"),
            }
        ),
    )

    detail = task_detail(Project.load(Storage(root)), "TASK-1")

    assert detail["commits"] == []
    assert not marker.exists()


def test_an_older_task_s_step_artifacts_and_nothing_else_are_served(
    root: Path,
) -> None:
    project = _older_task(root)
    task = root / ".ww/tasks/TASK-9"
    # A link inside the steps directory to a file outside it is no artifact.
    (task / "runs/01-bugfix/steps/99-elsewhere.md").symlink_to(root / "README.md")
    run = task_detail(project, "TASK-9")["runs"][0]
    reference = run["artifacts"][-1]["ref"]

    text = artifact_text(project, "TASK-9", "01-bugfix", reference)

    assert "Added the entry." in text
    assert "99-elsewhere.md" not in [entry["path"] for entry in run["artifacts"]]
    for other in (
        ".ww/tasks/TASK-9/state.json",
        ".ww/tasks/TASK-9/runs/01-bugfix/steps/../../../state.json",
        ".ww/tasks/TASK-9/runs/01-bugfix/steps/99-elsewhere.md",
        ".ww/tasks/TASK-9/runs/02-merge-to-dev/steps/02-merge.md",
        "README.md",
        "../README.md",
        str(task / "runs/01-bugfix/steps/01-init.md"),
    ):
        with pytest.raises(StateError, match="is not an artifact"):
            artifact_text(project, "TASK-9", "01-bugfix", other)
    with pytest.raises(StateError, match="is not an artifact"):
        artifact_text(project, "TASK-9", "../TASK-9/runs/01-bugfix", reference)
    with pytest.raises(StateError, match="invalid task ID"):
        artifact_text(project, "../TASK-9", "01-bugfix", reference)


def test_the_server_serves_an_older_task_s_artifact(server: VisualizerServer) -> None:
    _older_task(server.storage.root)
    reference = ".ww/tasks/TASK-9/runs/02-merge-to-dev/steps/02-merge.md"

    status, body = _get(
        server, f"/api/artifact?task=TASK-9&run=02-merge-to-dev&ref={reference}"
    )
    assert (status, b"Merged cleanly." in body) == (200, True)
    status, _ = _get(
        server, "/api/artifact?task=TASK-9&run=02-merge-to-dev&ref=README.md"
    )
    assert status == 400


def test_the_envelope_reads_a_task_this_ww_wrote(root: Path) -> None:
    _developed_once_rejected(root)

    envelope = read_task_envelope(root / ".ww/tasks/TASK-1", "TASK-1")

    assert (envelope.task_id, envelope.format, envelope.problem) == (
        "TASK-1",
        "ww.task-state",
        None,
    )
    (run,) = envelope.runs
    assert (run.run_id, run.workflow, run.status) == ("01-task", "task", "in_progress")
    assert run.created_at and run.updated_at


def test_only_a_run_s_own_artifacts_are_served(root: Path) -> None:
    _developed_once_rejected(root)
    project = Project.load(Storage(root))
    reference = _develop(task_detail(project, "TASK-1"))["artifact"]

    text = artifact_text(project, "TASK-1", "01-task", reference)

    assert "## Rules" in text
    for other in ("ww.yaml", "../ww.yaml", str(root / "ww.yaml")):
        with pytest.raises(Exception, match="is not an artifact"):
            artifact_text(project, "TASK-1", "01-task", other)


@pytest.fixture(name="server")
def _server(root: Path) -> Iterator[VisualizerServer]:
    storage = Storage(root)
    watcher = Watcher(lambda: Project.load(storage), interval=3600)
    server = VisualizerServer(0, storage, watcher)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        watcher.stop()
        server.shutdown()
        server.server_close()


def _get(server: VisualizerServer, path: str) -> tuple[int, bytes]:
    url = f"http://127.0.0.1:{server.server_address[1]}{path}"
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_the_server_answers_the_page_and_its_data(server: VisualizerServer) -> None:
    _developed_once_rejected(server.storage.root)

    status, page = _get(server, "/")
    assert status == 200
    assert b"<title>ww</title>" in page
    status, body = _get(server, "/api/atlas")
    assert status == 200
    assert [entry["name"] for entry in json.loads(body)["workflows"]] == ["task"]
    status, body = _get(server, "/api/tasks")
    assert [entry["id"] for entry in json.loads(body)["tasks"]] == ["TASK-1"]
    status, body = _get(server, "/api/task?id=TASK-1")
    assert json.loads(body)["runs"][0]["workflow"] == "task"
    status, body = _get(server, "/api/artifact?task=TASK-1&run=01-task&ref=ww.yaml")
    assert status == 400
    assert "is not an artifact" in json.loads(body)["error"]
    assert _get(server, "/api/task")[0] == 400
    assert _get(server, "/nowhere")[0] == 404


def test_a_request_naming_another_host_is_refused(server: VisualizerServer) -> None:
    port = server.server_address[1]
    for host, expected in (
        (f"attacker.example:{port}", 403),
        ("127.0.0.1:1", 403),
        ("", 403),
        (f"localhost:{port}", 200),
        (f"127.0.0.1:{port}", 200),
    ):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/tasks", headers={"Host": host}
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                status = response.status
        except urllib.error.HTTPError as error:
            status = error.code
        assert (host, status) == (host, expected)


def test_a_watched_change_is_announced_and_refreshes_the_data(
    server: VisualizerServer,
) -> None:
    root = server.storage.root
    url = f"http://127.0.0.1:{server.server_address[1]}/api/events"
    events: list[str] = []
    connected = threading.Event()

    def listen() -> None:
        with urllib.request.urlopen(url, timeout=10) as stream:
            for raw in stream:
                line = raw.decode("utf-8").strip()
                if line.startswith("event: hello"):
                    connected.set()
                if (
                    line.startswith("data:")
                    and connected.is_set()
                    and events is not None
                ):
                    events.append(line)
                if len(events) == 2:
                    return

    listener = threading.Thread(target=listen, daemon=True)
    listener.start()
    assert connected.wait(10)
    before = json.loads(_get(server, "/api/atlas")[1])["workflows"][0]["description"]
    (root / "ww.yaml").write_text(
        WORKFLOWS.replace(
            "- name: task\n", "- name: task\n    description: Renamed.\n"
        ),
        encoding="utf-8",
    )
    server.watcher.poll()
    listener.join(10)

    assert json.loads(events[-1].removeprefix("data: ")) == {
        "config": True,
        "tasks": False,
    }
    after = json.loads(_get(server, "/api/atlas")[1])["workflows"][0]["description"]
    assert (before, after) == ("", "Renamed.")


def test_the_command_serves_the_checkout_until_interrupted(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli = importlib.import_module("ww.cli.main")
    seen: dict[str, Any] = {}

    def serve(storage: Storage, **options: Any) -> None:
        seen.update(options, config_root=storage.config_root)
        options["ready"]("http://127.0.0.1:1/")
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "serve_visualizer", serve)

    assert (
        cli.main(["--root", str(root), "visualize", "--port", "38001", "--no-open"])
        == 0
    )

    output = capsys.readouterr().out
    assert "ww visualize: http://127.0.0.1:1/ (Ctrl+C to stop)" in output
    assert "ww visualize stopped." in output
    assert seen["port"] == 38001
    assert seen["open_browser"] is None
    assert seen["config_root"] == root
    assert not (root / ".ww/executions.jsonl").exists()


DOCUMENTED = """documents:
  - notes: The task's notes.
workflows:
  - name: flow
    steps:
      - write: Write {{ww.documents.notes}}.
        saves:
          - documents.notes: The notes.
      - assess:
          assess: Is there more to do?
          positive:
            steps:
              - more: Do more.
      - finish: Finish.
"""


def test_only_the_chosen_outcome_and_the_task_s_documents_are_shown(
    tmp_path: Path,
) -> None:
    (tmp_path / "ww.yaml").write_text(DOCUMENTED, encoding="utf-8")
    service = WorkflowService(Storage(tmp_path))
    service.start("flow", "TASK-1", agent="codex", init_artifact="Do it.")
    service.next("TASK-1")
    notes = next(
        entry
        for entry in service.documents_listing("TASK-1")
        if entry["name"] == "notes"
    )
    Path(str(notes["path"])).parent.mkdir(parents=True, exist_ok=True)
    Path(str(notes["path"])).write_text("# Notes\n", encoding="utf-8")
    service.complete("TASK-1", artifact="Wrote.", summary_for_next="Done.")
    service.next("TASK-1")
    service.complete("TASK-1", artifact="Nothing more.", summary_for_next="No.")
    service.next("TASK-1", outcome="negative", caller_role="manager")
    project = Project.load(Storage(tmp_path))

    detail = task_detail(project, "TASK-1")

    paths = [item["path"] for item in detail["runs"][0]["items"]]
    assert "assess" in paths
    assert "assess/positive/more" not in paths
    assert [(doc["name"], doc["scope"]) for doc in detail["documents"]] == [
        ("notes", "task")
    ]
    assert detail["documents"][0]["last_update"]["step"] == "write"
    assert document_text(project, "TASK-1", "notes") == "# Notes\n"
    with pytest.raises(StateError, match="no document"):
        document_text(project, None, "notes")


def test_the_demo_is_a_real_run_with_neutral_paths() -> None:
    from ww.visualize.demo import SHOWN_ROOT, demo

    payload = demo()

    frames = payload["frames"]
    assert payload["workflow"]["name"] == "demo"
    assert [step["path"] for step in payload["workflow"]["steps"]] == [
        "plan",
        "implement",
        "run-checks",
        "review",
        "release-notes",
    ]
    assert payload["workflow"]["yaml"]["text"].startswith("- name: demo\n")
    assert all(frame["command"].startswith("ww ") for frame in frames)
    refused = [frame for frame in frames if frame["refused"]]
    assert len(refused) == 1
    assert "Fix required" in refused[0]["output"]
    assert any("Sent back by a goto" in frame["output"] for frame in frames)
    assert [a["name"] for frame in frames for a in frame["automatic"]] == [
        "run-checks",
        "run-checks",
    ]
    waiting = [f for f in frames if "choose the outcome of `review`" in f["output"]]
    assert [frame["step"] for frame in waiting] == ["review", "review"]
    assert frames[-1]["status"] == "completed"
    blob = json.dumps(payload)
    assert SHOWN_ROOT in blob
    for leak in ("/private/", "/var/folders/", "ww-demo-", "./ww "):
        assert leak not in blob


def test_every_workflow_carries_its_yaml(server: VisualizerServer) -> None:
    body = json.loads(_get(server, "/api/atlas")[1])
    task = next(entry for entry in body["workflows"] if entry["name"] == "task")
    assert task["yaml"]["label"] == "ww.yaml"
    assert task["yaml"]["text"].startswith("- name: task\n")


def test_nested_items_carry_their_depth(root: Path) -> None:
    _developed_once_rejected(root)

    items = task_detail(Project.load(Storage(root)), "TASK-1")["runs"][0]["items"]

    depth = {(item["name"], item["kind"]): item["depth"] for item in items}
    assert depth[("develop", "agent")] == 0
    assert ("develop-verify-1", "verification") not in depth


def test_the_feature_maps_tab_follows_the_setting(server: VisualizerServer) -> None:
    root = server.storage.root
    assert b'data-view="features"' in _get(server, "/")[1]
    assert json.loads(_get(server, "/api/features")[1]) == {"enabled": False}

    (root / "ww.json").write_text('{"feature_maps": true}', encoding="utf-8")
    features = root / ".ww" / "features"
    features.mkdir(parents=True)
    (features / "readme.yaml").write_text(
        "name: readme\nsummary: The project's introduction.\nparts: [README.md]\n",
        encoding="utf-8",
    )

    body = json.loads(_get(server, "/api/features")[1])
    assert body["enabled"] is True
    assert [entry["name"] for entry in body["maps"]] == ["readme"]
    assert body["maps"][0]["fields"]["parts"] == [
        {"pointer": "README.md", "broken": []}
    ]


def test_the_usage_endpoint_serves_runs_steps_versions_and_models(
    server: VisualizerServer,
) -> None:
    store = UsageStore(server.storage)
    status, body = _get(server, "/api/usage")
    assert status == 200
    assert json.loads(body) == {"runs": [], "steps": [], "versions": [], "models": []}

    store.append(
        [
            Stretch(
                task="TASK-1",
                run="01-task",
                step="develop",
                role="worker",
                agent="claudecode",
                session="s",
                file="claudecode:s",
                model="opus",
                source="transcript",
                first="2026-11-01T10:00:00Z",
                last="2026-11-01T10:05:00Z",
                counts=TokenCounts(input=10, output=2),
                ww_version="1.0.0b18",
            )
        ]
    )
    data = json.loads(_get(server, "/api/usage")[1])

    (run,) = data["runs"]
    assert (run["workflow"], run["ww_version"], run["tokens"]["output"]) == (
        "task",
        "1.0.0b18",
        2,
    )
    assert [step["step"] for step in data["steps"]] == ["develop"]
    assert data["versions"] == [
        {"version": "1.0.0b18", "first": "2026-11-01T10:00:00Z"}
    ]
    assert data["models"] == ["opus"]
    page = _get(server, "/")[1].decode("utf-8")
    assert 'data-view="usage"' in page and 'id="usageCharts"' in page
