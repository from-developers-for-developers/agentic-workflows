# SPDX-License-Identifier: GPL-3.0-or-later
"""Every configuration migration ww has, in the order releases added them.

A migration joins the end of :data:`CONFIG_MIGRATIONS` in the release that
deprecates its construct, and is applied after every one before it, so a
file several releases old is brought forward one release at a time. It
stays until the next major version after its ``removed_in``, when its
detector has done its job and it can be deleted.

An extension declares its settings migrations on its :class:`Extension` as
``settings_migrations``; they are judged against the extension's version and
applied inside its ``extensions.<id>`` section (see
:meth:`ww.extensions.ExtensionRegistry.settings_migrations`).
"""

from __future__ import annotations

from dataclasses import dataclass

from ww import __version__

from .changes import delete_key, rename_key
from .migration import ConfigMigration, FileKind

# ``assess.question`` became ``assess.assess`` (1.0.0b12): in an assessment
# mapping, standalone or attached to a step, and in the explicit
# ``name: assess`` step. Steps nest anywhere (steps, hooks, handlers, items,
# children, assessment branches), so both paths look at every depth.
ASSESS_QUESTION = ConfigMigration(
    id="assess-question",
    deprecated_in="1.0.0b12",
    why="an assessment's prompt key question is now assess",
    anchor="assessment-prompt-key-question",
    files=("workflows",),
    changes=(
        rename_key("**.assess.question", "assess"),
        rename_key("**[name=assess].question", "assess"),
    ),
    title="Assessment prompt key `question`",
    notes=(
        "Use `assess` inside the full assessment mapping. The compact "
        "`assess: <prompt>` form remains supported. The same applies inside "
        "an assessment attached to a regular step, and to the explicit "
        "standalone `name: assess` form, whose `question` field becomes "
        "`assess` too."
    ),
    example=(
        "- assess:\n"
        "    question: Are there issues?\n"
        "    positive:\n"
        "      handler: fix-findings\n",
        "- assess:\n"
        "    assess: Are there issues?\n"
        "    positive:\n"
        "      handler: fix-findings\n",
    ),
)

# ``restartable`` went away (1.0.0b22): ``start --abandon-open-run`` abandons
# any workflow's unfinished run, after its before_abandon_workflow hooks, so
# the key has nothing left to choose.
WORKFLOW_RESTARTABLE = ConfigMigration(
    id="workflow-restartable",
    deprecated_in="1.0.0b22",
    why="any workflow's unfinished run is now abandoned by start --abandon-open-run",
    anchor="workflow-key-restartable",
    files=("workflows",),
    changes=(delete_key("workflows[*].restartable"),),
    title="Workflow key `restartable`",
    notes=(
        "A start on a task whose run is unfinished is refused; `start "
        "--abandon-open-run` abandons that run, whatever its workflow, after "
        "the run's `before_abandon_workflow` hooks have run, and stops first "
        "when its workspace has uncommitted changes. The choice is made per "
        "start, so the key is removed. To clean up after an abandoned run, "
        "declare a `before_abandon_workflow` hook."
    ),
    example=(
        "workflows:\n  - name: ww-migrate\n    restartable: true\n",
        "workflows:\n  - name: ww-migrate\n",
    ),
)

# ``debug.report`` went away (1.0.0b32): ww no longer publishes debug
# reports to GitHub. A report stays local and ``ww debug show`` prints it for
# the operator to hand on, so the switch has nothing left to enable.
DEBUG_REPORT = ConfigMigration(
    id="debug-report",
    deprecated_in="1.0.0b32",
    why="ww no longer sends debug reports anywhere, so debug.report enables nothing",
    anchor="settings-key-debug-report",
    files=("settings",),
    changes=(delete_key("debug.report"),),
    title="Settings key `debug.report`",
    notes=(
        "Debug reports stay on the operator's machine under `.ww/debug/`, one "
        "Markdown file each, written only when the operator agrees at the end "
        "of a run. `ww debug show <id>` prints one to hand to ww's developers "
        "by any channel the operator chooses; there is no `ww debug report` "
        "command and no GitHub integration, so the switch is removed. "
        "`debug.collect` is unchanged."
    ),
    example=(
        '{"debug": {"collect": true, "report": true}}\n',
        '{"debug": {"collect": true}}\n',
    ),
)

CONFIG_MIGRATIONS: tuple[ConfigMigration, ...] = (
    ASSESS_QUESTION,
    WORKFLOW_RESTARTABLE,
    DEBUG_REPORT,
)


@dataclass(frozen=True)
class MigrationSet:
    """Migrations judged against one version: ww's own, or an extension's.

    ``owner`` names that version's software in messages: ``ww``, or an
    extension's identifier.
    """

    migrations: tuple[ConfigMigration, ...]
    version: str
    owner: str = "ww"


def ww_migrations(kind: FileKind) -> MigrationSet:
    """ww's own migrations for files of ``kind``, in release order."""
    return MigrationSet(
        tuple(migration for migration in CONFIG_MIGRATIONS if kind in migration.files),
        __version__,
    )
