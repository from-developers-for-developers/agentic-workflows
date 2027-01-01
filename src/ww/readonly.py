# SPDX-License-Identifier: GPL-3.0-or-later
"""What a ``readonly`` run compares to say the repository was left as it was.

A snapshot holds every tracked and untracked file by content, every ignored
file by metadata only (its contents are never read, so no secret reaches
git's object store, ww's state or a message), and the git state: ``HEAD``, the
current branch, local branches, tags, the stash, the index, ``config`` and the
hooks. Remote-tracking refs, branches checked out in another worktree, nested
repositories and ww's own files are not part of it; neither are files matching
the workflow's ``readonly.except`` globs, which never cover git state.
"""

from __future__ import annotations

import hashlib
import json
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ww.changes import git_output, glob_matcher, take_mark
from ww.config_files import (
    LOCAL_SETTINGS_FILE,
    RULE_AUTOMATION_FILE,
    SETTINGS_FILE,
    WORKFLOWS_FILE,
)
from ww.config_writes import atomic_write
from ww.errors import StateError
from ww.state_directory import state_directory

_WW_FILES = frozenset(
    {
        "ww",
        WORKFLOWS_FILE,
        SETTINGS_FILE,
        LOCAL_SETTINGS_FILE,
        "ww.local.yaml",
        "ww-setup.local.yaml",
        "WW_AGENT_INSTRUCTIONS.md",
        RULE_AUTOMATION_FILE,
    }
)
# The skills ww installs into an agent's directory.
_WW_SKILLS = ("**/skills/ww/**", "**/skills/ww-*/**", "**/skills/noww/**")
_SHOWN = 20

Entries = dict[str, str]


@dataclass(frozen=True)
class Snapshot:
    """One repository as a readonly run sees it; paths are from its top."""

    files: Entries
    ignored: Entries
    index: Entries
    refs: Entries
    hooks: Entries
    head: str
    branch: str
    stash: str
    config: str
    # Branches another worktree has checked out, whose moves are not ours.
    elsewhere: tuple[str, ...] = field(default=())

    def to_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Snapshot:
        return cls(**{**data, "elsewhere": tuple(data.get("elsewhere", ()))})


def take_snapshot(
    workdir: Path,
    ww_roots: tuple[Path, ...],
    exceptions: tuple[str, ...] = (),
    worktree_dirs: tuple[Path, ...] = (),
) -> Snapshot:
    """The snapshot of the repository holding ``workdir``.

    ``ww_roots`` are the directories ww keeps files of its own in, and
    ``worktree_dirs`` those it makes worktrees in; neither counts.

    Raises :class:`StateError` when it cannot be taken, for instance without
    git: a readonly run never passes unchecked.
    """
    top = Path(_required(workdir, "rev-parse", "--show-toplevel").strip())
    exempt = _exemption(top, ww_roots, worktree_dirs)

    excepted = glob_matcher(exceptions)

    def compared(name: str) -> bool:
        """Whether the file ``name`` counts: neither ww's nor excepted."""
        return not (exempt(name) or excepted(name))

    tree = take_mark(top)
    if tree is None:
        raise _unavailable(workdir, "git could not record its files")
    files: Entries = {}
    for record in _records(top, "ls-tree", "-r", "-z", "--full-tree", tree):
        details, _, name = record.partition("\t")
        mode, kind, digest = details.split()
        if kind == "blob" and compared(name):
            files[name] = f"{mode} {digest}"
    ignored: Entries = {}
    for name in _records(
        top, "ls-files", "-z", "--others", "--ignored", "--exclude-standard"
    ):
        # A trailing slash is a nested repository, which git does not list.
        if (
            not name.endswith("/")
            and compared(name)
            and (found := _metadata(top / name))
        ):
            ignored[name] = found
    index: Entries = {}
    for record in _records(top, "ls-files", "-s", "-z"):
        details, _, name = record.partition("\t")
        index[name] = f"{index.get(name, '')}{details};"
    refs: Entries = {}
    for line in _required(
        top,
        "for-each-ref",
        "--format=%(refname) %(objectname)",
        "refs/heads",
        "refs/tags",
    ).splitlines():
        name, _, digest = line.partition(" ")
        refs[name] = digest
    common = (top / _required(top, "rev-parse", "--git-common-dir").strip()).resolve()
    own = (top / _required(top, "rev-parse", "--git-dir").strip()).resolve()
    hooks_dir = common / "hooks"
    hooks = {
        path.name: f"{_mode(path)} {_digest(path)}"
        for path in (sorted(hooks_dir.iterdir()) if hooks_dir.is_dir() else ())
    }
    return Snapshot(
        files=files,
        ignored=ignored,
        # Git state: ``except`` never covers it.
        index={name: entry for name, entry in index.items() if not exempt(name)},
        refs=refs,
        hooks=hooks,
        head=(
            git_output(top, "rev-parse", "--verify", "--quiet", "HEAD") or ""
        ).strip(),
        branch=(git_output(top, "symbolic-ref", "--quiet", "HEAD") or "").strip(),
        stash=(git_output(top, "stash", "list", "--format=%H") or "").strip(),
        config=_digest(common / "config") + _digest(own / "config.worktree"),
        elsewhere=_branches_elsewhere(top),
    )


