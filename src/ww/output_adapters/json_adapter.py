# SPDX-License-Identifier: GPL-3.0-or-later
"""JSON output adapter."""

from __future__ import annotations

import json

from ww.instructions import Instruction
from ww.output_adapters.base import OutputAdapter
from ww.results import INITIALIZATION_NEXT_STEP, InitializationResult, ResetResult


class JsonOutputAdapter(OutputAdapter):
    """Render stable JSON for programmatic consumers."""

    def render_instruction(self, instruction: Instruction) -> str:
        return json.dumps(instruction.to_dict(), indent=2)

    def render_reset(self, result: ResetResult) -> str:
        return json.dumps(
            {
                "task_id": result.task_id,
                "removed": result.removed,
                "stop_by_hand": list(result.by_hand),
            },
            indent=2,
        )

    def render_initialization(self, result: InitializationResult) -> str:
        return json.dumps(
            {
                "root": result.root,
                "workflow_config": "ww.yaml",
                "project_config": "ww.json",
                "launcher": "ww",
                "created": list(result.created),
                "preserved": list(result.preserved),
                "manual_actions": list(result.actions),
                "next_steps": [INITIALIZATION_NEXT_STEP],
            },
            indent=2,
        )
