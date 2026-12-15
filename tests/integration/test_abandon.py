# SPDX-License-Identifier: GPL-3.0-or-later
"""A start asked to abandon a task's unfinished run does so, after its hooks."""

import subprocess
from pathlib import Path

import pytest

from tests.workflow_helpers import start_after_init
from ww.cli.main import main
from ww.errors import ConfigurationError, StateError
from ww.items import WorkItem
from ww.output_adapters.markdown import MarkdownOutputAdapter
from ww.service import WorkflowService
from ww.storage import Storage

WORKFLOWS = """workflows:
  - name: manual
    steps:
      - collect: Collect the cases.
        items:
          persistent: true
  - name: fix
    hooks:
      before_abandon_workflow:
        - argv: [sh, -c, 'echo "$0" >> cleaned', 'fix']
    steps:
      - work: Fix it.
"""


def _service(tmp_path: Path, workflows: str = WORKFLOWS) -> WorkflowService:
    (tmp_path / "ww.yaml").write_text(workflows, encoding="utf-8")
    return WorkflowService(Storage(tmp_path))


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_a_plain_start_never_abandons_an_open_run(tmp_path: Path) -> None:
    service = _service(tmp_path)
    first = start_after_init(service, "fix", "TASK-0", agent="codex")

    # A retried or repeated start must not throw away the run it opened.
    for workflow in ("fix", "manual"):
        with pytest.raises(StateError) as refused:
            service.start(workflow, "TASK-0", agent="codex")
        message = str(refused.value)
        assert "already has an unfinished run '01-fix' of workflow 'fix'" in message
        assert "instruction TASK-0 --role manager" in message
        assert "start again with --abandon-open-run" in message
    state = service.tasks.read_execution_state("TASK-0", first.run_id)
    assert state is not None
    assert state.status != "abandoned" and state.abandoned_by is None
    assert not (tmp_path / "cleaned").exists()