def differences(before: Snapshot, after: Snapshot) -> tuple[str, ...]:
    """What changed between two snapshots, as lines naming paths and refs.

    Never a file's contents.
    """
    found: list[str] = []
    if before.head != after.head:
        found.append("HEAD moved (a commit, reset or checkout)")
    if before.branch != after.branch:
        found.append(
            f"the current branch changed from {before.branch or 'a detached HEAD'} "
            f"to {after.branch or 'a detached HEAD'}"
        )
    elsewhere = {*before.elsewhere, *after.elsewhere} - {before.branch, after.branch}
    for ref in _changed(before.refs, after.refs):
        if ref not in elsewhere:
            found.append(f"ref {ref}")
    if before.stash != after.stash:
        found.append("the stash")
    if before.config != after.config:
        found.append("the git config")
    found.extend(f"git hook {name}" for name in _changed(before.hooks, after.hooks))
    staged = _changed(before.index, after.index)
    found.extend(f"index entry {name}" for name in staged)
    paths = set(_changed(before.files, after.files))
    paths.update(_changed(before.ignored, after.ignored))
    found.extend(f"file {name}" for name in sorted(paths))
    return tuple(found)


def described(found: tuple[str, ...]) -> str:
    """``found`` as one list, its tail counted rather than printed."""
    shown = ", ".join(found[:_SHOWN])
    if len(found) > _SHOWN:
        shown += f" and {len(found) - _SHOWN} more"
    return shown


def _changed(before: Entries, after: Entries) -> list[str]:
    return sorted(
        name for name in {*before, *after} if before.get(name) != after.get(name)
    )


def _exemption(
    top: Path, ww_roots: tuple[Path, ...], worktree_dirs: tuple[Path, ...]
) -> Callable[[str], bool]:
    """Whether a path from ``top`` is one of ww's own, which never counts."""

    def within(directory: Path) -> str | None:
        try:
            relative = directory.resolve().relative_to(top.resolve()).as_posix()
        except ValueError:
            return None
        return "" if relative == "." else f"{relative}/"

    own = {
        f"{prefix}{name}"
        for prefix in map(within, ww_roots)
        if prefix is not None
        for name in _WW_FILES
    }
    # A worktree directory that is the repository itself would hide it all.
    directories = tuple(filter(None, map(within, worktree_dirs)))

    skill = glob_matcher(_WW_SKILLS)

    def exempt(name: str) -> bool:
        return (
            name in own
            or ".ww" in name.split("/")[:-1]
            or name.startswith(directories)
            or skill(name)
        )

    return exempt


def _branches_elsewhere(top: Path) -> tuple[str, ...]:
    branches: list[str] = []
    here = top.resolve()
    current: Path | None = None
    for line in _required(top, "worktree", "list", "--porcelain").splitlines():
        key, _, value = line.partition(" ")
        if key == "worktree":
            current = Path(value).resolve()
        elif key == "branch" and current != here:
            branches.append(value)
    return tuple(sorted(branches))


def _metadata(path: Path) -> str | None:
    try:
        details = path.lstat()
        target = path.readlink() if stat.S_ISLNK(details.st_mode) else ""
    except FileNotFoundError:
        return None
    return f"{details.st_mode:o} {details.st_size} {details.st_mtime_ns} {target}"


def _mode(path: Path) -> str:
    return f"{path.lstat().st_mode:o}"


def _digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (FileNotFoundError, IsADirectoryError):
        return "-"


def _records(workdir: Path, *arguments: str) -> list[str]:
    return [part for part in _required(workdir, *arguments).split("\0") if part]


def _required(workdir: Path, *arguments: str) -> str:
    output = git_output(workdir, *arguments)
    if output is None:
        raise _unavailable(workdir, f"`git {arguments[0]}` failed")
    return output


def _unavailable(workdir: Path, reason: str) -> StateError:
    return StateError(
        f"a readonly run needs a git repository to show it left {workdir} as it "
        f"was: {reason}"
    )


def baseline_path(root: Path, task_id: str, run_id: str) -> Path:
    """Where ww keeps the snapshot a readonly run is compared with."""
    return state_directory(root) / "readonly" / task_id / f"{run_id}.json"


def write_baselines(path: Path, snapshots: dict[str, Snapshot]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {name: snapshot.to_dict() for name, snapshot in snapshots.items()}
    atomic_write(path, json.dumps(data))


def read_baselines(path: Path) -> dict[str, Snapshot]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {name: Snapshot.from_dict(entry) for name, entry in data.items()}
    except (OSError, ValueError, TypeError, AttributeError) as error:
        raise StateError(
            f"the readonly run's repository snapshot cannot be read: {path}: {error}"
        ) from error


def holds_repository(workdir: Path) -> bool:
    """Whether git holds ``workdir``."""
    return workdir.is_dir() and git_output(workdir, "rev-parse") is not None


def repository_of(workdir: Path) -> str:
    """The top of the repository holding ``workdir``."""
    return _required(workdir, "rev-parse", "--show-toplevel").strip()
