# SPDX-License-Identifier: GPL-3.0-or-later
"""A peer's store is read safely: regular files only, bounded, never followed."""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from ww import peer_store
from ww.peer_store import PeerEntry, PeerStore, PeerUnreadableError, Unreadable
from ww.sides import Peer

SOURCE = Path(__file__).parents[2] / "src" / "ww"
EXTENSIONS = Path(__file__).parents[2] / "ext"


@pytest.fixture
def store(tmp_path: Path) -> Path:
    root = tmp_path / "peer"
    (root / "tasks" / "T1").mkdir(parents=True)
    (root / "tasks" / "T1" / "state.json").write_text(
        '{"task_id": "T1"}', encoding="utf-8"
    )
    return root


def _reader(root: Path) -> PeerStore:
    return PeerStore(Peer("agbox:shop", root))


def test_a_regular_file_is_read(store: Path) -> None:
    reader = _reader(store)

    assert reader.read_json("tasks", "T1", "state.json") == {"task_id": "T1"}
    assert reader.entries("tasks") == (PeerEntry("T1", "directory"),)
    assert reader.entries("tasks", "T1") == (PeerEntry("state.json", "file"),)


def test_a_link_to_a_host_file_is_never_followed(store: Path, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("host only", encoding="utf-8")
    (store / "tasks" / "T1" / "leak.json").symlink_to(secret)

    with pytest.raises(PeerUnreadableError, match="not a regular file"):
        _reader(store).read_bytes("tasks", "T1", "leak.json")
    # A listing leaves links out.
    names = {entry.name for entry in _reader(store).entries("tasks", "T1")}
    assert names == {"state.json"}


def test_a_linked_directory_on_the_way_is_refused(store: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "state.json").write_text("{}", encoding="utf-8")
    (store / "tasks" / "T2").symlink_to(outside, target_is_directory=True)

    with pytest.raises(PeerUnreadableError, match="not a directory this side reads"):
        _reader(store).read_json("tasks", "T2", "state.json")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_pipe_is_refused_without_blocking(store: Path) -> None:
    os.mkfifo(store / "tasks" / "T1" / "pipe.json")

    with pytest.raises(PeerUnreadableError, match="not a regular file"):
        _reader(store).read_bytes("tasks", "T1", "pipe.json")


def test_an_oversized_file_is_refused(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(peer_store, "MAX_FILE_BYTES", 8)
    (store / "big.json").write_text("[" + "1," * 20 + "1]", encoding="utf-8")

    with pytest.raises(PeerUnreadableError, match="larger than 8 bytes"):
        _reader(store).read_bytes("big.json")


def test_too_many_entries_or_files_are_refused(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for index in range(3):
        (store / f"f{index}.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(peer_store, "MAX_DIRECTORY_ENTRIES", 2)
    with pytest.raises(PeerUnreadableError, match="more than 2 entries"):
        _reader(store).entries()

    monkeypatch.setattr(peer_store, "MAX_DIRECTORY_ENTRIES", 100)
    monkeypatch.setattr(peer_store, "MAX_FILES_READ", 2)
    reader = _reader(store)
    reader.read_bytes("f0.json")
    reader.read_bytes("f1.json")
    with pytest.raises(PeerUnreadableError, match="stopped after 2 files"):
        reader.read_bytes("f2.json")


def test_names_that_differ_only_in_case_are_refused(store: Path) -> None:
    (store / "tasks" / "Task").mkdir()
    if not (store / "tasks" / "T1").exists() or (store / "tasks" / "task").exists():
        pytest.skip("the filesystem folds letter case")
    (store / "tasks" / "task").mkdir()

    with pytest.raises(PeerUnreadableError, match="differ only in letter case"):
        _reader(store).entries("tasks")
    with pytest.raises(PeerUnreadableError, match="differ only in letter case"):
        _reader(store).read_bytes("tasks", "T1", "state.json")


@pytest.mark.parametrize("parts", [("..", "x"), ("tasks/T1",), ("",), ()])
def test_a_path_must_stay_inside_the_store(store: Path, parts: tuple[str, ...]) -> None:
    with pytest.raises(PeerUnreadableError):
        _reader(store).read_bytes(*parts)


def test_malformed_data_is_unreadable_instead_of_an_error(store: Path) -> None:
    (store / "broken.json").write_text("{not json", encoding="utf-8")
    (store / "binary.json").write_bytes(b"\xff\xfe")
    reader = _reader(store)

    assert isinstance(reader.load_json("broken.json"), Unreadable)
    assert isinstance(reader.load_json("binary.json"), Unreadable)
    missing = reader.load_json("missing.json")
    assert isinstance(missing, Unreadable)
    assert "cannot be read" in missing.reason


def test_a_missing_store_is_unreadable(tmp_path: Path) -> None:
    result = _reader(tmp_path / "absent").load_json("side.json")

    assert isinstance(result, Unreadable)
    assert "cannot be opened" in result.reason


# Only these modules may handle a peer's store location: the sides that
# define it, the reader that opens it, the settings that parse it, and the
# command that lists and edits the setting without opening the store.
_STORE_PATH_MODULES = {
    SOURCE / "sides.py",
    SOURCE / "peer_store.py",
    SOURCE / "cli" / "peers.py",
}


def _python_files() -> list[Path]:
    return [*SOURCE.rglob("*.py"), *EXTENSIONS.rglob("*.py")]


def test_nothing_else_opens_a_peer_store() -> None:
    offenders = []
    for path in _python_files():
        if path in _STORE_PATH_MODULES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "store_path":
                offenders.append(f"{path.relative_to(SOURCE.parent)}:{node.lineno}")
    assert offenders == []


def test_the_reader_never_writes() -> None:
    tree = ast.parse((SOURCE / "peer_store.py").read_text(encoding="utf-8"))
    forbidden_calls = {
        "write",
        "write_text",
        "write_bytes",
        "unlink",
        "remove",
        "rmdir",
        "mkdir",
        "rename",
        "replace",
        "rmtree",
        "chmod",
        "truncate",
        "makedirs",
    }
    forbidden_flags = {"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name in forbidden_calls:
                found.append(f"{name}() at line {node.lineno}")
            if name == "open" and any(
                isinstance(argument, ast.Constant)
                and isinstance(argument.value, str)
                and set(argument.value) & set("wax+")
                for argument in node.args[1:]
            ):
                found.append(f"open for writing at line {node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr in forbidden_flags:
            found.append(f"{node.attr} at line {node.lineno}")
    assert found == []


def test_control_characters_never_leave_the_store(store: Path) -> None:
    (store / "tasks" / "T1" / "state.json").write_text(
        '{"task_id": "T1\\u001b]52;c;cGF5\\u0007", "\\u009bkey": ["a\\u001b[2Kb"]}',
        encoding="utf-8",
    )
    (store / "tasks" / "T1" / "notes.md").write_text(
        "line\u001b[1A\n\tkept\n", encoding="utf-8"
    )
    (store / "tasks" / "T1" / "evil\u001b[2J.md").write_text("x", encoding="utf-8")
    reader = _reader(store)

    assert reader.read_json("tasks", "T1", "state.json") == {
        "task_id": "T1]52;c;cGF5",
        "key": ["a[2Kb"],
    }
    assert reader.read_text("tasks", "T1", "notes.md") == "line[1A\n\tkept\n"
    assert [entry.name for entry in reader.entries("tasks", "T1")] == [
        "notes.md",
        "state.json",
    ]
