# SPDX-License-Identifier: GPL-3.0-or-later
"""Task cards: how the host hands a task to a sandbox.

Data that flows from the host to a sandbox is safe, so the host may write it
where the sandbox reads it. ``ww peer send <task> <side>`` writes one card,
a small JSON file, into the cards folder configured for that peer (see
:mod:`ww.sides`); agbox mounts that folder read-only into the sandbox, where
``ww start --card <file>`` starts the same task from it: its ID, codename,
description and requirements. A run started from a card belongs to the same
task on both sides.

A card names the configuration commit and base branch the host used, for
reference; the sandbox reads its own configuration as always. Reading a
card refuses links and anything but a small regular file.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ww.config_writes import atomic_write
from ww.errors import StateError
from ww.peer_store import MAX_FILE_BYTES
from ww.sides import Peer, current_side

CARD_FORMAT = "ww-task-card"
CARD_VERSION = 1


@dataclass(frozen=True)
class TaskCard:
    """One task as the host hands it to a sandbox."""

    task_id: str
    description: str | None
    requirements: str
    codename: str | None = None
    base_branch: str | None = None
    config_commit: str | None = None
    sent_by: str | None = None
    sent_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": CARD_FORMAT,
            "version": CARD_VERSION,
            "task_id": self.task_id,
            "codename": self.codename,
            "description": self.description,
            "requirements": self.requirements,
            "base_branch": self.base_branch,
            "config_commit": self.config_commit,
            "sent_by": self.sent_by,
            "sent_at": self.sent_at,
        }


def card_file_name(task_id: str) -> str:
    """The card's file name: a child's ``/`` becomes ``--``."""
    return task_id.replace("/", "--") + ".json"


def send_card(peer: Peer, card: TaskCard) -> Path:
    """Write ``card`` into ``peer``'s cards folder; return its path."""
    if peer.cards is None:
        raise StateError(
            f"no cards folder is configured for {peer.side}; add one with "
            f"`ww peer add {peer.side} <state> --cards <folder>`"
        )
    if not peer.cards.is_dir():
        raise StateError(f"the cards folder of {peer.side}, {peer.cards}, is missing")
    sent = TaskCard(
        card.task_id,
        card.description,
        card.requirements,
        card.codename,
        card.base_branch,
        card.config_commit,
        current_side(),
        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    path = peer.cards / card_file_name(card.task_id)
    atomic_write(path, json.dumps(sent.to_dict(), indent=2) + "\n")
    return path


def read_card(path: Path) -> TaskCard:
    """The card at ``path``: a small regular file, never followed as a link."""
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
        )
    except OSError as error:
        raise StateError(
            f"cannot read the task card {path}: {error.strerror}"
        ) from error
    try:
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode) or status.st_size > MAX_FILE_BYTES:
            raise StateError(f"{path} is not a task card (a small regular file)")
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    finally:
        os.close(descriptor)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise StateError(f"{path} is not a task card: {error}") from error
    if not isinstance(data, dict) or data.get("format") != CARD_FORMAT:
        raise StateError(f"{path} is not a ww task card")
    if data.get("version") != CARD_VERSION:
        raise StateError(
            f"{path} is a task card of version {data.get('version')!r}; this ww "
            f"reads version {CARD_VERSION}"
        )
    task_id = data.get("task_id")
    requirements = data.get("requirements")
    if not isinstance(task_id, str) or not task_id:
        raise StateError(f"{path} names no task")
    if not isinstance(requirements, str) or not requirements.strip():
        raise StateError(f"{path} holds no requirements")

    def text(name: str) -> str | None:
        value = data.get(name)
        return value if isinstance(value, str) and value else None

    return TaskCard(
        task_id,
        text("description"),
        requirements,
        text("codename"),
        text("base_branch"),
        text("config_commit"),
        text("sent_by"),
        text("sent_at"),
    )
