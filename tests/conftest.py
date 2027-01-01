# SPDX-License-Identifier: GPL-3.0-or-later
"""Test-suite isolation from the operator's own configuration."""

from __future__ import annotations

import os
from collections.abc import Iterator
from unittest.mock import patch

import pytest

INHERITED_GIT_VARIABLES = (
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_AUTHOR_DATE",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
    "GIT_COMMITTER_DATE",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CEILING_DIRECTORIES",
)


@pytest.fixture(scope="session", autouse=True)
def isolated_git_configuration(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Keep test Git processes independent from the operator's configuration."""
    config = tmp_path_factory.mktemp("git-config") / "global"
    config.write_text("[commit]\n\tgpgsign = false\n", encoding="utf-8")
    environment = {
        "GIT_CONFIG_GLOBAL": str(config),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    # Identity and repository variables outrank any configuration, so a shell
    # that sets them would author test commits or point Git at its own repo.
    # ``patch.dict`` restores the whole environment, the removed names too.
    with patch.dict(os.environ, environment):
        for name in INHERITED_GIT_VARIABLES:
            os.environ.pop(name, None)
        # A sandbox sets the side; tests that mean one set it themselves.
        os.environ.pop("WW_SIDE", None)
        os.environ.pop("WW_STATE_DIR", None)
        yield


@pytest.fixture(scope="session", autouse=True)
def isolated_update_check(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Keep the update notice out of the suite, and out of the real home.

    Every ww command announces a pending update, which would otherwise fetch
    this checkout's remote and write to the operator's own state file. Tests
    that exercise the notice turn it back on for themselves.
    """
    environment = {
        "WW_UPDATE_CHECK": "0",
        "WW_STATE_HOME": str(tmp_path_factory.mktemp("ww-state")),
    }
    with patch.dict(os.environ, environment):
        yield


@pytest.fixture(scope="session", autouse=True)
def isolated_user_configuration(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Keep the operator's user-level configuration out of every test."""
    environment = {
        "WW_USER_CONFIG_DIR": str(tmp_path_factory.mktemp("ww-user")),
    }
    # The operator's choice of test environment, which tests of scripts/test
    # would otherwise inherit in place of the projects they build.
    with patch.dict(os.environ, environment):
        os.environ.pop("WW_VENV", None)
        yield


@pytest.fixture(scope="session", autouse=True)
def isolated_agent_sessions(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Keep the agent session running the suite, and its logs, out of it.

    ww records the session of the agent that runs it and reads that agent's
    logs for token usage; a suite run by an agent would otherwise read the
    operator's own sessions. Tests of usage set these for themselves.
    """
    environment = {
        "CLAUDE_CONFIG_DIR": str(tmp_path_factory.mktemp("claude-home")),
        "CODEX_HOME": str(tmp_path_factory.mktemp("codex-home")),
    }
    # ``patch.dict`` restores the whole environment, the removed names too.
    with patch.dict(os.environ, environment):
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
            os.environ.pop(name, None)
        yield


# The built-in files every test sees unless it asks for all of them.
DEFAULT_TEST_BUILTINS: tuple[str, ...] = ()


@pytest.fixture(scope="session", autouse=True)
def no_builtins(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Compose no built-in workflow below the tests' configurations.

    ww's learning workflows are built-ins; most tests describe a project's
    own workflows and would otherwise list them everywhere. Tests of the
    shipped set use the ``shipped_builtins`` fixture.
    """
    from ww import builtin_workflows

    directory = tmp_path_factory.mktemp("ww-builtins")
    shipped = builtin_workflows.BUILTIN_DIRECTORY
    for name in DEFAULT_TEST_BUILTINS:
        (directory / name).write_text(
            shipped.joinpath(name).read_text(encoding="utf-8"), encoding="utf-8"
        )
    with patch.object(builtin_workflows, "BUILTIN_DIRECTORY", directory):
        yield


@pytest.fixture
def shipped_builtins(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every built-in file ww ships, as a project outside the suite sees them."""
    from importlib.resources import files

    from ww import builtin_workflows

    monkeypatch.setattr(
        builtin_workflows,
        "BUILTIN_DIRECTORY",
        files("ww.assets").joinpath("workflows"),
    )
