# SPDX-License-Identifier: GPL-3.0-or-later
"""Which ref a configured branch name stands for.

``config_ref`` and the ww/git base branches name branches, usually bare, as
``dev``. Git resolves a bare name trying ``refs/tags/<name>`` before
``refs/heads/<name>``, so a tag named like the branch, which a plain fetch
from another repository brings along, would stand in for it: the host would
read its configuration and start its task branches from that tag's commit.
A bare name therefore means the local branch whenever one exists, and a full
ref name, ``refs/...``, is taken as written. Otherwise the name resolves as
before, unless peers are configured (see :mod:`ww.sides`): then a bare name
means the local branch only.
"""

from __future__ import annotations

from collections.abc import Callable

from ww.errors import ConfigurationError

FULL_REF_PREFIX = "refs/"


def branch_ref(
    name: str, branch_exists: Callable[[str], bool], *, strict: bool
) -> str | None:
    """The ref ``name`` stands for, or ``None`` when ``strict`` finds no branch.

    ``branch_exists`` answers whether a full ref such as ``refs/heads/dev``
    exists.
    """
    if name.startswith(FULL_REF_PREFIX):
        return name
    local = f"refs/heads/{name}"
    if branch_exists(local):
        return local
    return None if strict else name


def strict_branch_error(name: str, what: str) -> ConfigurationError:
    """The error for a bare ``name`` that names no local branch with peers set."""
    return ConfigurationError(
        f"{what} {name!r} names no local branch (refs/heads/{name}); with "
        "peers configured, ww reads a bare branch name as a local branch only, "
        "never as a tag or remote ref. Create the branch, or name the ref in "
        "full, such as refs/remotes/origin/" + name
    )
