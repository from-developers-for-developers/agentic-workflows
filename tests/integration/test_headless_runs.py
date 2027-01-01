# SPDX-License-Identifier: GPL-3.0-or-later
"""ww starting a step's agent headless, waiting for it, and what follows.

A shell script stands in for Codex: it answers the checks, and when started
on a step it reads its page and completes it with ww, or misbehaves as the
test asks through environment variables.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ww.agents import AgentRegistry
from ww.cli import main
from ww.headless import (
    LAUNCH_VARIABLE,
    HeadlessRuns,
    LaunchRecord,
    LaunchStore,
    worker_prompt,
)
from ww.headless.records import read_record, take, write_record
from ww.instructions.models import Instruction
from ww.project_config import ProjectConfig
from ww.service import WorkflowService
from ww.storage import Storage

WORKFLOW = """workflows:
  - name: task
    steps:
      - review: Review the change.
        agent: {name: codex, run: headless}
        model: gpt-6.1-sol
        reasoning: high
      - fix: Fix the findings.
"""

FAKE_CODEX = """#!/bin/sh
case "$1 $2" in
  "--version "*) echo 'codex-cli 0.164.0'; exit 0 ;;
  "login status") echo 'Logged in using ChatGPT'; exit 0 ;;
  "debug models")
    printf '%s%s\n' '{"models":[{"slug":"gpt-6.1-sol",' \\
      '"supported_reasoning_levels":[{"effort":"high"}]}]}'
    exit 0 ;;
esac
for last; do :; done
echo "argv: $*" >&2
echo "host session: ${CLAUDE_CODE_SESSION_ID:-none}" >&2
echo "launch: ${WW_HEADLESS_LAUNCH:-none}" >&2
echo '{"type":"thread.started","thread_id":"thread-1"}'
if [ -n "$FAKE_SLEEP" ]; then sleep "$FAKE_SLEEP"; exit 0; fi
if [ -n "$FAKE_FAIL" ]; then echo 'something broke' >&2; exit 3; fi
page=$(printf '%s' "$last" | sed -n 's/.*[Rr]un `[^ ]* \\([^`]*\\)`.*/\\1/p')
task=$(printf '%s' "$page" | cut -d' ' -f2)
assignment=$(printf '%s' "$page" | sed -n 's/.*--assignment \\([^ ]*\\).*/\\1/p')
branch=$(printf '%s' "$page" | sed -n 's/.*--branch \\([^ ]*\\).*/\\1/p')
"$PYTHON" -m ww.cli $page >/dev/null
if [ -n "$FAKE_RECORD_FAILURE" ]; then
  "$PYTHON" -m ww.cli fail "$task" --role worker \
    ${assignment:+--assignment "$assignment"} --error "Cannot review." >&2
  exit 0
fi
if [ -n "$FAKE_NEVER_RECORD" ]; then echo 'Reviewed; nothing found.' >&2; exit 0; fi
case "$last" in
  *"ended without recording"*) ;;
  *) if [ -n "$FAKE_FORGET_RECORD" ]; then echo 'Reviewed.' >&2; exit 0; fi ;;
esac
if [ -n "$branch" ]; then
  "$PYTHON" -m ww.cli complete "$task" --role worker --branch "$branch" \\
    --artifact "Reviewed $branch headless." >&2
else
  "$PYTHON" -m ww.cli complete "$task" --role worker \\
    ${assignment:+--assignment "$assignment"} \\
    --artifact "Reviewed headless." --summary "Reviewed." >&2
fi
if [ -n "$FAKE_LINGER" ]; then sleep "$FAKE_LINGER"; fi
printf '%s%s\n' '{"type":"turn.completed","usage":{"input_tokens":100,' \\
  '"cached_input_tokens":40,"output_tokens":7}}'
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "ww.yaml").write_text(WORKFLOW, encoding="utf-8")
    codex = tmp_path / "codex"
    codex.write_text(FAKE_CODEX, encoding="utf-8")
    codex.chmod(0o755)
    _settings(root, codex)
    monkeypatch.chdir(root)
    monkeypatch.setenv("PYTHON", sys.executable)
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join(
            [
                str(Path(__file__).resolve().parents[2] / "src"),
                os.environ.get("PYTHONPATH", ""),
            ]
        ),
    )
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "host-session")
    monkeypatch.setenv("WW_OPERATOR_WAIT", "30")
    monkeypatch.delenv(LAUNCH_VARIABLE, raising=False)
    for name in (
        "FAKE_SLEEP",
        "FAKE_FAIL",
        "FAKE_LINGER",
        "FAKE_FORGET_RECORD",
        "FAKE_NEVER_RECORD",
        "FAKE_RECORD_FAILURE",
    ):
        monkeypatch.delenv(name, raising=False)
    return root


