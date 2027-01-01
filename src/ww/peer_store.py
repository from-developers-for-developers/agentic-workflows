# SPDX-License-Identifier: GPL-3.0-or-later
"""Read another side's state store, and nothing more: the one way into a peer.

A peer store is written by another side, such as an agbox sandbox, so
everything in it is untrusted: its files may be links to the host's own
files, pipes that block a reader, devices, huge, malformed, or named twice
in different letter case. :class:`PeerStore` is the only code that opens a
peer store, and it never opens anything for writing. It walks every path
component from the store's root with ``O_NOFOLLOW`` relative to the
directory it already holds, so a link anywhere on the way is refused rather
than followed; it reads regular files only, checked before and after
opening; it caps the size of a file, the entries of a directory and the
files one reader opens; and it refuses a directory in which two names
differ only in letter case, along every path it walks. Whatever it refuses,
and anything that does not parse, is :class:`Unreadable`: a reason to show,
never an error that stops the command reading it.

What it returns is data written by another side, never instructions or
configuration for this one.
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ww.errors import WwError
from ww.sides import Peer

# The largest file a peer may hand this side.
MAX_FILE_BYTES = 8 * 1024 * 1024
# The most entries one directory of a peer may hold.
MAX_DIRECTORY_ENTRIES = 10_000
# The most files one reader opens, so a peer cannot make a command read
# without end.
MAX_FILES_READ = 50_000

_DIRECTORY_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
_FILE_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_CLOEXEC", 0)
)


class PeerUnreadableError(WwError):
    """A peer's file or directory this side refuses to read, with why."""


@dataclass(frozen=True)
class Unreadable:
    """What a peer holds that could not be read safely, and why."""

    reason: str


@dataclass(frozen=True)
class PeerEntry:
    """One readable entry of a peer's directory."""

    name: str
    kind: Literal["file", "directory"]