def test_a_new_start_abandons_the_unfinished_run_and_keeps_its_history(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    start_after_init(service, "manual", "TASK-1", agent="codex")
    service.next("TASK-1")
    service.add_item("TASK-1", WorkItem("case-1", "Upload."))
    service.complete("TASK-1", artifact="one", summary_for_next="one")
    # Round one is mid-way through its item stage; round two starts anyway.
    second = start_after_init(
        service, "manual", "TASK-1", agent="codex", abandon_open_run=True
    )
    assert second.run_id == "02-manual"

    first_state = service.tasks.read_execution_state("TASK-1", "01-manual")
    assert first_state is not None
    assert first_state.status == "abandoned"
    assert first_state.last_error == "abandoned by a new start of 'manual'"
    # The step it stood on is not left in progress in an abandoned run.
    assert "in_progress" not in {r.status for r in first_state.item_executions}
    assert any(
        record.error == "the run was abandoned for 'manual' before this finished"
        for record in first_state.item_executions
    )
    assert [item.id for item in service.items("TASK-1", "01-manual")] == ["case-1"]
    assert [item.id for item in service.items("TASK-1")] == ["case-1"]  # seeded
    old = service.instruction("TASK-1", "01-manual")
    assert old.status == "abandoned"
    rendered = MarkdownOutputAdapter().render_instruction(old)
    assert "## Run abandoned" in rendered
    assert "work on the task's current run" in rendered
    # Every task command addresses the open run, which is the new one; with
    # two runs, an unqualified instruction lists them as before.
    assert service.next("TASK-1").run_id == "02-manual"
    assert service.instruction("TASK-1").status == "task_summary"
    assert service.instruction("TASK-1", "02-manual").run_id == "02-manual"


def test_a_start_of_another_workflow_abandons_the_run_after_its_hooks(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    start_after_init(service, "fix", "TASK-2", agent="codex")

    second = start_after_init(
        service, "manual", "TASK-2", agent="codex", abandon_open_run=True
    )

    assert second.run_id == "02-manual"
    assert (tmp_path / "cleaned").read_text() == "fix\n"
    first = service.tasks.read_execution_state("TASK-2", "01-fix")
    assert first is not None
    assert first.status == "abandoned"
    assert first.last_error == "abandoned by a new start of 'manual'"
    assert first.abandoned_by == "manual"
    hook = first.item_executions[-1]
    assert hook.plan_item_id.endswith(":before_abandon_workflow:workflow:1")
    assert hook.status == "completed"
    # The hook ran once, for this run only; the new run has none to run.
    start_after_init(service, "fix", "TASK-2", agent="codex", abandon_open_run=True)
    assert (tmp_path / "cleaned").read_text() == "fix\n"


def test_a_failed_abandon_hook_keeps_the_run_open_and_refuses_the_start(
    tmp_path: Path,
) -> None:
    service = _service(
        tmp_path,
        WORKFLOWS.replace("""'echo "$0" >> cleaned', 'fix'""", "'exit 3'"),
    )
    start_after_init(service, "fix", "TASK-3", agent="codex")

    with pytest.raises(StateError, match="stopped in its before_abandon_workflow"):
        service.start("manual", "TASK-3", agent="codex", abandon_open_run=True)
    state = service.tasks.read_execution_state("TASK-3", "01-fix")
    assert state is not None
    assert state.status == "failed"
    assert state.abandoned_by == "manual"
    # A second try names the same stop rather than starting the hook again.
    with pytest.raises(StateError, match="--retry to run the hook again"):
        service.start("manual", "TASK-3", agent="codex", abandon_open_run=True)

    service.next("TASK-3", force=True, force_reason="Nothing to clean up.")
    state = service.tasks.read_execution_state("TASK-3", "01-fix")
    assert state is not None
    assert state.status == "abandoned"
    assert start_after_init(
        service, "manual", "TASK-3", agent="codex", abandon_open_run=True
    ).run_id == ("02-manual")


def test_uncommitted_changes_stop_the_start_until_the_operator_decides(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".gitignore").write_text(".ww/\ncleaned\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(
        tmp_path,
        "-c",
        "user.name=T",
        "-c",
        "user.email=t@example.com",
        "commit",
        "-qm",
        "init",
    )
    start_after_init(service, "fix", "TASK-4", agent="codex")
    (tmp_path / "half-done.txt").write_text("wip", encoding="utf-8")

    with pytest.raises(StateError) as refused:
        service.start("manual", "TASK-4", agent="codex", abandon_open_run=True)
    message = str(refused.value)
    assert "has uncommitted changes: `half-done.txt`" in message
    assert "Ask the operator what to do with them" in message
    assert "--keep-uncommitted" in message
    state = service.tasks.read_execution_state("TASK-4", "01-fix")
    assert state is not None
    assert state.status != "abandoned"
    assert state.abandoned_by is None
    assert not (tmp_path / "cleaned").exists()

    started = start_after_init(
        service,
        "manual",
        "TASK-4",
        agent="codex",
        keep_uncommitted=True,
        abandon_open_run=True,
    )
    assert started.run_id == "02-manual"
    assert (tmp_path / "half-done.txt").read_text() == "wip"


def test_an_abandon_hook_must_need_no_agent(tmp_path: Path) -> None:
    service = _service(
        tmp_path,
        """workflows:
  - name: t
    hooks:
      before_abandon_workflow:
        - prompt: Write down why the run stopped.
    steps:
      - work: Work.
""",
    )
    with pytest.raises(ConfigurationError, match="must be a command or an extension"):
        service.start("t", "TASK-5", agent="codex")


def test_restartable_is_deprecated_ignored_and_migrated(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = _service(
        tmp_path,
        "workflows:\n  - name: t\n    restartable: false\n    steps:\n"
        "      - work: Work.\n",
    )
    start_after_init(service, "t", "TASK-6", agent="codex")
    # The key no longer decides anything: --abandon-open-run does.
    assert (
        start_after_init(
            service, "t", "TASK-6", agent="codex", abandon_open_run=True
        ).run_id
        == "02-t"
    )

    assert main(["--root", str(tmp_path), "workflows"]) == 0
    assert (
        "ww warning: Deprecated: ww.yaml:workflows[0].restartable (line 3): "
        "any workflow's unfinished run is now abandoned by start "
        "--abandon-open-run (deprecated in ww 1.0.0b22); run ww migrate to fix. See "
        "ww docs upgrade#workflow-key-restartable."
    ) in capsys.readouterr().err
    assert main(["--root", str(tmp_path), "migrate", "--apply"]) == 0
    assert "restartable" not in (tmp_path / "ww.yaml").read_text(encoding="utf-8")


def test_uncommitted_files_reads_renames_and_unusual_names(tmp_path: Path) -> None:
    from ww.abandonment import uncommitted_files

    _git(tmp_path, "init", "-q", "-b", "main", ".")
    (tmp_path / "old name.txt").write_text("a", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.email=t@e.st", "-c", "user.name=T", "commit", "-qm", "s")
    _git(tmp_path, "mv", "old name.txt", "new -> name.txt")
    (tmp_path / "caf\u00e9.txt").write_text("b", encoding="utf-8")

    assert set(uncommitted_files(tmp_path) or ()) == {
        "new -> name.txt",
        "caf\u00e9.txt",
    }
