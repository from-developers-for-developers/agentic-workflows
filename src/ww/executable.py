# SPDX-License-Identifier: GPL-3.0-or-later
"""How the commands ww prints invoke ww.

A project names its ww binary in ``ww.json`` (``executable``),
so two installs, such as one for developing ww and one pinned to ``dev``, can
live side by side under different global names. Every command ww prints
starts with that binary, or with the project launcher, ``./ww``, when the
project names none, or names the default binary while the launcher is there
to run it. The CLI sets it once per invocation.

The launcher, like any file of the repository, is code a branch can change.
Where another side's work reaches this checkout (peers are configured, see
:mod:`ww.sides`), a printed command run in a worktree of that work would run
its launcher, so commands name the ww installed on this machine instead, by
absolute path: :func:`installed_command`.

This module imports nothing from ww, so any module may use it.
"""

from __future__ import annotations

import os
import shlex
import shutil
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

PROJECT_LAUNCHER_COMMAND = "./ww"
# The binary a project uses when it names none, and the one the launcher
# falls back to.
DEFAULT_EXECUTABLE = "ww-agentic-workflows"
_EXECUTABLE: ContextVar[str] = ContextVar(
    "ww_executable", default=PROJECT_LAUNCHER_COMMAND
)
# Whether the printed command is the installed ww (peers are configured).
_INSTALLED: ContextVar[bool] = ContextVar("ww_installed", default=False)


def project_command(
    configured: str | None, root: Path, *, installed: bool = False
) -> str:
    """How the commands printed for the project at ``root`` invoke ww.

    The launcher, unless ``configured`` names a binary of the project's own:
    the default binary's name, which an older ``init`` wrote into every
    ``ww.json``, is no choice while the launcher is there to run it. With
    ``installed``, the ww installed on this machine, never the launcher.
    """
    if installed:
        return installed_command(configured, root)
    if not configured:
        return PROJECT_LAUNCHER_COMMAND
    launcher = root / "ww"
    if (
        configured == DEFAULT_EXECUTABLE
        and launcher.is_file()
        and os.access(launcher, os.X_OK)
    ):
        return PROJECT_LAUNCHER_COMMAND
    return configured


def installed_command(configured: str | None, root: Path) -> str:
    """The ww installed on this machine, by absolute path, outside ``root``.

    The project's configured binary when it is found on ``PATH`` or named by
    path, else the program running now, else the standard binary on ``PATH``;
    a candidate inside the project, such as the launcher or a script in a
    worktree, is never one. Found nowhere, the standard binary's bare name,
    which the shell looks up on ``PATH``.
    """
    project = root.resolve()
    candidates: list[str | None] = []
    if configured:
        candidates.append(
            str(Path(configured).expanduser())
            if os.sep in configured
            else shutil.which(configured)
        )
    candidates.append(sys.argv[0] if sys.argv and sys.argv[0] else None)
    candidates.append(shutil.which(DEFAULT_EXECUTABLE))
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if not path.is_absolute():
            continue
        resolved = path.resolve()
        if project == resolved or project in resolved.parents:
            continue
        if resolved.is_file() and os.access(resolved, os.X_OK):
            return str(path)
    return DEFAULT_EXECUTABLE


@contextmanager
def printed_executable(command: str, *, installed: bool = False) -> Iterator[None]:
    """Print commands with ``command``, a project's :func:`project_command`.

    ``installed`` says it is the installed ww, which then also starts the
    hook commands ww registers with agents (:func:`installed_executable`).
    """
    token = _EXECUTABLE.set(shlex.quote(command))
    mark = _INSTALLED.set(installed)
    try:
        yield
    finally:
        _INSTALLED.reset(mark)
        _EXECUTABLE.reset(token)


def installed_executable() -> str | None:
    """The installed ww, quoted, while commands name it; else ``None``."""
    return _EXECUTABLE.get() if _INSTALLED.get() else None


def ww_command() -> str:
    """How a printed command invokes ww, as the command's first word."""
    return _EXECUTABLE.get()
