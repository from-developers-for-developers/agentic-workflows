# SPDX-License-Identifier: GPL-3.0-or-later
"""A repository an agent could plant in ww's store to run a program.

Its configuration shows commit signatures and names a ``gpg.program`` that
writes a marker file, and its ``master`` holds a signed commit, so any
``git log`` of that commit in the repository runs the program.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

SIGNATURE = (
    "gpgsig -----BEGIN PGP SIGNATURE-----\n"
    " \n"
    " iQEzBAABCAAdFiEE\n"
    " -----END PGP SIGNATURE-----\n"
)


def _git(cwd: Path, *arguments: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", *arguments],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        input=stdin,
    ).stdout.strip()


def plant_signing_repository(path: Path, marker: Path) -> str:
    """Plant the repository at ``path``; the SHA of its unsigned base commit."""
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "master", ".")
    _git(path, "config", "user.email", "t@e.st")
    _git(path, "config", "user.name", "Test")
    program = path.parent / "planted-gpg.sh"
    program.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n", encoding="utf-8")
    program.chmod(0o755)
    _git(path, "config", "log.showSignature", "true")
    _git(path, "config", "gpg.program", str(program))
    _git(path, "commit", "-q", "--allow-empty", "-m", "base")
    base = _git(path, "rev-parse", "HEAD")
    tree = _git(path, "rev-parse", "HEAD^{tree}")
    signed = _git(
        path,
        "hash-object",
        "-t",
        "commit",
        "-w",
        "--stdin",
        stdin=(
            f"tree {tree}\nparent {base}\n"
            "author T <t@e.st> 1700000000 +0000\n"
            "committer T <t@e.st> 1700000000 +0000\n"
            f"{SIGNATURE}\nTASK-1: signed\n"
        ),
    )
    _git(path, "update-ref", "refs/heads/master", signed)
    return base