class PeerStore:
    """Read-only access to one peer's state store."""

    def __init__(self, peer: Peer) -> None:
        self.peer = peer
        self._files_read = 0
        # Each directory's checked names, listed once per reader.
        self._listings: dict[tuple[str, ...], list[str]] = {}

    @property
    def side(self) -> str:
        return self.peer.side

    def read_bytes(self, *parts: str) -> bytes:
        """The content of the regular file at ``parts`` under the store."""
        *directories, name = _checked(parts)
        with self._directory(directories) as directory:
            return self._read(directory, name, parts)

    def read_text(self, *parts: str) -> str:
        """The file at ``parts`` as UTF-8 text, without control characters."""
        try:
            return _printable(self.read_bytes(*parts).decode("utf-8"))
        except UnicodeDecodeError as error:
            raise PeerUnreadableError(f"{_shown(parts)} is not UTF-8 text") from error

    def read_json(self, *parts: str) -> Any:
        """The JSON value the file at ``parts`` holds, its strings printable."""
        try:
            return _printable_values(json.loads(self.read_text(*parts)))
        except (ValueError, RecursionError) as error:
            raise PeerUnreadableError(f"{_shown(parts)} is not valid JSON") from error

    def read_json_lines(self, *parts: str) -> list[dict[str, Any]]:
        """The JSON objects of a file holding one a line, strings printable.

        A line that is not a JSON object is skipped, as in this side's files.
        """
        found = []
        for line in self.read_text(*parts).splitlines():
            try:
                value = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(value, dict):
                found.append(_printable_values(value))
        return found

    def location(self, *parts: str) -> Path:
        """Where the entry at ``parts`` is, to name it to the operator only."""
        return self.peer.store_path.joinpath(*_names(parts))

    def load_json(self, *parts: str) -> Any:
        """The JSON value at ``parts``, or :class:`Unreadable` with why."""
        try:
            return self.read_json(*parts)
        except PeerUnreadableError as error:
            return Unreadable(str(error))

    def entries(self, *parts: str) -> tuple[PeerEntry, ...]:
        """The files and directories of the directory at ``parts``, by name.

        Links, pipes, devices and sockets are left out: they are never read.
        So are names holding control characters, which would reach a terminal.
        """
        with self._directory(_names(parts)) as directory:
            names = self._listing(directory, parts)
            found: list[PeerEntry] = []
            for name in names:
                if _CONTROL.search(name):
                    continue
                try:
                    status = os.stat(name, dir_fd=directory, follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(status.st_mode):
                    found.append(PeerEntry(name, "file"))
                elif stat.S_ISDIR(status.st_mode):
                    found.append(PeerEntry(name, "directory"))
            return tuple(found)

    @contextmanager
    def _directory(self, parts: tuple[str, ...] | list[str]) -> Iterator[int]:
        """Hold the directory at ``parts``, reached without following a link."""
        _require_safe_platform()
        try:
            descriptor = os.open(
                os.path.realpath(self.peer.store_path), _DIRECTORY_FLAGS
            )
        except OSError as error:
            raise PeerUnreadableError(
                f"the state of {self.side} at {self.peer.store_path} cannot be "
                f"opened: {error.strerror or error}"
            ) from error
        try:
            walked: list[str] = []
            for part in parts:
                walked.append(part)
                self._listing(descriptor, walked[:-1])
                try:
                    child = os.open(part, _DIRECTORY_FLAGS, dir_fd=descriptor)
                except OSError as error:
                    raise PeerUnreadableError(
                        f"{_shown(walked)} is not a directory this side reads "
                        f"(a link or missing): {error.strerror or error}"
                    ) from error
                os.close(descriptor)
                descriptor = child
            yield descriptor
        finally:
            os.close(descriptor)

    def _listing(self, directory: int, parts: tuple[str, ...] | list[str]) -> list[str]:
        """The directory's names, checked once per reader (see :func:`_listing`)."""
        key = tuple(parts)
        if key not in self._listings:
            self._listings[key] = _listing(directory, parts)
        return self._listings[key]

    def _read(self, directory: int, name: str, parts: tuple[str, ...]) -> bytes:
        self._files_read += 1
        if self._files_read > MAX_FILES_READ:
            raise PeerUnreadableError(
                f"reading {self.side} stopped after {MAX_FILES_READ} files"
            )
        self._listing(directory, parts[:-1])
        try:
            before = os.stat(name, dir_fd=directory, follow_symlinks=False)
        except OSError as error:
            raise PeerUnreadableError(
                f"{_shown(parts)} cannot be read: {error.strerror or error}"
            ) from error
        _require_regular(before, parts)
        try:
            descriptor = os.open(name, _FILE_FLAGS, dir_fd=directory)
        except OSError as error:
            raise PeerUnreadableError(
                f"{_shown(parts)} cannot be opened: {error.strerror or error}"
            ) from error
        try:
            opened = os.fstat(descriptor)
            _require_regular(opened, parts)
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise PeerUnreadableError(
                    f"{_shown(parts)} changed while it was opened"
                )
            if opened.st_size > MAX_FILE_BYTES:
                raise PeerUnreadableError(_too_large(parts))
            chunks: list[bytes] = []
            size = 0
            while chunk := os.read(descriptor, 1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise PeerUnreadableError(_too_large(parts))
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            os.close(descriptor)


def _checked(parts: tuple[str, ...]) -> tuple[str, ...]:
    """A file's ``parts``: at least one plain name (see :func:`_names`)."""
    if not parts:
        raise PeerUnreadableError("a path inside the peer store is needed")
    return _names(parts)


# Characters a terminal acts on rather than shows: C0 controls but tab and
# newline, DEL and C1 controls. A peer's text could otherwise move the
# cursor, hide ww's own lines or set the clipboard.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def printable(text: str) -> str:
    """``text`` without control characters, for what was decoded after reading."""
    return _printable(text)


def _printable(text: str) -> str:
    return _CONTROL.sub("", text)


def _printable_values(value: Any) -> Any:
    """``value`` with every string in it, keys included, printable."""
    if isinstance(value, str):
        return _printable(value)
    if isinstance(value, list):
        return [_printable_values(item) for item in value]
    if isinstance(value, dict):
        return {_printable(key): _printable_values(item) for key, item in value.items()}
    return value


def _names(parts: tuple[str, ...]) -> tuple[str, ...]:
    """``parts`` as plain names: no separators, no ``.`` or ``..``, none empty.

    No parts at all name the store itself.
    """
    for part in parts:
        if (
            not part
            or part in {".", ".."}
            or "/" in part
            or "\0" in part
            or (os.altsep is not None and os.altsep in part)
        ):
            raise PeerUnreadableError(f"{part!r} is not a name inside a peer store")
    return parts


def _listing(directory: int, parts: tuple[str, ...] | list[str]) -> list[str]:
    """The names a peer directory holds, refused when too many or twinned."""
    try:
        names = sorted(os.listdir(directory))
    except OSError as error:
        raise PeerUnreadableError(
            f"{_shown(parts) or 'the store'} cannot be listed: "
            f"{error.strerror or error}"
        ) from error
    if len(names) > MAX_DIRECTORY_ENTRIES:
        raise PeerUnreadableError(
            f"{_shown(parts) or 'the store'} holds more than "
            f"{MAX_DIRECTORY_ENTRIES} entries"
        )
    folded: dict[str, str] = {}
    for name in names:
        twin = folded.setdefault(name.casefold(), name)
        if twin != name:
            raise PeerUnreadableError(
                f"{_shown(parts) or 'the store'} holds {twin!r} and {name!r}, "
                "names that differ only in letter case"
            )
    return names


def _require_regular(status: os.stat_result, parts: tuple[str, ...]) -> None:
    if not stat.S_ISREG(status.st_mode):
        raise PeerUnreadableError(
            f"{_shown(parts)} is not a regular file (a link, pipe, device or "
            "directory), so it is not read"
        )


def _require_safe_platform() -> None:
    """Refuse where a peer cannot be walked without following links."""
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise PeerUnreadableError(
            "this platform cannot open files without following links, so a "
            "peer store is not read here"
        )


def _too_large(parts: tuple[str, ...]) -> str:
    return f"{_shown(parts)} is larger than {MAX_FILE_BYTES} bytes"


def _shown(parts: tuple[str, ...] | list[str]) -> str:
    return "/".join(parts)
