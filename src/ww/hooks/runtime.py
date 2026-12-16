# SPDX-License-Identifier: GPL-3.0-or-later
"""What ww answers when an agent calls one of its hooks.

The hooks are gentle by design: they add one line of context, and nothing is
ever blocked.

- ``session-start`` prints one line saying that ww coordinates work here and
  how to list its workflows (or that ww is used only on request), and hands
  the session to ``on_session_start``, which notes where it began.
- ``stop``, after every turn, answers with nothing. It hands the session to
  ``on_stop``, which registers the session's new commits as direct work (see
  ``ww.session_work``), and a turn's tokens, when the agent reports them as
  Cursor does, to ``on_turn``.
- ``interrupt`` is still accepted, so a hook file written by an older ww keeps
  working, and answers with nothing.

An adapter reads the agent's payload and renders the answer; everything else
is decided here.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ww.agents import Agent, HookEvent, HookPayload, TurnUsage
from ww.config_files import WORKFLOWS_FILE
from ww.session_work import REGISTERING
from ww.storage import Storage

from .install import hook_protocol, hooks_installed
from .notices import session_context


@dataclass(frozen=True)
class HookAnswer:
    """What the hook prints, and a word for the audit log about why."""

    text: str
    decision: str


ALLOW = HookAnswer("", "allowed")


def answer_hook(
    storage: Storage,
    agent: Agent,
    event: HookEvent,
    raw_payload: str,
    *,
    on_request: bool = False,
    on_turn: Callable[[TurnUsage], None] | None = None,
    on_session_start: Callable[[HookPayload], str] | None = None,
    on_stop: Callable[[HookPayload], str] | None = None,
) -> HookAnswer:
    """ww's answer to one hook call; the caller contains every error.

    ``on_request`` is the project's ``"enabled": "on_request"``: the session
    is told that ww is used only when the user asks for it.  ``on_turn``
    records the tokens of a turn the payload reports; ``on_session_start``
    and ``on_stop`` keep the session's direct work, each returning a word on
    what it did. A failure there is only noted, so the session still gets its
    context and the turn's tokens are still recorded.
    """
    hooks = hook_protocol(agent)
    payload = hooks.parse(event, _payload(raw_payload))
    if event == "stop":
        decisions = []
        if payload.usage is not None and on_turn is not None:
            usage = payload.usage
            decisions.append(
                _contained(lambda _: on_turn(usage) or "turn usage recorded", payload)
            )
        if on_stop is not None:
            decisions.append(_contained(on_stop, payload))
        return HookAnswer("", "; ".join(decisions) or "nothing to answer")
    if event != "session-start":
        return HookAnswer("", "nothing to answer: interrupt is retired")
    noted = _contained(on_session_start, payload) if on_session_start else None
    if not payload.wants_context:
        return HookAnswer("", "; ".join(filter(None, ("no context needed", noted))))
    text = session_context(
        compacted=payload.source == "compact",
        on_request=on_request,
        registers_commits=(
            on_stop is not None
            and noted in REGISTERING
            and _stop_installed(storage, agent)
        ),
    )
    return HookAnswer(
        hooks.context_reply(text.rstrip("\n")) + "\n",
        "; ".join(filter(None, ("context", noted))),
    )


def _stop_installed(storage: Storage, agent: Agent) -> bool:
    """Whether the agent calls ww's current hooks, ``stop`` included."""
    return any(
        hooks_installed(storage, agent, local=local)
        for local in (False, True)
        if not local or hook_protocol(agent).local_settings_file is not None
    )


def _contained(callback: Callable[[HookPayload], str], payload: HookPayload) -> str:
    """Run one session callback; a failure becomes its decision word."""
    try:
        return callback(payload)
    except Exception as error:  # noqa: BLE001 - a hook must never break the agent
        return f"session work failed: {type(error).__name__}"


def _payload(raw: str) -> dict[str, object]:
    try:
        value = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def is_project_root(root: Path) -> bool:
    """Only a directory holding the repo workflow file is a ww root."""
    return (root / WORKFLOWS_FILE).is_file()
