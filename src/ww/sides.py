# SPDX-License-Identifier: GPL-3.0-or-later
"""Sides: the host and the sandboxes whose ww state a checkout may read.

A side is one place ww runs for a project: the operator's machine, the host,
or a sandbox such as an agbox container working in its own clone. Each side
keeps its own state store, the ``.ww`` it sees, and only that side writes
it. Nothing a sandbox writes may decide what ww runs on the host, so the
host never shares a writable store with a sandbox; it may only read a
sandbox's store, a *peer*, through :mod:`ww.peer_store`.

A side is named by its id: ``host`` by default, or the value of
``WW_SIDE``, which a sandbox sets (``agbox:<project>``). Each store records
the id of the side that created it, once, in ``.ww/side.json``.

The peers a checkout may read are listed in ``peers`` in ``ww.local.json``
and nowhere else: that file lies in the operator's checkout, which a
sandbox in its own clone cannot reach, while ``ww.json`` and the user file
reach a checkout through commits and other projects. With no peers, ww
behaves as it always did.

```json
{"peers": [{"side": "agbox:shop", "state": "/home/me/.agbox/shop/ww",
            "cards": "/home/me/.agbox/shop/cards"}]}
```

``cards``, optional, is the folder ``ww peer send`` writes task cards to
for that side, which agbox mounts read-only into the sandbox.

A task or run another side holds is named ``<side>/<task>``; every command
here that acts on a task refuses such a reference.

``sandbox`` in ``ww.local.json`` says this checkout is still shared with a
sandbox that writes its files, ``.ww`` included (agbox's shared mode):
``"shared"``, or ``{"mode": "shared", "refuse_actions": true}``. Every
command then warns, and with ``refuse_actions`` the commands that run
handlers, hooks or checks are refused.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ww.config_files import (
    LOCAL_SETTINGS_FILE,
    configuration_file_exists,
    read_configuration_file,
    user_directory,
)
from ww.config_writes import atomic_write
from ww.errors import ConfigurationError
from ww.state_directory import state_directory

SIDE_VARIABLE = "WW_SIDE"
SANDBOX_KEY = "sandbox"
HOST_SIDE = "host"
# The file inside a store naming the side that created it.
SIDE_RECORD = "side.json"
PEERS_KEY = "peers"
# A side id: letters, digits, dots, dashes, underscores and colons, such as
# "host" or "agbox:shop". No slash: references join side and task with one.
_SIDE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
# What a slug keeps; everything else becomes a dash.
_SLUG_UNSAFE = re.compile(r"[^a-z0-9._-]+")


@dataclass(frozen=True)
class Peer:
    """Another side's state store that ww may read, never write.

    ``store_path`` is read only through :class:`ww.peer_store.PeerStore`.
    """

    side: str
    store_path: Path
    # Where ``ww peer send`` writes task cards for this side, if anywhere.
    cards: Path | None = None

    @property
    def slug(self) -> str:
        return side_slug(self.side)


def validate_side(value: object, context: str) -> str:
    """``value`` as a side id, or a :class:`ConfigurationError` naming ``context``."""
    if not isinstance(value, str) or not _SIDE.fullmatch(value.strip()):
        raise ConfigurationError(
            f"{context} must be a side id: up to 64 letters, digits, dots, "
            "dashes, underscores or colons, starting with a letter or digit, "
            'such as "host" or "agbox:shop"'
        )
    return value.strip()


def side_slug(side: str) -> str:
    """``side`` in a form safe for Git ref names and every filesystem.

    Lower case, since a case-insensitive filesystem cannot tell two cases
    apart; every other character than a letter, digit, dot, dash or
    underscore becomes a dash, and no dot or dash leads, trails or repeats
    in a way Git refuses (``agbox:Shop`` becomes ``agbox-shop``).
    """
    slug = _SLUG_UNSAFE.sub("-", side.lower())
    slug = re.sub(r"\.{2,}", ".", slug)
    slug = re.sub(r"-{2,}", "-", slug).strip(".-")
    if slug.endswith(".lock"):
        slug = slug.removesuffix(".lock") + "-lock"
    return slug or "side"


def current_side() -> str:
    """The side this process runs on: ``WW_SIDE``, else the host."""
    configured = os.environ.get(SIDE_VARIABLE)
    if configured is None or not configured.strip():
        return HOST_SIDE
    return validate_side(configured, SIDE_VARIABLE)


def parse_peers(data: Any, path: str) -> tuple[Peer, ...]:
    """The ``peers`` list of a settings file, validated."""
    if data is None:
        return ()
    if not isinstance(data, list):
        raise ConfigurationError(f"{path}.{PEERS_KEY} must be a list")
    peers: list[Peer] = []
    for index, item in enumerate(data):
        context = f"{path}.{PEERS_KEY}[{index}]"
        if not isinstance(item, dict):
            raise ConfigurationError(f"{context} must be an object")
        unknown = set(item) - {"side", "state", "cards"}
        if unknown:
            raise ConfigurationError(
                f"{context} has unknown key(s): {', '.join(sorted(unknown))}"
            )
        side = validate_side(item.get("side"), f"{context}.side")
        location = item.get("state")
        if not isinstance(location, str) or not location.strip():
            raise ConfigurationError(f"{context}.state must be a path")
        store = Path(location.strip()).expanduser()
        if not store.is_absolute():
            raise ConfigurationError(f"{context}.state must be an absolute path")
        cards_value = item.get("cards")
        cards = None
        if cards_value is not None:
            if not isinstance(cards_value, str) or not cards_value.strip():
                raise ConfigurationError(f"{context}.cards must be a path")
            cards = Path(cards_value.strip()).expanduser()
            if not cards.is_absolute():
                raise ConfigurationError(f"{context}.cards must be an absolute path")
        for earlier in peers:
            if earlier.side == side or earlier.slug == side_slug(side):
                raise ConfigurationError(
                    f"{path}.{PEERS_KEY} lists side {side!r} twice "
                    f"(its slug {side_slug(side)!r} must be unique too)"
                )
        peers.append(Peer(side, store, cards))
    return tuple(peers)


@dataclass(frozen=True)
class SharedMode:
    """``sandbox`` in ``ww.local.json``: this checkout is shared with a sandbox."""

    refuse_actions: bool = False


def parse_sandbox(data: Any, path: str) -> SharedMode | None:
    """The ``sandbox`` setting of a settings file, validated."""
    if data is None:
        return None
    if data == "shared":
        return SharedMode()
    if isinstance(data, dict) and data.get("mode") == "shared":
        unknown = set(data) - {"mode", "refuse_actions"}
        refuse = data.get("refuse_actions", False)
        if not unknown and isinstance(refuse, bool):
            return SharedMode(refuse)
    raise ConfigurationError(
        f'{path}.{SANDBOX_KEY} must be "shared" or {{"mode": "shared", '
        '"refuse_actions": true|false}'
    )


def _local_settings(root: Path) -> dict[str, Any]:
    path = root / LOCAL_SETTINGS_FILE
    if not configuration_file_exists(path):
        return {}
    try:
        raw = json.loads(read_configuration_file(path))
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigurationError(f"invalid {path}: {error}") from error
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{path} must contain a JSON object")
    return raw


# Checkouts this user's ww saw shared with a sandbox, kept outside every
# checkout: the sandbox can rewrite ``ww.local.json``, but not this file.
SHARED_CHECKOUTS_FILE = "shared-checkouts.json"


def shared_mode(root: Path) -> SharedMode | None:
    """Whether the checkout at ``root`` is shared with a sandbox.

    ``ww.local.json`` says so, and ww remembers it in the user's own
    configuration directory: removing the setting from the checkout, which
    the sandbox can write, changes nothing, and only ``ww peer isolate``
    (:func:`forget_shared`) ends it. Refusing actions, once set, stays set.
    """
    local = parse_sandbox(_local_settings(root).get(SANDBOX_KEY), LOCAL_SETTINGS_FILE)
    key = str(root.resolve())
    checkouts = _shared_checkouts()
    remembered = checkouts.get(key)
    recorded = (
        SharedMode(remembered.get("refuse_actions") is True)
        if isinstance(remembered, dict)
        else None
    )
    if local is None:
        return recorded
    mode = SharedMode(
        local.refuse_actions or bool(recorded and recorded.refuse_actions)
    )
    if mode != recorded and current_side() == HOST_SIDE:
        checkouts[key] = {"refuse_actions": mode.refuse_actions}
        _write_shared_checkouts(checkouts)
    return mode


def forget_shared(root: Path) -> None:
    """Stop treating the checkout at ``root`` as shared: ``ww peer isolate``."""
    checkouts = _shared_checkouts()
    if checkouts.pop(str(root.resolve()), None) is not None:
        _write_shared_checkouts(checkouts)


def _shared_checkouts() -> dict[str, Any]:
    path = user_directory() / SHARED_CHECKOUTS_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigurationError(f"invalid {path}: {error}") from error
    checkouts = raw.get("checkouts") if isinstance(raw, dict) else None
    if not isinstance(checkouts, dict):
        raise ConfigurationError(f"{path} must hold a checkouts object")
    return checkouts


def _write_shared_checkouts(checkouts: dict[str, Any]) -> None:
    path = user_directory() / SHARED_CHECKOUTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps({"checkouts": checkouts}, indent=2) + "\n")


def shared_warning(mode: SharedMode) -> str:
    """What every command says while the checkout is shared with a sandbox."""
    text = (
        f"this checkout is shared with a sandbox ({LOCAL_SETTINGS_FILE}: "
        f"{SANDBOX_KEY}): its files, .ww included, can be written by the "
        "sandbox, and ww runs what they say"
    )
    if mode.refuse_actions:
        text += "; commands that run handlers, hooks or checks are refused"
    return text


def configured_peers(root: Path) -> tuple[Peer, ...]:
    """The peers the checkout at ``root`` may read, from ``ww.local.json`` alone.

    A peer must be another side than this one, and its store must not be
    this checkout's own ``.ww``, lie inside it or hold it, so nothing that
    maintains this store ever touches a peer's.
    """
    raw = _local_settings(root)
    peers = parse_peers(raw.get(PEERS_KEY), LOCAL_SETTINGS_FILE)
    own = current_side()
    store = state_directory(root).resolve()
    for peer in peers:
        if peer.side == own:
            raise ConfigurationError(
                f"{LOCAL_SETTINGS_FILE} lists side {peer.side!r} as a peer, "
                "but that is this side"
            )
        check_store_location(peer.store_path, store)
        if peer.cards is not None:
            check_store_location(peer.cards, store)
    return peers


def check_store_location(peer_store: Path, own_store: Path) -> None:
    """Refuse a peer store that is, holds or lies inside this side's store."""
    location = peer_store.resolve()
    if (
        location == own_store
        or own_store in location.parents
        or location in own_store.parents
    ):
        raise ConfigurationError(
            f"peer state {peer_store} overlaps this side's own store "
            f"{own_store}; a peer's store must lie apart from it"
        )


