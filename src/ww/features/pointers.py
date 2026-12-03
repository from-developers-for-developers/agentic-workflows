# SPDX-License-Identifier: GPL-3.0-or-later
"""Pointers from a feature map into the project, and whether they resolve.

A pointer is a project-relative path, a glob (``*``, ``?``, ``[...]`` and
``{a,b}`` alternatives), a directory, or a file path with an anchor after
``#``: a heading of a Markdown file, or a word any other file contains.
Checks read files as text and never parse a language.

Whether a pointer covers a path is decided from the path alone, so a file a
change deleted is still covered by the pointer that named it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

_GLOB = re.compile(r"[*?\[{]")
_BRACES = re.compile(r"\{([^{}]*)\}")
_MARKDOWN = frozenset({".md", ".markdown"})
_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*?)[ \t]*#*[ \t]*$")
# More alternatives than any map needs: ``{a,b}`` groups multiply.
_MAX_PATTERNS = 64


@dataclass(frozen=True)
class Pointer:
    """One place a map points to: ``path`` and an optional ``anchor``."""

    path: str
    anchor: str | None = None

    @classmethod
    def parse(cls, text: str) -> Pointer:
        path, separator, anchor = text.partition("#")
        return cls(path.strip(), anchor.strip() if separator else None)

    @property
    def is_glob(self) -> bool:
        return bool(_GLOB.search(self.path))

    def __str__(self) -> str:
        return self.path if self.anchor is None else f"{self.path}#{self.anchor}"

    def shape_problem(self) -> str | None:
        """What makes this pointer malformed, whatever the project holds."""
        if not self.path:
            return "names no path"
        if self.anchor == "":
            return "has an empty anchor after #"
        if _BRACES.sub("", self.path).count("{") or self.path.count("}") != (
            self.path.count("{")
        ):
            return "has an unbalanced or nested { } group"
        if _pattern_count(self.path) > _MAX_PATTERNS:
            return f"expands to more than {_MAX_PATTERNS} patterns"
        for pattern in _expanded(self.path):
            pure = PurePosixPath(pattern)
            if pure.is_absolute() or ".." in pure.parts:
                return "must be a path inside the project"
            if any("**" in part and part != "**" for part in pure.parts):
                return "uses ** inside a name; write it as its own path segment"
        if self.anchor is not None and (self.is_glob or self.path.endswith("/")):
            return "an anchor needs a single file, not a glob or a directory"
        return None

    def files(self, root: Path) -> tuple[Path, ...]:
        """The existing paths this pointer names under ``root``.

        Nothing for a malformed pointer, and nothing a symbolic link leads
        out of the project to.
        """
        if self.shape_problem() is not None:
            return ()
        inside = root.resolve()
        if not self.is_glob:
            candidates: set[Path] = {root / self.path}
        else:
            candidates = set()
            for pattern in _expanded(self.path):
                try:
                    candidates.update(root.glob(pattern))
                except (ValueError, NotImplementedError, OSError):
                    continue
        return tuple(
            sorted(path for path in candidates if _exists_inside(path, inside))
        )

    def patterns(self) -> tuple[str, ...]:
        """The path with every ``{a,b}`` group expanded: git pathspecs."""
        return _expanded(self.path)

    def covers(self, path: str) -> bool:
        """Whether the project-relative ``path`` is, or lies inside, what this
        pointer names: the file itself, a file in the directory, or a match of
        the glob or of a directory it matches."""
        parts = PurePosixPath(path).parts
        for pattern in self.patterns():
            named = PurePosixPath(pattern).parts
            if not _GLOB.search(pattern):
                if parts[: len(named)] == named:
                    return True
                continue
            if any(_glob_match(named, parts[:end]) for end in range(1, len(parts) + 1)):
                return True
        return False


def pointer_problems(pointer: Pointer, root: Path) -> tuple[str, ...]:
    """Why ``pointer`` does not resolve under ``root``; empty when it does."""
    malformed = pointer.shape_problem()
    if malformed is not None:
        return (malformed,)
    found = pointer.files(root)
    if not found:
        return ("matches no file" if pointer.is_glob else "no such file or directory",)
    if pointer.anchor is None:
        return ()
    target = found[0]
    if not target.is_file():
        return ("an anchor needs a file, and this is a directory",)
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return (f"cannot be read: {error.strerror or error}",)
    if target.suffix.lower() in _MARKDOWN:
        if pointer.anchor not in _headings(text):
            return (f"has no heading {pointer.anchor!r}",)
    elif not _whole_word(pointer.anchor).search(text):
        return (f"does not contain {pointer.anchor!r}",)
    return ()


def _exists_inside(path: Path, root: Path) -> bool:
    try:
        return path.exists() and path.resolve().is_relative_to(root)
    except (OSError, ValueError):
        return False


def _pattern_count(pattern: str) -> int:
    """How many patterns ``pattern``'s ``{a,b}`` groups expand to."""
    count = 1
    for group in _BRACES.findall(pattern):
        count *= group.count(",") + 1
    return count


def _expanded(pattern: str) -> tuple[str, ...]:
    """``pattern`` with each ``{a,b}`` group expanded, for :meth:`Path.glob`."""
    match = _BRACES.search(pattern)
    if match is None:
        return (pattern,)
    return tuple(
        expanded
        for option in match.group(1).split(",")
        for expanded in _expanded(
            pattern[: match.start()] + option + pattern[match.end() :]
        )
    )


def _glob_match(pattern: tuple[str, ...], parts: tuple[str, ...]) -> bool:
    """Whether path ``parts`` match glob ``pattern`` segment by segment, ``**``
    standing for any number of segments."""
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return any(
            _glob_match(pattern[1:], parts[skip:]) for skip in range(len(parts) + 1)
        )
    return (
        bool(parts)
        and fnmatchcase(parts[0], pattern[0])
        and _glob_match(pattern[1:], parts[1:])
    )


def _headings(text: str) -> frozenset[str]:
    """The text of every ATX heading in a Markdown document."""
    return frozenset(
        found.group(1)
        for line in text.splitlines()
        if (found := _HEADING.match(line)) is not None
    )


def _whole_word(name: str) -> re.Pattern[str]:
    """``name`` not run into a longer identifier on either side."""
    return re.compile(rf"(?<![\w]){re.escape(name)}(?![\w])")
