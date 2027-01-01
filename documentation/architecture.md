# Architecture

## Purpose

`ww` makes workflow behavior inspectable and executable through one compiled
plan. A single compiler expands the selected workflow into every effective step
and lifecycle handler, in execution order. This prevents instructions from
silently omitting global, workflow, or step hooks.

## System shape

```text
notation frontend + project-local agent actions
                    |
                    v
 normalized definitions -> semantic validator -> flat WorkflowPlan -> task snapshot
                                                                  |          |
                                                                  v          +-> plan CLI rendering
                                                     lifecycle coordinator
                                                               |
                           +---------------------------+---------------------------+
                           v                           v                           v
                  transition functions        automatic action executor     instruction builder
```

The built-in frontend in `../src/ww/config/` parses `../ww.yaml` into the
immutable definitions in `../src/ww/workflow_config.py`; another notation can
produce those definitions directly through the same loader contract. Shared
cross-definition rules live in `../src/ww/workflow_validation.py`, so notation
parsers do not acquire different workflow semantics. `workflow_config.step_paths`
is the one walk of a step tree with its logical paths (nested steps,
collection and per-child stages under their parent's path); the
validator, the plan compiler, rule placement and the `rules` listing's
`targets` all use it, so a step filter is checked, applied and listed against
the same set of names. Validation is also where
the built-in workflows join the configured ones: `../src/ww/builtin_workflows.py`
parses the YAML files shipped in `../src/ww/assets/workflows/` (`scriptize.yaml` with `ww-scriptize-rules`, and
`onboarding.yaml` with ww's learning and setup workflows) with the same frontend, once per process, and adds each workflow the
configuration does not define itself and `../ww.json` does not
switch off, with the documents and modes its file declares, dropping a
recommendation of a workflow that is switched off; every loader passes
through validation, so no frontend can miss them. The learning workflows are
plain notation: no core concept exists for them. They reach ww through
its CLI (`onboarding --set`, `setup apply`, `rules add`), named in their text
with `{{ww.executable}}`, a runtime value from `../src/ww/executable.py`. The module imports the
frontend only when it first reads a file, since the frontend validates through
it. The scriptizing workflow declares its own Git lifecycle hooks to isolate
tool installs and configuration changes from the operator's current branch.
`ww/git` always branches it from the required default base and follows its
worktree settings; built-in composition needs no project lane setting.
`lookup` (`../src/ww/cli/lookup.py`) is the entry point of direct work, and
says where it happens (`direct_work.task_workspace`, from the ww/git records;
ww/git's `open-task-workspace` command opens a branch and worktree with its
own workflow handlers):
`../src/ww/task_references.py` maps what the operator called a task onto the
task format and the IDs the storage port lists, and the command answers with
one next step, continuing an open run or naming the `record` command, and
asking the operator through the agent's choice menu (`../src/ww/agents/`)
only when the reference matches several tasks. `../src/ww/direct_work.py` holds
the direct-work entries kept in each task's `direct-work.json` (a
`TaskDirectWorkStorage` port of the storage adapters) and finds the commits for
them from the ww/git records and `git log`; `WorkflowService.record_direct_work`
backs `record`, and `reconcile_direct_work` runs before a manager's
`instruction` page. `../src/ww/session_work.py` registers direct work without
the agent: the agent hooks (`../src/ww/hooks/runtime.py`) hand it each
`session-start`, which writes a session record under `.ww/sessions/`, and each
`stop`, which appends the session's own new commits as a `session` entry
through the same storage port; the CLI passes these callbacks only where ww is
enabled and not `on_request`. `inherit` is resolved by
the YAML frontend itself, once every workflow is parsed: the heir becomes a
complete copy with its own settings on top, and global hooks filtered to a
workflow are extended to its heirs, so validation, the compiler, `plan`, and
`discover` only ever see complete definitions. Built-in workflows join only at
validation, after that, so they cannot be inherited. The service receives its
configuration loader at its composition boundary and does not know which
notation produced the model. The `WorkflowPlanCompiler` in `../src/ww/plan/`
validates that model again at its public boundary, then exclusively resolves
implicit action names, filters hooks, evaluates interpolation availability, and assigns
deterministic execution order.

`../src/ww/inspect.py` stands beside this pipeline rather than in it: `ww
inspect` reads the working tree and the local Git history into a profile and
prints it, with no configuration, no task state, no writes and no network.

Before the YAML frontend parses anything, `../src/ww/config/composition.py`
composes the configuration levels — the user's
`ww.yaml` in the user configuration directory, the required repo
`../ww.yaml`, and the checkout's
`ww.local.yaml` — each with the files its leading `imports`
list names, into one mapping and dumps it back to YAML text. The parser
receives that text exactly as it would a single file, so composition adds no
parsing rules of its own: it only folds files in order, user to local and
each level's imports before its root, replacing same-named catalog and profile
entries in place, appending hooks per phase, and letting later scalar keys
win. Levels and imports share one fold on purpose, so there is a single set of
override rules to learn and to test. An `extends: false` in any file of a
level restarts the fold at that level; composition consumes the key, so the
parser never sees it. Imports resolve next to the file that lists them, while
every other relative path is left as authored and so keeps resolving against
the repo root; files are labelled from the repo root, or from `~` for the
user level. Composition keeps a record of each override and each file an
`extends: false` left out, which `lint` prints as notices, and the list of files
it folded, which `lint` and `plan` print; it leaves a name repeated within one
file untouched so validation still reports it. A lone repo file without
`imports` or `extends` passes through unchanged, unless a configuration
migration changed it, when its migrated mapping is dumped back to YAML.
Composition runs on every read and writes nothing to disk. The other
readers of the raw file, `init`'s checks in `../src/ww/cli/initialization.py`
and the storage's missing-key and setup checks in `../src/ww/storage.py`, read
the composed mapping too, so a definition in an imported file counts as
present everywhere. The same fold records each winning workflow definition's
physical source label and public level (`global`, `project`, or `local`). The
normalized `WorkflowConfiguration` owns this immutable metadata, so imports
inherit their importing level, overrides follow the winning definition, and
the discovery catalog reads the same source of truth. Built-in workflows have
no configured provenance.

Explicit `argv` and `shell` action fields are the canonical YAML command
notation. `CommandAction` rejects string commands and emits typed
`CommandDefinition` values. The normalized model and compiler do not carry or
reinterpret YAML command grammar; another frontend must emit the same typed
actions directly.

`task_format` is not part of that contract: it describes the checkout and the
tracker a repository uses, not what a workflow does, so it is a key of
`../ww.json`, parsed and validated in
`../src/ww/project_config.py` at every settings level, and the YAML frontend
rejects the key in any file with an error that names the file. It accepts
only the explicit `{{timestamp}}`, `{{digit}}`, and `{{uuid}}` placeholders, or
`explicit`, and drives generated top-level and child task IDs; when it is
absent, ww retains the standard `TASK-<timestamp>` convention. A task started
in a configured project follows that project's own format when its settings
file sets one (`ExtensionRegistry.task_format(project)`); reference
resolution keeps the root's. Numeric formats allocate the first free positive
integer without a fixed ceiling; timestamp collisions use a bounded suffix retry.
When `ww/git` worktrees are enabled, generated IDs also reserve the configured
rendered worktree path. This prevents a task whose persisted state is gone from
adopting an unrelated or stale checkout with the same task-derived name.
Project configuration has a narrower purpose: `../ww.json` contains
ww-wide operational limits, per-extension settings, and optional execution
settings for the implicit init and workflow-summary built-ins. Limits on failed
checks and automatic retries remain distinct. Built-in model defaults stay
internal because they do not need
authored configuration merely to reproduce default behavior. Its `enabled`
switch is the one setting agents act on directly: when it is false, `discover`
tells agents not to use ww and `start` refuses, while commands for existing
tasks keep working so in-flight work can still be inspected or finished.
`../src/ww/project_config.py` reads it through the same three levels, but
always deep-merges them — objects key by key, every other value replaced — and
has no `extends`: settings are per-user and per-checkout values to adjust, not
definitions to replace. Each file is migrated as it is read (`_read_level`),
and `ProjectConfig` keeps each file's own extension sections (`levels`) and
the deprecation `notices` reading earned; neither takes part in comparing
two configurations. The `./ww` launcher written by `init` repeats that
lookup for its one key, `executable`, in a few lines of Python, because it must
choose the binary before any ww code runs. `init` writes no `executable`
key: the default binary is ww's knowledge, not the project's. What pages
print is decided once per command by `executable.project_command`: the
configured binary when it names something other than the default, `./ww`
when nothing is configured, and `./ww` as well when the key names the
default, as an older `init` wrote into every `ww.json`, while `<root>/ww` is
an executable file, so that name is printed only where no launcher is there
to run; `init`'s permission list follows the same command. The launcher is git-ignored, so the ww/git
extension copies it, mode included, into each worktree it creates
(`_copy_launcher`), and the printed command runs from the worktree as well.

Initialization is a convergent project-repair operation rather than a one-time
state transition. It fills absent root configuration keys and recreates missing
ww-owned files, but preserves authored values. The `./ww` launcher is the one
existing file `init` replaces: it is ww-owned and holds nothing authored (the
binary is the `executable` setting), and a launcher an older ww wrote reads
old configuration names and runs the wrong binary, so `init` rewrites one that
differs from `PROJECT_LAUNCHER` and `lint` warns about it. Runtime state, including task
documents, lives below `../.ww` so projects can exclude one directory as a unit;
the `.gitignore` lines `init` writes (`RUNTIME_IGNORE_LINES` in
`../src/ww/config_files.py`) ignore that directory's contents rather than the
directory, because Git cannot re-include a file under an ignored directory, and
then re-include the shared learning file `project.md`; existing lines are never touched. Agent instructions remain at the project root because
`../AGENTS.md` and `../CLAUDE.md` must be able to reference a durable, versioned file.
The interactive answers are remembered in `.ww/init-choices.json` so a repeat
run asks nothing already decided; `init --force` reads none of them back (it
still writes the new answers), which is safe because every step of init only
adds — skills, instruction references, hooks, `.gitignore` lines and settings
keys are never removed or rewritten. The closing permission notice is built
from the agent adapters in `../src/ww/agents/`: an agent whose permission
format ww knows has a `Permissions` part, whose `shared_file` and `allow()`
entries the notice prints (only Claude Code today), and every other set-up
agent is named with the plain command prefixes, so ww never prints a format it
cannot vouch for. The same part's `local_file` is where init's opt-in role
rules go (merge, never clobber, keep ignored).

Both configuration files share the `ww` stem, and their names
are defined once in `../src/ww/config_files.py`, together with the local
names derived from the same stem and the level order; the user level reuses
the repo names in its own directory. The user directory follows
`WW_USER_CONFIG_DIR`, then `XDG_CONFIG_HOME`, then `~/.config`; the override
exists so tests, which set it in a session-wide fixture in
`../tests/conftest.py`, never read a developer's real user files.
A user directory that is the project root contributes no separate level. `init` creates the directory, since
nothing else does. Only the repo YAML file marks a project root, so a user
file cannot turn an arbitrary directory into a ww project. `init` writes only repo-level files,
but runs its checks on the composed result, and adds the local-file patterns to
`.gitignore` unconditionally, creating the file only in a Git checkout.

That file is deliberately short. It states when to use ww and the rules for
following its responses, and it sends agents to `discover`
(`../src/ww/cli/discover.py`), which renders the project's current workflows,
modes, a start synopsis, and resume commands. ww's own workflows stay in the
`workflows` catalog; the JSON keeps the full lists. Keeping the choices in a
command rather than in copied prose means the guidance cannot drift from the
configuration. Branch strategies are the one option core cannot know itself:
an extension that names branches declares `branch_strategies`, and the registry
asks only configured extensions, as it does for reserved paths. The shipped
`ww` skill is a thin trigger for the same flow, `noww` its opt-out,
`ww-rule` the way rules are written, and `ww-setup` with its siblings thin
starters of the learning workflows; `init` installs them into each agent
directory the discovery module knows about.
Potentially project-opinionated edits such as `../.gitignore` remain explicit user
choices.

Onboarding state (`../src/ww/onboarding.py`) is split by what it describes:
the operator's optional `explain` preference lives in `state.json` in the user
directory, shared by every project, and the project's `setup.done` and
`learned.project` timestamp live in project metadata under the `ww.` namespace.
Another key is an unknown onboarding key. That namespace is reserved in `SavedMetadata` itself, so no workflow
can save into it, and the storage port stays the one writer of
`.ww/metadata.json`. `discover` reads the state to add its onboarding guidance;
`ww onboarding` is the only command that sets it, and records only the
operator's stated preference, so it needs no confirmation.

This separation is intentional. Configuration is an authored contract and a
`WorkflowPlan` is its agent-specific interpretation. At `start`, ww persists
that interpretation in the authoritative task state document. State transitions
use only the saved snapshot. No executor
or instruction layer reimplements hook selection, handler discovery, or YAML
interpretation.

`WorkflowService` is the lifecycle coordinator, not the implementation home
for every concern it invokes. Named state changes—beginning, completing,
failing, retrying, recovering, selecting assessment outcomes, and
materializing items—and their matching step projections live in
`../src/ww/transitions.py`; subprocess and extension side effects are invoked
by the registered actions through `ActionExecutor` in
`../src/ww/action_execution.py`; and caller-facing state views including
bootstrap requests are built in `../src/ww/instructions.py`. Structural
assignment membership lives in `../src/ww/assignments.py`, keeping
manager/worker boundaries independent of presentation and handler names.
Three coordinators own the larger sub-lifecycles and reach the service only
through the `RunLifecycle` protocol in `../src/ww/run_coordination.py`
(load, commit, drain, resume, render): `../src/ww/recovery.py` resolves
interrupted automatic items, `../src/ww/child_coordination.py` starts children
and projects their run records onto the parent, and
`../src/ww/metadata_publication.py` validates, records, and projects metadata
intents. Task identity rules (validation, generated IDs, worktree claims) live
in `../src/ww/task_ids.py`. The service keeps
the ordering and locking responsibility that joins those pieces, while
`RunCoordinator` in `../src/ww/run_coordination.py` loads and atomically publishes
complete run records through the persistence ports. These are direct
collaborators rather than a general dependency-injection framework: the split
exists to make side effects and state rules independently checkable while
keeping the execution path explicit.

`../src/ww/output.py` owns CLI presentation, including compiled plan rendering and
selection of the Markdown or JSON instruction adapter. Keeping plan rendering
outside the compiler leaves compilation focused on producing normalized plan
data, while the small adapters remain a deliberate format boundary rather than
a general response framework. There is no project-local template lookup or
parallel artifact-rendering subsystem; artifacts are the content supplied when
an artifact-enabled item completes.

For an active workflow step, the instruction builder also exposes the ordered
names of its later sibling steps. Markdown presents those names as lightweight
scope guidance so an agent can avoid duplicating work reserved for later steps,
without copying their descriptions into the current prompt. Deriving this list
from the persisted plan keeps the guidance deterministic across status and
resume operations.

Per-child stages are the one deliberately deferred part of compilation. Their
compiled templates remain immutable in the snapshot. Once child collection
finishes, ww publishes a new, numbered plan revision that contains one concrete
lifecycle for each collected child while retaining the original template plan
for audit and recovery. Initial and materialized items use the same
execution-record factory, so automatic command ledgers cannot disappear during
expansion. Plan items also carry their ordered ancestor paths explicitly;
materialization substitutes the child path throughout that relationship and
rebuilds the recursive step projection. The executor therefore never has to
infer hierarchy from display paths. Work items never expand the plan: an items
container's substeps are compiled once (see [Workflow items](#workflow-items)).

`artifact_from` is an artifact-reference hint, not a scheduler. It names one
step or a list of them (`artifact_dependencies` on the step and the plan item,
in the order written), and validation resolves each name on its own to the
nearest earlier artifact-producing step: an earlier sibling
first, then an earlier step at each enclosing level. An assessment and an item
collection are visible to their nested outcome or items substeps after their
own work completes; a group has no artifact of its own. The compiler records
each resolved plan path, and child materialization substitutes its concrete child
path. The instruction builder names each dependency as `ww artifacts` lists it,
in the written order.
For a group or an assessment outside its chosen outcome, it selects the latest
completed artifact beneath that path in the current run. An assessment with no
artifact-producing outcome step falls back to its own artifact when available.
The plan remains the authority for the dependency, and execution order remains
the authored order.

Assessments add a deliberately bounded form of conditional topology. The
compiler retains every declared outcome as a labeled nested subtree in the
immutable plan, rather than constructing a different plan after the agent has
made its judgment. Once the assessment completes, the manager selects one
declared label through `next --outcome`; execution activates only that subtree
and records all alternatives as skipped. This makes the decision explicit and
auditable while preserving normal substep lifecycles, artifacts, and recovery.
Attached assessments retain the ordinary step action. The compiler annotates
its final agent leaf with `assessment_attached`; for automatic actions and
groups it appends a final agent decision. The instruction page renders the
work first and `assessment_prompt` afterward. `assessment_repeats.instruction_plan`
creates a transient view of later rounds containing only reassessment, without
rewriting the frozen source action. `round_positions` restricts attached
repetition to the assessor and outcomes, preserving original work/start hooks
and deferring completion hooks until a terminal outcome. Source values remain
available while repeat-local outcome values are cleared. Attached rounds also
retain the original source change mark, rule resolutions and check reports:
reassessment judges the same work, so it cannot restart the rule repair budget.
Synthetic assessors inherit the step's execution settings, including profiles;
attached prompts use normal validation and value interpolation.

The parser reads only `assess`: the deprecated inner `question` is renamed
before it parses anything, by the `assess-question` configuration migration
(see "Configuration migrations" below), which also refuses a mapping holding
both spellings. The upgrade guide is generated from the migrations (`ww docs
upgrade`; `documentation/deprecations.md` holds the same text). Goto edges
are derived only from assessment outcome and verification failure declarations;
there is no separate workflow permission list.
The compact assessment has the same boundary without a subtree: a positive
outcome continues normally and a negative outcome completes the workflow. A
declared outcome with `stop_workflow: true` compiles to no subtree at all; the
assessment item lists it among its outcomes and its stops, and selecting it
completes the workflow the way compact `negative` does.
`../src/ww/assessments.py` is the single reading of that plan data: which
outcomes exist, what each does, and whether a completed assessment is waiting
for one. It also supplies the standard answers an assessment does not declare,
which select no subtree: the transition skips every outcome's work and moves
the cursor past it. The transition that applies an outcome and the instruction pages that
ask for it both use it, so the page never offers a command the transition
refuses.

Repeating assessments also use the frozen plan. The assessment leaf carries
`repeat_until`, which is validated against its outcomes. The service waits
until the selected branch and the assessment's hooks finish, then
`../src/ww/assessment_repeats.py` resets only that lifecycle, retains the
assessment session key and archives the previous records in execution history.
Operation IDs and artifact generations change for the new round. Round-local
provided values are cleared before it starts. A terminal outcome exits this
local repetition; a nonterminal answer without work is refused.

The host still owns agent sessions. `repeat_communication` on instruction
pages and durable handoff blocks carries exact submitted findings and outcome
result texts, their references, session key and round. The manager maps that
key to an actual agent ID and resumes it across rounds. In auto, branch agent
work must use its own worker assignment. The assessor launches that worker
when nested delegation is available; otherwise the manager relays the same
findings to the worker and its unchanged result back to the waiting assessor.
Assignment tokens prevent an earlier round from submitting later work, and
recorded worker tokens let handoff reprints resolve their original generation.
The round limit stops before resetting the exhausted round, retaining all
evidence for a retry or an explicit operator waiver.

Gotos stay inside the same frozen plan: the plan never grows a loop. The
compiler checks every goto against the compiled items in
`../src/ww/plan/gotos.py` and freezes them as the plan's `gotos`; a step's
`complete --goto` or an outcome's `goto` only records a `pending_goto` on the
run. `../src/ww/gotos.py` takes it once the cursor has left the asking step's
items, hooks included, in the same drain loop that runs automatic items. Going
back it moves the earlier records of the span into `execution_history` and
starts each item over with a round-specific operation scope, so a re-run hook's
command streams and external operations never collide with the earlier
round's; going ahead it marks the items between skipped. The run's `gotos`
log, the records' `goto` number and `goto_round`, and the artifact address's
round suffix are what the pages and the history read; nothing about the
plan's items changes. Taking a goto ends the open assignment; when the
manager's `next` took one and the run stands at an agent step,
`WorkflowService._next` opens a new assignment for it, so the step a goto
reaches is dispatched with its own token, as on the first round.

## Configuration migrations

`../src/ww/migrations/config/` holds every configuration construct ww has
deprecated or removed, as `ConfigMigration` values in release order
(`catalog.CONFIG_MIGRATIONS`). Each is declared once, with key paths
(`paths.KeyPath`: dotted keys, `[*]`, `*`, `**` and `[key=value]`) and
changes (`changes.py`: `RenameKey`, `DeleteKey`, `SetValue`, `MoveKey`, or a
`Change` subclass), each of which gives both an in-memory `apply` and the
YAML text `edit` for the same change. `loading.migrate_loaded` is the
in-memory form: every loader passes it the mapping it parsed from one file,
before validation — composition's `_read_file` and its single-file path,
`parse_yaml_text` for text parsed directly, the rule-file frontmatter reader
in `config/rules.py`, and `project_config._read_level` for each settings
file. A migration in its window returns the mapping in the current shape
with a notice; one past `removed_in`, judged against ww's own version with
`packaging`, raises a `ConfigurationError` naming the removal; one a major
version past that is skipped. So the parser, the validator, the compiler and
the engine only know the current shape. The CLI prints the workflow and
settings files' notices to stderr before a command (`_configuration_deprecations`),
keeping JSON clean. A command naming a task prints each notice once for that
task (`_unshown_deprecations`, digests in `.ww/deprecations-shown.json`).

`files.migrate_file` is the file form: it edits YAML through
`yaml_text.YamlText`, which composes the file and locates each key and value
by its node marks, so an edit replaces only those characters or whole lines.
It refuses a place it cannot edit safely (`EditRefusedError`), re-parses the result
and keeps a migration's edits only if they read as its in-memory
transform; JSON is rewritten from the migrated mapping.
`project.project_files` names a project's files (composition's
`configuration_files`, read without migrating so a removed construct is
still found, the rule files of the project's own groups and steps, and the
settings files), and `project.project_findings` runs every migration over
them for `lint`, which prints each finding as a `Deprecated:` line marked
by what fixes it. The package imports nothing of the configuration, so the
loaders can use it; `project.py` is the one module that reads the
configuration and is imported on its own.