def _settings(root: Path, codex: Path, **headless: object) -> None:
    (root / "ww.local.json").write_text(
        json.dumps(
            {"agents": {"codex": {"headless": {"binary": str(codex), **headless}}}}
        ),
        encoding="utf-8",
    )


def _ww(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = main(["--root", str(root), *args])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _start(
    root: Path, capsys: pytest.CaptureFixture[str], runtime: str = "single"
) -> str:
    code, page = _ww(
        root,
        capsys,
        "start",
        "TASK-1",
        "--workflow",
        "task",
        "--agent",
        "claudecode",
        "--role",
        "manager",
        "--requirements",
        "Review headless.",
        "--description",
        "Review headless",
        "--runtime",
        runtime,
    )
    assert code == 0, page
    return page


def _launches(root: Path) -> list[dict[str, object]]:
    return [record.to_dict() for record in LaunchStore(root).runs("TASK-1", "01-task")]


def _alive(pid: int) -> bool:
    """Whether ``pid`` still runs.  A zombie has ended: under a PID 1 that
    reaps no orphans, such as pytest in a container without an init, the
    stopped agent stays one, and signal 0 still reaches it."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return True
    return stat.rpartition(")")[2].split()[0] != "Z"


def _error_log(root: Path, launch: dict[str, object]) -> str:
    path = root / ".ww/tasks/TASK-1/runs/01-task/headless" / f"{launch['id']}.err.log"
    return path.read_text(encoding="utf-8")


def test_ww_starts_the_steps_agent_and_wait_returns_the_next_page(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _start(project, capsys)

    code, page = _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    assert code == 0, page
    assert "## Manager: ww runs `codex` headless for `review`" in page
    assert "wait TASK-1" in page

    code, page = _ww(project, capsys, "wait", "TASK-1")
    assert code == 0, page
    assert "perform `fix`" in page
    (launch,) = _launches(project)
    assert launch["status"] == "exited"
    assert launch["session_id"] == "thread-1"
    assert launch["usage"] == {
        "input": 60,
        "cache_write": 0,
        "cache_read": 40,
        "output": 7,
        "reasoning": 0,
    }
    argv = launch["argv"]
    assert isinstance(argv, list)
    assert argv[1:9] == [
        "exec",
        "--json",
        "--skip-git-repo-check",
        "-m",
        "gpt-6.1-sol",
        "-c",
        "model_reasoning_effort=high",
        "-C",
    ]
    errors = _error_log(project, launch)
    # The host's session is not handed to the agent; its launch is.
    assert "host session: none" in errors
    assert f"launch: {launch['id']}" in errors


def test_wait_returns_the_next_page_only_once_the_completing_run_has_ended(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The agent completes the step, then takes a while before it prints its
    # usage and exits: the page has moved on while its run is still going.
    _start(project, capsys)
    monkeypatch.setenv("FAKE_LINGER", "3")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert code == 0, page
    assert "perform `fix`" in page
    (launch,) = _launches(project)
    assert launch["status"] == "exited"
    assert launch["exit_code"] == 0
    assert launch["session_id"] == "thread-1"
    assert launch["usage"] == {
        "input": 60,
        "cache_write": 0,
        "cache_read": 40,
        "output": 7,
        "reasoning": 0,
    }


def test_a_run_that_lingers_after_completing_holds_wait_only_until_its_deadline(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys)
    monkeypatch.setenv("FAKE_LINGER", "60")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    monkeypatch.setenv("WW_OPERATOR_WAIT", "1")

    deadline = time.monotonic() + 30
    page = ""
    while "perform `fix`" not in page and time.monotonic() < deadline:
        started = time.monotonic()
        code, page = _ww(project, capsys, "wait", "TASK-1")
        assert code == 0, page
        assert time.monotonic() - started < 10

    assert "perform `fix`" in page
    (launch,) = _launches(project)
    assert launch["status"] == "running"
    _ww(project, capsys, "reset", "TASK-1", "--yes")


def test_in_auto_the_preview_selects_no_worker_and_the_agent_gets_the_token(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    page = _start(project, capsys, runtime="auto")
    assert "ww runs `codex` headless for `review`, so no worker is selected" in page
    assert "--selected-agent" not in page

    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert code == 0, page
    assert "dispatch the `fix` assignment" in page
    (launch,) = _launches(project)
    assert launch["assignment"]
    argv = launch["argv"]
    assert isinstance(argv, list)
    assert f"--assignment {launch['assignment']}" in argv[-1]


def test_a_run_that_ends_without_completing_shows_why_and_the_choices(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys)
    monkeypatch.setenv("FAKE_FAIL", "1")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert code == 0, page
    assert (
        "## Manager: the headless run of `review` ended without completing it" in page
    )
    assert "it exited with code 3 without completing the step" in page
    assert "- Agent session: `thread-1`" in page
    assert "something broke" in page
    assert "launch TASK-1 --resume" in page
    assert "launch TASK-1 --session" in page
    assert "git status" in page

    # Waiting again, or showing the page, starts nothing new.
    _ww(project, capsys, "instruction", "TASK-1", "--role", "manager")
    assert len(_launches(project)) == 1

    monkeypatch.delenv("FAKE_FAIL")
    code, page = _ww(project, capsys, "launch", "TASK-1", "--resume")
    assert code == 0, page
    code, page = _ww(project, capsys, "wait", "TASK-1")
    assert "perform `fix`" in page
    first, resumed = _launches(project)
    assert resumed["resumes"] == first["id"]
    argv = resumed["argv"]
    assert isinstance(argv, list)
    assert argv[1:3] == ["exec", "resume"]
    assert argv[-2] == "thread-1"


def test_a_run_that_ends_cleanly_without_recording_is_resumed_once_to_record(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The agent does the work and says so, but never runs the completion
    # command: ww resumes its session once, asking only for the record.
    _start(project, capsys)
    monkeypatch.setenv("FAKE_FORGET_RECORD", "1")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    code, page = _ww(project, capsys, "wait", "TASK-1")
    assert code == 0, page
    assert "perform `fix`" in page
    first, reminded = _launches(project)
    assert first["reminder"] is False
    assert reminded["reminder"] is True
    assert reminded["resumes"] == first["id"]
    argv = reminded["argv"]
    assert isinstance(argv, list)
    assert argv[1:3] == ["exec", "resume"]
    assert argv[-2] == "thread-1"
    assert "ended without recording your result" in argv[-1]
    assert "Do not redo the work" in argv[-1]


def test_a_run_reminded_once_that_still_does_not_record_goes_to_the_manager(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys)
    monkeypatch.setenv("FAKE_NEVER_RECORD", "1")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert code == 0, page
    assert (
        "it ended without completing the step, even after ww resumed it once "
        "to ask for it"
    ) in page
    assert "launch TASK-1 --resume" in page
    assert len(_launches(project)) == 2
    # Waiting again reminds no more.
    _ww(project, capsys, "wait", "TASK-1")
    assert len(_launches(project)) == 2


def test_no_reminder_while_the_checkout_is_shared_with_a_sandbox(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A sandbox could have written the launch record: resuming is the
    # manager's decision, as stopping is.
    _start(project, capsys)
    monkeypatch.setenv("FAKE_FORGET_RECORD", "1")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    settings = json.loads((project / "ww.local.json").read_text(encoding="utf-8"))
    (project / "ww.local.json").write_text(
        json.dumps({**settings, "sandbox": "shared"}), encoding="utf-8"
    )

    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert code == 0, page
    assert "ended without completing it" in page
    assert "launch TASK-1 --resume" in page
    assert len(_launches(project)) == 1


def test_a_run_that_recorded_a_failure_is_not_reminded(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # `ww fail` is a recorded result too: nothing is owed.
    _start(project, capsys)
    monkeypatch.setenv("FAKE_RECORD_FAILURE", "1")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert "Cannot review." in page
    (launch,) = _launches(project)
    assert launch["reminder"] is False


def test_starting_again_and_giving_the_step_back_to_a_session(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys, runtime="auto")
    monkeypatch.setenv("FAKE_FAIL", "1")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    _ww(project, capsys, "wait", "TASK-1")

    code, page = _ww(project, capsys, "launch", "TASK-1")
    assert code == 0, page
    _ww(project, capsys, "wait", "TASK-1")
    assert len(_launches(project)) == 2

    code, page = _ww(project, capsys, "launch", "TASK-1", "--session")
    assert code == 0, page
    assert "### Worker bootstrap" in page
    assert "ww runs `codex` headless" not in page
    code, page = _ww(project, capsys, "launch", "TASK-1", "--session")
    assert code == 1
    assert "already given back to a session" in page


def test_a_program_that_fails_the_checks_is_not_started(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _settings(project, tmp_path / "missing-codex")
    _start(project, capsys)

    code, page = _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    assert code == 0, page
    assert "## Manager: ww did not start `codex` for `review`" in page
    assert "- Error: " in page and "missing-codex" in page
    assert _launches(project) == []


def test_a_silent_agent_is_stopped_after_its_idle_timeout(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings(project, tmp_path / "codex", idle_timeout_minutes=0.03)
    _start(project, capsys)
    monkeypatch.setenv("FAKE_SLEEP", "60")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert "printed nothing for 0.03 minutes and was stopped" in page
    (launch,) = _launches(project)
    assert launch["status"] == "idle"


def test_a_wait_that_ends_while_the_run_goes_on_shows_the_waiting_page(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys)
    monkeypatch.setenv("FAKE_SLEEP", "60")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    monkeypatch.setenv("WW_OPERATOR_WAIT", "1")

    code, page = _ww(project, capsys, "wait", "TASK-1")
    assert code == 0, page
    assert "## Manager: ww runs `codex` headless for `review`" in page

    code, page = _ww(project, capsys, "reset", "TASK-1", "--yes")
    assert code == 0, page
    assert not list((project / ".ww").rglob("headless/*.json"))


def test_wait_does_not_return_a_page_read_midway_through_the_completion(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys)
    monkeypatch.setenv("FAKE_SLEEP", "60")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    # The run's agent completes the step: in the single runtime that records
    # `review` and then opens `fix`, holding the task lock throughout.
    midway, release = threading.Event(), threading.Event()
    open_next = WorkflowService._open_next_in_single

    def held_midway(
        service: WorkflowService, task_id: str, instruction: Instruction
    ) -> Instruction:
        midway.set()
        release.wait(timeout=30)
        opened = open_next(service, task_id, instruction)
        # The agent ends once its step is completed; `wait` waits for that.
        (launch,) = _launches(project)
        pid = launch["agent_pid"]
        assert isinstance(pid, int)
        os.killpg(pid, signal.SIGTERM)
        return opened

    monkeypatch.setattr(WorkflowService, "_open_next_in_single", held_midway)
    worker = threading.Thread(
        target=lambda: WorkflowService(Storage(project)).complete(
            "TASK-1",
            artifact="Reviewed.",
            summary_for_next="Reviewed.",
            caller_role="worker",
        )
    )
    worker.start()
    assert midway.wait(timeout=30)
    threading.Timer(0.5, release.set).start()

    page = WorkflowService(Storage(project)).wait("TASK-1", 30)
    worker.join()

    # Midway, `fix` is pending and the page tells the manager to run `next`.
    assert (page.step, page.status) == ("fix", "in_progress")
    _ww(project, capsys, "reset", "TASK-1", "--yes")


def test_reset_stops_a_run_that_is_still_going(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys)
    monkeypatch.setenv("FAKE_SLEEP", "60")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        (launch,) = _launches(project)
        if launch["agent_pid"]:
            break
        time.sleep(0.1)
    pid = launch["agent_pid"]
    assert isinstance(pid, int)

    _ww(project, capsys, "reset", "TASK-1", "--yes")

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not _alive(pid):
            break
        time.sleep(0.1)
    else:
        pytest.fail("the headless agent was not stopped")


def test_a_headless_agent_runs_no_manager_command(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys)
    monkeypatch.setenv(LAUNCH_VARIABLE, "abc")

    code, page = _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    assert code == 1
    assert "started headless by ww for one step" in page
    code, page = _ww(project, capsys, "wait", "TASK-1")
    assert code == 1


def test_the_prompt_names_the_page_and_forbids_manager_commands(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _start(project, capsys)
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    (launch,) = _launches(project)
    argv = launch["argv"]
    assert isinstance(argv, list)
    prompt = argv[-1]

    assert prompt.startswith("You are a ww worker. Run `")
    assert "instruction TASK-1 --run 01-task --role worker`" in prompt
    assert "never run a command with `--role manager`" in prompt
    assert worker_prompt.__module__ == "ww.headless.runs"


def test_reset_waits_for_a_just_launched_supervisor_before_stopping_it(
    tmp_path: Path,
) -> None:
    runs = HeadlessRuns(Storage(tmp_path), ProjectConfig(), AgentRegistry())
    sleeper = subprocess.Popen(["sleep", "60"], start_new_session=True)
    record = LaunchRecord(
        id="1a7e0001",
        task_id="TASK-1",
        run_id="01-task",
        item_id="item",
        step="review",
        agent="codex",
        argv=("codex",),
        workspace=str(tmp_path),
        started_at="2026-11-09T00:00:00+00:00",
        sequence=time.time_ns(),
    )
    runs.store.write(record)
    locks: list[int | None] = []

    def supervisor_reports() -> None:
        time.sleep(0.5)
        # A supervisor holds its lock while it lives; only then is it stopped.
        locks.append(take(runs.store.supervisor_lock(record)))
        write_record(
            runs.store.path(record),
            LaunchRecord.from_dict(
                {**record.to_dict(), "status": "running", "supervisor_pid": sleeper.pid}
            ),
        )

    reporter = threading.Thread(target=supervisor_reports)
    reporter.start()
    (stopped,) = runs.stop_all("TASK-1").stopped
    reporter.join()
    for lock in locks:
        if lock is not None:
            os.close(lock)

    assert stopped.status == "stopped"
    assert sleeper.wait(timeout=15) != 0


GROUP = """workflows:
  - name: task
    steps:
      - name: review
        description: Merge the reviews.
        parallel: true
        steps:
          - security: Review security.
            agent: {name: codex, run: headless}
          - performance: Review performance.
            agent: {name: codex, run: headless}
          - quality: Review quality.
      - fix: Fix the findings.
"""


def _group(project: Path, tmp_path: Path, **headless: object) -> None:
    (project / "ww.yaml").write_text(GROUP, encoding="utf-8")
    _settings(project, tmp_path / "codex", **headless)


def test_headless_branches_run_at_once_within_max_parallel(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _group(project, tmp_path, max_parallel=1)
    _start(project, capsys)

    code, page = _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    assert code == 0, page
    assert "ww runs the branches marked headless itself" in page
    assert "Headless: ww runs `codex`" in page
    assert "Headless: `codex` waits for room under its `max_parallel`" in page
    assert "wait TASK-1" in page

    code, page = _ww(project, capsys, "wait", "TASK-1")
    assert code == 0, page
    launches = _launches(project)
    assert [launch["branch"] for launch in launches] == ["security", "performance"]
    assert all(launch["status"] == "exited" for launch in launches)
    # The headless branches recorded their artifacts; the session one is the
    # manager's subagent's, and nothing more is waited for.
    assert page.count("- Artifact: `") == 2
    assert "Wait for the headless branches" not in page
    assert "- Page: `" in page and "--branch quality" in page


def test_wait_returns_only_once_the_branches_that_recorded_artifacts_have_ended(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _group(project, tmp_path)
    _start(project, capsys)
    monkeypatch.setenv("FAKE_LINGER", "3")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert code == 0, page
    assert page.count("- Artifact: `") == 2
    records = LaunchStore(project).runs("TASK-1", "01-task")
    assert [record.status for record in records] == ["exited", "exited"]
    assert all(record.usage.output == 7 for record in records)


def test_a_failed_branch_offers_its_own_choices(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _group(project, tmp_path)
    _start(project, capsys)
    monkeypatch.setenv("FAKE_FAIL", "1")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")

    code, page = _ww(project, capsys, "wait", "TASK-1")
    assert "exited with code 3 without recording the branch's artifact" in page
    assert "launch TASK-1 --branch security --resume" in page
    assert "launch TASK-1 --branch performance --session" in page

    monkeypatch.delenv("FAKE_FAIL")
    code, page = _ww(
        project, capsys, "launch", "TASK-1", "--branch", "security", "--resume"
    )
    assert code == 0, page
    code, page = _ww(
        project, capsys, "launch", "TASK-1", "--branch", "performance", "--session"
    )
    assert code == 0, page
    code, page = _ww(project, capsys, "wait", "TASK-1")
    assert page.count("- Artifact: `") == 1
    assert "launch TASK-1 --branch performance" not in page
    code, page = _ww(project, capsys, "launch", "TASK-1", "--branch", "quality")
    assert code == 1
    assert "does not run headless" in page


def test_a_relaunch_waits_for_room_under_max_parallel(
    project: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings(project, tmp_path / "codex", max_parallel=1)
    _start(project, capsys)
    monkeypatch.setenv("FAKE_FAIL", "1")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    _ww(project, capsys, "wait", "TASK-1")
    # Another run of the same agent, in another task, takes the only place.
    other = LaunchRecord(
        id="07e40001",
        task_id="TASK-9",
        run_id="01-task",
        item_id="item",
        step="review",
        agent="codex",
        argv=("codex",),
        workspace=str(project),
        started_at="2026-11-09T00:00:00+00:00",
        status="running",
    )
    LaunchStore(project).write(other)
    # Its supervisor lives: it holds its lock.
    lock = take(LaunchStore(project).supervisor_lock(other))

    code, page = _ww(project, capsys, "launch", "TASK-1")
    assert code == 1
    assert "as many headless runs as its max_parallel allows" in page
    assert lock is not None
    os.close(lock)


def _record(tmp_path: Path, **fields: object) -> LaunchRecord:
    values: dict[str, object] = {
        "id": "90e00001",
        "task_id": "TASK-1",
        "run_id": "01-task",
        "item_id": "item",
        "step": "review",
        "agent": "codex",
        "argv": ("codex",),
        "workspace": str(tmp_path),
        "started_at": "2026-11-09T00:00:00+00:00",
        **fields,
    }
    return LaunchRecord(**values)  # type: ignore[arg-type]


def test_a_run_whose_supervisor_died_is_lost_and_nothing_else_is_signalled(
    tmp_path: Path,
) -> None:
    """After a restart the recorded pids may belong to other programs: the
    run is recorded lost, and reset signals none of them."""
    store = LaunchStore(tmp_path)
    stranger = subprocess.Popen(["sleep", "60"], start_new_session=True)
    record = _record(
        tmp_path,
        status="running",
        supervisor_pid=stranger.pid,
        agent_pid=stranger.pid,
        sequence=time.time_ns(),
    )
    store.write(record)
    # Its locks exist, but nothing holds them any more.
    for path in (store.supervisor_lock(record), store.agent_lock(record)):
        os.close(take(path) or 0)

    (found,) = store.runs("TASK-1", "01-task")
    assert found.status == "lost" and found.finished
    assert store.running("codex") == 0
    runs = HeadlessRuns(Storage(tmp_path), ProjectConfig(), AgentRegistry())
    assert runs.stop_all("TASK-1").stopped == ()
    assert stranger.poll() is None
    stranger.kill()
    stranger.wait()


def test_the_timeout_holds_after_the_agent_closes_its_output(tmp_path: Path) -> None:
    from ww.headless.supervisor import Supervisor

    store = LaunchStore(tmp_path)
    record = _record(
        tmp_path,
        argv=("sh", "-c", "exec >&-; sleep 30"),
        timeout_minutes=1 / 60,
        sequence=time.time_ns(),
    )
    store.write(record)

    started = time.monotonic()
    Supervisor(
        store.path(record), store.output_path(record), store.error_path(record)
    ).run()

    (ended,) = store.runs("TASK-1", "01-task")
    assert ended.status == "timed_out"
    assert time.monotonic() - started < 20
    assert store.output_path(record).stat().st_mode & 0o077 == 0


def test_launches_of_one_second_keep_the_order_they_were_made_in(
    tmp_path: Path,
) -> None:
    store = LaunchStore(tmp_path)
    for name, sequence in (("ffffffff", 1), ("00000000", 2)):
        store.write(_record(tmp_path, id=name, status="exited", sequence=sequence))

    latest = store.latest("TASK-1", "01-task", "item")
    assert latest is not None and latest.id == "00000000"


def test_a_reassigned_step_stops_its_old_headless_agent(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _start(project, capsys)
    monkeypatch.setenv("FAKE_SLEEP", "60")
    _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    (old,) = _launches(project)

    code, page = _ww(
        project, capsys, "next", "TASK-1", "--role", "manager", "--reassign"
    )
    assert code == 0, page

    launches = _launches(project)
    first = next(launch for launch in launches if launch["id"] == old["id"])
    assert first["status"] == "stopped"
    assert first["error"] == "the step was reassigned"
    _ww(project, capsys, "reset", "TASK-1", "--yes")


def test_a_stop_keeps_the_end_a_run_recorded_by_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = HeadlessRuns(Storage(tmp_path), ProjectConfig(), AgentRegistry())
    record = LaunchRecord(
        id="d0e00001",
        task_id="TASK-1",
        run_id="01-task",
        item_id="item",
        step="review",
        agent="codex",
        argv=("codex",),
        workspace=str(tmp_path),
        started_at="2026-11-09T00:00:00+00:00",
        status="running",
        supervisor_pid=999_999,
        sequence=time.time_ns(),
    )
    runs.store.write(record)
    lock = take(runs.store.supervisor_lock(record))
    signalled: list[int | None] = []

    def supervisor_ends_first(pid: int | None) -> None:
        # The agent exited by itself, and its supervisor recorded it, just
        # before the stop's signal reached it.
        signalled.append(pid)
        write_record(
            runs.store.path(record),
            LaunchRecord.from_dict(
                {**record.to_dict(), "status": "exited", "exit_code": 0}
            ),
        )

    monkeypatch.setattr("ww.headless.runs.stop_group", supervisor_ends_first)
    try:
        result = runs.stop("TASK-1", "01-task", reason="the step was reassigned")
    finally:
        assert lock is not None
        os.close(lock)

    assert signalled == [999_999]
    assert result.stopped == ()
    (kept,) = runs.store.runs("TASK-1", "01-task")
    assert kept.status == "exited" and kept.exit_code == 0


def _planted(project: Path) -> Path:
    """The headless directory of TASK-1's run, where a sandbox sharing the
    checkout may write anything."""
    headless = project / ".ww/tasks/TASK-1/runs/01-task/headless"
    headless.mkdir(parents=True, exist_ok=True)
    return headless


@pytest.mark.parametrize("link", ["symlink", "hardlink"])
def test_reset_signals_no_process_whose_lock_is_another_file(
    project: Path, capsys: pytest.CaptureFixture[str], link: str
) -> None:
    """A planted record names any process, and its lock is ww's own activity
    gate, which reset holds: the lock is not the run's, so nothing is
    signalled."""
    _start(project, capsys)
    headless = _planted(project)
    victim = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        record = _record(
            project,
            id="abcd0123",
            status="running",
            supervisor_pid=victim.pid,
            agent_pid=victim.pid,
            sequence=time.time_ns(),
        )
        write_record(headless / "abcd0123.json", record)
        gate = project / ".ww/locks/.activity.lock"
        gate.parent.mkdir(parents=True, exist_ok=True)
        gate.touch()
        lock = headless / "abcd0123.supervisor.lock"
        if link == "symlink":
            lock.symlink_to("../../../../../locks/.activity.lock")
        else:
            os.link(gate, lock)

        code, out = _ww(project, capsys, "reset", "TASK-1", "--yes")

        assert code == 0, out
        assert victim.poll() is None
    finally:
        victim.kill()
        victim.wait()


@pytest.mark.parametrize("written_by_sandbox", ["shared", "untrusted"])
def test_reset_leaves_a_run_a_sandbox_could_record_to_be_stopped_by_hand(
    project: Path, capsys: pytest.CaptureFixture[str], written_by_sandbox: str
) -> None:
    _start(project, capsys)
    if written_by_sandbox == "shared":
        settings = project / "ww.local.json"
        local = json.loads(settings.read_text(encoding="utf-8"))
        settings.write_text(json.dumps({**local, "sandbox": "shared"}))
    else:
        (project / ".ww/untrusted-runs.json").write_text(
            json.dumps(
                {
                    "runs": [
                        {
                            "task_id": "TASK-1",
                            "run_id": "01-task",
                            "marked_at": "2026-12-15T00:00:00Z",
                        }
                    ]
                }
            )
        )
    store = LaunchStore(project)
    victim = subprocess.Popen(["sleep", "60"], start_new_session=True)
    record = _record(
        project,
        id="abcd0123",
        status="running",
        supervisor_pid=victim.pid,
        sequence=time.time_ns(),
    )
    store.write(record)
    # The lock is the run's own and held: only the record's origin is in doubt.
    lock = take(store.supervisor_lock(record))
    try:
        code, out = _ww(project, capsys, "reset", "TASK-1", "--yes")
        assert code == 0, out
        assert victim.poll() is None
        assert (
            f"stop process group {victim.pid} of TASK-1 run 01-task "
            "(headless launch abcd0123) by hand"
        ) in out
    finally:
        assert lock is not None
        os.close(lock)
        victim.kill()
        victim.wait()


def test_a_planted_record_never_steers_where_ww_writes(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A record is written back only where it was read, and only when its own
    task, run and ID name that file."""
    _start(project, capsys)
    target = tmp_path / "outside_target" / "victim.json"
    target.parent.mkdir()
    target.write_text('{"keep": true}\n', encoding="utf-8")
    headless = _planted(project)
    planted = _record(project, status="running").to_dict()
    (headless / "x.json").write_text(
        json.dumps({**planted, "id": "../../../../../../../outside_target/victim"})
    )
    # Filed under TASK-1, naming another task.
    (headless / "abcd0123.json").write_text(
        json.dumps({**planted, "id": "abcd0123", "task_id": "TASK-2"})
    )

    # `next` on any task counts every task's runs.
    assert LaunchStore(project).running("codex") == 0
    code, out = _ww(project, capsys, "reset", "TASK-1", "--yes")

    assert code == 0, out
    assert target.read_text(encoding="utf-8") == '{"keep": true}\n'
    assert list(target.parent.iterdir()) == [target]
    assert not (project / ".ww/tasks/TASK-2").exists()


def test_a_record_that_is_a_pipe_or_a_link_is_not_read(tmp_path: Path) -> None:
    pipe = tmp_path / "0123abcd.json"
    os.mkfifo(pipe)
    target = tmp_path / "elsewhere.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "4567cdef.json"
    link.symlink_to(target)

    assert read_record(pipe) is None
    assert read_record(link) is None


def test_a_headless_worker_records_into_a_moved_state_folder(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent's own ww, started elsewhere, finds the folder, and its
    sandbox lets it write there."""
    monkeypatch.setenv("WW_STATE_DIR", "shared/state")
    _start(project, capsys)
    code, page = _ww(project, capsys, "next", "TASK-1", "--role", "manager")
    assert code == 0, page

    code, page = _ww(project, capsys, "wait", "TASK-1")

    assert code == 0, page
    assert "perform `fix`" in page
    (launch,) = _launches(project)
    argv = launch["argv"]
    assert isinstance(argv, list)
    assert any(str(project / "shared/state") in each for each in argv)
    assert not (project / ".ww").exists()
