# SPDX-License-Identifier: GPL-3.0-or-later
"""Sides, their ids and slugs, the peers a checkout reads, and side records."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from ww.errors import ConfigurationError
from ww.sides import (
    HOST_SIDE,
    SIDE_RECORD,
    Peer,
    configured_peers,
    current_side,
    parse_peers,
    peer_reference,
    peer_refusal,
    record_side,
    recorded_side,
    side_slug,
)

# What Git accepts in one ref name component, roughly, and no filesystem
# refuses: no colon, no slash, no leading dot or dash.
_SAFE_SLUG = re.compile(r"[a-z0-9][a-z0-9._-]*")


@pytest.mark.parametrize(
    ("side", "slug"),
    [
        ("host", "host"),
        ("agbox:shop", "agbox-shop"),
        ("agbox:Shop", "agbox-shop"),
        ("Box..Two", "box.two"),
        ("box:-:x", "box-x"),
        ("data.lock", "data-lock"),
    ],
)
def test_a_side_slug_is_safe_for_refs_and_filesystems(side: str, slug: str) -> None:
    assert side_slug(side) == slug
    assert _SAFE_SLUG.fullmatch(side_slug(side))


def test_the_side_defaults_to_the_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WW_SIDE", raising=False)
    assert current_side() == HOST_SIDE
    monkeypatch.setenv("WW_SIDE", "agbox:shop")
    assert current_side() == "agbox:shop"


@pytest.mark.parametrize("value", ["agbox/shop", "-x", "has space", "a" * 65])
def test_an_invalid_side_id_is_refused(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("WW_SIDE", value)
    with pytest.raises(ConfigurationError, match="must be a side id"):
        current_side()


def test_peers_are_validated(tmp_path: Path) -> None:
    store = str(tmp_path / "store")
    assert parse_peers([{"side": "agbox:shop", "state": store}], "f") == (
        Peer("agbox:shop", Path(store)),
    )
    with pytest.raises(ConfigurationError, match="must be a list"):
        parse_peers({"side": "x"}, "f")
    with pytest.raises(ConfigurationError, match="unknown key"):
        parse_peers([{"side": "a", "state": store, "trust": True}], "f")
    with pytest.raises(ConfigurationError, match="absolute path"):
        parse_peers([{"side": "a", "state": "relative/store"}], "f")
    with pytest.raises(ConfigurationError, match="twice"):
        parse_peers(
            [{"side": "agbox:a", "state": store}, {"side": "agbox-a", "state": store}],
            "f",
        )


def _local(root: Path, peers: list[dict[str, str]]) -> None:
    (root / "ww.local.json").write_text(json.dumps({"peers": peers}), encoding="utf-8")


def test_peers_come_from_the_local_file_only(tmp_path: Path) -> None:
    assert configured_peers(tmp_path) == ()
    store = tmp_path.parent / f"{tmp_path.name}-peer"
    _local(tmp_path, [{"side": "agbox:shop", "state": str(store)}])
    assert configured_peers(tmp_path) == (Peer("agbox:shop", store),)


@pytest.mark.parametrize("inside", [".ww", ".ww/peers/shop", "."])
def test_a_peer_store_may_not_overlap_this_store(tmp_path: Path, inside: str) -> None:
    _local(tmp_path, [{"side": "agbox:shop", "state": str(tmp_path / inside)}])
    with pytest.raises(ConfigurationError, match="overlaps this side's own store"):
        configured_peers(tmp_path)


def test_this_side_is_never_its_own_peer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WW_SIDE", "agbox:shop")
    _local(tmp_path, [{"side": "agbox:shop", "state": "/elsewhere"}])
    with pytest.raises(ConfigurationError, match="that is this side"):
        configured_peers(tmp_path)


def test_only_a_configured_side_makes_a_peer_reference() -> None:
    peers = (Peer("agbox:shop", Path("/s")),)
    assert peer_reference("agbox:shop/TASK-1", peers) == peers[0]
    assert peer_reference("agbox-shop/TASK-1/01-task", peers) == peers[0]
    # A child task names its parent first, never a side.
    assert peer_reference("TASK-77/slice-1", peers) is None
    assert peer_reference("TASK-1", peers) is None
    assert peer_reference("agbox:shop/", peers) is None
    assert "belongs to agbox:shop, which alone runs" in peer_refusal(
        "agbox:shop/TASK-1", peers[0]
    )


def test_a_store_records_its_side_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / ".ww"
    monkeypatch.setenv("WW_SIDE", "agbox:shop")

    assert record_side(runtime) is None
    assert recorded_side(runtime) == "agbox:shop"
    first = (runtime / SIDE_RECORD).read_text(encoding="utf-8")
    assert record_side(runtime) is None

    monkeypatch.delenv("WW_SIDE")
    warning = record_side(runtime)

    assert warning is not None and "created by side 'agbox:shop'" in warning
    # Written once: another side never replaces it.
    assert (runtime / SIDE_RECORD).read_text(encoding="utf-8") == first