def peer_reference(reference: str, peers: tuple[Peer, ...]) -> Peer | None:
    """The peer a ``<side>/<task>`` reference names, if any.

    Only a configured side counts, by its id or its slug, so a child task
    such as ``TASK-7/slice-1`` is never taken for one.
    """
    side, separator, rest = reference.strip().partition("/")
    if not separator or not rest:
        return None
    return next(
        (peer for peer in peers if side in {peer.side, peer.slug}),
        None,
    )


def split_peer_reference(
    reference: str, peers: tuple[Peer, ...]
) -> tuple[Peer, str] | None:
    """The peer a ``<side>/<task>`` reference names and the task part, if any."""
    peer = peer_reference(reference, peers)
    if peer is None:
        return None
    return peer, reference.strip().partition("/")[2]


def peer_refusal(reference: str, peer: Peer) -> str:
    """Why a command here does not act on another side's task."""
    task = reference.strip().partition("/")[2]
    return foreign_refusal(f"{peer.side}/{task}", peer)


def foreign_refusal(reference: str, peer: Peer) -> str:
    """Why this side acts on nothing ``peer`` owns, and what it may do."""
    return (
        f"{reference} belongs to {peer.side}, which alone runs and changes it; on "
        f"this side, {current_side()}, it is view-only. See it with `ww status "
        f"{reference}`, or take a run over here, at a commit you reviewed, with "
        f"`ww adopt {reference}/<run> --commit <sha>`"
    )


