# SPDX-License-Identifier: GPL-3.0-or-later
"""The process that watches one headless agent: ``python -m ww.headless.supervisor``.

ww starts it detached, so the ww command that launched the agent can return
at once.  It starts the agent's program in a session of its own, copies its
output to the log, reads each JSON line for the session ID and usage, stops
the program when it runs past its timeout or prints nothing for longer than
its idle timeout, and records how it ended, whatever ends it.  The launch
record it is given holds everything it needs; the environment is the one it
was started with.  It holds the run's supervisor lock for its whole life, and
hands the agent the agent lock (:mod:`ww.headless.records`).
"""

from __future__ import annotations

import json
import os
import re
import selectors
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any

from ww.agents import AgentRegistry, HeadlessLauncher, StreamFacts

from .records import LaunchStatus, read_record, take, write_record

# How long a stopped program has to end before it is killed.
GRACE_SECONDS = 10.0
# The supervisor's arguments: the record, the output log, the error log.
ARGUMENTS = 3
# How often the record is rewritten while output arrives.
WRITE_EVERY_SECONDS = 2.0
# How long output may still arrive once the agent has exited: a process it
# started may hold the stream open for good.
DRAIN_SECONDS = 5.0
# What a session ID looks like; anything else is never put on a command line.
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stop_group(pid: int | None) -> None:
    """Stop the process group ``pid`` leads: politely, then for good."""
    if pid is None:
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + GRACE_SECONDS
    while time.monotonic() < deadline:
        try:
            os.killpg(pid, 0)
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(0.2)
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return


def _facts_reader(agent: str) -> Callable[[dict[str, Any]], StreamFacts]:
    launcher = AgentRegistry().resolve(agent).launcher("headless")
    if isinstance(launcher, HeadlessLauncher):
        return launcher.stream_facts
    return lambda line: StreamFacts()


class Supervisor:
    """Runs one launch's program to its end and keeps its record."""

    def __init__(self, path: Path, output: Path, errors: Path) -> None:
        self.path = path
        self.output = output
        self.errors = errors
        record = read_record(path)
        if record is None:
            raise SystemExit(f"no launch record at {path}")
        self.record = record
        self.last_write = 0.0
        lock = take(path.with_name(f"{record.id}.supervisor.lock"))
        if lock is None:
            raise SystemExit(f"launch {record.id} has a supervisor already")
        self.lock = lock
        self.agent_lock = path.with_name(f"{record.id}.agent.lock")

    def save(self, **changes: Any) -> None:
        self.record = replace(self.record, **changes)
        write_record(self.path, self.record)
        self.last_write = time.monotonic()

    def run(self) -> int:
        process: subprocess.Popen[bytes] | None = None
        try:
            self.facts = _facts_reader(self.record.agent)
            agent_lock = take(self.agent_lock)
            if agent_lock is None:
                raise RuntimeError("the agent lock is held already")
            try:
                with _private(self.errors) as errors:
                    process = subprocess.Popen(
                        list(self.record.argv),
                        cwd=self.record.workspace,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=errors,
                        start_new_session=True,
                        # The agent and what it starts hold the lock while
                        # they run; ww's copy is let go at once.
                        pass_fds=(agent_lock,),
                    )
            except OSError as error:
                self.save(status="could_not_start", error=str(error), ended_at=now())
                return 1
            finally:
                os.close(agent_lock)
            self.save(
                status="running", supervisor_pid=os.getpid(), agent_pid=process.pid
            )
            assert process.stdout is not None
            ended, code = self._watch(process, process.stdout)
            self.save(status=ended or "exited", exit_code=code, ended_at=now())
            return 0
        except BaseException as error:
            # Whatever stops the supervisor, the run's end is recorded and
            # its agent does not outlive it unwatched.
            if process is not None and process.poll() is None:
                stop_group(process.pid)
            self.save(
                status="lost",
                error=f"its supervisor failed: {error!r}",
                exit_code=process.poll() if process is not None else None,
                ended_at=now(),
            )
            if isinstance(error, Exception):
                return 1
            raise

    def _watch(
        self, process: subprocess.Popen[bytes], stream: IO[bytes]
    ) -> tuple[LaunchStatus | None, int | None]:
        """Copy the output until the program ends; how it was stopped, if it
        was, and its exit code.

        The timeouts hold until the program has ended, not only while its
        output is open.
        """
        started = time.monotonic()
        last_output = started
        exited_at: float | None = None
        timeout = _seconds(self.record.timeout_minutes)
        idle = _seconds(self.record.idle_timeout_minutes)
        selector = selectors.DefaultSelector()
        selector.register(stream, selectors.EVENT_READ)
        open_stream = True
        buffer = b""
        with _private(self.output) as log:
            while True:
                if open_stream and selector.select(timeout=1.0):
                    chunk = os.read(stream.fileno(), 65536)
                    if not chunk:
                        open_stream = False
                        selector.unregister(stream)
                    else:
                        log.write(chunk)
                        log.flush()
                        last_output = time.monotonic()
                        buffer += chunk
                        *lines, buffer = buffer.split(b"\n")
                        for line in lines:
                            self._read(line)
                        if time.monotonic() - self.last_write > WRITE_EVERY_SECONDS:
                            write_record(self.path, self.record)
                            self.last_write = time.monotonic()
                elif not open_stream:
                    time.sleep(0.2)
                moment = time.monotonic()
                code = process.poll()
                if code is not None:
                    exited_at = exited_at or moment
                    if not open_stream or moment - exited_at > DRAIN_SECONDS:
                        break
                    continue
                if timeout is not None and moment - started > timeout:
                    stop_group(process.pid)
                    return "timed_out", process.wait()
                if idle is not None and moment - last_output > idle:
                    stop_group(process.pid)
                    return "idle", process.wait()
            if buffer:
                self._read(buffer)
        return None, process.wait()

    def _read(self, line: bytes) -> None:
        try:
            value = json.loads(line)
        except ValueError:
            return
        if not isinstance(value, dict):
            return
        facts = self.facts(value)
        changes: dict[str, Any] = {}
        if (
            facts.session_id
            and self.record.session_id is None
            and _SESSION_ID.fullmatch(facts.session_id)
        ):
            changes["session_id"] = facts.session_id
        if facts.usage is not None:
            changes["usage"] = self.record.usage + facts.usage
        if changes:
            self.record = replace(self.record, **changes)


def _private(path: Path) -> IO[bytes]:
    """``path`` opened to append, readable by its owner only: an agent's
    output can hold what it read from files or the environment."""
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab")


def _seconds(minutes: float | None) -> float | None:
    return minutes * 60 if minutes is not None else None


def main(argv: list[str]) -> int:
    if len(argv) != ARGUMENTS:
        print(
            "usage: python -m ww.headless.supervisor RECORD OUTPUT ERRORS",
            file=sys.stderr,
        )
        return 2
    path, output, errors = (Path(each) for each in argv)
    return Supervisor(path, output, errors).run()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
