# SPDX-License-Identifier: GPL-3.0-or-later
"""``ww peer``: the other sides' state stores this checkout may read.

``add`` and ``remove`` edit ``peers`` in ``ww.local.json``, the only file
that may hold it (see :mod:`ww.sides`), keeping every other key as it is;
``list`` shows them, and ``send`` writes a task card into a peer's cards
folder (see :mod:`ww.task_cards`). Nothing here opens a peer's store.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ww.config_files import LOCAL_SETTINGS_FILE
from ww.config_writes import atomic_write
from ww.direct_work import recorded_branch
from ww.errors import ConfigurationError, StateError
from ww.extensions import ExtensionStore
from ww.service import WorkflowService
from ww.sides import (
    PEERS_KEY,
    Peer,
    check_store_location,
    configured_peers,
    current_side,
    parse_peers,
    side_slug,
    validate_side,
)
from ww.storage import Storage
from ww.task_cards import TaskCard, send_card
from ww.task_descriptions import task_description


def run_peer_command(
    storage: Storage, service: WorkflowService, args: argparse.Namespace
) -> str:
    """Carry out ``ww peer add``, ``list``, ``remove`` or ``send``."""
    if args.peer_action == "list":
        return _listing(configured_peers(storage.root), args.json_output)
    if args.peer_action == "send":
        return _send(storage, service, args.task_id, args.side)
    with storage.lock_project():
        path = storage.root / LOCAL_SETTINGS_FILE
        raw = _read(path)
        peers = list(configured_peers(storage.root))
        if args.peer_action == "add":
            peer = _new_peer(storage, args.side, args.state, args.cards, peers)
            peers.append(peer)
            text = (
                f"ww now reads the state of {peer.side} at {peer.store_path}, "
                "and never writes it.\n"
            )
        else:
            side = validate_side(args.side, "the side")
            kept = [peer for peer in peers if side not in {peer.side, peer.slug}]
            if len(kept) == len(peers):
                raise StateError(f"no peer {side!r} is configured")
            peers = kept
            text = f"ww no longer reads the state of {side}.\n"
        if peers:
            raw[PEERS_KEY] = [_entry(peer) for peer in peers]
        else:
            raw.pop(PEERS_KEY, None)
        parse_peers(raw.get(PEERS_KEY), LOCAL_SETTINGS_FILE)
        atomic_write(path, json.dumps(raw, indent=2) + "\n")
    if args.json_output:
        return _listing(tuple(peers), True)
    return text


def _entry(peer: Peer) -> dict[str, str]:
    entry = {"side": peer.side, "state": str(peer.store_path)}
    if peer.cards is not None:
        entry["cards"] = str(peer.cards)
    return entry


def _send(storage: Storage, service: WorkflowService, task_id: str, side: str) -> str:
    """Write a card for ``task_id`` into the cards folder of ``side``."""
    peer = next(
        (
            each
            for each in configured_peers(storage.root)
            if side in {each.side, each.slug}
        ),
        None,
    )
    if peer is None:
        raise StateError(f"no peer {side!r} is configured")
    requirements = service.requirements(task_id).text
    if not requirements:
        raise StateError(f"{task_id} has no recorded requirements to send")
    runs, _, _ = storage.task_persistence.read_task_record(task_id)
    branch = recorded_branch(ExtensionStore(storage.root, "ww/git"), task_id)
    base = branch.get("base") if branch else None
    card = TaskCard(
        task_id,
        task_description(run.state.description for run in runs),
        requirements,
        storage.task_persistence.read_codename(task_id),
        base if isinstance(base, str) else None,
        runs[-1].state.config_commit if runs else None,
    )
    path = send_card(peer, card)
    return f"Sent {task_id} to {peer.side}: {path}\n"


def _new_peer(
    storage: Storage,
    side_text: str,
    state: Path,
    cards: Path | None,
    peers: list[Peer],
) -> Peer:
    side = validate_side(side_text, "the side")
    if side == current_side():
        raise ConfigurationError(f"{side!r} is this side, not a peer")
    if any(
        side in {peer.side, peer.slug} or side_slug(side) == peer.slug for peer in peers
    ):
        raise ConfigurationError(f"a peer {side!r} is already configured")
    location = state.expanduser().absolute()
    if not location.is_dir():
        raise ConfigurationError(f"{location} is not a directory")
    check_store_location(location, storage.runtime_path.resolve())
    folder = None
    if cards is not None:
        folder = cards.expanduser().absolute()
        if not folder.is_dir():
            raise ConfigurationError(f"{folder} is not a directory")
        check_store_location(folder, storage.runtime_path.resolve())
    return Peer(side, location, folder)


def _read(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigurationError(f"invalid {path}: {error}") from error
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{path} must contain a JSON object")
    return raw


def _listing(peers: tuple[Peer, ...], as_json: bool) -> str:
    if as_json:
        return (
            json.dumps(
                {
                    "side": current_side(),
                    "peers": [
                        {
                            "side": peer.side,
                            "slug": peer.slug,
                            "state": str(peer.store_path),
                        }
                        for peer in peers
                    ],
                },
                indent=2,
            )
            + "\n"
        )
    if not peers:
        return f"No peers are configured in {LOCAL_SETTINGS_FILE}.\n"
    lines = [f"This side: {current_side()}", "", "Peers (read-only):"]
    lines.extend(f"- {peer.side} ({peer.slug}): {peer.store_path}" for peer in peers)
    return "\n".join(lines) + "\n"