def store_refusal(runtime: Path) -> str | None:
    """Why nothing may run from the store at ``runtime``, when another side's."""
    recorded, side = recorded_side(runtime), current_side()
    if recorded is None or recorded == side:
        return None
    return (
        f"the store {runtime} belongs to side {recorded!r}, and this is side "
        f"{side!r}: its tasks say which commands ww runs, so this side only "
        "views them. Give each side its own store and read the other as a peer "
        "(`ww peer add`), or, when this store is now this side's, take it with "
        "`ww peer isolate`, which holds its open runs until you accept each"
    )


def claim_store(runtime: Path) -> None:
    """Record this side as the owner of the store: ``ww peer isolate``."""
    if recorded_side(runtime) in {None, current_side()}:
        return
    (runtime / SIDE_RECORD).unlink(missing_ok=True)
    record_side(runtime)


def recorded_side(runtime: Path) -> str | None:
    """The side recorded in the store at ``runtime``, when it is readable."""
    try:
        data = json.loads((runtime / SIDE_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    side = data.get("side") if isinstance(data, dict) else None
    return side if isinstance(side, str) else None


def record_side(runtime: Path) -> str | None:
    """Record this side in the store at ``runtime`` once; warn on a mismatch.

    The record is created with ``O_EXCL``, so it is written once and never
    replaced. Returns a warning when the store was created by another side
    than this one, which means two sides write the same store.
    """
    # Imported here: the storage adapters import the settings, which import
    # this module.
    from ww.storage_adapters.task_document import TASK_STATE_SCHEMA_VERSION

    side = current_side()
    runtime.mkdir(parents=True, exist_ok=True)
    record = {
        "side": side,
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        # The task state schema this ww writes; older records lack it.
        "schema": TASK_STATE_SCHEMA_VERSION,
    }
    try:
        descriptor = os.open(
            runtime / SIDE_RECORD, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644
        )
    except FileExistsError:
        recorded = recorded_side(runtime)
        if recorded is not None and recorded != side:
            return (
                f"this store, {runtime}, was created by side {recorded!r}, but "
                f"this is side {side!r}: each side should keep its own store"
            )
        return None
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(record, indent=2) + "\n")
    return None
