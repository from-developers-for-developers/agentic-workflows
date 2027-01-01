# SPDX-License-Identifier: GPL-3.0-or-later
"""Where ww keeps its state for a project: the one owner of that path.

It is ``<project root>/.ww``, unless the environment variable
``WW_STATE_DIR`` names another folder, relative to the project root or
absolute. The setting belongs to one side (see :mod:`ww.sides`), so it is
read from the environment alone: a committed file would move the state of
every side at once.

What a project commits under ``.ww``, its feature maps and ``project.md``,
is part of the repository and never moves.

Stored references to artifacts always read ``.ww/tasks/...``, wherever the
folder is, and :func:`resolve_reference` finds the file: a store keeps
working after it was moved, and another side can read it.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from ww.errors import ConfigurationError, StateError

STATE_VARIABLE = "WW_STATE_DIR"
# The default folder, and the first segment of every stored reference.
STATE_NAME = ".ww"
# A moved folder carries its own ignore file: git then never lists it,
# whatever the project's ``.gitignore`` says, on any machine it is copied to.
IGNORE_FILE = ".gitignore"
IGNORE_TEXT = "# Written by ww: its state is never part of the project.\n*\n"
# What shows that a folder with content is a ww state folder.
_MARKERS = ("side.json", "locks")
# Written by file managers; a folder with nothing else counts as empty.
_NOISE = frozenset({".DS_Store"})
# Present once the operator was told of the state the default folder holds.
_LEFT_BEHIND_SHOWN = "left-behind-shown"
# Every moved folder this process resolved, and the project root it serves.
_MOVED: dict[Path, Path] = {}


def _setting() -> str | None:
    """The configured folder as it was written, or ``None`` when unset."""
    return os.environ.get(STATE_VARIABLE, "").strip() or None


def _expanded(setting: str) -> Path:
    try:
        return Path(setting).expanduser()
    except RuntimeError as error:
        raise ConfigurationError(f"{STATE_VARIABLE}={setting}: {error}") from error


def state_directory(root: Path) -> Path:
    """The folder ww keeps the state of the project at ``root`` in."""
    default = root / STATE_NAME
    setting = _setting()
    if setting is None:
        return default
    directory = Path(os.path.normpath(root / _expanded(setting)))
    if directory == Path(os.path.normpath(default)):
        return default
    _MOVED[directory] = root
    _MOVED[directory.resolve()] = root
    return directory


def moved_state_root(directory: Path) -> Path | None:
    """The project root whose moved state folder ``directory`` is, if any."""
    return _MOVED.get(directory)


def state_label() -> str:
    """The state folder as text names it: as configured, else ``.ww``."""
    return (_setting() or STATE_NAME).rstrip("/") or "/"


def reference_label(reference: str) -> str:
    """A stored reference as text shows it, in the folder configured now."""
    return state_label() + reference.removeprefix(STATE_NAME)


def state_reference(root: Path, path: Path) -> str:
    """The stored form of a file under the state folder: ``.ww/...``."""
    return (STATE_NAME / path.relative_to(state_directory(root))).as_posix()


def resolve_reference(root: Path, reference: str) -> Path:
    """The file a stored reference names, in the state folder ww uses now."""
    first, separator, rest = reference.partition("/")
    if first == STATE_NAME and separator:
        return state_directory(root) / rest
    return root / reference


def holds_state(directory: Path) -> bool:
    """Whether ``directory`` has the state folder of a project of its own.

    An absolute setting names one folder for every directory, so it says
    nothing about this one.
    """
    if (directory / STATE_NAME).exists():
        return True
    setting = _setting()
    return (
        setting is not None
        and not _expanded(setting).is_absolute()
        and state_directory(directory).exists()
    )


def check_state_directory(root: Path) -> None:
    """Refuse a configured folder that cannot safely hold ww's state."""
    directory = state_directory(root)
    if directory == root / STATE_NAME:
        return
    location, top = directory.resolve(), root.resolve()
    if location == top or location in top.parents:
        raise _refused(
            directory, "is the project root or holds it; name a folder of its own"
        )
    if ".git" in location.parts:
        raise _refused(directory, "lies inside a .git directory")
    for path in (location, *location.parents):
        if path.exists():
            if not path.is_dir():
                raise _refused(directory, f"cannot be a folder: {path} is a file")
            break
    try:
        found = (
            {entry.name for entry in location.iterdir()} - _NOISE
            if location.is_dir()
            else set()
        )
    except OSError as error:
        raise _refused(directory, f"cannot be read: {error.strerror}") from error
    if (
        found
        and not found.intersection(_MARKERS)
        and _ignore_text(location) != IGNORE_TEXT
    ):
        raise _refused(
            directory,
            "holds files that are not ww's state; name a new or empty folder",
        )


def prepare_state_directory(root: Path) -> None:
    """Create a moved state folder with the file that has git ignore it."""
    directory = state_directory(root)
    if directory == root / STATE_NAME or (directory / IGNORE_FILE).exists():
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / IGNORE_FILE).write_text(IGNORE_TEXT, encoding="utf-8")
    except OSError as error:
        raise StateError(
            f"cannot prepare the state folder {directory} ({STATE_VARIABLE}): {error}"
        ) from error


def listed_by_git(root: Path) -> bool:
    """Whether git would list a file of a moved state folder as the project's.

    ww's own ignore file prevents that, unless the project tracks files there
    or the folder came with another ``.gitignore``.
    """
    directory = state_directory(root)
    if directory == root / STATE_NAME:
        return False
    options = ("--cached", "--others", "--exclude-standard")
    try:
        result = subprocess.run(
            ["git", "ls-files", *options, "--", str(directory)],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


def left_behind(root: Path) -> Path | None:
    """The default folder, when it holds tasks a moved one leaves unread.

    Said once per moved folder, which records that it was.
    """
    default, directory = root / STATE_NAME, state_directory(root)
    tasks = default / "tasks"
    if directory == default or not tasks.is_dir() or not any(tasks.iterdir()):
        return None
    try:
        (directory / _LEFT_BEHIND_SHOWN).touch(exist_ok=False)
    except OSError:
        return None
    return default


def _ignore_text(directory: Path) -> str | None:
    try:
        return (directory / IGNORE_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _refused(directory: Path, reason: str) -> ConfigurationError:
    return ConfigurationError(
        f"{STATE_VARIABLE}: the state folder {directory} {reason}"
    )