`ww migrate` (`cli/migrate.py`) is dispatched from `main` before the
extension registry reads any settings, since a removed construct stops them
loading, and reads the checkout's files (`_CHECKOUT_CONFIG_COMMANDS`).
`project.migrate_project` loads the configuration and the settings when it
can, for the rule files, the configured projects and the extensions'
settings migrations (`ExtensionRegistry.settings_migrations`); when either
does not load it finds them from the raw files instead (imports, rule paths
that exist, `projects` entries, and `ExtensionRegistry.section_migrations`
for the extensions the `extensions` sections name). The command shows the
findings and `FileMigration.diff()`, writes with `write_files`, resolves
choice migrations from `--choose` or a terminal prompt, and fails `--check`
on `removed` findings (all findings with `--deprecations`).
`migrations/guide.py` renders the upgrade guide from `CONFIG_MIGRATIONS`
(each migration's `title`, `notes` and `example` feed only the guide);
`design_docs` serves it as the generated document `upgrade`, and as one
section for `<document>#<anchor>`, which is the reference
(`ConfigMigration.reference`, `ww docs upgrade#<anchor>`) every message
names. `scripts/generate_upgrade_guide.py` writes it to
`documentation/deprecations.md`; a test keeps the two equal.

`ww migrate --tasks` (`migrations/tasks.py`) rewrites stored task state in
the current format: for each task and child task, under `lock_task`, the
filesystem adapter's `outdated_task_files` compares the index's schema
version and each run document with what `encode_run_document` makes of it
now (`_same_run`), the files `task_state_files` names are copied to
`.ww/backups/tasks-<UTC time>/`, and `read_task_record` plus
`commit_task_aggregate` write the task again. A task that does not read is
reported and left alone.

## Handlers and discovery

`HandlerDefinition` holds a typed `DefinedAction` or a core handoff definition,
plus shared defaults such as
execution settings and what the YAML's `variables` and `saves` declare
(`provide`/`outputs`, `save_metadata`, `update_document`, `update_item` on the
model; the notation names never reach the plan). A `StepDefinition` adds
container and step policy. `HookDefinition` adds filters, lifecycle phase, and
provenance while storing the handler directly. Named hook references
and name-only extension steps are represented as name-only handlers and
resolved during compilation. This keeps extension actions on the same compiled
execution path whether they define a lifecycle boundary or an authored step. A
step's YAML `handler` reference instead copies its root handler definition while
retaining the step's own identity and explicit overrides, so it compiles as the
same single ordinary step rather than introducing a reference action at runtime.
Catalog entries may carry a complete step container as well as an action; this
lets workflows reuse a named nested sequence without a second execution
or container abstraction. The parser materializes that tree at the referencing
step, leaving validation and plan compilation responsible for the same topology
regardless of whether it was inline or shared.
`HandlerDefinition.handlers` is a distinct ordered sequence of fully
automated actions. It gives catalog handlers a reusable command sequence
without introducing step containers or separate lifecycle boundaries. Shared
validation rejects empty groups, reference cycles, agent-owned actions,
agent-supplied inputs, and step-specific policy, including in unused catalog
groups. Existing hook lists retain their broader action support.

The action resolver flattens nested groups and catalog references, applying
group defaults while preserving member overrides. The compiler emits one
ordinary automatic plan item per member under the enclosing step or hook's
identity. This keeps execution ordering, command evidence, repair assignments,
and operator recovery on the existing execution path: retrying a failed
member leaves its successful predecessors completed. Hook references expand
under their original phase and filters; eligible `before_complete` members
become ordinary completion checks. No group-specific runtime state machine is
needed.

A compiled `PlanItem` stores one operation. Ordinary work uses `PlannedAction`
with a stable registry identifier and action-specific payload; the closed core
set uses `WorkflowHandoff` and `ChildWorkflowRun`. The owner
and execution mode remain separate core policy:

- CLI actions and workflow transitions are ww-owned.
- Skills, slash commands, prompts, and MCP prompts are agent-owned.

Plan items additionally carry an execution mode. CLI and extension items are automatic:
they remain ww-owned even if their declared inputs must first be collected from
an agent. Agent-facing inputs are not independent work items; the completion
instruction collects them and resumes the automatic command.
Skills, slash commands, prompts, and MCP prompts are explicit agent
instructions. An MCP prompt records the connection name and renders an
instruction telling the agent to use that connection before the configured
prompt text. Because ww does not execute agent-owned MCP calls itself, MCP
failures must be reported by the agent as functional failures. That preserves a
single task state machine where `next` retries a failed item. Workflow
transitions are a coordinator operation, separate from automatic command
execution.

Skipping a failed item is an exceptional operator action rather than an agent
retry policy. The CLI `next --force` path therefore asks the service what the
force would do first, refusing without a prompt when nothing is forceable, and
then requires an interactive confirmation that states that effect and
explicitly warns agents not to approve it without permission;
a negative or unavailable response leaves the failed state unchanged. This
preserves the normal retry behavior while allowing an operator to proceed after
resolving an issue outside ww. Forcing past a failed rule verifier also
waives, on the step it verifies, the rules it judged
(`WorkflowService._waive_verified_rules`, the step's `checks_waived`), so the
held completion is recorded without them, its artifact naming the waiver,
instead of being sent to a new verifier of the same rules.

`next --skip` is the operator's other way past an item, in any state rather
than only a failed one. As with `--force`, the CLI asks
`WorkflowService.skip_target` what it would pass over, refusing before any
prompt where it cannot apply, and then needs the operator's confirmation or
`--yes`. `transitions.skip_span` decides the items: a step with the rest of its
`step_span` from the cursor (completion hooks, substeps, assessment outcomes),
anything else alone; `transitions.skip_items` completes each of them with the
reason as its result, answers an assessment among them `skipped` (and waives a
`repeat_until` round), drops a goto the skipped step requested, and closes the
open assignment. `WorkflowService._skip` writes the given artifact through
`write_completion_artifacts` before that, stops any headless run on the
skipped items, and renders the next item's page without dispatching it, so
each skip stays one confirmed decision. Rule verifiers and repairs, item
collections, a pending assessment and a child workflow that has begun are
refused in `_skippable`.

Automatic commands preserve the boundary between executable source and
workflow data. Normal actions are stored as argument vectors; the compiler and
executor interpolate each argument independently and invoke the program without
a shell. Shell behavior is a separate, explicit action whose script is never
interpolated. It can receive dynamic values only through declared environment
variables or positional arguments. This representation is persisted in the
plan snapshot so a resumed run cannot reinterpret ordinary data as shell
syntax.

The YAML frontend mirrors this model: `argv`, `shell`, skill, slash-command,
MCP, and prompt action keys live directly on global handlers, steps, and
singular hooks. Only an ordered group uses the `handlers` container.

`AgentDiscovery` resolves actions from `.agents/` plus the directory of the
run's agent's `Layout`; an agent without a layout finds none. For an action
without an explicit kind, automatic resolution is one-way and singular: skill, then slash command, then prompt fallback. CLI
actions are already typed before discovery begins. This removes the prior
possibility of returning both a skill and a command for one configured action.

`../src/ww/actions/contracts.py` defines typed payloads, phase contexts, and
the internal action registry. Each built-in action has a module under
`../src/ww/actions/`; parsing chooses an action at the notation boundary. A
registered action validates its definition, plans and encodes its payload, and
produces instruction content. The compiler supplies interpolation and
discovery through `ResolutionContext` while retaining item identity, ordering,
hooks, dependencies, and shared policy. The instruction builder supplies state,
role, runtime, and execution settings through `InstructionContext`, then adds
completion values, metadata, artifacts, and continuation commands. Core
operations such as workflow transitions are represented separately from
registered actions, so persisted plans cannot mistake engine behavior for an
extension action. YAML uses `handoff_to` and `children.workflow` for those
operations; `action: {type: ...}` selects registered actions only.

Handler references retain shared precedence in the parser, while the action's
`override_definition` hook owns payload-specific inheritance.
Commands use it for permissions and prompts for text; aliases that share a
payload contract follow the same behavior. Preflight receives read-only
operation data and identity validation only. Recovery receives saved-operation
data and checker-only extension access, separate from the command executor used
for real execution; neither phase needs a fabricated plan snapshot.

Automatic actions additionally implement the optional typed execution contract:
they decide which effects to request and interpret their aggregate result, but
return only a typed result (success or failure, output, declared values, and an
optional workspace proposal). They never receive a plan snapshot, execution
state, persistence adapter, or lifecycle callback. Core validates that result,
records completion or failure, applies permitted values/workspace changes, and
advances the cursor. This keeps a new automatic action from acquiring an
accidental way to change workflow lifecycle policy.

Composite definition expansion has an internal planning contract in
`../src/ww/plan/constructs.py`. The compiler normalizes a `StepDefinition` as a
sequence, parallel group, assessment, item flow, child workflow, or leaf and dispatches it
through a checked registry. Construct planners request nested compilation, a
scoped annotated region, or a leaf emission; they do not receive the compiler,
mutable plan list, execution state, or persistence services. The compiler
remains the owner of lifecycle hooks, inherited policy, identities, positions,
and the flat `WorkflowPlan`. Assessment branches and item/child collections
carry immutable annotations, preventing nested scopes from leaking into later
siblings. The registry is internal, not a YAML plugin surface.

The `explicit` visibility setting is resolved while configuration is
normalized: workflow inheritance runs first, then each structural group,
items substep, and child stage inherits its nearest setting while preserving
an explicit `false`. The compiler stores the effective value on each plan
item; current-schema snapshots decode an omitted optional field as `false`.
Instruction pages render operation and per-file diff guidance from that saved value, while
ww-owned automatic work keeps its existing command and result output.

An automatic action may override the `preflight` hook. Core runs it before
recording the durable `in_progress` boundary; for extensions this verifies the
frozen provider identity before a handler can run. A rejected identity is thus
a configuration failure, not a synthesized unknown external outcome.

The execution context exposes read-only runtime identity and values plus narrow
effect services. Its command service executes exactly one declared segment and
owns durable start/result records, operation IDs, attempts, environment
injection, full output storage, and resume reads. `CommandAction` owns segment
ordering, interpolation, aggregation, and assertions; it asks the service for
already-completed output before rendering a segment, so recovery never
reinterprets completed work. The extension service preserves frozen provider
identity and settings while giving `ExtensionAction` the established extension
API context. Recovery checking is the `check_recovery` hook on
`AutomaticAction`, not a built-in action name, so any registered automatic
action can reuse the recovery coordinator without new lifecycle branches.

Recovery checks return an internal generic action result rather than an
extension-shaped value. A checker explicitly attests either the whole action or
one interrupted command segment. Whole-action attestation applies its validated
output, declared values, and proposed working directory through the normal
result path. Segment attestation records only that segment's stdout and resumes
the remainder; it cannot introduce values or a workspace change. `ExtensionAction`
adapts the public extension checker API at this boundary, preserving extension
compatibility without making every automatic action extension-shaped.

The registry is an internal extension point. To add an agent-owned action,
define separate immutable definition and planned payload types if they differ,
subclass `Action` (or `AutomaticAction` for work ww runs itself) and implement
its abstract lifecycle methods with a stable identifier and planned type.
Register it with `actions.register(...)` before loading configuration. A YAML
step or handler can select it with `action: {type: <identifier>, ...}`; built-in
shorthand retains its current syntax. Generic parsing, planning, snapshot, and
instruction consumers need no new action-kind branch. New automatic scheduling
semantics require a corresponding core capability and are outside this internal
registration boundary.

Registration rejects inconsistent actions before planning: the class must
subclass `Action`, owner and execution mode must agree, and automatic actions
must subclass `AutomaticAction`; the abstract base enforces the lifecycle
methods. Everything else core needs to know about a payload—durable command
segments, output attestation, what an operator may attest manually, artifact
attribution, extension binding—comes from one
`traits(planned)` call returning an `ActionTraits` value with plain defaults,
so core keeps the policy and actions only state facts about themselves.
Explicit action YAML can declare returned values as bare `variables` entries
(the model's `outputs`); core still validates and
persists them, so a custom automatic action can feed downstream values without
new parser or executor branches.

Profiles are resolved by the compiler only for workflow and step actions; they
tailor an agent's instructions without defining execution topology. A step
profile overrides the workflow default. The compiler prefers a matching profile
file in the selected agent directory's `agents/` folder, then inline/root YAML
text, and finally the profile name alone. The compiled plan stores the resolved
instruction, so it remains stable for the life of a task.

Every compiled workflow starts with ww's reserved `init` step, even though that
step is absent from the normalized workflow definition. Keeping it compiler-owned
gives YAML and future notation frontends one fixed requirement-capture boundary:
the agent corrects grammar and style, preserves meaning, and writes the task's
requirements artifact without analysis or planning. The step uses low reasoning
and deliberately ignores workflow profiles so workflow-specific behavior cannot
change this archival purpose. Configuration validation rejects any declared
step named `init`, but includes the implicit step when validating hook filters
and top-level artifact dependencies.

## Lifecycle ordering

The compiler emits workflow and step lifecycles in one ordered plan. Global and
workflow `before_start_workflow` hooks run once before the implicit `init` step.
At `start`, the manager immediately records the supplied `--requirements` in
the implicit step; it is never dispatched as an agent assignment. Each declared
step then runs `before_start`, the step itself, `before_complete`, and
`after_complete` in global, workflow, then step order. After the final step,
global and workflow `before_complete_workflow` hooks run once, followed by the
built-in summary or handoff transition. Workflow boundaries reject step filters
because their purpose is to provide one stable location independent of workflow
shape. Filters remove an item from the plan entirely. Because `init` is an
ordinary artifact-producing step in the compiled plan, a first
declared step can consume its artifact with `artifact_from: init`.

`before_abandon_workflow` hooks compile into the plan's separate
`abandon_items`, which the run's cursor never reaches on its own. A `start` on
a task with an unfinished run is refused unless it carries
`--abandon-open-run` (`WorkflowService._abandon_open_run`), so abandoning is
never the side effect of a retried start. Given it,
`../src/ww/abandonment.py` closes the step the run stood on as `failed`,
appends the hooks after the run's items with fresh records, points the cursor
at the first and sets `abandoned_by`, and the service stops the run's
headless agents (`HeadlessRuns.stop`); `_plan_gate` neither replans nor stops
a run while `abandoned_by` is set; `drain` then runs them with the ordinary executor, so their
commands keep the durable, recoverable ledger every automatic item has, and
closes the run as `abandoned` instead of `completed` when the cursor reaches
the end. Keeping them out of `items` leaves every rule that reads the plan's
end as completion untouched. They are restricted to automatic items because
no agent is present inside `start`.

The compiler carries declared values forward after both steps and hooks,
validates `{{name}}` interpolation data flow, binds available built-ins, and
preserves unresolved declared inputs for future execution. A plan is therefore
safe to render before a task exists.

Core variable names and value construction are owned by `../src/ww/variables.py`.
Every ww-provided value lives under `ww.` (`ww.task.id`, `ww.project.dir`,
`ww.metadata.<path>`, `ww.item.field.<name>`, ...); a user variable may not
start with `ww`. Stable values such as `ww.task.id`, `ww.task.slug` (the ID
with a child's `/` replaced by `-`, the one spelling run-report IDs and
`ww/git` names share) and `ww.task.workflows` are bound during compilation;
dynamic values are
resolved from current execution state when an instruction or automatic action
is rendered. This lets `ww.task.workspace_dir` follow a run's selected
checkout without freezing a path into the plan snapshot. ww's own namespaces
never count as "not available yet": only extension namespaces (and a per-child
stage's `ww.child.*`) stop a step for `value_unavailable`.

Durable metadata is separate from the workflow-value ledger. Agent-owned
handlers declare captures as `metadata.<path>` or `project_metadata.<path>`
entries of `saves`; the compiled item retains each agent-facing completion
name (the path as written, `project_metadata.`-prefixed for project scope),
dotted storage path, scope, and description so a
resumed run produces the same instruction. CLI plan items implicitly capture
successful, assertion-checked full stdout for each metadata save; no source
property is needed. The automatic executor uses the same `MetadataPublisher`
as agent completion: prepare while in progress, commit publication intents
with completion, then reconcile before continuing. Publication interruption
leaves durable intents, so recovery does not replay the successful command.
Task-scoped references use
`{{ww.metadata.<path>}}`, while project-scoped references use
`{{ww.project_metadata.<path>}}`. Both remain unresolved at compile time because a
value may be created by an earlier item or another task. Explicit namespaces
keep ownership visible and avoid implicit task-over-project shadowing.

## Execution and persistence

`ww lint` and `ww plan --workflow <name> --agent <agent>` remain read-only.
Linting validates the complete normalized configuration without requiring a
particular workflow or agent, so configuration feedback does not depend on
plan-rendering inputs or create runtime audit/state data. It also compiles
every workflow's plan, accepting one that compiles for any supported agent,
so errors only compilation finds, such as `select_rules_for` targets, fail
lint as they would fail `start`. `start` publishes one
authoritative task state document and drains leading ww-owned automation.
A manager-role `next` dispatches one structural assignment. For an ordinary
leaf, the assignment contains its preparation hooks, main action, and completion
hooks. Worker-role completion stores each agent result and advances through
eligible automatic and agent-owned items inside that bound. When the bound ends,
the durable assignment marker is cleared and control returns to the manager
before the next lifecycle starts. Assignments that follow and that ww performs
entirely by itself, with no agent item, value request, verifier, repair or
repeating assessment (`unattended` in `../src/ww/assignments.py`), run within
the same `next`, so a chain of handler-only steps does not cost the manager
one `next` per step. The chain stops at the first assignment that involves an
agent, and at any failure, wait, repeat round or handoff; a handler that fails
there has its repair dispatched by that `next`, as it would have been alone.

The terminal entry point (`../src/ww/cli/terminal_run.py`) checks the compiled
plan at the service boundary, before `start` creates state or executes init
hooks. Validating the compiled items covers generated steps, inherited hooks
and catalog handlers exactly as execution sees them. A static handoff's target
is checked here too, before the source workflow can have side effects. The
wrapper supplies init requirements and completes the built-in summary from
the saved handler results. Normal task creation, dispatch, completion and
recovery consequently use the same contracts for terminal and agent runs.

`run --verbose` passes a line sink, `Trace`, to `run_terminal`. The wrapper
reports the checked plans and each page it advances to, and sets it on the
service's `ActionExecutor.trace`, which reports each automatic item it starts,
every command segment (argv, directory, names of the variables the action
adds, exit status, duration and whole output), each extension handler call,
its own retries, failures and produced values. The executor only emits lines;
without a sink it does nothing, and the durable records are unchanged.

`../src/ww/assignments.py` derives assignment membership from step paths,
ancestors, lifecycle phases, coordinator kinds, and the final summary marker.
Execution state persists the assignment's first plan-item identity and
inherited model and reasoning settings; recomputing its bound from the saved
plan keeps reloads and dynamic materialization deterministic without fragile
cursor ranges. Parent preparation hooks are separate assignments, while
trailing parent completion hooks follow the last descendant. Dynamic items,
child coordination, workflow transitions, and successor execution instances
remain manager boundaries. An assignment covers one step and the hooks that
belong to it; items substeps follow the same rule, so the number of collected
items never changes assignment topology, and there are no item-only assignment
policies. A step reserved for the manager starts its own assignment. Each
covered item still has its own plan item and execution record. The instruction
builder prints the task requirements in full only on the assignment's first
agent page, pointing at `ww requirements` on its later ones, and lists
assignment items, automatic items, completed items, and the currently running
automatic item so a re-read page reflects live progress.

The same module collects the inputs of a completion window. Matching variable
requests share one value across its automatic handlers, so overlapping project
and workflow hooks do not make an otherwise valid transition fail. Conflicting
descriptions remain an error with the variable name and both item identities;
the instruction builder and completion validator use the same collection.

Declared `--metadata name=value` inputs are validated at the same completion
boundary and routed to the scope recorded in the saved plan. Completion first
commits the source item and its metadata publication intent in the authoritative
task aggregate; only then is metadata projected. A failed projection is retried
from that intent, so metadata never proves an uncommitted completion. Task
projection is serialized by the task lock. Project projection is keyed by the
producing operation and records the observed values for its keys: retry is
idempotent when the desired values are already present, while an intervening
different value is reported as a conflict rather than overwritten. Later items
are rendered or dispatched only after their task's pending projection succeeds.
`instruction` renders the detailed state, including the active
assignment or manager handoff and a live automatic operation as unfinished
rather than guessing that its process died. Roles describe caller responsibility,
not authorization, and omitted roles preserve the earlier service behavior.

`CallerRole` (`manager` or `worker`) is separate from `NextRole`, which adds
`operator`, a human who is never a caller. `operator_reason` derives from saved
state whether a task needs that human and why: failed work, child failure,
handler failure or interruption, or a disputed check. Those states use
`awaiting_operator`; `blocked` means ww is waiting on its own work, such as a
child workflow, a running automatic handler, or an interrupted idempotent
handler that `next` can replay. `replays_harmlessly` is shared by control and
recovery, so instruction pages do not ask for an operator decision when
recovery can safely proceed. The reason is carried by `Instruction`, keeping
instruction JSON, status JSON, and Markdown consistent.

The ledger records command segments separately, so a partial CLI failure retries
only the failed or unrun segment. Every finished segment is committed the moment
its process exits, success or failure, so the ledger is a durable boundary in
both directions: a success is never replayed to aggregate its output, and a
recorded failure stays a known outcome even if ww dies before the coordinator
writes the item failure. Each new run persists a unique execution-instance
identity in addition to its human-readable numbered run name. Item and command
operation IDs include that identity, so retries keep the same idempotency key while
resetting and recreating a task cannot recover an external effect from the deleted
execution. Older records retain their already-persisted operation IDs. Each command
also records its attempt count, and command actions receive those identities through
environment variables. Full stdout and stderr streams
live in stable, run-scoped output artifacts. Hot execution state keeps only a
bounded preview plus the artifact reference, which prevents one noisy command
from making every later transition rewrite its complete output. Recovery reads
the referenced stream when it must reconstruct output from completed segments.
The state also contains a recursive step
projection for human-readable parent/child status and a matching recursive
artifact layout. Parent steps begin with their first child and complete only
after their descendants and parent-scoped completion work finish.

Each compiled plan item carries the one-based declaration ordinal for every
level of its step hierarchy. Persisting this ordinal path keeps artifact names
ordered among siblings without asking storage adapters to reconstruct workflow
structure from a slash-separated name. The compiler assigns the values before
bootstrap filtering, and per-child expansion recalculates them when runtime
siblings are materialized, so artifact references remain stable representations
of the effective workflow hierarchy. `ArtifactAddress` in
`../src/ww/storage_adapters/base.py` takes the item's levels from the plan's
explicit `ancestors`, never by splitting its step path on `/`: a step named by
a handler reference, such as `ext/ww/git/handlers:git-commit`, and the
completion hooks that inherit its path are one level, not four. Each level's
name, and each hook's name, becomes one filesystem-safe segment (`/`, `:` and
`\` become `-`), while ordinary names keep their layout. When the ordinals and
levels still disagree, the error names both. Hook artifact filenames remain
keyed by their flat plan position because multiple hooks can share one step
boundary.
The `Step N of M` label of a step artifact comes from the same ordinals
(`step_label` in `../src/ww/plan/models.py`): the dotted ordinal path as `N`
and the highest top-level ordinal in the plan as `M`, so the label never
drifts from the file name and the total survives expansion and replanning. A
bootstrap request records its item's `step_ordinals` for the same reason: the
bound run's plan no longer holds the identity step, and the recorded ordinals
name both its file and its label.

Execution progresses through ordinary plan items. Completion-check rejection,
judged-rule verification, handler repair, automatic retries and interrupted
operation recovery retain their existing purpose and limits. Recovery history
keeps prior attempts and immutable stream references. Ordinary step artifact
paths use declaration ordinals.

Persisted model contracts use closed `Literal` sets across plans, execution
records, child coordination, and instructions. `PlanItem` validates
combinations that would make automatic dispatch ambiguous. Persisted loaders
reject malformed nested records rather than filtering them, and cross-layer
records use keyword construction so schema changes do not depend on field
position. Ruff, mypy, and pytest are development release gates.

Automatic work is persisted as `in_progress` before an external side effect.
A locked `next` settles that boundary: a recorded non-zero command exit is a
known failure and follows ordinary failure handling; otherwise the item is
`interrupted`, preserving completed segments while marking the outcome
unknown. `next` does not replay unknown work implicitly. `idempotent: true`
permits replay with the same operation identity; otherwise the operator chooses
`next --retry` or attests the result. A command that cannot be launched is a
known failure because no external process ran. Checker-capable automatic
actions can report success, failure, or unknown. Extension results are checked
against their declared structured outputs, and recovery checkers follow the
same validation contract as first execution.

Workflow handoff (`handoff_to`) is the supported cross-workflow operation.
Validation allows at most one, as the last top-level step with no applicable
completion hook or as that step's final `after_complete` hook. Its terminal
transition completes the source run and starts the successor as the task's next
numbered run. Both runs retain separate snapshots, state, and artifacts, and
the ledger records the source summary as `handed off to <target>`. General
nested workflow calls remain unsupported. `recommended_next_workflow` is the
operator-confirmed counterpart: it is frozen in the completed plan and starts
only after the operator chooses it.

Task state is committed through the storage adapter as one logical transition.
The filesystem adapter atomically publishes the task state as one index plus
one file per run. `.ww/tasks/<id>/state.json` is a slim index (format,
schema version, task ID, aggregate revision, active run, run order with each
run's revision, handoff and ledger). `.ww/tasks/<id>/runs/<run_id>/state.<revision>.json`
holds one encoded run (plan, execution state, items and children) with its own
extension snapshots, in a file named for the revision it was written at. A
commit writes the changed runs to new revision-named files, publishes the index
last, then deletes every run file the index no longer names. A reader opens only
the files the index it read names, so a crash before the index is published
leaves the previous revision fully readable; the orphaned files are removed by
the next commit. A missing or unreadable named file is a state error.
The adapter validates the active-run pointer and holds a task lock across read,
modification, and commit, using the index revision as the compare-and-swap
guard. Stale writers are rejected without changing the authoritative record.
There is no migration or fallback read of the earlier single-file layout; a
child task cannot be named `runs`. `ww.task_envelope` is the one tolerant
reader of both layouts: it takes from the index, inline runs or the run files
the index names only the envelope that no schema renames (task ID,
`written_by`, and each run's ID, workflow, status, times and description),
for the visualizer's reduced view and `ww tasks`.

A task's one-line description lives on each run's state (`description`, set by
`start` and omitted when absent); `ww.task_descriptions` validates it at start,
derives a child's from its parent's text, and picks the task's: the first one
its runs recorded. `ww.task_list` builds the rows `ww tasks` prints, one per
task and child, from the full record or, when that does not read, from the
envelope; it also owns `run_status`, the status the visualizer shows.
`ww.task_codenames` owns codenames, the operator's aliases stored per task by
the storage adapter (`read_codename`, `write_codename`, `lock_codenames`):
their rules, their uniqueness under the codename lock, and `resolve_task`,
which the CLI applies to every `task_id` argument but `start`'s and `plan`'s
before dispatch; `lookup` passes the codenames to `resolve_task_reference`.

The disk codec is separate from expanded domain serializers and public output.
It omits only versioned record defaults, deduplicates immutable extension
settings in a content-addressed table, and stores expanded items as changes
from the template plan. Decoding restores dense records before model and plan
digest validation. The stored plan digest is re-derived on load because plan
serialization and defaults vary by ww version. Run directories hold artifacts
and command output next to the run's own state file.

The task index and the run documents each have a format discriminator, a
schema version and `written_by`, the ww version that wrote the file; plan
snapshots and execution states nested in a run carry their own schema
versions. Each is a separate format in `ww.migrations.data`, which declares
every persisted format's current and oldest readable version and its chain of
pure `dict -> dict` migrations, one per version step. Every loader hands the
raw mapping to `upgrade` before decoding, so decoders and the engine see only
the current shape: an older file is migrated in memory, and written back at
the current version on the next commit that rewrites it (an unchanged run
keeps its document, `written_by` included, since `_same_run` ignores both
revision and writer). A newer version is refused naming the writer and
asking for an upgrade, except that a file at a higher version without
`written_by` is refused as a beta from before the versions were renumbered;
nested formats, which never carry `written_by` (`records_writer=False`), are
always read as newer, since their run document was checked first. A version
below the oldest is refused naming the ww to finish the task with. A document format migrates the compact mapping
before defaults are restored; a nested format migrates its expanded mapping
when it is decoded. `written_by` is in no digest or comparison. Decoders
read every field that has a dataclass default as optional, so an additive
field never needs a version. All of these formats use schema 1, with empty
chains, except the plan snapshot at schema 2: its one migration,
`ww.migrations.plan_snapshot.artifact_dependency_lists`, rewrites every plan
item mapping below the snapshot (plan, template plan, verification plans) from
`artifact_dependency` to the list `artifact_dependencies`. The rewritten plan
has a new digest, which `TaskRunAggregate.from_dict` re-derives, so the run
document is rewritten on its next commit. A plan construct ww removed from its
runtime is a `RemovedConstruct` in `ww.migrations.removals`, with a detector over the raw
plan snapshot mapping: `decode_run_document` runs the detectors on the
expanded run before decoding it, and a match raises `RemovedConstructError`
(a `StateError` the filesystem adapter passes on unwrapped), naming the task,
the run, the construct and the ww to finish it with. Only that task is
refused; scans across tasks skip it, as for any unreadable task. The list
is empty today. The separate CLI
audit log uses one invocation ID for each started/terminal pair, redacts
user-supplied completion values and failure text from command lines, and
rotates by size. Workflow recovery never depends on audit files.

The public persistence boundary is split into typed run, artifact,
task-metadata, and project-metadata ports. `TaskStorageAdapter` composes the
task-scoped ports; independent plan/state writes are not part of the contract.
Run queries, item and child reads, handoffs, and summaries derive from the
atomic aggregate. A behavioral suite checks missing records, compare-and-swap,
locking, artifact stability, and whole-task deletion across filesystem and
memory adapters. Project metadata has its own lock so unrelated task locks
cannot race updates. Metadata leaves are strings and leaf/object collisions
are rejected.

The supported model layers are normalized authored definitions
(`workflow_config.py`), compiled plans (`plan.py`), and persisted execution
records (`execution_models`). Persisted state is decoded in one current
format: every older record schema a format still migrates is upgraded to it
first, and every other task layout or record schema is rejected.

## Installation updates

`ww.__version__` comes from installed distribution metadata, with the
non-release placeholder `0+unknown` for a source tree that was never
installed; release numbers are chosen by CI and never written into the
source. Update notices share the CLI announcement
path: editable source installations use Git history; packaged installations
use `package_updates` to select newer compatible PyPI versions and persist a
per-environment/version daily cache. The PyPI request has a two-second timeout
and a response-size limit. Failures do not affect normal command execution.

`upgrade` is an explicit installation operation and does not initialise a
workflow or create task state. Before invoking the owning installer (pip or
pipx), or fast-forwarding an editable checkout to its fetched tracking branch,
it works out the version it installs (the newest compatible PyPI release, or
the release series in the fetched `pyproject.toml`). When that is a new major
version, `ww.upgrade_checks` judges the current project against it with this
build's own lists: the configuration findings of ww's migrations whose
`removed_in` the target reaches, and the runs of tasks in progress whose plan
holds a `ww.migrations.removals` construct the target removes
(`ww.open_work.runs_refused_by`). It refuses unless `--force`. Afterwards it
runs the new version's `migrate --check --deprecations` in a new process and
offers `ww migrate`; it never migrates. Prerelease selection follows the
installed version, with an explicit `--pre` override. The guard checks the
current project, not all projects sharing the installation. See
[features.md](features.md#update-notices-and-upgrading-ww).

## Release guarantees and intentional limits

### Version and compatibility policy

The package version identifies a release, rather than promising that every
internal representation is a public API. Before 1.0, a minor-version increase
may include an intentionally documented incompatible change; patch releases do
not intentionally change documented command-line, persisted-record, or public
extension API contracts. Release notes must call out an incompatible change and
the affected boundary.

Persisted plans and execution records carry their format versions, which
change only on a backward-incompatible change. The reader migrates a version
it still supports to the current one and rejects every other version rather
than guessing; see [compatibility.md](compatibility.md).
A plan stores each item's operation with an explicit type: registered
actions keep their identifier and type-specific plain payload, and resumed work
uses those saved payloads without resolving workflow configuration again. An unavailable action stays inspectable as saved data; instruction or
execution requests report the missing implementation.
Filesystem layouts, `.ww/` contents, and task records are implementation
details and must not be edited or consumed as a stable external API.

The documented extension API is the compatibility boundary for third-party
extensions. Extensions should declare and test the ww release range they use.
An extension API change is announced in release notes; removed public extension
API is deprecated for at least one minor release when practical. Internal
modules and bundled extensions are not a compatibility promise for external
code.

Recovery and persistence integrity are release criteria, not aspirational
properties. The release-gate suite exercises interrupted automatic handlers,
partial command recovery, publication failures, repeated completion requests,
child-start reconciliation, dynamic plan expansion, extension-store updates,
lock cleanup interleavings, and an extension installed as an independent Python
distribution. Every storage adapter must also pass the same behavioral
contract, including malformed identity rejection and compare-and-swap behavior.
CI runs these focused checks before the complete test suite.

Publishing calls the same release-gates workflow on each push to `main`
(`release.yml`); pushes to `dev` run only the gates (`dev-ci.yml`). After the
gates pass, a build job releases only when the push changed `src/`, `ext/` or
`pyproject.toml`: `scripts/release_version.py` continues `pyproject.toml`'s
version series from what PyPI holds and stamps the result into the build's
checkout, never into a commit; the job builds and checks the final wheel and
sdist and uploads those files as a workflow artifact. A publishing job
downloads that artifact and authenticates to PyPI through Trusted Publishing
in the `pypi` environment; only that job can request an OIDC token, and it
does not execute checkout code. A last job tags the released commit
`v<version>`. See [releases and development builds](development-releases.md)
for the release process, setup and retry behavior.

The guarantees for the current local execution model are:

- A run executes from its persisted plan snapshot. That snapshot is immutable
  within a revision; per-child materialization publishes a new numbered revision
  and matching execution ledger as one aggregate transition.
- Plan/state identity includes task, workflow, agent, configuration and
  plan digests, plan revision, ordered item IDs and positions, cursor bounds,
  active-item identity, and command-record correspondence. A storage adapter must
  reject an aggregate that breaks those relationships. The plan digest is
  compared within one ww version: decoding re-derives it, and the runtime
  compares it to catch a plan revised by another process.
- Writes to the same extension-store file are serialized, and replacement
  writes are atomic for unlocked readers. A dependent read-modify-write is
  protected only when the extension uses `update_text`; separate reads and
  writes do not acquire a transaction spanning both calls.
- Interruption after automatic work starts is represented as an unknown outcome
  and is never replayed implicitly, unless the handler itself declared
  `idempotent: true`. A segment that already recorded its exit is a known
  failure, not an unknown outcome. Completed command segments are retained,
  and retry, checker-based recovery, or operator attestation is explicit.
- Atomic replacement writes fsync the temporary file before the rename and the
  containing directory after it, so a committed state survives power loss, not
  only process death.

These guarantees do not provide exactly-once external side effects. An
extension without a checker may require an operator decision, and an extension
that writes outside its provided store is responsible for its own concurrency.
Cross-host locking, distributed scheduling, and automatic reconciliation with
arbitrary remote systems remain intended future capabilities rather than
current behavior.

## Runtimes

A runtime says where manager and worker responsibilities live, not what the work
is. The plan and command protocol are identical in both runtimes, and the
executor never branches on runtime.

`single` is one session switching between both roles. Its defining constraint is
that an agent cannot change its own execution settings, so a `single` run lives
with the session's model and reasoning and does not delegate hooks.
A parallel step is the one exception: its page asks the session to launch
its branches as subagents with their own settings (see
[Parallel steps](#parallel-steps)), and the `single` runtime instruction says
so.

`auto` keeps manager commands and recovery in the main session and gives
each assignment to a worker. The worker submits its own item and hook results
until explicit handoff, then returns the "Handoff to manager" block that ww
builds from the saved state (`instructions/handoff.py`): the items performed
with their outcomes, artifacts, checks, fix rounds and change set, plus the
worker's capped `--summary`. A step's checks are read from the report that
is current for it: a held completion's own re-check
(`HeldCompletion.report`, noted as "checks passed; rules being verified")
rather than the rejected attempt the record's last report still holds, and
an open step's last report is labelled the rejected attempt it is
(`HandoffStep.checks_note`), so the manager never reads a stale failure as
current. `HandoffBlock.run_completed` is set when the run the manager would
continue, the task's own or a child's parent's, has nothing left; the block
then ends by pointing at `status`, since `next` on a completed run is
refused and no page may name a command that errors. The service takes the open
assignment's items before a worker command runs, so the block can still name
them after the command closed the assignment. Every agent item dispatched in
an assignment, and the record a handler repair repairs, carries the
assignment's token as `worker_assignment` (moved with the token on
`--reassign`), so the block recovers an item from `execution_history` when
its record was replaced by a goto, replan, retry or verification round, and
a completed record that only holds repair artifacts still counts; an empty
list reads "none recorded". A manager page after the worker's own `fail`
(`operator_reason: work_failed`) presents the error as the worker's reported
reason rather than the saved/not-saved line other stops use. A repair's
bootstrap page carries `Instruction.repaired_step` and
`repaired_assignment`: the step a rule-repair or handler repair serves and
the latest assignment whose worker performed it, to which the manager gives
the command when that worker is still available. When the assignment ended with
an assessment, the block also carries that step's name and its pending
outcome labels (`choosing_outcome_of`, `outcomes`, from `pending_assessment`),
so its manager line is one `next --outcome <label>` command per label rather
than a plain `next`, which with an outcome pending re-renders the choose page
instead of reaching `select_assessment_outcome` (`--force` still does, and is
refused there). `WorkflowService` builds the block in one method, used by both the completion
path and `ww handoff`, which reprints it for an ended assignment from the saved records. A worker's `complete`
on a `role: manager` item is refused; the manager completes it with `--role
manager`. `next` while an item is open follows the same ownership: the page is
shown again when the session asking holds the open item (every item in
`single`, a `role: manager` item such as an interactive step in `auto`), and
refused for a worker's open item with the three ways out named,
`instruction`, `complete`, and `next --reassign`.
A step's `role` says who performs it, and it is resolved along the same chain
as the profile: workflow, enclosing steps, the step. For a `role: manager`
action the compiler clears profile and execution-selection hints, so
orchestration cannot accidentally treat inherited or step-level agent, model,
or reasoning values as a delegation request. The role is persisted with the
compiled item to keep resumed instructions equally local. `subagents` follows
the same chain and is a separate question: not who performs a step, but
whether its performer may spawn helpers of its own; the compiler keeps it on a
manager's step when it clears the worker shape, and the page states it.

Ownership of an assignment is enforced, not only described. The manager's
`next` mints a token for each assignment it opens and stores it beside the
assignment in the task state; the worker's pages carry it, and every
worker-role command of the `auto` runtime must present it. The token is
closed wherever the assignment ends, so a worker that outlived its assignment,
or one told to do the manager's step, is refused by the service rather than
trusted to stop. The manager is identified by its role, not a token, which is
what lets it recover the open token from state after its own context was
compacted.
A worker may delegate one bounded hook when its runtime permits, but remains
responsible for completing that item; nested workers cannot take over manager
commands or submit the same item independently. Worker selection still belongs
to the manager. The compiled plan preserves the fully inherited requested agent,
model, and reasoning on every item, while assignment and item records preserve
caller-reported selections independently. This separation keeps authored intent
stable when the manager chooses `auto`, a close substitute, or a bounded
delegate for one hook.

`../src/ww/runtimes.py` holds the instruction text and is the single source for the
`runtimes` catalog. Instructions are guidance to the agent, never execution:
nothing in the executor branches on the runtime. The selected runtime and the
manager's start-time model/reasoning are persisted in execution state so a
resumed instruction preserves that guidance. Manager dispatch records the
assignment's intended settings, and each activated agent item records the
reported model/reasoning as execution provenance. ww does not launch a model or
change a live session's settings.

The presentation contract distinguishes durable state from command context.
JSON retains control, role, request, and selection fields for integrations.
Markdown turns the same state into one role and one next action. The public
`status` command projects only the current task identity, workflow step and
state, plus runtime and execution selection, so scripts and agents can inspect
progress without loading role-specific work instructions. `instruction` owns
the full normalized instruction rendering for work resumption and delegation.
`start` and explicit `instruction` service paths mark their instructions for a short
manager introduction; internally generated responses do not, so worker continuations
do not repeatedly pay that token cost. `WorkflowService` also sets
`Instruction.session_continues` on a page that answers the command of a
session which read the page before it a moment ago: `complete` (through
`_continues_session`) in `single`, for the manager in `auto`, and for an `auto`
worker while `assignment_continues`; and `next --outcome` in `single` or for
the manager. `dispatch_own_step` carries the flag onto the manager's own next
step that `complete --role manager` dispatches. The Markdown adapter's
`_continues` accepts the flag for a page that is not stopped for the operator,
failed or interrupted and carries no `handoff_block` (a worker's last reply,
which the manager reads), and every trim (the generated-by line, manager
introduction, rules notice, requirements pointer, next steps, previous
artifacts, the guidance before the completion command, the `fail` block, a fix
page's draft) checks it, so pages from `start`, `next` without an outcome and
`instruction` are untouched. A repeating-assessment or verification page
renders `handoff.repeat_brief`, one line with the round and when it ends,
instead of `repeat_markdown`'s relay protocol and JSON, only in `single`: in
`auto` the manager relays that protocol between sessions, so it stays in full.
The JSON adapter is unaffected beyond reporting the flag. Caller role disambiguates an
`auto` handoff from a manager inspecting the same pending state.

## Extensions

Handlers, modes, and commands can come from outside the project. An extension is
`vendor/name`, and `../src/ww/extensions/api.py` is the whole contract a third party
codes against.

Two decisions shape everything else.

**References are always qualified.** An extension is addressed as
`ext/<vendor>/<name>/<section>:<item>` and its items are never merged into the
project's bare namespace. Two extensions may both define `git-commit` and
neither shadows the other or a project handler, so installing one cannot change
the meaning of a name already in use. That property is what makes automatic
discovery safe, and it is why no `extensions:` allow-list is needed: nothing
discovered has any effect until it is named in full.

**Extensions provide no workflow hooks.** A workflow hook decides when work runs against a
particular workflow and step. That is knowledge the project's configuration
holds and an extension cannot; an extension supplies the work, never its
placement.

**Discovery is metadata-only; execution is trusted.** The registry learns
identifiers and source identities from directory layout, bundled resources, and
entry-point names without importing extension modules. It loads code only when
a workflow references that extension or an operator explicitly asks for its
catalog or command. This keeps saved-state commands and unrelated workflows
usable when another extension is broken. Loaded extensions still execute as
trusted in-process Python: qualified names prevent namespace collisions, not
import-time side effects or access to the host process.

An extension handler compiles to a sixth plan kind, `extension` — ww-owned and
automatic, like `cli` — but it runs in ww's own process rather than as a shell
command. That is what lets it remember: `ww/git`'s `git-commit` records each
commit it makes to `../.ww/ext/ww/git/commits.jsonl`, which `./ww extension ww/git
commits` reads back. Each extension's store is namespaced and reached only
through the store object. Writes to one store file are serialized, replacement
writes are atomic for unlocked readers, and `update_text` holds the same file
lock across a complete read–modify–write operation. Extensions must use that
operation when new state depends on old state; separate reads and writes do not
form a transaction, and atomic replacement alone cannot prevent lost updates.

Such records outlive the task state they belong to, so two optional hooks keep
them from shaping a later task under the same ID. `claims_task` reports that an
extension still holds a task ID, and generated-ID claims ask it after task
state and `reserved_paths`; `forget_task` drops the task's records, and
`reset` calls it. Both reach the extensions listed at the root or in the
task's project, even with an empty section, and any with a store, since a
handler referenced without settings still writes records. `ww/git` claims an
ID with a branch record or an existing task branch, forgets the task's and its
children's branch and commit records, and trusts a recorded base only for the
same branch while that branch exists; otherwise it resolves `base_branches`
again.

Unlike a shell handler, an extension handler has no per-command ledger: it is
one unit, and an explicit retry re-runs it whole. The extension API can expose
a tri-state checker for interrupted operations; checker errors remain unknown
rather than becoming ordinary handler failures. It can also expose an input
validator for its `provide` values. Core runs it through
`AutomaticAction.validate_inputs` from `complete`, before the step result or
the values are saved, with a context that offers handler lookup only — no
store, workspace, or effects — so a refused value is a refused completion,
not a recorded failure. The same boundary makes retry honest about values: a
failed automatic item that declares `provide` drops those values from the
workflow values when it is returned to pending, keeping them on its record,
so `drain` raises the ordinary input request again and the page can show what
the handler was given last time. A successful one drops them too
(`release_provided_values` in `../src/ww/transitions.py`, called from
`ActionExecutor` after the handler's record is written), except the names a
later item of the same completion window still declares, which stay until
that item has run; the supplied values remain on the record's
`supplied_values`. Workflow values thus hold only what no consumer has used
yet, and a later consumer of the same name, a commit after a review group,
raises its own input request instead of reusing the earlier value. A
handler that needs its inputs only sometimes declares a precondition,
`ExtensionHandler.needs_input`, which the compiler carries as
`ProvidedVariable.conditional` on the plan item and `ActionExecutor.needs_input`
evaluates through `AutomaticAction.needs_input` with the handler's ordinary
context: `drain` consults it when the item's values are missing and runs the
item without a request when they are not needed, and the completion window
(`completion_inputs.py`) accepts a conditional value left out, so a commit on
a clean workspace neither asks for a message nor stops the assignment; once
ww has requested the value, it is required. The "steps completed since this
handler last ran" list of a request is keyed on the handler rather than the
plan item: the builder reads `item_executions` and `execution_history` for
any placement of the same handler, skips a run whose result says it found
nothing to do, and orders records completed in the same second by plan
position. A
reference's `args` are the other input:
the name-only handler carries them, the compiler checks their count against
the handler's declared `arguments` and validates their templates like shell
`args`, the plan payload keeps them (omitted when empty, so older plans read
unchanged), and the extension service renders them with the item's values
into `ExtensionContext.arguments` when the handler or its checker runs. The
compiled item stores the
reference and declared output names rather than the callable, so a persisted
snapshot stays readable without loading anyone's code, and an unknown extension
or item fails at compile time — before a task exists.

The item also records the public API version, extension version, provider
source, source fingerprint, and that extension's settings. Dispatch uses the
recorded settings and rejects a different version, API version, or provider
source (`ExtensionRegistry.validate_identity`, comparing
`ExtensionIdentity.compatibility`); the extension receives a detached copy of
the recorded settings. The fingerprint is recorded for audit only: like ww's
own code, an extension may be fixed in place while a task is in flight, so a
change in behaviour is signalled by a version bump rather than by the bytes of
the file. For the same reason none of these fields is part of an item's
definition when a run compares plans (`replanning._EXTENSION_ADOPTED`), except
the version's major part (`registry.major_version`: the leading number, or the
whole version when it does not start with one), which `_definition` adds as
`extension_major_version`. The configuration digest
(`WorkflowService._configuration_digest`) covers the root's extension settings
and the current `compatibility` of the extensions the given plan runs
(`replanning.planned_extensions`, which skips items planned without an
identity): the saved plan's when `_compare_plan` checks a run, the compiled
plan's at `start` and handoff, and the new template's for the digest a replan
records. Only those extensions are loaded; one that no longer loads leaves the
run on its saved plan, like a configuration that no longer loads. So a new
version, API version or source of an extension the run uses makes the next
`next` compile again: a minor or patch change leaves every definition equal
and `keep_plan` adopts the current identity and settings without a
`plan_changed` stop, while a new major version changes the definition of
every item running the extension and stops for the operator, whose
`--keep-plan` adopts it into the saved items and whose `--replan` reruns those
items with the rest of their step. Either choice records a digest the next
comparison reproduces. Dispatch therefore rejects an identity only when the
extension changed after the last `next`, such as between `next` and the
`complete` that runs its hook.

`_load` accepts an extension whose `api_version` lies between
`MIN_SUPPORTED_EXTENSION_API_VERSION` and `EXTENSION_API_VERSION`
(`extensions/api.py`), with separate errors for an API newer than ww knows and
one it no longer supports. It then asks `extensions/deprecations.py` for a
notice per `DeprecatedApiFeature` in `DEPRECATED_API` (feature, `deprecated_in`,
`removed_in`, replacement and a `used_by` detector over the loaded
`Extension`) that the extension uses; the registry keeps them as `notices`,
which the CLI prints after the command as `ww warning: Deprecated: ...` and
`ww lint` lists as `Notice:` lines. `DEPRECATED_API` is empty today.

An `Extension` may declare `settings_migrations`, configuration migrations
of its own section judged against its own version. The registry applies
them in `settings`, file by file: `_section` migrates each settings level's
section (`ProjectConfig.levels`, or `ProjectSettings.levels` for a project's
own files) before merging them, and adds the notices to `notices`; an
extension without migrations takes the merged section as before.
`frozen_settings` applies them to the copy a saved plan froze
(`action_execution.item_settings` and frozen variable-override bindings)
each time it is used. The stored copy is not migrated when the run document
is decoded: decoding is a pure function of the file, the copy is
content-addressed by its hash, and the extension's code is loaded only when
something runs. `settings_migrations()` loads every configured extension for
`lint`; nothing else loads an extension for its migrations.
Project-extension fingerprints cover `extension.py`; installed-provider
fingerprints cover distribution name, version, and entry-point metadata. The
plan schema requires identity metadata.

Extension settings live in `../ww.json`. Initialization merges
missing defaults without replacing existing extension choices. The split is
deliberate: `../ww.yaml` says what a
workflow does, and the project config says how the tools around it behave. ww
validates the file's shape and hands each extension its own section untouched —
it cannot know a third party's schema, so an extension validates its own
settings and reports its own errors. The cost is that a typo surfaces when a
handler first runs, which is why `ww/git` carries a `settings` command that
prints what resolved. A section naming no installed extension is rejected: a
block that silently applies to nothing is worse than an error, because the file
looks configured and the behaviour never changes.

Discovery registers ww's bundled extensions first, then
`<root>/ext/<vendor>/<name>/extension.py`, then `ww.extensions` entry points.
The `ww/git` source remains in the repository's `../ext` directory for local
development, but Hatch includes it as package data and the registry loads it as
a bundle; editable installs fall back to that source path. This means a target
project never has to copy `ww/git` merely because ww was installed elsewhere.
Duplicate identifiers remain an error rather than a precedence rule, so a
project cannot silently replace a bundled extension. The one exception is a
project root that is itself a source checkout of ww, recognised by
`src/ww/extensions/registry.py`: its `ext/ww/*` is a copy of ww's own bundled
extensions, possibly another version, rather than something the project adds,
so discovery skips it and the running install's bundled copy is used. Without
that, an install from one checkout (such as a development install) could not
run in another checkout of ww. Other vendors' extensions in such a checkout
are discovered as usual. Packaged entry points use
`vendor.name` as their entry-point name so the registry can identify and
deduplicate them without importing their modules. On load, the public API
version, contribution types, normalized names, unique handler/mode/command/variable
names, and callables are validated at the boundary; handler and command return
shapes are validated after invocation.

Variable overrides are intentionally narrower than handler outputs. A referenced
extension may override only a variable already defined by core; it cannot add a
new global name, and two extensions cannot claim the same variable. Overrides
are evaluated from live task context, while unreferenced extensions remain
unloaded. This preserves explicit activation and lets `ww/git` recover the task
workspace from its recorded worktree when persisted working-directory state is
not sufficient.

## Concurrency

Two `ww` invocations in one project are unrelated processes competing for the
same files, and nothing in the CLI's shape prevents an agent, a human, and a
hook from overlapping. The failure that matters is silent: two processes read
one `state.json`, each decide the next item, and one overwrites the other, with
no error anywhere. Atomic replacement does not help — it only guarantees that a
reader never sees half a write.

The fix is one exclusive lock per task, held by `WorkflowService` across a whole
`start`, `next`, `complete`, or `reset`. The span is the unit that needs
protecting, so that is the only place the scope is taken: the persistence
storage adapter's methods assume the caller holds it, and `lock_task` on the port is the
documented boundary, defaulting to a no-op for storage adapters with no shared storage.
Two further scopes cover what no task owns — `ww init`, and the
`../.ww/executions.jsonl` log every command appends to across tasks.

Reads are deliberately unlocked. Replacement is atomic, so a reader always sees
a whole aggregate document; `RunCoordinator.load` selects the run, state, and plan
snapshot from that single decoded revision. Locking reads instead would make
`instruction` and compact `status` reads queue behind a command that may be running a CLI handler—the command you
reach for when something looks stuck.

Locks are advisory POSIX locks on sidecar files under `../.ww/locks`, never on the
guarded file itself, because atomic replacement swaps the target's inode and
`reset` deletes whole task directories. The kernel drops them when a process
dies. Handoff order between waiters is unspecified — no operating system
promises FIFO — and `WW_LOCK_TIMEOUT` bounds every wait so real contention fails
loudly rather than hanging.

Sidecar paths intentionally outlive the lock that used them, so their presence
does not mean a task is stuck. `ww cleanup` takes an exclusive maintenance gate
while normal lock users hold it shared; it can therefore remove inactive
sidecars only after every holder and waiter has left, without splitting a race
between old and newly created lock inodes. The command log records an operation
as `started` before work begins and adds `ok` or `error` when it returns. This
leaves useful evidence when an outside runtime terminates a command mid-flight.

## Deferred nesting

Definition models support recursive child steps. The compiler retains every
parent lifecycle boundary while emitting leaf work as a flat sequence with a
hierarchical step path and immediate-parent reference. The executor persists the
matching state tree: a parent begins with its first child and completes after
its last child, without forcing plan rendering or agent instructions to become
nested.

Hook filters share that hierarchy. Bare names retain a convenient broad match,
but an exact logical path takes precedence when a wrapper and nested leaf share
a name. This lets completion hooks target the wrapper boundary without firing
inside its child sequence. Slash-separated logical paths select one nested
branch precisely. Items substeps are compiled once under their plain logical
path, so hook configuration does not depend on the collected items.

General workflows nested inside workflows, returning workflow calls, and chained
handoffs remain deferred.

## Task runs

A task is a durable container rather than a single workflow execution. Every
sequential workflow run persists its plan snapshot, execution state, and ledger
history in the task-root `state.json` index and the run's own
`runs/<run_id>/state.<revision>.json`. Numbered run directories also hold artifacts or
command output when those exist. Separate task-root metadata keeps
the task identity and cross-run values independent from execution publication.
This separates immutable run history from the task identity needed by future
external trackers such as Jira.

The task root also retains the generic metadata object shared by all of those
runs. Agent completions can update only paths declared by the active plan item,
while prompts, automatic commands, extension contexts, and workflow transitions
can consume them through the `ww.metadata` interpolation namespace. The
`metadata <task-id>` command exposes the complete object as JSON for inspection
without making the execution aggregate the source of truth for it.

Project metadata provides the same validated dotted-path model across task
containers through the explicit `ww.project_metadata` namespace. It is read live
when actions are rendered, supporting project-wide discoveries that evolve over
time; workflows needing a stable per-task value must capture that value into
task metadata. `metadata --project` exposes the shared object without coupling
its lifetime to any task.

The compiler appends ww's internal `update-workflow-summary` action as the
final `before_complete_workflow` handler for every non-handoff workflow. It
supplies the concise summary value, and the executor records it only after that
handler completes, keeping the task-wide ledger aligned with durable workflow
completion without requiring workflow configuration.

## Replanning a running task

`replanning.py` owns how a run takes a changed workflow definition. The
snapshot keeps the configuration digest it was compiled under and, when a
bootstrap request performed the first step, that step's name
(`bootstrap_step`), so the workflow can be compiled again exactly as the run
started. The manager's `next` and `instruction` compare the digest first and
compile only when it differs; `plan_change` then compares the saved template
with the new one item by item, ignoring placement fields (`id`, `position`,
`step_ordinals`) and an extension item's identity and settings
(`_EXTENSION_ADOPTED`). Changes are listed by aligning items on their identity
(workflow, step, parent, phase, name) with `difflib`, as added, removed,
moved or changed, each changed field with its compact JSON before and after.

The new concrete plan follows the new template's order (`_entries`). Each
concrete item maps to its template origin: its own ID, or for a generated
verification or repair item the item it serves. An unchanged template item
keeps its concrete items, its per-child expansion and generated items
included, with their records wherever they now sit; a changed or added item
is the newly compiled one with a fresh record. A fresh item renews every
later item of the same step, of a step inside it, or of a step around it
(`_related`), since those finish the work it redoes, and drops generated items
serving a renewed one; sibling steps keep their records. Fresh records use a
`replan-<revision>` operation scope, displaced finished records move to
`execution_history`, and the plan revision is bumped. The cursor moves to
the earliest fresh item, or stays at the item it was on; when that takes the
run off its current item (`_rewinds`), whatever stopped the run there (a
failure, an input request, an open assignment) is cleared. `reruns` names
only finished items that run again, which is what the operator confirms. A
changed expanded per-child stage, recognised as template items
(`child_template`) the run has expanded, and a replan that reruns or moves
the cursor back past a children step with a record refuse the replan.
`keep_plan` adopts the new digest and the current extension identity and
settings without otherwise touching the plan, which is also how a change
that leaves the run's template as it is gets taken silently.

## External task identity bootstrap

Most tracker-backed workflows do not know their durable ID until an agent has
created or fetched the external issue. The first declared workflow step may
declare exactly the variable `task_id` and therefore has a narrow bootstrap role when `start` is called
without an ID. ww records that short-lived request under `../.ww/bootstrap`, runs
only that agent-owned action, and binds the returned normalized ID before it
creates any task state, branch, worktree, run ledger, or ordinary lifecycle
hooks. This avoids a misleading generated `TASK-*` directory becoming the
identity of a Jira-backed task.

Bootstrap binding is resumable: the request is marked `binding` before the
task aggregate is published and `completed` afterwards. A retry reuses the
persisted external ID, either publishing the missing aggregate or completing
the request marker for an aggregate that was already published, without
starting a duplicate run.

Once bound, ww starts the regular workflow under the external ID and preserves
the bootstrap artifact alongside the run's step artifacts. The identity action
itself is omitted from the ordinary plan because it has already happened; normal
`before_start_workflow` hooks and the implicit `init` step then run against the
real task. An explicit task ID is
authoritative, so `task_id` cannot be supplied by a normal completion. Keeping
this as a special first-step contract — no hooks, nesting, or additional
provided values — makes the boundary visible and lets tracker integrations stay
ordinary MCP-backed agent work instead of becoming a Jira-specific subsystem.
Both omission of an already-completed bootstrap action and removal of an
authoritative `task_id` input are compilation options. The service does not
rewrite a compiled plan, and `plan` can therefore request the same
interpretation that `start` persists.

## Task worktrees

An extension may select a working directory for a run. The git extension does
so when it creates a task worktree. The executor persists that directory with
the run state, exposes it in agent instructions, and uses it for later shell
and extension handlers. This keeps branch creation, agent work, and automatic
commits in the same checkout instead of silently falling back to the root
worktree.

The same selection is exposed to workflow interpolation as
`{{ww.task.workspace_dir}}`. Core resolves it to the canonical project root (or the
persisted working directory); referenced extensions then receive a constrained
override opportunity. The Git override prefers the primary checkout when it is
on the exact task branch and otherwise uses the selected or recorded worktree.

An agent instruction calls the selected checkout the task workspace and makes
it explicit with a `cd` command. The neutral name covers both a linked worktree
and the primary checkout when it already uses the configured task branch.
When an operator invokes ww from that linked worktree without `--root`, CLI
root discovery follows Git's common directory back to the primary checkout, so
the task ledger, `.ww` runtime, and configuration remain shared rather than
being recreated inside the worktree. An explicit `--root` remains authoritative.
Pointed at a linked worktree of a ww project, it opens a separate store there,
so every such command warns on stderr that ww without `--root` does not read
it, and `start` refuses to create a task in it unless `--separate-store`
asks for that store deliberately: sandboxed agents passing `--root` from
their worktree otherwise created tasks the operator's ww never saw. A task command that finds no task names the other store when that store
holds it: the primary checkout's, under a `--root` at a worktree, or the current
worktree's own, without `--root`.

ww's configuration (`ww.yaml`, `ww.json`, rule files, the check store and
the files checks declare) is therefore never read from the worktree, whose
branch may predate it. It is read from `Storage.config_root`: in a Git project
a read-only copy of a commit (see
[Configuration snapshots](#configuration-snapshots)), otherwise the root.
`{{ww.root}}` (and `WW_ROOT` in every check's environment) names that
directory, so a check defined there runs in the worktree against its change set
while reaching its own scripts and configs there. A page whose working
directory differs from it carries `Instruction.config_root`, with
`config_commit` and `config_ref` for a copy, and tells the agent to read ww's
configuration only there or through `$WW_ROOT`; `config.rules.shown_source`
prints rule files relative only when ww runs in that directory, otherwise by
their absolute path there.

The git extension separates `start-task-branch` from `create-worktree`. The
first establishes the task branch without occupying it when worktrees are
enabled; the second may be placed independently in workflow hooks and is a
no-op when worktrees are disabled. If the primary checkout already uses the
task branch when either handler runs, it is selected as the task workspace.
This lets an operator deliberately use the primary session for task work
without ww creating or directing work back to another checkout.

Branch-name formats are named strategies in the Git extension configuration.
Normally the workflow name selects a strategy before the extension falls back
to `default`; `start --branch-strategy` records an explicit selector in the
run's durable value environment. Keeping the selector with execution state,
rather than changing project configuration for one invocation, ensures delayed
hooks, retries, and bootstrap ID binding resolve the same branch name. An
explicit name must exist, because silently falling back would make the CLI
override misleading.

Base-branch selection belongs to the Git extension's project settings rather
than the workflow plan. A global literal or command-backed base can be replaced
for a named workflow; structured `argv` execution keeps arguments separate from
shell syntax. The selected branch is recorded when the task branch is created,
so later worktree creation, retries, and return-to-base behavior use the same
resolved value even if a command would subsequently produce something else.
A handler that finds the task branch ready instead of creating it (it exists
already, or the checkout is on it) back-fills the record (`_adopt_branch`),
so `{{ww.git.*}}` and later handlers see it too. Current-branch mode
records nothing on purpose: a record means "the task has its own branch",
and direct-work reconciliation would then read `base..branch` instead of
finding the commits that name the task. With no record, the namespace's
resolvers derive values from settings and git (`_derived_branch`): the task
branch only once it exists, its base from the parent's branch or
`base_branches`, never from whatever the checkout happens to be on. The
namespace declares `recorded_by` (`start-task-branch`, `create-worktree`),
and `ww lint` compiles every workflow and warns when one reads an extension
namespace whose `recorded_by` handlers none of its items run.

The git extension treats that selected checkout as a safety boundary. Before
its commit handler stages work, it confirms the workspace is the Git worktree
root and validates every changed path; it then validates the staged index again
before committing. This makes a mistaken workspace or an escaping path a hard
failure instead of silently committing from a different checkout.

After staging, the handler also requires a non-empty index before it invokes
`git commit`. This keeps hook failures meaningful in repositories that use
pre-commit tooling such as Husky and lint-staged: an ignored or otherwise empty
change set is reported by ww directly instead of being misrepresented as a hook
integration failure.

## Configuration snapshots

An operator switching branches in the main checkout must not change what a
running task's agents read. In a Git project, `../src/ww/config_snapshots.py`
therefore reads ww's configuration from a commit, never from what is checked
out. `ConfigSnapshots(root)` resolves `config_ref` from the checkout's
`ww.json` levels. `config_ref` says where snapshots come from, so it is never
read from one. Its default is the ww/git `base_branches.default`. It resolves
the ref to a commit and materializes `<root>/.ww/config/<sha>/` without a
checkout (`git ls-tree` and `git cat-file`). The materialization starts from
`ww.yaml`, `ww.json` and `ww-rule-automation.json` and follows every YAML or
JSON string that names a committed file, every `{{ww.root}}/<path>` and
`$WW_ROOT/<path>` reference, every rule directory's `*.md`, and in a rule
file's frontmatter the files its `check` reaches or lists in `files`. The
walk is `reached_files.scan` over a `ConfigFiles` source, the commit's tree
here; it also returns the files a command reaches (`Reach`: a mapping with
`argv` or `shell`, its root references and its `files` or `config` list)
that the source lacks, which the snapshot keeps in `.ww-reached-files.json`
inside the copy. A copy without that record was written by an earlier ww and
is written again and swapped in. Every command warns from the record
(`ConfigSnapshots.missing`); reading the checkout, `checkout_missing` runs
the same scan over `CheckoutFiles` and keeps it in `.ww/reached-files.json`
with a digest of every path it looked at, reused while their `stat`s match.
A project in
a subdirectory of its repository is addressed through `rev-parse
--show-prefix`. The copy is written to a temporary directory, made read-only,
and renamed into place, so a reader never sees half of one. One commit has
one copy, reused by every reader, and a missing copy is written again on the
next read. The result is a `ConfigSource`, a directory plus the commit and
ref it came from. Without Git, with `config_ref: false`, with a default ref
that does not resolve, or with a commit that has no `ww.yaml`, the result is
`ConfigSource(root)`, the checkout as before. An explicit `config_ref` that
names no commit is a `ConfigurationError`.

`Storage(root, config=ConfigSource)` keeps the two apart: `config_root` is
where the configuration is read (`config_path`, `project_config_path`, the
`RuleStore`, `resolve_rules`, `CheckScope.root`, the `{{ww.root}}` value,
the extension registry's `ww.json`), and `root` is where everything ww writes
lives: task state, locks, executions, logs, rule statistics, disputes and the
configuration edits ww makes. `config_files._levels` reads the local level
(`ww.local.*`), which no commit holds, from the checkout that
`checkout_directory` derives from a snapshot path, so it still applies on top
of the copy. A snapshot is read through the same loaders as the checkout, so
configuration migrations apply to it in memory; nothing rewrites it.

The CLI chooses the source once per invocation (`_config_source`). Commands
that edit the configuration or read none of it (`init`, `lint`, `setup`,
`onboarding`, `inspect`, the writing `rules` commands, and others) read the
checkout, where the edit is made and committed. A command that addresses a
task whose run has pinned a commit reads that commit's copy. Every other
command, `start` included, reads the ref's current commit. `start` records
that commit and ref on the run (`ExecutionState.config_commit` and
`config_ref`). The pin is carried across handoffs, and child tasks inherit
it through the process's storage. `WorkflowService.refresh_configuration`
(`ww config refresh`) moves an open run to the ref's current commit, and the
next `next` compares the plan with it like any other configuration change.
`TaskStatus.config` reports the pin and how many commits the ref has moved
ahead. Pruning keeps `configuration_pins()`, the commits open runs read, plus
the ref's current commit. `ww config prune` runs it, and so do `next`,
`complete`, `reset`, `cleanup` and `config` after they succeed, and a
failure there never fails the command.

The copy holds only committed configuration and the logic files checks name.
Documents named in step text are read in the worktree. Tools come from
`PATH` or the step's directory, so `rules convert` refuses a `--config` file
that Git ignores (`rule_conversion.require_committable`).


## The state folder

`../src/ww/state_directory.py` is the one owner of where state lies:
`state_directory(root)` is `root/.ww`, or the folder `WW_STATE_DIR` names, and
`Storage.runtime_path` is the same for code that has a `Storage`. Nothing else
spells the path, but for the committed files under `.ww` (`config_files`:
`SHARED_RUNTIME_FILES`, `FEATURES_DIRECTORY`), which never move. It reads only
the environment, so child processes resolve the same folder.

References are stored in one form, `.ww/...` (`state_reference`), and read
through `resolve_reference`, never as `root / reference`; text names them
through `reference_label` and `state_label`. `state_directory` remembers every
moved folder it resolved: `config_files.checkout_directory` finds the checkout
of a configuration snapshot there, since its path no longer tells, and
`changes.all_files` skips it without git. With git, the ignore file
`prepare_state_directory` writes keeps the folder out of every listing. The
CLI calls `check_state_directory` before it reads anything in the folder.

## Sides and peers

`../src/ww/sides.py` names the side a process runs on (`current_side`:
`WW_SIDE`, else `host`), its ref- and filesystem-safe `side_slug`, and the
`Peer`s a checkout may read (`configured_peers(root)`, from `ww.local.json`
alone; `project_config` accepts `peers` only at the local level through
`LOCAL_ONLY_SETTINGS`). `record_side` writes `.ww/side.json` once with
`O_EXCL`; the CLI calls it before any command that writes the store and
warns when another side created it (`store_refusal`, below, has already
stopped the commands that run anything). Before `_config_source` reads any task
state, `cli.main._peer_reference_refusal` refuses a task argument whose
first segment is a peer's side or slug (`peer_reference`), so no command
reads a peer's state to act on it. With peers, `executable.project_command(
..., installed=True)` prints `installed_command`, the ww installed outside
the project, instead of `./ww`.

`../src/ww/peer_store.py` is the only code that opens a peer's store
(`Peer.store_path`; `tests/unit/test_peer_store.py` enforces both that and
that the module holds no write call or flag). `PeerStore` walks from
`realpath(store_path)` with `os.open(..., O_NOFOLLOW, dir_fd=...)` per
component, lists each directory to refuse case twins and oversized listings,
reads regular files only (an `lstat` before and an `fstat` after opening,
compared by inode), bounded by `MAX_FILE_BYTES`, `MAX_DIRECTORY_ENTRIES` and
`MAX_FILES_READ`, and raises `PeerUnreadableError`; `load_json` turns that into
an `Unreadable(reason)` value.

`../src/ww/peer_tasks.py` reads a peer's tasks for display only: it walks
`tasks/` through one `PeerStore` (which caches each directory's checked
listing per reader), reads each task with `task_envelope.envelope_from`, the
same plain-JSON envelope reader the reduced view of an unreadable task
uses, and never a schema decoder, storage adapter or service; step
artifacts and headless launch records are listed from the files as
written. `task_list.with_peer_rows` places them in `ww tasks`,
`render_peer_status` prints `ww status <side>/<task>` (the commands
`_peer_reference_refusal` lets through are `_PEER_REFERENCE_COMMANDS`), and
`visualize.tasks.peer_task_list`, `task_detail` and `artifact_text` serve
them to the page, which the server reads on every request since the watcher
follows only this side's store.

Runs are the unit ww/git keys branches by: `_record_branch` adds the
context's `run_id`, `_own_record` reads the run's own latest record and
falls back to the task's latest (records written before carried no run), and
`run_branch_name` names any other run's branch and worktree. One open run
per task and side stays enforced in one place,
`WorkflowService._abandon_open_run`, which reads only this side's store,
and the task lock in one, `FileTaskStorageAdapter.lock_task`. `branch_sources`
and `import_branch` take branches from remote-tracking refs without ever
resetting a local branch; `ConfigSnapshots.pinned` refuses, with peers, a
pinned commit the repository lacks.

`../src/ww/peer_records.py` reads what the other views show of a peer: usage
(`read_peer_usage`, `read_peer_task_usage`, summed by `usage.report`), debug
reports, workflow feedback and documents, through `PeerStore` and the parsers
this side's stores use (`debug_reports.parse_report`,
`run_reports.parse_record`), which take text or data and open nothing. They
stay out of this side's stores, so reviews, learning and sensitivity checks
never see them.

`../src/ww/state_seals.py` holds `StateSeals`, the checksums of this side's
task files in the user configuration directory, active only with peers.
`FileTaskStorageAdapter` reads every file ww acts on through `_read_sealed`
and writes it inside `StateSeals.writing`; `refuse_altered`, which `cli.main`
sets for every command outside `_VIEWING_COMMANDS`, decides whether a
mismatch raises `AlteredTaskError` or is noted in `altered` for a warning. A
write always refuses, so nothing reseals a changed file but
`accept_altered` (`ww peer trust`). `_pinned_state` refuses as well: the
commit a changed state names would choose the configuration and extensions
that load. `sides.store_refusal` stops the commands `_runs_actions` names in a
store another side created, and `_peer_owned_refusal` names the owner of a
task only a peer has.

`../src/ww/task_cards.py` writes and reads task cards (`send_card` into a
peer's `cards` folder, `read_card` refusing links and large or malformed
files); `cli/peers.py` sends them and `cli.main._start` starts from one.
`../src/ww/adoption.py` adopts a peer's run: `plan_adoption` checks every
precondition without changing anything (the configuration source, the peer
run through `peer_tasks`, the local open run, the workflow, and the branch
through ww/git's `import-branch check` command, reached by the extension
API like any extension command), `cli.main._adopt` asks the operator, and
`adopt` runs `import-branch create`, calls `WorkflowService.start` with
labelled description and requirements, copies the peer's step artifacts
through `PeerStore` into the task's documents and records the adoption in
the task's metadata. `executable.printed_executable(..., installed=True)`
also marks the command as the installed ww, which `HookProtocol.hook_command`
puts in registered hooks.

`../src/ww/untrusted_runs.py` keeps the runs `ww peer isolate` marked when a
checkout stopped being shared (`mark_open_runs`, `trust`), and
`untrusted_refusal`, which `cli.main` checks right after resolving a task
reference. It asks the operator rather than recompiling: ww runs the concrete
plan, which items, gotos and replans change on purpose, so a fresh compile
cannot tell an edit from progress. `sides.shared_mode` reads `sandbox` from
`ww.local.json` and remembers it in the user's `shared-checkouts.json`,
which only `forget_shared` (`ww peer isolate`) clears; `cli.main` warns for
it and, with `refuse_actions`, refuses the commands `_runs_actions` names:
`_SHARED_REFUSED_COMMANDS`, `rules run` and `agents --check`.
`extensions.registry._project_providers` then imports nothing from `ext/`,
and `_answer_hook` returns before loading anything in any shared checkout.
`FileTaskStorageAdapter._refuse_links` makes task state reached
through a symbolic link unreadable, and `_isolate` prunes every
configuration snapshot, links removed rather than followed.
`ConfigSnapshots._trusted` checks a reused snapshot against a rescan of its
commit when peers are configured.

`../src/ww/git_refs.py` holds `branch_ref`: a bare branch name means
`refs/heads/<name>` when it exists, a `refs/` name is used as written, and
otherwise the bare name stands unless `strict`, which peers make it.
`ConfigSnapshots.resolve` and `ahead`, and ww/git's `_branch_revision`
(task branch start points, `merge-branch`), resolve through it.

## Parent and child tasks

One workflow can decompose a task into independently executable child tasks.
The parent owns the decomposition through one step with a `children` mapping
(`ChildFlow` in `../src/ww/workflow_config.py`), whose own action records each
child with `ww add-child`. `ChildFlowPlanner` in `../src/ww/plan/constructs.py`
compiles it like an `items` step: the collect leaf, then a ww-owned
`ChildWorkflowRun` leaf nested under it as `<step>/children`, so one step owns
the whole child lifecycle and its completion hooks follow the children. The
run leaf is a coordinator boundary rather than agent work: `ww start-child
<parent> <child>` starts one selected child workflow at a time. Until then a
`pending` child record may still be edited with `ww update-child`
(`WorkflowService.update_child`).

Children are normal task containers stored directly beneath their parent, for
example `.ww/tasks/TASK-123/TASK-123.1/`. They retain their own run history,
artifacts, items, hooks, and workflow summary, while the parent's run-local
`children.json` records the selected child workflow, status, and short result.
This keeps the parent status meaningful without letting either workflow mutate
the other's plan or artifacts.

With `children.steps`, the parent owns stages for its children. The parser turns
the stage carrying `workflow:` into a `ChildWorkflowRun` stage: inside
`children`, `workflow:` runs a child and never performs a workflow handoff.
`ChildFlowPlanner` compiles the stages as templates under `<step>/{child}` with
the `child_stage` marker and the `child_template` flag.
When collection completes, `materialize_child_plan` in
`../src/ww/transitions.py` expands the templates once for each collected child,
binding each copy by `child_number`, the child's position in the append-only
children list. That position remains stable when a child binds its own task ID.
Each per-child run leaf waits only for its own child; `ChildCoordinator` refuses
to start another child, and completion saves that child's summary as the leaf's
artifact. `WorkflowService._child_values` resolves `{{ww.child.*}}`, including
the child task's extension namespace values, for agent pages, automatic
handlers, and `value_unavailable` checks.

A per-child stage may carry `start_child`, which compiles into the launch of its
`ChildWorkflowRun` operation (templates over the child's record, saved with the
plan). It is not an action: starting a child locks the parent, so it cannot run
inside the executor's parent lock. After releasing it, `WorkflowService.next`
renders the launch from the fresh child record and calls the same
`ChildCoordinator.start_child` as the command; a validation failure fails the
coordinator item, and a parent already failed is no longer refreshed back to
waiting while the child it could not launch has no run.

`complete --role manager` is composed in the CLI: after the service's `complete`, the
command calls `WorkflowService.dispatch_own_step`, whose policy
(`manager_continues_itself`) reads the page the completion returned and, when the next
step is the manager's own, calls `next` as the manager would and keeps the completion's
`session_continues`; the service's `complete` never dispatches, so every other caller
keeps its single-step contract. `init`'s opt-in permission rules come from
each agent's `Permissions` part in `ww.agents`.

Amendments to a task's requirements live behind their own storage port
(`TaskAmendmentStorage`: `read_amendments`, append-only `append_amendment`), per
task rather than per run, and are removed with the task. The instruction builder
decides what a page shows of the requirements (`_RequirementsPage`: in full on
the first page that asks an agent for work, a pointer afterwards, amendments
always); the Markdown renderer only presents it. An amendment records, in
`not_reflected_in`, the steps whose completion ww had accepted and was holding
for verification when it arrived: their artifacts are recorded as written, so
later pages say the amendment is not reflected there.

Child launch settings are independent of the parent session: `start-child` can
override workflow, runtime, agent, model, and reasoning. The service validates the
target before the coordinator persists the launch, including the single-level
children boundary and identity requirements. The coordinator freezes resolved settings
in the child record before launch, so retrying an interrupted start cannot
accidentally inherit a different session configuration. Identity requests carry
the same settings into the bound run. Existing child records without these fields
inherit the parent settings; the parent's execution state is never reconfigured.

`add-child` is also accepted while a per-child stage is the active item. The
guard in `WorkflowService.add_child` refuses once the cursor has left the
per-child items. Otherwise the new child is appended and
`append_child_lifecycle` (in `../src/ww/transitions.py`) expands one more
lifecycle from `snapshot.template_plan` through `_expand_templates`, with no
replaced items and placed after the last planned child's last item. The child
record and the grown plan are committed in the same task lock, so a child is
never recorded without its stages.

The scope is deliberately one level: a child workflow cannot itself declare
`children`. When the last child completes, ww completes
the parent coordinator and resumes the parent's ordinary completion lifecycle,
including its `after_complete` hooks and built-in workflow summary. A failed
child instead marks that coordinator failed so the parent does not appear done.

Child publication and parent notification are separate task commits, so terminal
reconciliation is repeatable. A child `next` retries notification,
and a waiting parent's ordinary `next` refreshes every child outcome from the
authoritative child aggregates before deciding whether to keep waiting. Repeating
that refresh after the parent has advanced or completed is safe.

A child handoff preserves its parent and start-operation binding while giving
the successor its own execution-instance identity. Reconciliation follows the
latest run with that binding, even when its workflow changes, so completing a
selection run cannot complete the parent while the successor still has work.

When the git extension is configured to create task branches, a child starts
from its parent task branch rather than the global base branch. Git cannot have
a branch and a slash-nested branch beneath it simultaneously, so the child
branch appends its local child ID to the parent branch with a dash.

## Projects and task working directories

The project root and a task's working directory are different things. The root
owns configuration, `.ww` state, artifacts, and locks; the working directory is
where a task's commands, hooks, and extension handlers run. The root is
resolved on every invocation, so it is always right for the filesystem the
process runs in; everything ww persists that names a location, the working
directory and a step's profile file, is stored relative to the root and
resolved against it when used or printed (`ww.workspace`). A checkout mounted
at another path, such as inside a container, therefore reads the same state
and prints paths valid there. Without projects the two coincide unless a Git
worktree moves a task. The optional `projects` list in
`ww.json` makes the distinction explicit; it belongs to the JSON settings,
which a checkout's `ww.local.json` can override, because checkouts are laid
out differently on each machine while the workflows are shared: `start --project` or
`add-child --project` resolves a configured directory and persists it as the
run's working directory, records the project name in the run's workflow values,
and a handoff successor inherits both. Core knows nothing about repositories;
it only resolves a name to a directory that must exist. The `ww/git` extension
derives the repository from the task's working directory, resolving a worktree
back to its primary checkout through the shared git directory, so one
extension serves single-repository projects and multi-repository workspaces
without configuration.

A repository's conventions, such as its base branch, commit subject format,
worktree layout, or tracker key format, belong to that repository, so a
configured project may carry `ww.json` and
`ww.local.json` of its own. Core reads exactly the keys
`ww.project_config.PROJECT_FILE_KEYS` names, `extensions` and `task_format`
(`ww.project_config.load_project_settings`, cached per project by the
extension registry), and applies the sections over the root's effective
section with the same deep merge as between levels, while a project's
`task_format` replaces the root's for IDs generated in that project; every
other key of such a file describes the project as a ww root of its own, and
the workspace root keeps that authority. Adding a key a project may contribute
is a change to that one tuple and its reader. The root also remains the only place that decides which
extensions are configured: each project file's sections are validated against
the installed extensions with the file named in the error. The overlay is
resolved per plan item, not per task, because an item may work in the root
while its task works in a project: `PlanCompilationOptions.project` reaches the
action resolver, which asks `ExtensionRegistry.settings(identifier, project)`
for items whose `workdir` is `task` or `project` and for the root's settings
otherwise, and the result is recorded in the plan like every extension
setting, then refreshed from the root's settings whenever the run adopts a
new configuration digest. Dispatch, preflight checks, and recovery take the frozen copy from
one place, `ActionExecutor.item_settings`, which falls back to the same
per-item resolution. Reserved-path and branch-strategy queries take the
project too, so ID generation and `discover` see what a task there will see.
A project's base branch lives in that project's own file only.

A plan item may work somewhere other than the task's working directory. The
compiler freezes each item's `workdir` (`task`, `project`, or `root`) in the
plan: a step inherits it along the step chain, as it inherits a profile, while
a hook takes it only from its own entry or the handler it names. The plan
omits the default `task`, so plans without the setting are unchanged.
`ww.workspace.item_workspace` resolves the value against the root, the
persisted working directory, and the run's `ww.project.dir`, and
`ww.variables.item_workspace_values` pairs that directory with the item's
interpolation values, overriding `ww.task.workspace_dir` for a non-`task` item.
The instruction builder and every executor context (commands, extensions,
preflight, and recovery) derive the item's directory and values from that one
function, so the `cd`, the process directory, and the interpolated path cannot
disagree. The chosen directory is never persisted as the run's working
directory, and core adds no Git handling for it.

## Documents

A document is the durable complement of metadata: a free-format file declared
once at the root, resolved to a task or project location, and edited in place
by the agent that a step's `documents.<name>` entry of `saves` names. Core deliberately owns as
little of it as possible. The compiler freezes the declarations into the plan
so a run resolves paths without the configuration, the compiler admits
`ww.documents.<name>` as an interpolation name, and completion checks that each
promised file exists before journaling run, step, time, and content hash. The
journal, not the file, is what state knows; the file's content and format stay
the workflow's. The document store and the interaction log are the two task
records kept beside the storage adapter, on the filesystem under the task
directory; `reset` asks each, and each extension through `forget_task`, to
forget the task before the adapter removes what it owns, so a task started
later under the same ID inherits nothing.

## Children that bind their own identity

A child added without an ID under a child workflow whose first step provides
`task_id` is recorded under a temporary request ID, the same shape the
top-level bootstrap flow uses. `start-child` then opens an identity request
bound to the parent instead of a run. Completing the request validates the
supplied ID as one segment beneath the parent, starts the child run with the
identity step already done and the parent binding recorded, and finally renames
the parent's child record. The binding runs inside the request's lock and is
idempotent, so a retried request after a crash finds the bound child and only
repairs the parent record. The compiler flags the children collection with
`child_identity` when the child workflow binds identity, so the collection
instruction can tell agents not to pass `--id` without loading the child plan
at render time. The request's page renders the text it was opened with
(`init_artifact`) as the task requirements, and `requirements` answers for a
request from the bootstrap record, since no run exists yet. Every service
entry that accepts a request ID first strips the parent qualifier the parent's
child record uses (`bare_request_id` in `../src/ww/task_ids.py`), so
`EPIC-1/REQUEST-…` names the request rather than falling into the run path. A
failed request has exactly two recoveries, retry and reset: `next --retry`
reopens it, `next --force` is refused because no task exists to skip the step
in, and `reset` removes the bootstrap record and returns the parent's child
record to `pending` through `ChildCoordinator.release_child`, keeping its
start operation so `start-child` opens a fresh request; a request that has
begun binding refuses reset and names the task to reset instead.

## Workflow items

Collections are task/run data owned by concrete items containers. The compiler
propagates `item_context` through structural ancestry and compiles normal
substeps once. Child stages alone retain `child_template` expansion; their
concrete paths also make nested collection identities concrete. No item record
becomes a plan node, and item counts cannot change assignment topology.

`item_collections.py` owns context selection and collection predicates. Work-item
records carry a context distinct from their ID and the executable plan's IDs.
Service mutation commands validate run, role, assignment, active context and
record constraints under the task lock. Verification owns no mutation authority.
Persistent reuse is scoped by context and clears outcomes for new executions,
while run aggregates retain previous evidence.

Internal completion boundaries keep pending bookkeeping durable without treating
it as a failed handler. Field requirements are evaluated at their normal boundary
and accrued from executed/completed plan records for final validation. Successful
commands are recorded before their field-input continuations, so resuming a
boundary cannot repeat a side effect. Terminal exits check the contexts they
leave before publishing success.

Instruction composition preserves item references and emits deduplicated lookup
and mutation templates. Executable bindings reject these collection references;
there is no implicit current work item. A `status` page takes the collection's
records from the same aggregate read as its state, so its guidance never mixes
two revisions. The task-state and plan schema boundaries
reject old execution plans before any mutation, with previous-build guidance.

## Parallel steps

A `parallel: true` group is one plan item, not a sequence. `normalize_construct`
turns it into a `ParallelDefinition`, and `ParallelPlanner` in
`../src/ww/plan/constructs.py` emits a single prompt leaf for it (its
`description`, or a default asking for each branch's findings). The compiler
makes that item the manager's, refuses it under an effective
`subagents: false`, and freezes the branches on it as
`PlanItem.parallel_branches`: one `ParallelBranch` each (`../src/ww/plan/models.py`)
with its interpolated prompt and the agent, model, reasoning and profile it
inherits along the step chain. No branch is a plan item, an assignment or a
cursor position, so the executor, assignments, gotos and recovery see an
ordinary agent step; the shape limits (at least two leaf branches, nothing but
a prompt and performer settings on a branch, no parallel group in an `items`
body or a child stage) are checked in `../src/ww/workflow_validation.py`.

The branches' runtime state is one field on the group's execution record,
`PlanItemExecution.branch_artifacts` (branch name to artifact reference). A
replan that gives the step a fresh record carries over the artifacts of the
branches defined as before (`replanning._carried_branches`). A rule verifier
of a parallel step is a plain agent item: `verification_item` clears the
step's branches, its rule selections and its feature-map writing.
`../src/ww/parallel_branches.py` owns it: `active_group` refuses any branch
command unless the cursor's item is a parallel step in progress,
`write_branch_artifact` writes a branch's artifact into the step's directory
numbered by the branch's ordinal and the step's goto round, `record_branch`
records it, and `require_branches` is the gate `complete` applies before a
parallel step's checks, rules and hooks. The service's `branch_instruction`
is read-only; `complete_branch` takes the task lock, records one branch and
returns which are still missing, and never completes the step. A goto or
repeat that re-enters the step starts with a fresh record, so its branches
start over.

Pages follow the same split. The step's own page carries `BranchView`s (with
each recorded artifact) and asks its performer to launch one subagent per
branch at once, in `auto` and `single` alike. A branch's page is a
`BranchPage` rendered by `../src/ww/output_adapters/branch_pages.py`: the
branch prompt with the step's `artifact_from` inputs, the task, the working
directory and modes, and the one `complete --branch` command. `artifact_from`
naming a parallel step resolves through `InstructionBuilder._parallel_artifacts`
to the step's own artifact followed by each branch's, in declaration order.
`ww visualize` shows a parallel item's branches with their model and
reasoning.

## Interactive steps and the operator page

ww cannot hear a conversation between the agent and the operator, so an
interactive step owns only the record and the gate: the agent talks first,
then one `interact --transcript` appends both sides to one append-only file
per task (`interactions.py`, which also parses the transcript), the step
record counts entries and
remembers whether the operator ended or paused the conversation, and
completion is refused until it was ended. How the operator is asked is the
agent's business: each agent adapter in `ww.agents` carries its choice
mechanism, which the instruction builder resolves from the run's agent and
puts on the page.

A session that ends mid-conversation loses what was not yet recorded; ww does
not recover it from the agent's transcript, and the next session asks the
operator where they were.

The operator page is an extra on top of ordinary interactive steps. The
compiler accepts `interactive: page` only on a step inside `items.steps`. The
page presents the nearest collection and stores answers keyed by run and
concrete step; with `choices`, each item carries its own choice, so ending the
interaction needs no step-level `--choice`. The
answer sheet is input evidence, separate from the collection's outcomes. A
completed sheet records an interaction; the agent applies fields and explicit
transitions and completes the ordinary step. This avoids conflating an operator's
answer with successful resolution, external reporting, or acceptance checks.

## The visualizer

`ww visualize` is an extra on top of the engine, like the operator page:
`../src/ww/visualize/` holds everything UI-specific (the server, the page, the
view models and the watcher), and the core knows nothing of it beyond the CLI
handler. The command is read-only (no execution log) and reads the checkout's
configuration, not a snapshot, so edits show while it runs.

- `project.py` loads the extension registry and the configuration afresh
  through `load_configuration`; a load error becomes part of the page, not a
  failure of the server.
- `atlas.py` builds the Workflows tab from each workflow's compiled plan
  (`ww.plan.compile_for_any_agent`, shared with `lint`), using the plan's own
  container fields, so inherited steps, resolved handler groups, hooks, rules,
  checks, gotos, items, children and hand-offs are what ww would run; the
  definitions add only whether an assessment is standalone and its outcome
  labels. The library comes from `rules_listing`, the rule statistics, the
  handlers, documents, modes, profiles and composed settings. Each workflow
  also carries its YAML: `config.composition.workflow_text` takes the winning
  definition from `workflow_sites` and `entry_text` cuts that entry out of its
  file with its comments (the YAML node's marks, never a re-serialisation);
  `builtin_workflow_text` does the same for ww's shipped files.
- `tasks.py` builds the Tasks tab through the task storage adapter,
  `unreadable_tasks`, `operator_reason`, extension namespace values, the
  service's artifact and document listings, and
  `direct_work.task_commits`: ww's own commits for the task, its registered
  direct work's and its recorded branch's since the base, without the guess
  from commit messages that `unseen_commits` falls back to. Outcome steps
  of an outcome the assessment did not choose, and that never ran, are left
  out. A step's rules come from the same
  `rule_outcomes` that writes its artifact's `## Rules` section, with
  `item_reports` and `rule_verification.recorded_verdicts` for a look back at
  any item: `rule_outcomes` and `item_reports` take an item `index` (the
  cursor by default), and `recorded_verdicts` reads what each verification
  item submitted once the held completion is gone. Each item carries a `depth`
  for indenting it under its step: its plan ancestors that the page shows as
  rows (steps and groups, not an outcome or a `{child}`/`{item}` slot), plus
  one for a step's hooks, a rule verifier and a handler group's later members.
  A task whose record does not read (`read_task_record` raises `StateError`)
  is shown reduced: `ww.task_envelope` reads its envelope from the index and
  the run documents with plain JSON, never the schema decoders, and lists the
  Markdown files under each run's `steps` directory; `tasks.py` adds the
  task's commits, metadata and direct work, and names the reason in a badge
  (an older or newer `ww.task-state` schema, judged by the schema number and
  `written_by`, or any other reason). `artifact_text` serves such a task only
  the files that listing names.
- `demo/` is a whole ww project (`ww.yaml`, `ww.json`, `rules/`) shipped as
  package data and read only by the visualizer. `demo.demo()` builds its
  workflow card with `build_atlas` and records a run: it copies the project to
  a temporary directory (no Git and no extensions), plays a fixed script of
  acts through `ww.cli.main.main` with `--root`, and keeps per act the command,
  the captured output (the Markdown adapter's page, with the directory
  renamed), the files written, the step and status from the run's state and
  the automatic items ww completed. An act whose exit status is not the
  expected one (one completion is meant to be refused by a check) stops the
  recording with an error, so a change to ww that breaks the demo fails its
  test instead of shipping a wrong recording.
- `watch.py` polls modification times and sizes of the files the core names
  (`config.composition.configuration_files` for the YAML levels and their
  imports, the settings levels, the declared rule files and the
  rule-automation store) and of `.ww/tasks` and `.ww/ext`, keeping one
  version per kind.
- `server.py` is a standard-library `ThreadingHTTPServer` bound to
  `127.0.0.1` on a port hashed from the project (30000–39999; the operator
  page uses 40000 and up). It serves `/`, `/api/atlas`, `/api/tasks`,
  `/api/task?id=`, `/api/artifact?task=&run=&ref=` (only references the run
  records), `/api/usage` (`ww.usage.usage_stats`, built per request and not
  cached, since collections append to usage files the watcher does not
  follow), `/api/demo` (the demo, recorded once per server, warmed in a
  background thread at start) and `/api/events`, a server-sent event stream whose `change`
  event says whether the configuration, the tasks or both changed. Built data
  is cached per watcher version. A request whose `Host` is not `127.0.0.1` or
  `localhost` on the server's port is refused with 403, against DNS
  rebinding.

## Agent hooks

See [documentation/agent-hooks.md](agent-hooks.md) for the user-facing
behaviour (the session-start line, per-agent table, install/uninstall/show);
this section is the internal design behind it.

The hooks stay small on purpose. ww once listed unfinished tasks at session
start, reminded an agent to close a step when it stopped, recorded interrupted
sessions, and recovered conversations from transcripts. The result confused
sessions that had nothing to do with the task, so only the one line a session
needs to find ww remains. `ww.hooks.runtime` answers it: `session-start`
prints `session_context` from `ww.hooks.notices`, and every other event
answers nothing. The hook protocols in `ww.agents.hooks`, one per agent
adapter, only translate: each reads its agent's payload into one neutral
record and renders ww's answer in the agent's reply shape. A protocol holds no
agent name; ww passes the name the agent is addressed by, so an extension's
agent registers `--agent ext/<vendor>/<name>/agents:<key>`. The three events,
the payload fields (including the ones nothing reads now) stay accepted, so a
hooks file written by an older ww keeps working; `stop` and `interrupt` calls from an older installation exit 0 with no
output and write no state. ww keeps no hook record per task: `reset` only
removes the `interrupted.json` and `stop-reminders.json` an older version
may have left, so they cannot keep the task directory alive.

`ww.open_work` is reduced to what the Tasks tab of `visualize` needs: it
reads every task's record and returns, as `UnreadableTask`, the ones that
raised `StateError` (both storage adapters wrap a bad record that way), so a
broken task is named instead of hidden; `discover` no longer lists them, and
commands addressing such a task still fail with an `UnreadableTaskError`,
which the CLI follows with what to do about it. It is not used by the hooks, and no command lists unfinished tasks:
the operator names the task, and `lookup`'s "continue" outcome and
`instruction` find the open run.

The runtime form is intercepted before normal command parsing. It always
exits 0 without stderr, because exit code 2 means "continue" to some agents'
stop hooks and stray text would enter the agent's context, and it skips the
update notice. It still writes one audit record per call with ww's decision,
never the payload, so a session can be followed without the agent's text.

Installation writes only the agent's project file, or with `--local` the one it
keeps out of version control, merging ww's one `session-start` entry and
recognising ww's entries, including older `stop` and `interrupt` ones, by
their command. `init` offers it per agent and treats a failure as a manual
action, never as an init failure.

## Automatic handler repairs

Command handlers retain ww ownership throughout execution and repair. A known
failure with `on_failure: fix` creates a persisted repair assignment on the
existing execution record, rather than inserting a synthetic plan step. This
keeps plan identity and lifecycle hooks stable: the agent repairs the cause,
while ww alone retries the command and decides when its step can advance.

`handler_repairs.py` owns the transition from a known failure to repair,
including the failure budget and closure of the previous assignment's token.
The execution record retains pending repair state, failure counts and repair
artifacts. The service routes dispatch and completion explicitly for these
assignments; instruction building presents agent work even though the plan
item remains automated. In `auto`, a repair has a scoped worker token and the
handler's worker guidance; repeated failures stay with that worker. In
`single`, the current session receives repair work immediately. Submission
persists the repair artifact before ww retries through the existing command
ledger, preserving prior attempts and completed predecessor items.

`ActionExecutor.run` retries a failure an action itself reported
`limits.auto_retries` times before it fails the item; each failure is kept in the
record's `retry_errors` and each attempt is committed before the next. An
interruption is not a reported failure and is not retried.

The same `limits.fixes` policy escalates exhausted repairs to the operator.
Operator retries renew the budget; forcing skips the failed automated item.
Interrupted operations keep their existing recovery boundary because their
external outcome is unknown. `on_failure: fix` authorizes retry of a known
failure, while `idempotent: true` independently permits replay after interruption.

Existing `before_complete` checks retain their original rejection loop with
the step's worker. The compiler freezes optional `on_failure_instruction`
guidance into either the handler plan item or the completion check, so failures
can be explained without embedding retry instructions in an ordinary step's
work description.

## Rules and checks

A rule is knowledge given to a step; a check is evidence collected after it.
The two are kept apart so that the agent that did the work never grades it: a
rule's sentence reaches the step's page and its artifact, while its `check`, a
plain command handler, is run by ww at completion on the files the step
changed, and the result decides whether the completion is recorded at all.

The boundaries follow the rest of the system. `config/rules.py` is a frontend:
it reads rule files and the root `rules` mapping, resolves group references
and paths against the declaring file, and hands normalized definitions to the
step parser; extensions contribute groups as Python objects, so the YAML
composer merges them under the same names. The compiler freezes each step's
applicable rules and checks into the plan item, and a `before_complete` hook
with `on_failure: fix` becomes a check there rather than a hook item, so
execution has one rejection mechanism and never reinterprets hooks or rules.
Modes follow the same path: the compiler freezes each agent step's modes, the
run's selected modes and the automatic ones whose filters admit the step,
with their descriptions into the plan item, and the page renders them from
there.
`changes.py` measures a step's change set with git alone: a tree mark taken
when the step begins and another at completion, both written from a temporary
index so the real index, the stash and the worktree are untouched, and their
difference is what the checks see in `WW_STEP_CHANGED_FILES`. The same two
marks give `changed_lines`, a file's added and removed lines, so a rule's
`contains_in_diff` selects by what the step changed in a file while
`contains_in_file` reads its whole text; `select_files` applies the globs
and both kinds of strings in one place for checks and judged rules alike.
Without git the globs select every file, `contains_in_diff` reads whole
files, and the report says so; no other VCS and no snapshot fallback exist
on purpose.

`rule_checks.RuleChecker` runs inside `complete`, after every existing
validation and before anything is written. Checks are read-only and
repeatable, so they keep no command ledger; their outputs are stored like
other command output and their reports live on the item record, one per
attempt, which is the single authority for how often a step was rejected.
A check that cannot run here is `unavailable` (`CheckStatus`) with its
reason, never failed: a file it declares under `files`, or one its command
reaches as `{{ww.root}}/<path>` or `$WW_ROOT/<path>`
(`reached_files.command_references`), is missing where ww reads its
configuration (`missing_file` against `CheckScope.root`, tested before the
command runs, which itself runs in `CheckScope.directory`), the
command could not be launched, or the shell exited 126 or 127.
`CheckReport.failed` leaves such results out, so they reject no completion,
count in neither `check_failures` nor the rule statistics, and are never
reused from a held completion; `rule_verification.judged_now` hands the
check's rule, or the rules a derived check covers, to a verifier for that
completion, as it does for a converted check whose configuration is
missing, and every page and the artifact list them apart from the failures.
The fix limit is per check: `check_failures(id)` against that check's own
`max_fixes`, and the fix page shows each failed check's own count and
names in its heading the check nearest its limit, the one that will stop
the step, rather than the number of rejections. A
rejection leaves the step with its worker and the supplied artifact as a
draft, which the fix page shows in full and the next completion replaces
entirely; when that completion is accepted, `write_completion_artifacts`
appends the draft to the step's artifact file as a `## Previous attempt`
section, so a rejected result is kept rather than overwritten. A held
completion carries the draft it displaced in `HeldCompletion.previous_artifact`
for the same purpose. The limit turns into an operator decision (`fix_limit`)
whose two exits, a fresh count or a recorded waiver, are transitions like any
other.
Judged rules, those without a command, are verified by an agent that is never
the step's worker. Completing such a step first narrows them by the step's
change set through the one applicability test checks use,
`rule_checks.applicable_files`: `verification_needs` returns the rules a
verifier must still judge, each with its scope and the changed files in it,
and the IDs the change set left out, which `record_not_applicable` keeps on
the item record (`rules_not_applicable`) so the artifact reports them and
the statistics count them; `reject_completion` clears that set. A step
named by an earlier step's `select_rules_for` begins with the rules that
selection did not keep resolved as left out (`RuleResolution.left_out_by`,
from `selection_of`, which reads the latest completed `select-rules` item's
`rule_selection`). `selection_candidates` is every rule of the step, so a
selection covers checked rules too: `resolve_rules` records a rule with its
own command as `checked` and a left-out one stays so, `RuleChecker` skips
the own checks of left-out rules, a left-out converted rule joins no derived
check, and `judged_now` hands it to no verifier. `verification_needs` judges
a left-out judged rule only when it is scoped and the change set reaches it,
and returns the rest as a third set, kept as `rules_left_out`.
`_resolve_rule_selections` turns the names into plan item IDs once the plan
is compiled, expanding a step with substeps to the agent steps inside it
that carry a rule. The `select-rules` item is compiled after the
step's `before_complete` hooks with the step's worker settings, so
`assignment_at` keeps it in the step's assignment. When no
rule remains, the completion is recorded as usual. Otherwise ww holds the
completion: the arguments, the change set and the draft artifact stay on
the item record, and ww inserts one verification item per distinct worker
setting before the step as a new plan revision, each an assignment of its
own. A verifier only judges: it gives verdicts with evidence and never
writes anything else.

`VerificationDefinition` carries optional verifier settings and an ordinary
`on_failure` repair tree or a standalone goto. The compiler freezes these
lifecycles in the source item's `VerificationPlan`; runtime materialization
rebases them into the source's current item/child paths. The default repair
is the focused `fix-rule-violations` prompt, inheriting source execution
settings without copying its action or hooks. Verifier lifecycle hooks run
each round within the verifier's assignment; source completion hooks wait
for accepted verification. This keeps hook results inside the verdict's
lifecycle rather than allowing a verdict to settle before its hooks finish.

`verification_flow` installs and resets repair lifecycles, waits for verifier
hooks before settling verdicts, and builds exact communication envelopes.
The source keeps its `HeldCompletion` through rejected verdicts and repair.
`verification_repair_pending` marks a repair to open after an operator retry;
a waiver clears it before replaying the held submission. Each failed
verifier's raw `--rule-result` strings and exact artifact text are retained;
repair records identify that verifier and round. Reused plan items archive
their prior executions with unique operation/artifact generations.
`repeat_session` identifies the retained verifier context across rounds and
`repeat_communication` exposes findings, repair results, and original context
on both instruction and handoff pages. For rule verification it stays small
whatever the number of rules: rule IDs, the raw verdicts that did not pass,
the IDs of those that passed, and the absolute path of the findings artifact
rather than its text. Auto requires separate repair workers;
hosts without nested delegation use the manager's exact-message relay to
the same verifier. Existing fix counters apply without an assessment cap.
An explicit failure goto archives the failed held submission and uses the
ordinary pending-goto transition and goto limit without recording a pass.
Repair items remain in the frozen plan for evidence and reuse, but a later
goto or enclosing repeat skips them until another source rejection asks
for repair. A repair worker's source-rule dispute stops on the held source
record so retry and waiver retain their existing meaning and counters.

A `readonly` workflow reuses this machinery with a different subject and no
repair, rather than a separate engine. The compiler freezes the flag as
`WorkflowPlan.readonly`, drops every hook whose extension handler declares
`ExtensionHandler.writes` (refusing such a handler as a step), and admits no
root group by its filters, so a step gets only the rules it names;
`rules: ["*"]` (`ALL_GROUPS`) expands through
`WorkflowConfiguration.referenced_groups` at compile time, so a built-in
workflow gets the project's groups. The builder prepends the `READONLY`
notice to every page. A built-in cannot be edited by a project, so
`ww.json`'s `workflows.<name>.readonly.except` (`ProjectConfig
.readonly_exceptions`) adds its exceptions.

"Changed nothing" is decided by `readonly.py`, beside the change marks and
not through them, since a mark leaves out ignored files and git state.
`take_snapshot` records tracked and untracked files by content (the tree of
`take_mark`), ignored files by metadata only, so their contents never reach
git's object store, ww's state or a message, and the index, local branches,
tags, `HEAD`, the stash, `config` and the hooks; it omits ww's own files,
branches checked out in another worktree and nested repositories, and applies
`readonly_except` to files, never to git state. `start` takes the baseline
before the run exists, so a run that cannot be checked never starts, keeps it
in `.ww/readonly/<task>/<run>.json` and sets `ExecutionState
.readonly_guarded`. `service._readonly_changes` compares the current snapshot
with that baseline as an agent step begins, at `complete`
(`_refuse_readonly_changes`, before anything is recorded), around each command
ww runs (`_stop_readonly` fails the item whatever its `on_failure` says) and
after the rule checks. The baseline moves only when nothing changed, so a
change between two items is never taken as a starting point. A run without
the flag, started by an earlier version, keeps the former comparison of change
marks at `complete`. `service._rules_scope` gives the `CheckScope` a
`RuleSubject`: `files` when the selection that chose the step's rules
carries `RuleSelection.files` (from `complete --select-files`), measured from
`changes.empty_tree` and narrowed by those globs, else `branch`, measured
from `changes.branch_base`, the tree of `git merge-base HEAD <base>` with the
base from the ww/git `base_branches` entry of the run's lane or `default`, or
`HEAD`'s tree without one. `CheckScope.change_set` is then what checks,
`ww check` and `verification_needs` see, an empty subject runs no check and
leaves every judged rule not applicable (`nothing_to_check`), and
`HeldCompletion` records the subject and base so the verifier page
(`VerificationPage.subject`) can name the diff or the whole files. Failures
are settled as findings: `_complete` does not reject on failed checks and
`_settle_verification` replays the held completion despite failing verdicts,
so `completion_artifacts.rule_outcomes` reports `failed` and `verified fail`
with `RuleOutcome.findings`; `drain` advances past a failed `on_failure: fix`
command with `skip_failed_item(note=READONLY_FAILURE)` instead of
`request_repair`. No fix counter, waiver or dispute is ever reached.

Turning rules into checks is a project task of its own,
`ww-scriptize-rules`, whose checks the operator records with `rules
convert`. They live in `ww-rule-automation.json`, read with the rest of the
configuration and written in the checkout, keyed
by the hash of the rule text, with checks that may cover several rules; it is
derived knowledge that ww owns and commits, never configuration, so YAML and
rule files are never rewritten. When a step begins, `resolve_rules` settles
each rule without a command once, as `converted` (its store check runs) or
`judged`, whatever interim status an old store gives it. A failing verdict is
a rejection like a failed check and counts toward the same limit; when
nothing is left to verify, ww records the held completion by replaying it
with the saved arguments.

The agent facing a check has two commands of its own. `check` runs the
active step's checks now, through a checker without an output writer, so it
records nothing and can be run as often as wanted; `dispute` records the
agent's one argument against every check it names that rejected it, all of
them or none, as the `disputes` tuple on the item record with one dispute-log
entry each, and stops the task for the operator, whose `--retry` lets them
stand and whose `--force` waives each disputed check for the step
(`_waivable` lists them for the page and for `force_target`). Waivers are
kept per check on the item record, and
disputes in a log beside the store, so a check that is disputed often shows
up in `lint`. `rule` and `rules` are read-only views over the frozen plan and
the store; `rules prune` deletes orphan store entries after asking, and
`rules revoke` rejects one check and its rules the same way. `rules convert`
and `rules decline` (`rule_conversion.py`) record an operator-approved check
or `not_convertible` rules through the same locked store write. `resolve_rules`
is given the configuration directory and resolves a converted check's rules
as judged when one of its `config` files is missing there.

Only the operator's `rules` commands write the store, and `rules convert` is
the one approval path. `rules.check_guidance` in
`ww.json` reaches `ww-scriptize-rules` through `rules --json` only.
`rule_conversion.scriptize_notice` counts the declared rules that are
`unscriptized`, from the configuration and the store, in one place: the
`discover` report and the first page `start` returns carry its notice, unless
`ww-scriptize-rules` is switched off or is the workflow started, and `lint`
lists the same rules from `unscriptized_rules`. The notice is a view; it
selects no work.

`rule_stats.py` keeps the per-rule counters in `.ww/rules/stats.json`, a
ww-owned local file keyed by rule ID. The service counts at the three points
a completion settles: a rejection by checks, a rejection by a verifier's
verdict, and the acceptance; `evaluations` derives from the step's record and
the settling check report what that settlement decided about each rule, so
each rule counts once per settlement (applied and checked or judged, failed,
waived, or not applicable), and `reject_completion` clears the record's
not-applicable rules so a later settlement never counts a stale set. The
store writes under its own lock and drops a write it cannot make: statistics
never fail a completion. An unreadable file counts as empty and is replaced,
except one a newer ww wrote, which is kept for it. `rules` and `rules stats` read it through
`rule_views`, and `lint` hints at rules never applied (`never_applied_rules`).

Rules are written by the operator, through the `ww-rule` skill, never by a
running task. The skill holds the judgment (atomic rules, amendments, globs,
placement, wording, one confirmation); `rule_writes.py` holds the writes, each
planned as a set of file contents and applied together, then validated by
loading the configuration as any command would, and restored whole when that
fails. Rule files are edited in place, keeping every line a change does not
concern; the repo YAML is never rewritten whole, because PyYAML cannot round-trip
comments, so new groups go into `ww-rules.yaml`, a ww-owned import, and the
repo file gains only its `imports` entry, checked by reading it back. A rule
added or moved into a group that lists its files one by one is written beside
the group's last file (or in `--dir`) and listed the same way: `ww-rules.yaml`
is rewritten whole, any other declaring file gains the one list line, and the
write is refused, naming the line to add by hand, when the list cannot be
extended without touching anything else.
`rules promote` is the one write that also changes the store, after the rule
files validated. The write mechanics both this and `ww setup apply` use — a
`FileWrite` plan, the `Transaction` that restores every file, and
`import_write`, which adds one `imports` entry, and `list_item_write`, which
appends one item to the block list at a key path, both checking nothing else
moved — live in `../src/ww/config_writes.py`, with `dump_yaml`, which writes every YAML
file ww owns the way a person would: block style, no anchors or aliases, an
empty value rather than `null` (`- run-tests:`), long text folded with `>-` and
multi-line text as a `|` block, short scalar lists such as `argv` inline,
sequences indented under their key, and a blank line between top-level sections
and between the items of a top-level list. The output loads back to the same
data.

`ww setup apply` (`../src/ww/setup_apply.py`) is how the setup skills put
configuration "in proper places" without an agent editing ww's own files, which
some agents' safety layers refuse. It places a validated fragment into a
ww-owned import file per audience — `ww-setup.yaml`, imported by the repo
file, or `ww-setup.local.yaml`, imported by the local file (created holding
only that import) — and merges the fragment's `settings` into the matching JSON
level key by key, refusing rather than overwriting a different value. The setup
file is rewritten whole with the same merge rules composition applies to
imports (named entries replaced, rule groups whole, hooks appended, an
identical hook skipped), so a second apply refines the first. Because a
level's root file folds after its imports, a fragment definition the root file
also holds would have no effect; the plan warns about each one. The plan is
validated in memory before the operator is asked: `config_files.staged_files`
makes the configuration readers (composition and the settings levels) see the
planned contents in place of the files on disk, so validating never touches
the project, and only a change that loads is ever shown. The files are written
once, after confirmation, in a `Transaction` that writes through symbolic links,
keeps file permissions, and turns an `OSError` into a ww error after putting
every file back.

`ww setup update` (`../src/ww/workflow_update.py`) is the one write path for a
workflow the configuration already defines. `config.composition.workflow_sites`
lists every applied file that defines the name, in fold order, so the last is
the definition in force; the target is that one, or, with `--level`, the
last at that level, refused when it is not the winner (an edit there would
change nothing). The write replaces only the target list item's lines, found
with PyYAML's node marks (trailing blank and comment lines stay with the file);
it is checked to reload as the old data with that entry swapped, validated in
memory with `staged_files` like `setup apply`, and must leave the workflow's
provenance pointing at the file written before the operator sees a diff.
Comments inside the replaced entry are the disclosed loss; nothing else in the
file moves. It is written through the same `Transaction`. `--inspect` on both
setup commands compiles a workflow under the staged contents and prints its
plan. The `ww-wizard` skill orchestrates these commands, `discover`'s
provenance and the rules skills; it holds no engine of its own.

## Operator feedback learning

Feedback deduction runs after workflow completion, without introducing plan
items, assignments or completion gates. A boolean `learnable` flag on a step
is retained as metadata in the saved plan. It selects artifacts independently
of whether a step is interactive. The instruction builder suggests the
`ww-deduce-feedback` skill only on completed runs with eligible artifacts and
when the default-on `feedback_learning` setting permits it.

The source command reads eligible completed artifacts through task storage.
Stable source IDs and exact quoted evidence let the agent match meaning while
ww owns identifiers, counting, and persistence. Recording deductions validates
completed-run sources and does not commit a run transition. Existing-point
updates require their ID, and repeated artifact/quote evidence is idempotent.
`last_encountered_at` records source completion time rather than analysis time,
preserving feedback chronology when deduction happens later.

`FeedbackStore` writes candidates under a dedicated lock with atomic replacement;
`MemoryFeedbackStore` supports embedded execution without candidate-file writes.
Task completion only counts exposure. Candidate deletion belongs to the
explicit `feedback prune` command used during the separate `ww-feedback-rules`
review; it is never a side effect of workflow completion or deduction. Review
judgement may retain stale candidates using their IDs. Rule installation still
requires approval of concrete proposals through validated existing rule commands.

## Run reports: debug reports and workflow feedback

Two optional collections `ww.json` switches on, `debug.collect` and
`feedback.collect`, are asked at the end of each run. The plan compiler reads
them from the project settings when it compiles the end of the workflow, so a
run asks for exactly what was switched on when it started, and the saved plan
keeps asking for it whatever the setting says later.

`run_reports` holds the workflow feedback and what both share. The feedback
kind is a `ReportKind` (directory, two `ProvidedVariable` arrays, prompt) that
rides on the built-in `update-workflow-summary` handler (`summary_variables`,
`summary_prompt`), with `abandon_feedback_item` for a run being abandoned.
`RunReportStore` keeps one JSON file per run under `.ww/feedback/` (format
`run report`), written atomically under the project's lock manager; a
completed run that is committed again does not rewrite its record. The module
also owns the shared helpers: `workflow_shape(plan)`, a structural digest of
the compiled plan (names, steps, phases, sources, kinds, owners, roles,
registered handlers, items and children markers, rule and check counts, and
the counts of items, steps and hooks), never the `ww.yaml` text; `OWN_ITEMS`,
the item names ww adds itself; `task_digest` and `record_id`; and `redact`,
which turns the task and run IDs into `<task>` and `<run>`, then emails into
`<email>`, quoted and backticked values into `<value>` (a backticked ww
command keeps its words and is redacted inside, and a quoted debug-report
placeholder such as `step-1` stays, `PLACEHOLDER`), path-like tokens into
`<path>` and Jira-like keys into `<ticket>`.

`debug_reports` holds the debug reports. `debug_item` is an internal
`before_complete_workflow` item, `assess-ww`, compiled right before the
summary with `role: manager` (and among `abandon_report_items` for a run being
abandoned), so under `auto` the manager, the session that met ww's pages and
refusals across the run, performs it itself and the summary follows in the
same assignment; `active_assignment` ends a worker's span at an agent hook the
manager performs, as it does at a `role: manager` step. Under `single` the one
session performs it like any item. It is not compiled into the
`ww-check-debug-report` workflow (`CHECK_WORKFLOW`). Its prompt has the agent
look for anything about ww worth reporting, ask the operator in a sentence or
two and wait, and supply one value, `debug_report`: `none`, or a JSON object
(`title`, `errors`, `commands`, `actual`, `expected`, `details`) that
`parse_report_value` checks at `complete` (`asks_for_reports`), so a malformed
one comes back to the agent. The prompt puts `NO_PROJECT_DATA_RULE` last and in
bold. The service's `render` adds a notice from `DebugReportStore.notice`: the
run's `Placeholders`, each project name beside its placeholder, and the events
ww observed, from the pending file.

`Placeholders.of_plan` maps the plan's names in a fixed order: workflows to
`workflow-a`, `workflow-b`; step path segments and step items to `step-N`;
hook items and registered handlers to `handler-N`; rule IDs to `rule-N`;
modes to `mode-N`; a verifier keeps its step's placeholder and its
`-verify-N` suffix; ww's own names (`ww-…`, `ww/…`, `OWN_ITEMS`) stay.
`DebugReportStore.record_run`, called by the service right after the
completing or abandoning commit, takes and removes the pending events of the
task and of the run's `bootstrap_request_id`; for `none` that is all, so a
declined report leaves nothing. Otherwise it renders the report: every string
the agent wrote and every event passes `Placeholders.apply` (each known name,
whole-word, replaced by its placeholder) and then `redact`; the structure is
`hidden_shape(workflow_shape(plan))`. The file is `.ww/debug/<report_id>.md`,
the task's digest and the run's number, so the workflow name stays out of
it; its first line is an HTML comment with the metadata (`schema`, ID, date,
title, `check`, `warning`), which `DebugReport.markdown` leaves out and
replaces with the warning when the report is flagged. A report that exists is
not rewritten, since a completed run is committed more than once under
`auto`. `reports` and `get` convert an older JSON debug record first
(`_converted`: placeholders from its own shape, `check: not-run`) and remove
it. `note` appends an event to the pending file
(`.ww/debug/pending/<slug>.jsonl`), keeping `ww`-sourced events only while
`debug.collect` is on and dropping, with `once`, a repeat of an event already
pending; `add_note` appends an operator note to a report. The service
observes through one helper (`_observe`, never failing the command): `fail`
on a task or a request, `next --force` with the resolved target and reason,
`dispute`, the `plan_changed` gate, and `commit`, which notes every
transition whose `operator_reason` is set, once per stop. `debug_note`
resolves the operator's `ww debug note` target to a report, the task's latest
report, or the pending file; a note alone writes no report.

The sensitivity check is the built-in `ww-check-debug-report` workflow
(`check-debug-report.yaml`, `readonly`, `manual`, `runtime: auto`), whose
`review` step requests `model: cheapest` and `reasoning: low`. A report
written by an `auto` run starts with `check: pending`, one written under
`single` with `not-run`. The instruction builder asks the service's
`debug_report_check` for a completed page; for a pending report of this run
it returns the report's ID and `check_command`, and the Markdown adapter has
the manager start the check with it. The check's worker records its verdict
with `ww debug flag <id> --warning "<text>"` or `--clean`
(`DebugReportStore.flag`). The CLI's `debug` command lists, shows (`--path`,
`--json`), notes and flags; `workflow-feedback` lists and shows feedback
records. ww sends nothing anywhere: there is no GitHub integration, and
`discover` neither counts nor offers reports. The removed `debug.report`
switch is dropped on load by the `debug-report` settings migration.

### Suggested reviews

`reviews` decides when the completed-workflow page suggests a review of the
gathered data: debug reports, workflow feedback records and feedback
candidates, each a `ReviewKind` naming the skill that reviews it.
`ReviewStore` keeps `.ww/reviews.json` (format `review state`) under the
project's lock manager: per kind the entry IDs that existed at its last
review (`mark_reviewed`) and the completed-run number its declined
suggestion is snoozed until (`decline`), plus the count of completed runs.
It owns no entries: the service hands it one callable per kind that lists the
current IDs from `DebugReportStore.reports`, `RunReportStore.records` or
`FeedbackStore.listing`, so an
entry is unreviewed when its ID is not in the reviewed set, and one pruned or
replaced since drops out. The service's `commit` counts a completed run
through `complete_run`, keyed by task and run and remembered for the last
hundred runs, so a run committed again as completed counts once. The
instruction builder asks `suggestions` for the completed page; a kind is due
at `THRESHOLD` (5) unreviewed entries once the completed-run count is past
its snooze, `SNOOZE_RUNS` (5) runs after the decline. Both are constants, not
settings. The Markdown adapter renders the due kinds after the
`ww-deduce-feedback` suggestion with one `ww review decline <kind>` command
each; the skills call `ww review done <kind>` when they finish.

## Token usage

`../src/ww/usage/` places the agents' tokens on tasks, for every agent the
project names (`project_collector` takes them from `AgentRegistry.known()`,
as the execution log's session lookup does). `collector.py` reads
the sessions the execution log names (recent ones automatically, all with
`ww usage collect`, plus a scan of the agents' directories for sessions
whose logged working directory is inside the root) through each agent's
`UsageReader`, from read positions kept in `.ww/usage/files.json` by file ID,
under one lock. A session's tokens go to the task of its latest ww command,
on the step `timeline.py` finds under way at that time, until the task's run
finished; tokens before a command wait in the file's state until `start` or
a worker's `instruction` claims them, any other command leaves them outside,
or, for a quiet subagent without commands, its spawner's place at the spawn
takes them. `store.py` appends one `Stretch` per task, step, role, model,
file and ww version to `.ww/usage/tasks/<id>.jsonl` (or `.ww/usage/outside.jsonl`), apart
from the task state, and
`report.py` sums them for `ww usage`, `ww tasks` and `ww visualize`. The CLI
collects after `complete`, `fail` and `record` and before showing usage, the
visualize server every 30 seconds, and the Cursor `stop` hook records its
turn through `Collector.record_turn`; every one suppresses failures.

Each `Stretch` also carries `ww_version`: `Collector._version` takes it from
the `ww_version` the execution log records on every command, as the version
of the owner's (the task's, or `session:<id>` outside tasks) latest command
at the stretch's first token, or its first command after for tokens a
`start` claims. The version is part of the grouping key, so an upgrade in
the middle of a step splits its tokens. It is written only when known, so
older records load unchanged with `None`. `runs.py` adds what the records
cannot know: `note_run`, which the CLI calls (failures suppressed) after a
successful `start`, `next` or `start-child`, appends one `RunFacts` per task
run to `.ww/usage/runs.jsonl` under the store's lock, the first line per run
winning: workflow, start time (the run's `created_at`), ww version, and
`map_counts`, the feature maps under `.ww/features/` and how many of the
project's files (`ww.changes.project_files`, `.ww/` excluded) they cover.
`stats.py`'s `usage_stats` turns the task records and run facts into the
visualize page's data, reading no log: one point per task run and per run
step with its tokens split by model and by version and its dominant
version, the run dated by its recorded start (else its first token) and its
workflow recorded or read from the run ID (`NN-<workflow>`), plus each
version's first run and the models seen. Tokens outside any task are left
out. The Usage tab draws its charts from that as inline SVG.

## Agents

Everything ww says or writes differently for one coding agent lives in
`../src/ww/agents/`; no other module keys a table by an agent's name. An
`Agent` (`base.py`) is an adapter whose parts each have a neutral default and
may be absent, since an agent behind an API has no directory, hooks, or shell:

- `layout` (`layout.py`): the project directory holding its skills,
  commands, and profiles, its own instruction file besides the shared
  `AGENTS.md`, and the markers `inspect` reports. `AgentDiscovery` reads
  skills and commands from `.agents/` and that directory; `instruction_files`
  is the one rule `init` links and storage reports instruction files by.
- `hooks` (`hooks.py`): a `HookProtocol`, the agent's hooks file shape,
  payload parsing, and reply shape. `ww.hooks` keeps every decision.
- `permissions` (`permissions.py`): how the agent allows ww's commands.
- `choices` and `waiting` (`interaction.py`): how pages offer operator
  choices and run the operator-page wait.
- `skill_prefix`: what the operator types before a skill's name.
- `launchers` (`launch.py`): how ww starts the agent itself, one `Launcher`
  per transport (`launcher(transport)` picks one); none means the agent runs
  only in a session. See [Launchers](#launchers).
- `session_variable`: the environment variable through which the agent
  tells the commands it runs which session runs them; `session_of` finds the
  one set, and `ww.cli.audit` records it with the host on every execution
  log record.
- `usage` (`usage.py`): a `UsageReader` that finds a session's log files by
  its ID alone and turns their new lines into `Usage`, `Call` (a ww command
  the agent ran, from its shell tool calls) and `Spawn` events, with numbers
  and IDs only. Like a hook protocol it holds no agent identity: its file
  keys are bare IDs, which the collector qualifies with the name ww
  addresses the agent by, so an extension agent may reuse a built-in reader. A Cursor `stop` payload yields a `TurnUsage` on
  `HookPayload.usage` instead.

`ClaudeCode`, `Codex`, and `Cursor` are the built-in adapters. The
`AgentRegistry` (`registry.py`) resolves a name, in order, to a built-in, an
agent declared with data under `agents` in `ww.json` (`DeclaredAgent`,
parsed by `ww.project_config`), an extension's `Agent` subclass addressed as
`ext/<vendor>/<name>/agents:<key>`, or `custom:<name>` (`CustomAgent`, every
default). Built-in and extension agents are both classes the registry creates
with the name they were addressed by, so hook commands and pages carry that
name. `known()` lists the built-ins, the declared agents, and the agents of
the extensions the root settings list, even with an empty section;
`discover`, `ww agents`, `init`, and lint's any-agent compile iterate it.
Places that read no settings (`inspect`, the parser's help) use
`builtin_agents()`. That order (Codex, Claude Code, Cursor) is the one
`discover` and the catalogs print; `hook_agents()` picks the hook-capable
agents in the order init offers hooks and the help names them (Claude Code,
Codex, Cursor, then extension agents).

An agent plays two roles. The host is the run's agent (`start --agent`): the
compiler resolves it to find skills and profiles, the instruction builder puts
it on each `Instruction` (`host`) so the Markdown adapter renders its choice
and wait mechanisms, and `init` and `ww hook` use its layout, hooks, and
permissions. A step's `agent:` is the requested agent, advice for the manager
when it runs in a session; its launchers are how ww starts it itself.

### Launchers

A transport is how a requested agent runs: `session` (the worker the manager
starts or plays), `headless` (ww runs the agent's command-line program), or
`api` (reserved: ww calls a model's API). `launch.py` holds the contract: a
`Launcher` names its `transport` and its `recording`, who records the
result, kept apart from how the agent starts: `ResultRecording.WORKER` for a
headless agent, an ordinary worker that runs `./ww complete` itself, and
`ResultRecording.WW` for an agent that cannot run ww's commands. A
`LaunchRequest` carries the worker bootstrap as the prompt, the workspace,
the model and reasoning, the directories outside the workspace the agent must
be able to write (`writable`: ww's state and, in a worktree, the existing
`objects`, `refs` and `logs` of the repository's Git directory and the
worktree's own, from `_commit_directories`; never `hooks` or `config`, which
Git runs or reads outside any sandbox),
and the agent's `HeadlessSettings`, whose every value has a neutral default.

`headless.py` holds what every program shares. A `HeadlessLauncher`
subclass states its program's facts (default binary name, `minimum_version`
and `tested_up_to`, reasoning levels or `None` for none, `cheapest_model`,
the permission levels it can honour, the settings it has flags for, the
flags ww sets itself) and implements what differs: the login command and how
to read it, the model-list command and its parser, `known_model` for a
program without a list, the launch and resume commands, and
`stream_facts`, which reads the session ID and usage from one line of its
JSON output. From those the base derives the checks, which return `Finding`s
(error: do not start; warning: not confirmed) and never print: `probe()`
finds the binary (the configured path, else `PATH`), reads the version,
the login and the model list into a `Readiness`; `selection_findings()`
checks a model and reasoning against the list, per model where the list
gives levels, and without a list checks only what is known (as linting
will); `settings_findings()` reports settings the program cannot honour. A
model list is cached by `CatalogCache` in `.ww/agents/catalogs/<agent>.json`
and used only while the same binary reports the same version. Probes run
with no input and a short timeout through a `Runner`, which tests replace.

A step's transport is parsed once at the frontend (`_agent_request` in
`ww.config.values`): `HandlerDefinition.run` and `WorkflowDefinition.run` are
set together with `agent` and are `None` when it is inherited. The compiler's
`ExecutionHints` carries `run` with the agent, so a string agent resets it to
`session`, and `WorkflowPlanCompiler._requested_run` records it on the plan
(`PlanItem.requested_run`, `ParallelBranch.requested_run`, omitted from the
persisted plan when `session`). It applies only to a worker's agent step;
there it resolves the agent's headless launcher and turns the errors of
`selection_findings` (without a model list) and `settings_findings` into a
`ConfigurationError`. `agents.<builtin>.headless` in `ww.json` is parsed by
`parse_agent_settings` and `parse_headless_settings` into
`ProjectConfig.headless`, read through `headless_settings(name)`.

The built-in launchers are `ClaudeCodeHeadless`, `CodexHeadless` and
`CursorHeadless`, beside their agents.

### Headless runs

`../src/ww/headless/` runs them. `HeadlessRuns` (`runs.py`) sits at the
service's public boundary: `WorkflowService.next` is `_advance` followed by
`headless.dispatch(..., launch=True)`, and the manager's `instruction` is
`_page` followed by `dispatch(..., launch=False)`. The assignment engine is
untouched: it issues the assignment (with its token in `auto`) as for any
worker; `dispatch` recognises a worker dispatch of a `requested_run ==
"headless"` item and, once per assignment, checks the agent's program
(`HeadlessLauncher.check`, with the catalog cache) and starts it with the
worker bootstrap as its prompt (`worker_prompt`). The result is an
`Instruction` with a `HeadlessView` (`not_started`, `refused`, `running`,
`failed`), which `output_adapters/headless_pages.py` renders instead of the
dispatch page. A run that was given back (`launch --session`) leaves the page
as it was.

Each start is a `LaunchRecord` (`records.py`), the run's single authority,
at `.ww/tasks/<task>/runs/<run>/headless/<id>.json`, with the agent's output
(`<id>.out.jsonl`) and errors (`<id>.err.log`) beside it; the environment is
never written down. `HeadlessRuns` writes the record and starts the
supervisor (`python -m ww.headless.supervisor`) detached, in a session of its
own, with an environment that drops every known agent's session variable
(so the agent's ww calls carry its own session, not the host's) and adds the
settings' `env` and `WW_HEADLESS_LAUNCH`. The supervisor starts the agent in
another session with no input and the workspace as its directory, copies its
output to the log, feeds each JSON line to the launcher's `stream_facts` for
the session ID and usage, stops the agent's process group past
`timeout_minutes` or `idle_timeout_minutes` (also once the agent has closed
its output), and records how the run ended, whatever ends it. A session ID
must match a fixed pattern before it is recorded, since `relaunch` puts it on
a command line, and both logs are created readable by their owner only.

An agent may do its work and exit cleanly without running its completion
command. `WorkflowService.wait` then calls `HeadlessRuns.remind` once the
task lock is free and the page is read again, so a completion still being
written is never taken for a missing one: a launch that exited with code 0,
named a session, was not released and is not itself a reminder
(`_owes_reminder`) is resumed in that session with a prompt asking only for
the record, and marked `reminder` so it happens once. Nothing is resumed
while a sandbox could have written the record (`_signal_refusal`).

A record says a run is going; only its locks say whether anything still
runs. The supervisor holds `<id>.supervisor.lock` (`flock`) for its whole
life and hands the agent `<id>.agent.lock` through `pass_fds`, closing its
own copy, so the agent and anything it starts hold it; the system frees both
however a process ends. `LaunchStore.reconcile`, applied on every read,
records a run whose locks are both free as `lost` (after `STARTUP_SECONDS`
for a just-written record; a lock-less record of an earlier ww is trusted
while its supervisor's pid lives). A lock counts only when it is the run's
own regular file: `held` opens it without following a symbolic link and
takes a file with a second link, or one that is not the file at its path, as
free, so a planted link to a lock some other process holds, ww's own activity
gate included, lends a record nothing. `LaunchStore.read` accepts a record
only when its ID has the form `new_id` makes and its task, run and ID name the
very file it was read from, so a record written back never reaches another
file. `HeadlessRuns.stop` signals a process only while it holds its lock, so
a reused process ID is never signalled; it stops the supervisor first, which
then cannot record the agent's end as an exit of its own, and keeps an end
the run recorded by itself just before. It signals nothing while a sandbox
could have written the record (the checkout is in shared mode, or the run is
marked untrusted): it records the run stopped with the process groups to stop
by hand, which `reset` prints. `stop_all` (`reset`), `_reassign`, `--force`
past a step and abandoning a run call it. Each check-then-launch (`dispatch` with `launch=True`, `relaunch`)
holds `.ww/agents/launch.lock`, so no step is launched twice and no agent
past its `max_parallel`; records are ordered by `sequence`, the launch's
nanosecond time.

A run's `Target` is what it works on: a step (its bootstrap with the
assignment token), or one branch of a parallel step in progress (the branch's
page command; `LaunchRecord.branch`), each with its agent, model and
reasoning. For a parallel step `dispatch` handles every headless branch
without an artifact the same way and returns the `BranchView`s with their
`HeadlessView`. A target whose agent already has `max_parallel` runs going in
any task (`LaunchStore.running`) is shown `queued` instead of started.

`WorkflowService.wait` polls every two seconds until no step or branch run is
going or queued (the step completed and moved on, or the runs ended without
completing it) or the bound (`WW_OPERATOR_WAIT`) passes. Each poll first
dispatches with `launch=False` and asks `HeadlessRuns.ending` for the run's
records that are neither finished nor released and that the page no longer
shows: an agent that completed its step, or recorded its branch's artifact,
and has not yet exited, so its supervisor has not written its exit code,
session and usage. While there are such runs and the bound has not passed,
`wait` keeps the page without launching, so the next step's run does not start
beside them; otherwise it dispatches with `launch=True`, which starts queued
runs as room frees up.
`WorkflowService.launch` starts the step's agent again (`relaunch`, resuming
the last record's session with the launcher's resume command) or marks the
last record `released`. The CLI refuses every manager command, and `start`,
`next`, `wait`, `launch`, `start-child` and `reset`, in a process whose
environment has `WW_HEADLESS_LAUNCH`: a headless agent performs one step. Reasoning values pass through
unchanged: Claude Code's `--effort`, Codex's `model_reasoning_effort`, and
none for Cursor, whose model names carry it. `ww agents --check`
(`ww.cli.agent_checks`) probes each agent that has a headless launcher, or
the ones named, and exits 1 when one has an error.

## Feature maps

`../src/ww/features/` owns feature maps and reads nothing but the project's
files. `maps.py` reads `.ww/features/*.yaml` with PyYAML into `FeatureMap`s
and collects every shape problem as a `Problem` instead of stopping at the
first, so one unreadable map never hides the others; `FeatureMaps.check()`
adds the pointers that no longer resolve. `pointers.py` parses a `Pointer`
(path and optional anchor) and resolves it under the root with text
operations only: existence, `Path.glob` after expanding `{a,b}`, a whole-word
search, or a Markdown ATX heading. Nothing there knows a programming
language, which keeps maps usable in any project.

The `feature_maps` setting lives on `ProjectConfig`; `project_config` refuses
it in any settings file but the repo's (`REPO_ONLY_SETTINGS`), so every
checkout of a project treats maps alike. `init` asks for it and, when the
repo file keeps it on, `Storage` re-includes `.ww/features/` in `.gitignore`
and marks `.ww/features/*.tasks` `merge=union` in `.gitattributes`.
`ww.cli.features` renders `ww features` and its `lookup`, `show`, `changed`,
`stale`, `check` and `template` actions from a `FeaturesRequest`.

`Pointer.covers` decides from a path alone whether a pointer names it, so
deleted files still map; `FeatureMap.covers`, `FeatureMaps.coverage` (affected
maps and unmapped files, the maps' own files left out) and
`FeatureMaps.lookup` build on it. `history.py` asks Git only: `staleness`
counts the commits to a map's pointers (as pathspecs, `:(glob)` for globs)
after the map's last commit and names their tasks from the `WW-Operation`
trailer or the ww/git `commit_format`; `changed_paths` reuses
`ww.changes` (`branch_base`, `take_mark`, `touched_files`) for a directory's
changes since `HEAD` or since it forked from a base branch. The service's
`run_workspace` gives a task's workspace and base branch, sharing
`_base_branch` with the readonly rule scope. `task_lists.py` owns the
`<name>.tasks` files: `record_task` appends a task once, and
`read_task_list` keeps the first line of each task, which a union merge may
repeat. `ww.visualize.features` builds the Feature maps tab through the same
functions; `/api/features` is not cached, since whether pointers resolve and
how stale a map is follow the code, while the watcher follows
`.ww/features/` to say when to refetch.

`read_feature_maps` is a step boolean carried from `StepDefinition` to
`PlanItem` (omitted from the persisted plan while false, so older plans
read unchanged). The instruction builder sets `Instruction.read_feature_maps`
only for an agent-owned item while the repo settings keep feature maps, and
the Markdown adapter's `_feature_maps` renders the page section and the
`## Feature maps` artifact template. `ww.features.reports.read_maps_report`
parses that section (`Used:`, `Gaps:`); `WorkflowService.feature_map_reports`
reads it from the run's completed reading steps' artifacts on demand instead of
storing a second copy.

`write_feature_maps` takes the same path. `ww.feature_map_steps` joins the
maps to a run: `run_base_branch` (shared with the readonly rule scope),
`maps_reports` (the reading steps' reports), `maps_due_for` (the change
set through `changed_paths` or a step's mark, mapped by
`ww.features.due.maps_due` into a `MapsDue` of touched maps, unmapped files,
broken pointers and gaps), `refusal` and `record_run_tasks`. The instruction
builder's `_feature_maps_due` and the service's `_settle_feature_maps`, which
runs right after the readonly refusal in `complete`, both read `maps_due_for`,
so the page and the completion agree. A refusal raises `StateError` before
anything is recorded, like a missing artifact, so it counts no fix attempt and
needs no rejection record; `read_maps_answers` reads the artifact's answers.

`writes_maps(plan, item, config)` decides who answers: `run` for a
`write_feature_maps` step, `step` for every agent step of a writable workflow
of the project's without one (`falls_back`: not readonly, not one of ww's
built-in workflows), `None` otherwise; `maps_due_for` measures the matching change set
(`changed_paths` since the fork, or `touched_files` since the step's change
mark, which `_change_mark` now also takes for a `step` answerer). The builder
shows a `step` answerer's section only once something is due. The lint pass
`_feature_maps_lint` in `ww.cli.main` reports both cases from the compiled
plans.

`ww-map-features` is an ordinary built-in workflow
(`assets/workflows/feature-maps.yaml`): two `before_complete` hooks with
`on_failure: fix` hold its `map` step, one failing when
`WW_STEP_CHANGED_FILES` (added and modified files, `.ww/` left out; deletions
are not listed) names any file, the other
running `{{ww.executable}} features check`. `Storage._initialization_actions`
suggests it (`results.MAP_FEATURES_ACTION`) while feature maps are on and no
map exists. `FEATURES_DIRECTORY` lives in `config_files` beside the other
`.ww` paths.
