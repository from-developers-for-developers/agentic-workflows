# `../ww.yaml` specification

`../ww.yaml` defines what `ww` workflows do. The file is strict: unknown
keys, invalid types, and invalid references are errors.

This is the exact reference; [the features guide](features.md) says when to use
what, and [the examples](examples.md) are runnable. An installation prints
its own same-version copies with `ww docs specification`, `ww docs features`
and `ww docs examples` (`docs` is read-only and takes no project state).

## Common types

- **Name:** a non-empty string matching `[A-Za-z_][A-Za-z0-9_.-]*`.
- **Extension reference:** a qualified name such as
  `ext/ww/git/handlers:git-commit` where explicitly supported.
- **Description:** a string. It is optional unless stated otherwise.
- **Template:** `{{variable}}`, double braces everywhere. A name without
  `ww.` is always a variable an earlier step handed back (`variables`) or an
  automatic action returned. Every value ww provides lives under `ww.`:
  `{{ww.task.id}}`, `{{ww.task.slug}}` (the task ID as one path component,
  a child's `/` replaced by `-`), `{{ww.task.workspace_dir}}`,
  `{{ww.task.workflows}}` (the configured workflow names), `{{ww.project.name}}`,
  `{{ww.project.dir}}`, `{{ww.project.names}}`, `{{ww.root}}` (the directory
  ww reads its configuration from: in a Git project the read-only copy of the
  task's commit of `config_ref`, otherwise the project root; never a task
  worktree),
  `{{ww.executable}}` (how
  printed commands invoke ww: `./ww` or the configured `executable`),
  `{{ww.documents.<name>}}`,
  `{{ww.metadata.<path>}}`, `{{ww.project_metadata.<path>}}`, inside an items
  context `{{ww.item.*}}` field references, which stay visible and come with a
  lookup command rather than a value (see [Item values](#item-values)), and on
  a per-child stage `{{ww.child.*}}`. A
  configured extension may add values under `{{ww.<namespace>.<name>}}`:
  with `ww/git` listed in the settings, `{{ww.git.branch}}` (the task's
  branch), `{{ww.git.base_branch}}` (the branch it was created from) and
  `{{ww.git.branch_strategy}}` (the branch format key in use). Any other
  `ww.` name is an error at load. Without a record, ww/git derives the
  branch values from its settings and git where it can, and `ww lint` warns
  about a workflow reading `{{ww.git.*}}` with no hook running
  `start-task-branch` or `create-worktree`. A value its extension cannot give
  yet, such as a task branch that does not exist yet, stops the task before an
  agent step reading it starts (`operator_reason: value_unavailable`;
  `next --retry` checks again) and fails an automatic handler reading it.

Names must be unique within their catalog or sibling step list.

## Root

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `extends` | boolean | no | `false` makes this file's level ignore the levels above it; see [Configuration levels](#configuration-levels). Defaults to `true`. |
| `imports` | list of file paths | no | Other YAML files composed into this one; see [Imports](#imports). Must come before every key but `extends`. |
| `workflows` | list of workflows | yes | At least one workflow is required in the composed configuration: in this file, an imported one, or another level. |
| `modes` | list of modes | no | Reusable agent guidance. |
| `profiles` | mapping | no | Named agent profiles. |
| `documents` | list of documents | no | Durable, free-format files that workflows read and update across runs. |
| `handlers` | list of handlers | no | Reusable actions referenced by hooks. |
| `hooks` | hooks mapping | no | Hooks applying across workflows. |
| `rules` | mapping of rule groups | no | Named groups of rule files, active where their filters allow; see [Rules](#rules). |

The generated task ID format, `task_format`, is not a key of this file: it
lives in `ww.json` (see the features guide), and a
`task_format` key in a YAML file is an unknown key.

## Imports

A root file — `../ww.yaml` or the root file of another
[configuration level](#configuration-levels) — may split its definitions across
other YAML files by listing them under `imports`, which must come before every
other key except `extends`:

```yaml
imports:
  - workflows/handlers.yaml
  - workflows/review.yaml

workflows:
  - task: The standard development workflow.
    steps:
      - develop: Implement the change.
      - code-review: ~
```

- Each entry is a non-empty path, relative to the directory of the file that
  lists it, to an existing file that contains a mapping. Only `imports` resolve
  this way: every other relative path in any file, such as a document `path`,
  a handler's `argv`, or the settings' `projects` and `worktree_dir`, still
  resolves against the project root.
- An imported file may define every root key above except `imports`: imports do
  not nest, so every imported file is listed in its level's root file. A file
  may not be listed twice, may not be one of the level root files, and a root
  file may not import itself.
- Definitions fold in list order, and the root file last. A later file
  overrides an earlier one, so a root file overrides every import it lists:
  - an entry of `workflows`, `modes`, `documents`, or `handlers`, and a
    `profiles` entry, replaces the entry of the same name from an earlier file,
    in that entry's original position;
  - `hooks` entries carry no name, so each phase's entries from a later file
    run after those from earlier files;
  - any other key takes the later file's value.
- Overriding across files is not an error. `lint` prints one notice per
  overridden definition, naming the file that defined it and the file that
  overrode it. A name repeated within a single file is still reported as a
  duplicate.
- The files are composed in memory, on every command, into one document that is
  then read exactly as a single `ww.yaml`; nothing is cached on disk.
  Every rule in this specification applies to that composed document.

## Configuration levels

Workflows come from up to three levels, applied top to bottom:

| Level | Root file | Required |
| --- | --- | --- |
| user | `ww.yaml` in `$WW_USER_CONFIG_DIR`, else `$XDG_CONFIG_HOME/ww/`, else `~/.config/ww/` | no |
| repo | `../ww.yaml` | yes |
| local | `../ww.local.yaml`, next to the repo file | no |

The repo file is what makes a directory a ww project; a user file alone
never does. A level is its root file plus the files that root imports, and
each level may use `imports` as described above. `init` creates the user
directory when it is missing.

- Levels fold in order, user first, each level's imports before its root
  file, with the same rules as imports: a lower level overrides the levels
  above it, named entries are replaced one by one, `hooks` entries of each phase
  are added after those from above, and any other key takes the lower level's
  value.
- `extends` is a boolean, `true` by default. When any file of a level — its
  root or one of its imports — sets `extends: false`, that level ignores every
  level above it and folding starts again there. `extends: true` changes
  nothing. `lint` reports each file left out as a notice.
- `lint` lists the configuration files it read, and `plan` ends with the same
  list; `lint` notices name the file of the level that overrode a definition.

The `discover --json` entries in `workflows` and `builtin_workflows` include
additive `source` and `source_level` fields. Configured
workflows report the winning YAML definition's physical source label and its
public level (`global`, `project`, or `local`); imported definitions keep the
level of the file that imported them. A workflow with no configured
YAML definition, such as an unconfigured built-in, reports `null` for both
fields; a built-in that a configuration file defines has that file as its
origin. Existing workflow
fields keep their meanings. The Markdown shows each project workflow as
`name — [level: path] description`, sorted local, then project, then global,
stable within a level, with the home directory written `~` and an honest
`other` label, never `local`, for a workflow without a configured source. The
ordering is only guidance for choosing between workflows that fit, never
overriding an explicit request, and does not change configuration or execution
order. `discover` Markdown omits the rules notice (`rules_notice` stays in
JSON and in task instructions).

`discover --handlers --json` reports `guidance`, `show` (the command that shows
one handler) and `handlers`, one `{name, kind, summary}` per root handler in
declaration order. `kind` is `agent`, `command`, `extension` or `group`;
`summary` is the description's first sentence, or the handler's commands, or
its members, cut at 100 characters. Handoffs, child runs and handlers with
none of these are left out. `discover --handlers <name> --json` reports one
handler as `{name, kind, description, commands, members}`; an unknown name is
an error that lists the known ones.

```yaml
# ~/.config/ww/ww.yaml
handlers:
  - name: test
    argv: [pytest]
```

```yaml
# ww.local.yaml
modes:
  - economy: Keep answers short.
```

`ww.json` has matching user (`ww.json` in
the user directory) and `.local.json` levels, which are always deep-merged and take no `extends` key; `task_format`
is one of its keys, so a lower JSON level replaces it. See the features guide.

Projects, the directories a task may work in, are configured in
`ww.json` rather than here because their locations differ per
machine; see the features guide.

### Configuration read from a commit

In a Git project the repo level is read from a commit rather than from the
checkout. The commit is the one `config_ref` in `ww.json` names, by default the ww/git
`base_branches.default`. ww copies `ww.yaml`, `ww.json`,
`ww-rule-automation.json`, their imports, the rule files and directories
they declare, and every committed file a check reaches as
`{{ww.root}}/<path>` or `$WW_ROOT/<path>`, in those files or in a rule
file's `check`, or lists in a rule file's `check.files`, a step rule's
`files` or a store check's `config`, into the read-only directory
`.ww/config/<sha>/`, which `{{ww.root}}` and `WW_ROOT` then name. A file a
script calls, such as a helper or a PHP file a shell script runs, is copied
only when the check lists it in `files`: ww reads commands, not scripts. A
copy records the files its commands reach that the commit lacks; every
command reading the configuration warns about each on stderr (`ww warning:
<rule file or store check> reaches <path>, which commit <sha> ... does not
hold`), and, reading the checkout, about each the checkout lacks, from a scan
kept in `.ww/reached-files.json` until a file it looked at changes. A copy
without that record, written by an ww that left out what a rule file's
check reaches, is written again. A run
records the commit it starts with and reads it until it ends; `ww config
refresh <task>` moves it to the ref's current commit. Commands outside a
task read the ref's current commit. Commands that edit the configuration
read the checkout. `config_ref` itself and the local level (`ww.local.yaml`,
`ww.local.json`) are always read from the checkout, and the local level
applies on top of the copy. Without Git, with `config_ref: false`, or when the
ref's commit has no `ww.yaml`, the repo level is read from the checkout. An
explicit `config_ref` that names no commit is an error. Files that a step's
text only mentions are not copied.

A bare branch name in `config_ref` or a ww/git base branch resolves to
`refs/heads/<name>` when that branch exists, otherwise as Git resolves it; a
name starting with `refs/` is used as written. With peers configured, a bare
name resolves to `refs/heads/<name>` only, and a bare `config_ref` that names
no local branch but another ref, such as a tag, is an error. ww/git starts a
task branch from, and merges, the ref so resolved.

### The state folder

ww's state lies in `<project root>/.ww`, or in the folder the environment
variable `WW_STATE_DIR` names: relative to the project root, or absolute, with
`~` expanded. Empty counts as unset, and no configuration file can set it. In
this document `.ww/...` means that folder, except for the committed files
`.ww/project.md` and `.ww/features/`, which always lie in the project root's
`.ww`.

Every command refuses a configured folder that is the project root or holds
it, lies in a `.git` directory, is a file or lies below one, is, holds or lies
inside a peer's store, or has content and no sign of being a state folder
(`side.json`, `locks/` or ww's own `.gitignore`). A command writes a
`.gitignore` with `*` into a moved folder that has none, and warns when git
lists files there all the same. Apart from files the project tracks there, the
folder never counts as a change of the project, for a `readonly` run or a
step's changed files.

Artifact references are stored as `.ww/tasks/...` wherever the folder is and
are resolved against the folder configured when they are read. When the
default `.ww` holds tasks that a moved folder leaves unread, ww says so once
per folder, on stderr, and changes nothing. State checksums are kept per
folder: a moved store starts from a baseline of its own.

### Sides and peers

A side is one place ww runs for a project: `host`, or the id in `WW_SIDE` (up
to 64 letters, digits, dots, dashes, underscores or colons, starting with a
letter or digit, no slash). Each side writes only its own store. A store
records the side that created it in `.ww/side.json` (`{"side",
"recorded_at"}`), written once with an exclusive create by the first command
that writes the store; a later command from another side stops if it would
run anything (below), and otherwise warns on stderr when it writes the store.
A side's slug lowercases its id and turns every character other than a
letter, digit, dot, dash or underscore into a dash.

`peers` in `ww.local.json` is a list of `{"side": <id>, "state": <absolute
path>}`. Sides and slugs are unique, no peer is this side, and no peer's
store is, holds or lies inside this side's `.ww`. `ww peer add <side>
<path>` (an existing directory), `ww peer list [--json]` and `ww peer remove
<side>` edit and show the list, keeping the file's other keys. With peers
configured:

- a task argument (`task_id`, `lookup`'s reference, `features changed`'s
  task) whose part before the first `/` is a peer's id or slug is refused
  before anything reads task state, naming the side that owns it, this side,
  `ww status` and `ww adopt`. A reference no task here answers to, which is a
  peer's task ID or codename (letter case ignored), is refused the same way,
  but by `start`, `plan`, `record`, `lookup` and `feedback`;
- printed commands start with the installed ww: the project's configured
  binary found on `PATH` or named by path, else the running program, else
  `ww-agentic-workflows` on `PATH`, each by absolute path and never one
  inside the project; found nowhere, the bare standard name.

A peer's tasks are read from `tasks/` in its store, each through
`ww.task_envelope.envelope_from` over `PeerStore` (index `state.json`, run
documents, `codename.json`); a directory under a task other than `runs`
holding `state.json` or `direct-work.json` is a child task, at most 6 levels
deep. `ww tasks` appends them as rows whose `task_id` is `<side>/<task>`,
whose `codename` is `<side>/<codename>`, and whose JSON carries `side`; with
`task_format: explicit`, a row whose task ID matches a task here follows
that task's block. `ww tasks --json` adds `peers: [{side, slug,
unreadable}]` when peers are configured. `ww status <side>/<task> [--run
RUN] [--json]` prints the task read-only: `side`, `task_id`, `reference`,
`codename`, `status`, `unreadable`, `read_only: true` and `runs` (`run`,
`reference`, `workflow`, `status`, `created_at`, `updated_at`,
`written_by`, `description`, `artifacts`, the Markdown files under the
run's `steps`, at most 500, and `headless`, the run's launch records as
written, never probed). `status`, `documents` and `adopt` are the commands
whose task argument may be a peer reference; `usage <side>/<task>`, `debug
show <side>/<id>` and `workflow-feedback show <side>/<id>` take one too.
`ww visualize` adds peer tasks to `/api/tasks` (with `unreadable_peers`),
serves `/api/task` and `/api/artifact` for them, and marks them
`reduced.kind: "peer"`.

With peers, `ww usage --json` adds `total` (this side), `peers` (`side`,
`read_only`, `unreadable`, `tasks`, `outside`, `total`) and `combined`; `ww
debug --json` and `ww workflow-feedback --json` add `peers` (`side`,
`read_only`, `unreadable`, `skipped`, `records`), leaving their other keys to
this side; `ww documents` appends entries carrying `side` and `read_only`, for
the `.md` files in the peer's `documents/` folder, or one entry with `side`
and `unreadable`. Peer rows of `ww tasks` carry their `tokens`.

When `.ww/side.json` names another side, the commands `refuse_actions` would
refuse (below) exit 1 before the configuration loads; `ww peer isolate`
rewrites the record for this side.

With peers configured, every write of a task's `state.json`, run documents,
`metadata.json`, `items.json` or `amendments.json` records the file's SHA-256
in `state-seals/<first 16 hex digits of SHA-256 of the checkout's resolved
path>/` in the user configuration directory: one file per task (`{"task_id",
"files": {path: [digest, ...]}}`) and `baseline.json` (`{"root",
"sealed_at"}`), written once the tasks found when sealing began were sealed
as they were. A write records the new digest beside the old before replacing
the file and drops the old after, so either content matches if it is
interrupted; a write whose digest cannot be recorded does not happen. Each
read checks the bytes it uses, reading a file that does not match again to
allow for a concurrent write. A mismatch, or no digest at all, refuses every
write of the task and every command but `status`, `requirements`, `handoff`,
`artifacts`, `items`, `item`, `documents`, `metadata`, `codename`, `lookup`,
`reset`, `peer`, `debug`, `discover`, `features`, `interactions`, `lint`,
`plan`, `tasks`, `usage`, `visualize` and `workflow-feedback`, which warn on
stderr; the task's pinned configuration is then not used, and no process its
launch records name is signalled. `ww peer trust <task> [--yes]` records the
files as they are. Without peers nothing is checked, and the checkout's
digests are removed.

With peers configured, `ConfigSnapshots.pinned` first checks that the run's
pinned commit is in the repository (`git cat-file -e <sha>^{commit}`) and
otherwise fails with "commit <sha> ... isn't in this repository; fetch it",
never reading an existing `.ww/config/<sha>/` in its place.

ww/git's `branch_sources` (a list of remote names, no `/`, default none)
supplies a missing task branch: `start-task-branch` checks the name with
`git check-ref-format --branch`, creates it with `git branch --no-track --
<branch> refs/remotes/<source>/<branch>` from the first source that has it,
records `source` beside it, and reports `created <branch> from
<source>/<branch>`. An existing local branch is never replaced by a remote
one. Branch records carry `run_id`; a lookup takes the run's own latest
record, else the task's latest. A run's branch and worktree name is the
task's own for the task's only open run on this side, `<branch>-<side
slug>` for another side's run, and adds `-<run id>` for a further open run
on this side (`run_branch_name`); ww/git's `import_branch(context, source,
branch)` imports a remote branch under that side name when the task's name
is taken here, and refuses when that name is taken too.

A peer entry's optional `cards` is an absolute folder apart from this side's
`.ww` (`ww peer add ... --cards DIR`). `ww peer send <task> <side>` writes
`<cards>/<task, "/" as "--">.json` atomically: `{format: "ww-task-card",
version: 1, task_id, codename, description, requirements, base_branch,
config_commit, sent_by, sent_at}`. `ww start --card FILE` reads a card
(`O_NOFOLLOW`, a regular file of at most 8 MiB, format and version checked)
and takes from it the task ID (a given ID must match), and the description,
requirements and codename unless given; `--requirements` and
`--description` are required only without `--card`. The task's metadata
records `card_from`.

`ww adopt <side>/<task>/<run> --commit <sha> --agent A [--branch B] [--from
REMOTE] [--workflow W] [--yes]` starts a run here from a peer's. It refuses unless the configuration is read from a commit, the run
exists, this side has no open run of the task, the workflow exists here, and
ww/git's `import-branch check` finds the branch (given, else the sandbox's
latest ww/git record of that task and run) under `refs/remotes/<remote>/` at
exactly `<sha>`, with the task's configured branch absent here or at `<sha>`.
After `confirm_operator` (or `--yes`), `import-branch create` makes that
branch at `<sha>` (`git branch --no-track`), `start` runs with the sandbox
run's description suffixed `(adopted from <side>)` and requirements prefixed
`Adopted from <side>/<task>/<run>. The requirements below were written by
<side>:` (the run's `*-init.md` artifact), the run's step artifacts are
copied to `.ww/tasks/<task>/documents/adopted/<side slug>/<run>/`, and the
task metadata gains `adopted_from` and `adopted_commit`. The output lists the
steps the sandbox wrote artifacts for and how to move past them.

With peers configured, hook commands are `<installed ww> hook <event>
--agent <agent>` (`HookProtocol.hook_command`, recognised by `owns` like
`.../ww hook`), and ww/git's `create-worktree` copies no launcher.

Side records written now also hold `schema` (the task state schema this ww
writes); existing records are never rewritten. Peer rows in `ww tasks --json`
carry `schema_version` and `written_by` from the task's index, and the text
notes and `ww status <side>/<task>` (also as JSON keys) name a schema other
than this ww's.

With peers configured, `ConfigSnapshots.materialize` reuses an existing
`.ww/config/<sha>/` only when its files, read without following links, are
exactly the scan of `<sha>`'s tree (each equal to its blob) plus a record
equal to `snapshot_record` of that scan; otherwise it rebuilds the snapshot
and prints `ww warning: the configuration snapshot of <sha> did not match its
commit; it was written again from Git`. A snapshot is checked once per
process.

`sandbox` in `ww.local.json` (only there) is `"shared"` or `{"mode":
"shared", "refuse_actions": bool}`. On the host side, ww remembers it by the
checkout's resolved path in `shared-checkouts.json` in the user
configuration directory (`{"checkouts": {path: {"refuse_actions": bool}}}`),
so a checkout stays shared, and `refuse_actions` stays set, when the setting
disappears from `ww.local.json`, until `ww peer isolate`. Every command then
warns on stderr; with `refuse_actions`, `start`, `run`, `next`, `wait`,
`complete`, `check`, `fail`, `start-child`, `launch`, `adopt`, `extension`,
`rules run` and `agents --check` exit 1, and no project extension under
`ext/` is imported. Agent hooks in a shared checkout answer nothing, load no
extension and run no git. `ww peer isolate` removes `sandbox` and the
remembered entry, removes every configuration snapshot under `.ww/config/`
(each is written again from its commit when next read; a link there is
removed, never followed), and appends every open run of this store to
`.ww/untrusted-runs.json` (`{"runs": [{task_id, run_id, marked_at}]}`). Task
state reached through a symbolic link anywhere below `.ww/tasks` is
unreadable, so a linked task directory can neither escape the marks nor be
acted on. A command naming a marked task is refused
unless it is `status`, `instruction`, `requirements`, `handoff`,
`artifacts`, `items`, `item`, `documents`, `metadata`, `codename`, `lookup`,
`reset` or `peer`. `ww peer trust <task> [--yes]` clears the task's marks
after the operator confirms.

Peer stores are read only through `ww.peer_store.PeerStore`, which opens
the store's real path and every component under it with `O_NOFOLLOW`
relative to the directory it holds, reads regular files only (checked with
`lstat` before and `fstat` after opening, same inode), refuses files over 8
MiB, directories over 10,000 entries, more than 50,000 files per reader, and
any directory on its way holding two names that differ only in letter case,
and reports each refusal or parse failure as `Unreadable(reason)`. It drops
C0 control characters other than tab and newline, DEL and C1 controls from
every text and JSON string it returns, and leaves out of listings any name
holding one, so a peer's text cannot drive the terminal.

## Setup fragments

`ww setup apply <file> --for me|team` places configuration a setup skill
proposes; see the features guide for the command. `ww setup update <name>
<file> [--level local|project|global]` replaces one workflow the
configuration already defines, in the file that defines it: the fragment holds
only `workflows` with that one entry, the edit goes to the definition that
wins (or, with `--level`, is refused when a higher-precedence definition hides
that level's), and only that list item's lines change. The file is a YAML
fragment with any of the root keys `workflows`, `modes`, `profiles`,
`documents`, `handlers`, `hooks`, and `rules`, in this notation, plus an
optional `settings` mapping of `ww.json` keys:

```yaml
workflows:
  - review: Review a change before it is merged.
    steps:
      - read: Read the change and report what to fix.
modes:
  - gently: Suggest rather than insist.
settings:
  runtime: auto
```

Any other key, `imports` and `extends` included, is an error, and every entry
of a named catalog needs a name. The YAML part goes into a file ww owns and
rewrites whole, which the level's root file imports:

| `--for` | YAML part | Imported by | `settings` merge into |
| --- | --- | --- | --- |
| `team` | `ww-setup.yaml` | `ww.yaml` | `ww.json` |
| `me` | `ww-setup.local.yaml` | `ww.local.yaml`, created with only `imports` when missing | `ww.local.json` |

Each lives next to the repo file. An existing setup file keeps what the
fragment does not name: a workflow, mode, document, or handler of the same
name is replaced, a profile or rule group of the same name is replaced whole,
and hooks are appended phase by phase, skipping an entry identical to one
already in that phase. `settings` merge key by key, objects
recursively; a key that already holds a different value is a conflict, and
the whole apply is refused listing every one. A setup file the root file does
not import is refused, since ww would not know why it is not applied. A
fragment definition that the importing root file also defines is reported as a
warning: the root file folds after its imports, so it keeps its own.

## Modes and profiles

A mode has these keys:

| Key | Type | Required |
| --- | --- | --- |
| `name` | name | yes |
| `description` | string or list of non-empty strings | no |
| `workflows` | `"*"` or list of workflow names | no |
| `steps` | `"*"` or list of step names or paths | no |

Modes accept the named-entry shorthand too: `- economy: Use fewer tokens.` is
equivalent to `{name: economy, description: Use fewer tokens.}`. A null value
omits the description. The filters may sit beside the shorthand:
`{economy: Use fewer tokens., steps: [develop]}`.

A mode applies to a run when it is selected: `start --mode` names it, or,
without `--mode`, the workflow lists it in its `modes`. A mode with
`workflows` or `steps` (or both) is **automatic**: it also applies, without
being selected, to every step its filters admit, matched like a hook's
filters; a workflow's heirs follow it. `--mode` replaces only the workflow's
default modes and never removes an automatic mode. See
[Workflow and step filters](#workflow-and-step-filters) for the forms.

Every agent step's page, including items substeps and nested steps, lists its
modes in a **Modes** section, each with its description: the selected modes
first, then the automatic modes that admit the step, a mode both selected and
automatic once. The same pages get modes as get rules: not `init`, hooks,
verification items, or the built-in workflow summary. The modes are resolved
per step when the run starts and frozen in its plan snapshot, like rules.

Profiles use a mapping rather than a list:

```yaml
profiles:
  developer: Prefer small, well-tested changes.
  reviewer: ~
```

Each profile key is a name. Its value is a non-empty string or `null`.

## Workflows

Each item in `workflows` accepts:

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | name | yes | Workflow identifier. |
| `steps` | list of steps | yes, unless `inherit` is set | Ordered declared steps; may be empty. The implicit `init` step is not listed. |
| `description` | string | no | Human-readable purpose. |
| `hooks` | hooks mapping | no | Hooks for this workflow. |
| `modes` | list of names or extension references | no | Default modes; every local name must exist. |
| `agent` | agent name other than `auto`, or `{name, run}` | no | Preferred executor, inherited by every step; see [Agents and how they run](#agents-and-how-they-run). |
| `model` | non-empty string | no | Default model guidance; `auto` stops inheritance. A handoff into this workflow applies it to the new run; otherwise the new run keeps the source run's model. |
| `reasoning` | non-empty string | no | Default reasoning guidance. A handoff into this workflow applies it to the new run; when the target declares a different `model` but no `reasoning`, the new run's reasoning resets to `auto`, otherwise it keeps the source run's. |
| `profile` | profile value | no | Default agent profile. |
| `role` | `manager` or `worker` | no | The role every step inherits unless it or an enclosing step sets its own; see the step key. |
| `subagents` | boolean | no | `false`: no step's performer spawns subagents, unless a step sets `true`; see the step key. |
| `handoff` | — | — | Removed; rejected with a message. A workflow transition (`handoff_to` on the last step) makes a handoff workflow; see the step key `handoff_to`. |
| `runtime` | `single` or `auto` | no | The runtime `start` uses for this workflow when `--runtime` is omitted; it outranks the project default in `ww.json`, and the flag outranks it. A handoff into this workflow applies it to the new run too; without a `runtime`, the new run keeps the source run's. |
| `explicit` | boolean | no | Default `false`; every step inherits it unless it or an enclosing step sets its own; see the step key. |
| `hooks_from` | string | no | The workflow whose global hooks this one runs with: a global hook filtered with `workflows` applies here when its filter admits this workflow's own name or the named workflow, so this workflow takes that lane's branch, worktree and commit handling. Extensions receive the lane as `ExtensionContext.lane` and key per-workflow settings by it: `ww/git` takes the lane's `branch_name_formats` and `base_branches` entries, while its records and `{{ww.task.workflow}}` keep the workflow's own name and `{{ww.task.lane}}` gives its formats and argv base-branch commands the lane. Rule groups and modes filtered with `workflows` keep matching the workflow's own name only: they are the lane's conventions, not its handling. Must name another workflow that has no `hooks_from` of its own. Set it in the workflow definition in `ww.yaml`. The plan freezes it, so a run keeps its lane. |
| `needs_hooks_from` | boolean | no | The workflow refuses to run until `hooks_from` is set: `start` (before a bootstrap request is opened), a handoff to it, and a replan of a run whose recompiled workflow lacks it (a `plan_changed` refusal). The message names `hooks_from` in the workflow definition in `ww.yaml`. Defaults to `false`. |
| `readonly` | boolean or `{except: [globs]}` | no | The run leaves the repository as it was, ignored files and git state included, but for the files matching `except`, which means `readonly` too. ww refuses a completion, and stops a command, that changed it; rules apply to the branch's change set or to files a rule selection names; failures are reported instead of repaired; hooks that write, such as `ww/git`'s branch, worktree and commit hooks, are left out. Inherited through `inherit` like any setting; the plan freezes it. See [Readonly workflows](#readonly-workflows). Defaults to `false`. |
| `manual` | boolean | no | The workflow is started only when the operator names it; `discover` leaves it out (the `workflows` catalog still lists it, with `manual: true`), and `start` accepts it unchanged. Never inherited through `inherit`: a copy is listed unless it sets `manual` itself. Defaults to `false`. |
| `inherit` | workflow name | no | Copy that workflow completely: steps, workflow hooks, and every setting. The workflow's own keys other than `steps` and `hooks`, which it may not declare, replace the copied values. A global hook filtered to the inherited workflow also runs for this one. Chains are allowed; a cycle or unknown name is an error. |
| `recommended_next_workflow` | workflow name or null | no | Offered to the operator when a run completes: the page asks through the agent's choice menu and shows the `start` command for the same task, to run only on confirmation. Inherited like any setting; `null` clears an inherited one. Invalid in a handoff workflow (one with a `handoff_to` transition). |

Execution settings inherit from workflow to enclosing steps to the current
step. Hooks then apply the referenced root handler and the invocation override.
Omission inherits; explicit `model: auto` or `reasoning: auto` stops inheritance.
Model and reasoning are coupled: when a child changes the effective model and
omits reasoning, reasoning resets to `auto`. Repeating the same model preserves
the inherited reasoning. `agent` falls back to the agent passed to `plan` or
`start` and may not be `auto`.

### Agents and how they run

`agent` names an agent: `agent: codex`. The mapping form also says how it
runs: `agent: {name: codex, run: headless}`. `run` is one of:

| `run` | Meaning |
| --- | --- |
| `session` | The default, and what the string form means: the agent is advice for the manager, who starts the worker or plays it. |
| `headless` | ww starts the agent's own command-line program itself, with the ordinary worker bootstrap; see [Running agents headless](features.md#running-agents-headless). |
| `api` | Reserved for calling a model's API; refused for now. |

The mapping takes only `name` (required) and `run`. `run` is inherited
together with the agent: a step that names an agent in either form sets both,
so `agent: codex` below a headless workflow runs in a session again. Only a
worker's agent step runs headless: `run: headless` written on a step with
`role: manager`, an interactive step, a hook, or a step ww runs itself is an
error, while one inherited there, such as from the workflow, runs in a
session. The agent must be one ww can run headless (`claudecode`, `codex`,
`cursor`). A headless step's `model` and `reasoning` are checked against
what that agent's program takes when the plan compiles, after the agent's
model aliases resolve: a reasoning level it does not offer, any reasoning
for Cursor (whose model names carry it), and `cheapest` for an agent that
defines no cheapest model (Claude Code's is `haiku`) are errors, as is a
headless setting the agent cannot honour, such as `permissions: read-only`
for Codex or Cursor. A rule's `agent` names its verifier and takes the
string form only.

Project behavior lives in `ww.json`, separately from workflow syntax.
`enabled` defaults to `true`; `false` tells `discover` not to use ww and makes
`start` refuse, while `"on_request"` leaves ww available only when the user
asks for it. `limits.fixes` defaults to 3 and bounds failed checks and automatic handler
repair; `limits.auto_retries` defaults to 0 and bounds automatic retries;
`limits.gotos` defaults to 5 and bounds how often a run takes one goto.
`limits.assessments` defaults to 5 and bounds rounds of one repeating assessment.
`pages.worker_requirements` is `full` by
default or `pointer` to replace the first delegated worker page's full
requirements with a link to `ww requirements`.

`builtins` can override the model and reasoning requested by the implicit
`init` and workflow-summary actions. `workflows` switches bundled workflows
off by name (`{"enabled": false}`) or lets files change in a bundled
[readonly workflow](#readonly-workflows) (`{"readonly": {"except": [...]}}`);
a same-named workflow in a YAML configuration replaces the bundled one. `executable` selects the command printed for the project and run by the
`./ww` launcher. `runtime` defaults `start` when neither the command nor the
workflow sets one. `update_check` controls update notices. `debug.collect` and
`feedback.collect` enable the optional local run reports: a debug report
written only on the operator's yes, in placeholders, and workflow feedback;
the former `debug.report` switch is dropped by the `debug-report` settings
migration. `usage` controls token
usage read from the agents' session logs: `false` switches it off,
`log_roots` adds directories to look for logs in, and `prices` gives each
model's price in dollars per million tokens of each kind (see `ww usage` in
the features). `feature_maps` (default `false`) keeps
[feature maps](features.md#feature-maps) under `.ww/features/`; it may be set
only in the repo `ww.json`, since it applies to everyone working on the
project, and the user or local file that sets it is refused. `config_ref` names the Git
ref whose committed configuration tasks read, defaulting to the ww/git default
base branch, or is `false` to read the checkout (see
[Configuration read from a commit](#configuration-read-from-a-commit)).
`task_format` controls generated task IDs, `rules` configures check guidance, `projects` lists
available project directories, and `extensions` holds extension settings.
`peers` lists other sides' state stores ww may read but never write (see
[Sides and peers](#sides-and-peers)); only `ww.local.json` may set it, and
the user or repo file that sets it is refused.
`agents` declares agents ww has no adapter for, and holds under
`agents.<name>.headless` how ww runs a built-in agent headless (see
[Running agents headless](features.md#running-agents-headless)); a built-in
agent's entry takes no other key.
Missing keys retain their defaults; the following example shows the complete
shape written by `init`:

```json
{
  "enabled": true,
  "runtime": "single",
  "update_check": true,
  "feedback_learning": true,
  "feature_maps": false,
  "debug": {"collect": false},
  "feedback": {"collect": false},
  "usage": {"enabled": true, "log_roots": [], "prices": {}},
  "task_format": "TASK-{{uuid}}",
  "limits": {"fixes": 3, "auto_retries": 0},
  "rules": {},
  "builtins": {
    "init": {"model": "cheapest", "reasoning": "low"},
    "workflow_summary": {"model": "auto", "reasoning": "auto"}
  },
  "workflows": {},
  "projects": [],
  "extensions": {}
}
```

### Built-in workflows

ww ships workflows of its own as YAML files inside the package
(`ww/assets/workflows/*.yaml`), written in this notation: ww's learning and
setup workflows. Together they form a built-in level below the user level:

- A workflow, document, or mode that any configuration level defines under the
  same name replaces the built-in one. A project that declares a document of a
  built-in's name keeps its own, and the built-in workflow uses it.
- A built-in file may declare, besides `workflows`, the root `documents` and
  `modes` that belong to them, and nothing else. They come along while any of
  the file's workflows is enabled; when `workflows` in
  `ww.json` switches all of them off, the file contributes
  nothing.
- Built-in workflows follow the configured ones. They are added after the
  levels are composed, so `extends: false` never removes them.
- `discover`'s Markdown leaves the built-in workflows to the `workflows`
  catalog, which it points at; `builtin_workflows` in JSON still lists them
  apart from the project's.
- A built-in's `recommended_next_workflow` naming a workflow that is switched
  off is dropped.

The built-in workflows:

| Workflow | File | Purpose |
| --- | --- | --- |
| `ww-learn-project` | `onboarding.yaml` | Learns the repository (purpose, stack, verify commands, CI, review and release process, conventions, pitfalls) into `project`, refreshing an existing file. |
| `ww-suggest` | `onboarding.yaml` | Asks a few process questions (express setup skips them), designs a minimal setup with the operator, proposes it in full, and places it with `setup apply`. |
| `ww-solve` | `onboarding.yaml` | Proposes a change for a problem the operator describes; a workflow already defined is changed with `setup update`. |
| `ww-rules-from-artifacts` | `onboarding.yaml` | Proposes rules from past artifacts of chosen steps. |
| `ww-map-features` | `feature-maps.yaml` | Writes feature maps for the project's features, or refreshes stale ones; changes nothing outside `.ww/features/` and ends with a passing `ww features check`. |
| `ww-automate` | `onboarding.yaml` | Proposes a script and its handler for a step's mechanical work. |
| `ww-scriptize-rules` | `scriptize.yaml` | Scriptizes every rule with no check yet into checks, built and proven on a branch of its own from the required `ww/git` default base, following its worktree settings; automatic Git hooks. |
| `ww-check-rules` | `check-rules.yaml` | Checks the branch's changes, or the files the request names, against the project's rules and reports what breaks them; `readonly`. A `scope` step (`select_rules_for: [check]`) chooses the rules and, for existing code, the files; a `check` step carries `rules: ["*"]`. See [Readonly workflows](#readonly-workflows). |
| `ww-check-debug-report` | `check-debug-report.yaml` | The sensitivity check of one local debug report, started by the manager when an `auto` run's workflow-complete page asks for it; `readonly`, `manual`, `runtime: auto`. Its `review` step (`model: cheapest`, `reasoning: low`) reads the report named in the requirements and records `ww debug flag <id> --warning "<what may not be shared>"` or `--clean`. Never asked for a debug report itself. See the features guide, [The sensitivity check](features.md#the-sensitivity-check). |
| `ww-migrate` | `migrate.yaml` | Brings deprecated configuration up to date with the operator: `detect` (`ww migrate --json`, `ww migrate --check --deprecations`), `apply` (`ww migrate --apply`), the interactive `resolve`, where the operator decides each choice (`--choose <id>=<option>`) and manual change, and `verify` (`ww migrate --check --deprecations`, `ww lint`); `runtime: single`, no branch or commit. See [compatibility](compatibility.md#the-ww-migrate-workflow). |

`onboarding.yaml` also declares the documents `project` (`scope: project`,
`path: .ww/project.md`) and
`setup_proposal` (a task document at `.ww/tasks/{{ww.task.id}}/setup-proposal.yaml`),
and the mode `ww-narrate`. See the features guide,
[Setting ww up](features.md#setting-ww-up-learning-and-suggestions).

Workflows cannot be nested. A profile value is either a name or a mapping with
`name` and/or `description`:

```yaml
profile:
  name: reviewer
  description: Focus on correctness and regressions.
```

Workflows accept the [named-entry shorthand](#named-entry-shorthand). For
example, `- task: Run the standard development workflow.` supplies both the
name and description; `steps` and other workflow keys remain siblings.

### Readonly workflows

`readonly: true` makes a workflow that leaves the repository as it was. It may
act outside it, such as calling a CLI or an MCP server, when a step asks. It
suits checking code, such as a review with rule verification, a code-review agent step and a test
command:

```yaml
workflows:
  - name: review
    readonly: true
    steps:
      - name: scope
        description: Decide what to check.
        select_rules_for: [review]
      - name: review
        description: Review the code against the rules.
        rules: ["*"]
      - name: tests
        argv: [scripts/test]
        on_failure: fix
```

To let some files change, give the long form instead, a mapping whose only
key is `except`, a non-empty list of globs that match as a rule's `paths` do.
An absolute path or `..` is refused:

```yaml
    readonly:
      except:
        - .pytest_cache/**
        - "**/__pycache__/**"
```

A project adds exceptions to a shipped readonly workflow in `ww.json`,
without copying it:
`{"workflows": {"ww-check-rules": {"readonly": {"except": [".mypy_cache/**"]}}}}`.
ww ships no default exceptions.

In a readonly run:

- **Instructions.** Every page, the manager's and each worker's, says the run
  is readonly: change nothing in the repository, ignored files included,
  stage and commit nothing, create or switch no branch, and act outside it
  only when a step asks; findings go into the artifact. It lists the
  exceptions.
- **What is compared.** When the run starts ww takes a snapshot of the
  repository it works in, of the project root and of every configured
  [project](#projects), one per repository. A project or root that git does
  not hold is not compared: the content of every tracked and untracked file; the type,
  mode, size and modification time of every ignored file, never its content;
  and the git state: `HEAD`, the current branch, local branches, tags, the
  stash, the index, `.git/config` and the hooks, in each. Not compared:
  remote-tracking refs (a `git fetch` changes nothing), branches checked out
  in another worktree, nested repositories and worktrees inside the project,
  and ww's own files: `.ww/`, the rule-automation store, `ww.yaml`,
  `ww.json` and their local variants, `ww-setup.local.yaml`, `./ww`,
  `WW_AGENT_INSTRUCTIONS.md`, ww's installed skills and the `ww/git`
  `worktree_dir`. `except` globs, relative to the top of the repository,
  leave out files, never git state: staging or committing an excepted file
  still counts.
- **When.** At the start of each agent step, at its `complete`, before and
  after each command or handler ww runs itself, and after the rule checks.
  The snapshot is kept under `.ww/readonly/` and only moves when nothing
  changed, so a change made between two steps is caught too.
- **Enforcement.** `complete` is refused with the changed paths and git
  state. A command ww ran that changed something stops the run for the
  operator, whatever its `on_failure` says. ww restores nothing: restore the
  repository, then complete again or run `next --retry`. A readonly workflow
  does not start where a snapshot cannot be taken, for instance without git.
  A run started by an earlier version of ww keeps its old check, of tracked
  and untracked files at `complete` only.
- **Rule subject.** Rules, checks and judged rules alike, apply to a subject
  instead of the step's own change set:
  - the **branch**, by default: the working tree compared with the tree of
    `git merge-base HEAD <base>`, so committed and uncommitted work count
    together. `<base>` is the `ww/git` `base_branches` entry of the run's
    lane, else its `default` entry; only a literal string entry counts.
    Without one, or on the base branch itself, the subject is measured from
    `HEAD`, the uncommitted work alone.
  - **files**, when a rule selection named globs for the step with
    `--select-files` (see
    [Choosing the rules of later steps](#choosing-the-rules-of-later-steps)):
    the existing files matching them, tracked or untracked and not ignored,
    each whole, measured from the empty tree. The globs are relative to the
    step's directory and match as a rule's `paths` do.

  `WW_STEP_CHANGED_FILES`, rule scopes and `contains_in_diff` read that
  subject. An empty subject leaves nothing to check: no check runs, and
  every judged rule, scoped or not, is not applicable. `ww check` reports
  the same subject. A verifier's page names it, "Files the branch changed"
  with a `git diff` from the base, or "Files to judge, each whole" with
  none, and says what to judge: the branch's changes, leaving out
  violations in code the branch did not change, or every line of the listed
  files.
- **Reported failures.** A failed check does not reject the completion and a
  failing verdict does not open a repair: the step completes, and its
  artifact's `## Rules` section shows `failed` with the check's output and
  `verified fail (by <verification item>)` with each failure as `file:line —
  what`, nested under the rule. No fix limit, waiver or dispute arises, and
  `verification.on_failure` is not used. A command item with
  `on_failure: fix` that fails is not repaired either: it keeps its failed
  record with "Reported, not repaired: this run is readonly." added to its
  error, and the run goes on. A failing command without `on_failure: fix`
  stops the run as usual.
- **Rules a step gets.** Root groups' `workflows` and `steps` filters admit
  nothing: a step gets only the rules it names, so a step that decides what
  to check is not checked itself. `rules: ["*"]` names every group (see
  [Step rules](#step-rules)). A rule a selection left out stays out, even
  when the subject reaches its scope.
- **Current checkout.** Extension handlers declared to write
  (`ExtensionHandler.writes`; in `ww/git` `start-task-branch`,
  `create-worktree`, `git-commit`, `merge-branch`, `remove-task-worktree`
  and `return-to-base-branch`) are left out of the run's hooks, global ones
  included, so the run creates no branch, worktree or commit and works in
  the current checkout. A step whose own action is such a handler is a
  configuration error. Other handlers, such as `is-git-clean`, run as
  configured. A YAML command handler is not inspected: a readonly workflow
  should not run one that writes.

`workflows --json` lists `readonly` and `readonly_except` for each workflow,
and so does the visualizer's workflow data.

## Direct work

Direct work is a change the operator asked for in conversation, made outside
any workflow and registered afterwards. It replaces the former `catchall`
workflow: nothing is started, no step page is followed, and the agent works
exactly as in a plain conversation. ww only keeps the record.

**Storage.** Each task has `.ww/tasks/<task-id>/direct-work.json`, a JSON array
of entries, oldest first, written with the same locking and atomic replacement
as the task's other files. A task may hold direct work without ever having run
a workflow; registering it creates the task directory.

```json
[
  {
    "recorded_at": "2026-10-05T10:15:00+00:00",
    "summary": "Fixed the typo in the README.",
    "source": "agent",
    "commits": [
      {
        "sha": "9f2c1d0a...",
        "subject": "Fix a README typo",
        "committed_at": "2026-10-05T10:14:12+00:00"
      }
    ]
  }
]
```

`source` is `agent` for an entry made by `record`, `reconciled` for one ww
made itself on a manager page, and `session` for one the `stop` hook made from
the session's commits. `commits` may be empty. The storage adapter reads and appends
entries (`read_direct_work`, `append_direct_work`); removing the task removes
the file.

**`lookup --json`** carries `workspace` for a direct change: `null` unless
ww/git is configured with `separate_branch` or `worktrees`, else `{state,
branch, path, open, commit_format}`. `state` is `current` when the root
checkout is on the branch `branches.jsonl` last recorded for the task,
`worktree` when that record's `worktree` directory exists, and `ask`
otherwise, with `open` the command
`ww extension ww/git open-task-workspace <task> [<lane>]`, which runs
`start-task-branch` and then `create-worktree` for the task outside any run
(the lane's, else the `default`, branch format and base branch) and records
the branch with no `workflow`. `commit_format` is ww/git's `commit_format`
with the task ID and `<message>` filled in, or `null` when it holds other
placeholders.

**`record <task> --summary "<text>"`** appends one `agent` entry and prints it
with `--json`. The task ID is checked like any other and need not have a run.
ww finds the commits itself; the agent never lists them:

- With a branch recorded for the task in the `ww/git` extension's
  `branches.jsonl`, they are the commits on that branch since its recorded
  base (`git log <base>..<branch>`), in the task's worktree while it exists.
  The base is the recorded one, else `base_branches.default` of `ww/git`.
- Without a recorded branch, they are the commits on the current branch since
  `base_branches.default` whose message names the task ID. A branch name is
  not a mention, and `TASK-8` does not match `TASK-80`. When the current
  branch is the base itself, the range is empty, so the last 200 commits on it
  are searched instead.
- Either way, a commit whose SHA is in the extension's `commits.jsonl` (ww's
  own commits) or already in the task's `direct-work.json` is left out, so no
  SHA is recorded twice. Anything git cannot answer, such as a deleted branch
  or a default base that is not a branch name, yields an empty list; the
  entry is still recorded.

**Session registration.** With ww's hooks installed, `session-start` writes
`.ww/sessions/<agent>/<session>.json` (`agent`, `session`, `directory` as the
repository's top level, `started_at`, `head`, `checked_at`, `task_id`,
`authored`) when the agent sends a session ID (`session_id`; Cursor's
`conversation_id`), and a resumed session keeps it. It writes none, and its
decision says why, without a session ID, outside a git checkout with a
commit, without a `user.email`, or with an `explicit` `task_format`; the
session line then says nothing of registration. Records untouched for 30 days
are removed when a session begins.

`stop` reads the time, then `HEAD`, and lists
`git log --first-parent <head>..HEAD` in `directory`. It keeps the commits
whose committer email is the local `user.email`, whose author date is at or
after `checked_at`, whose author date and subject are not in `authored`, that
are neither in `commits.jsonl` nor in any task's `direct-work.json`, and whose
commit date falls in no window of a run working in `directory`: from its
creation to its last update, plus 12 hours while it is not closed. Each kept
commit goes to the task whose ID its message names, when ww holds that task,
which then becomes the session's; the others go to the session's task: the
one an `agent` entry holding a session commit belongs to, else `task_id`,
else a new ID from `task_format`, checked and appended under that ID's lock.
Consecutive commits for one task form one `session` entry; a checkout on a
task branch recorded in `branches.jsonl` uses that task in place of
`task_id`. Then, for every local branch whose tip differs from `tips` and that
`branches.jsonl` records for a task, other than the checkout's own, `stop`
appends the commits `record`'s branch search finds for that task, committed
since `started_at`, as one `session` entry on it. `stop` then stores `head`,
`checked_at`, `task_id`, the last 200 `authored` keys and `tips`, every local
branch's tip. A
`stop` for a session without a record writes one and registers from there.
The hooks do nothing of this where ww is disabled or `on_request`; each call's
decision is in the audit log.

**Reconciliation.** `instruction <task> --role manager` runs the same search
before it builds the page. When it finds commits ww had not seen, it appends
one `reconciled` entry whose summary is the commit subjects joined with `; `
and prints one line at the top of the page:
`ww recorded N direct-work commits it had not seen (see `ww status <task>`).`
(`commit` for one). `--json` output carries no such line, though the entry is
recorded. It is idempotent and ww's alone: a registration that failed or was
forgotten is made up for on the next run, and the agent is never asked to do
it. A task ww holds no data for is left alone, and other roles do not
reconcile.

Reconciliation counts only commits made outside the task's runs. Agents commit
inside a run too (a fix worker's commit, a manager's land merge), so a commit
whose committer date falls inside the active window of any run of the task is
workflow work and is skipped. A run's window starts at its creation and ends
when it completes or is abandoned; while it is unfinished it stays open. `record`
is the agent's own statement and does not apply the rule.

**`status <task>`** shows direct work the way it shows other optional keys,
only when there is some: the Markdown prints `direct work: <count>` and one
line per entry, `- <summary> (<source>, <short SHAs>)`, and the JSON has a
`direct_work` array of the stored entries. A task with direct work and no run
reports `workflow: none` and the step state `direct work only`.

**`wait <task>`** waits for the headless run of the task's current step (see
[Running agents headless](features.md#running-agents-headless)) and prints the
manager's page once no run is going or waiting for room (`max_parallel`), or
the same page after `WW_OPERATOR_WAIT` seconds; waiting starts runs that were
waiting for room. A run whose agent has completed its step (or recorded its
branch's artifact) but not yet exited still counts as going: `wait` returns,
and starts the next step's runs, only once it has ended and its record holds
its exit code, session and tokens, or once `WW_OPERATOR_WAIT` is up. A run
that exited with code 0, named a session and left its step (or branch) open is
resumed once, after the task lock is free and the page is read again, with a
prompt asking only for the completion command; that launch records
`reminder: true` and is never reminded again.
**`launch <task> [--branch <name>]`** starts the current step's (or its
branch's) agent again after a headless run ended without
completing it; `--resume` continues that run's agent session, and `--session`
gives it back to a session instead. A relaunch is refused while the agent has
no room under its `max_parallel`. Both are the manager's; a process started headless
by ww (`WW_HEADLESS_LAUNCH` set) is refused them and every `--role manager`
command.

**`lookup [<task>] --agent <agent>`** is read-only and answers one next step:
`continue` (the task has an open run: its `instruction` command),
`direct` (work directly, then the `record` command filled in, with the task ID
the reference resolved to, or a new one: ww-assigned from `task_format`, or
`<task-id>` under `explicit`), or `choose` (the reference matches several
tasks; the operator picks one). It never asks before a task ww has not seen:
`record` creates it.

## Documents

`documents` declares durable files by name. Their format is entirely the
workflow's business; ww knows only the name, a description, the scope, and
which step last updated the file. A task-scoped document lives in the task
directory, `.ww/tasks/<task-id>/documents/<name>.md`, and persists across every
run of that task; `scope: project` puts it in `.ww/documents/<name>.md`, shared
by all tasks; `scope: user` puts it in the user configuration directory (see
[Configuration levels](#configuration-levels)) as `<name>.md`, shared by every
project of the user, and ww creates that directory when it resolves the path:

```yaml
documents:
  - test_cases: The test cases derived from the issue, kept current across runs.
  - conventions: Conventions every task follows.
    scope: project
  - issue_notes: Notes kept with the repository, on the task's branch.
    path: documentation/issues/{{ww.task.id}}/notes.md
  - me: Who the operator is and how they like to work.
    scope: user
```

`path` places a document outside `.ww`. It is relative to the project root and
must stay inside it; a task-scoped path may use `{{ww.task.id}}`. When a run has a
working directory, such as a Git worktree, a task-scoped `path` resolves inside
that directory, so a document kept in the repository lands on the task's
branch; a project-scoped `path` always resolves against the project root. A
user-scoped `path` is relative to the user configuration directory and must stay
inside it; neither a project nor a user path may use `{{ww.task.id}}`. The
update journal stays under `.ww` in every case: for a user document it records
what this project's runs did to the shared file.

A step or handler that maintains a document lists it in `saves` as
`documents.<name>`, with the text instructing the update. Its worker may create
or edit that file in place, the one exception to the rule against writing
under `.ww`, and the file must exist when the step completes.
`{{ww.documents.<name>}}` in any
description resolves to the file's absolute path on the filesystem ww runs in,
whether or not the file exists yet:

```yaml
- derive_tests: Analyze the issue and derive test cases.
  saves:
    - documents.test_cases: One checklist item per case; keep items that still hold, mark superseded ones.
- report: Build the test report from {{ww.documents.test_cases}}.
```

## Steps

Every workflow has a built-in first step named `init`. It is omitted from
`steps`, and declaring `init` anywhere as a top-level, nested, or items substep
is an error because the name is reserved. Its fixed agent prompt records the
passed task requirements with corrected grammar and style, without analysis or
planning. It always produces an artifact, uses low reasoning, and does not
inherit the workflow profile.

Pages print the recorded requirements in full once, on the first instruction that
asks for work, and later pages point at `requirements <task> [--json]`, which
prints them again with their amendments. `amend <task> --requirements TEXT [--role ROLE]`
appends a timestamped amendment (at most 1000 characters, recorded with the caller
role or `operator`); it never rewrites the original and is refused for a completed
task. Amendments are shown on every page, newest last. The instruction JSON keeps
`task_requirements` and adds `requirements_in_full`, `requirements_command`, and
`task_amendments`.

`start` also requires `--description TEXT`: the task in one line, trimmed, at
most 120 characters; an empty, multi-line or longer value is refused before
anything is written. It is stored as the optional `description` of the run state
the start creates (omitted when absent, so older runs read unchanged) and kept
on an identity request until the task ID is bound. A run a handoff starts
carries its source run's description, and a child's run takes the first line of
the child's description, shortened to 120 characters. A task's description is
the first non-empty one among its runs, oldest first. `tasks [--json]` is
read-only and lists every task in natural ID order, each child after its parent,
as `task_id`, `description` (empty when none), `status` (the latest run's, with
`awaiting_operator` for a run waiting for the operator, `direct` for direct work
only), `workflows`, `updated_at` (the latest run update or direct-work entry)
and `unreadable` (why the task state could not be read, in which case the row
comes from the task envelope, or `null`), with `codename` after `task_id`.
The JSON is `{"tasks": [...]}`.

`start --codename NAME` and `codename <task> [NAME | --clear] [--json]` give a
task a codename, an alias stored at task level in
`.ww/tasks/<task-id>/codename.json` (`{"task_id": ..., "codename": ...}`),
removed with the task. A codename matches `[A-Za-z][A-Za-z0-9._-]*`, is at
most 40 characters, is not a tracker key (`[A-Za-z]+[-_][0-9]+`), is unique
in the project compared case-insensitively, and must not resolve as a task
reference: equal to another task's ID in any case, built from it by the task
format, or ending another task's ID after a separator. The check and the
write hold one project-wide lock; a start checks the codename before writing
anything, keeps it on an identity request until the ID is bound, and refuses
a task ID that is another task's codename. Every command with a `task_id`
argument except `start` and `plan` resolves it first: an existing task ID is
kept, otherwise a codename, compared case-insensitively, stands for its task,
and `codename/child` for that task's child. `lookup` treats a codename as a
strong match. Pages add `task_codename` to the instruction JSON when the task
has one and print it after the ID in the heading.

`complete <task> --role manager [--no-dispatch]` in the `auto` runtime also
dispatches the manager's own next step (as `next --role manager` would, with a
one-line `notices` entry) when that step is `role: manager`, nothing waits for the
operator, and no worker, assessment outcome or child is to be
chosen; `--no-dispatch` returns the pending page instead.

`complete <task> --adjustments "<text>"` reports the changes the
operator asked for during the step, in one or two sentences and at most 500
characters. ww stores it, trimmed, as the optional `adjustments` field of the step's
item record (`null` when absent), and shows it in `status` (`adjustments` and
`adjustments_step`, for the latest step of the run that recorded any), on the next
step's page under "Previous step result" (JSON: `previous_step_adjustments`), and
on the verification page of a step held for verification (`verification.adjustments`).
It reaches feedback deduction as the `adjustments` of the step's source. A repair
completion, a verification, a bootstrap completion and a completion that only supplies
values refuse it. Every agent-owned step page asks the worker to put an explicit
operator request made in the session into the artifact and into `--adjustments`.

The implicit step otherwise participates in the standard step lifecycle.
`before_start_workflow` runs once before `init`; it belongs at global or workflow
scope and does not accept a `steps` filter. Use `before_start` for
preparation local to `init` or another step. A top-level declared step may use
`artifact_from: init` to
receive the requirements artifact. Handoff targets and child-task workflow runs
each begin with their own `init` step.

A step accepts every [handler key](#handlers), plus:

| Key | Type | Meaning |
| --- | --- | --- |
| `hooks` | hooks mapping | Hooks local to this step. |
| `assess` | prompt string or assessment mapping | Decision attached after the step's work. Full form uses an inner `assess` prompt, outcome branches and optional `repeat_until`; see [Assessments](#assessments). |
| `rules` | list of rule entries | The step's own rules and the rule groups it names; see [Step rules](#step-rules). Not allowed on a step without agent work of its own, such as a container or a command. |
| `select_rules_for` | non-empty list of step names or paths | Later steps whose judged rules this step's worker chooses once its own work is done; each named step then gets, and is verified against, only those. See [Choosing the rules of later steps](#choosing-the-rules-of-later-steps). Only on a step with agent work of its own, outside `children`; inside an `items` body it chooses like any step. |
| `profile` | profile value | Overrides the profile inherited from the workflow and every enclosing step. Nested steps, groups and items substeps inherit it in turn. |
| `role` | `manager` or `worker` | Who performs the step. `manager` keeps it in the managing session in every runtime and ignores its profile, agent, model, and reasoning settings; `worker`, the default, lets an `auto` run delegate it. In `auto` the manager completes a `manager` step with `complete --role manager`, and `complete` with `--role worker` on it is refused. Inherited from the workflow and every enclosing step, like `profile`; nested steps, groups and items substeps inherit it in turn. Only agent steps take it: on a step ww runs, such as a command, it is an error. |
| `subagents` | boolean | When `false`, whoever performs the step, the manager or a worker, does all of its work alone and spawns no subagent for anything; the step's page says so. It says nothing about who performs the step (`role`) or with which model. Inherited like `profile`; a nested step may set `true` again. Defaults to `true`. |
| `explicit` | boolean | Requires the agent to describe each meaningful operation before doing it and show concrete edits or a focused diff after each changed file. Large changes may use a concrete diff artifact; changed files must remain individually named and secrets redacted. Inherited from the workflow and structural groups, items substeps, and child stages; a child may set `false` to opt out. Defaults to `false`. |
| `interactive` | `true`, `false`, or `page` | `true`: the step is a normal conversation with the operator, held by the session that can talk to them; it implies `role: manager`, and `role: worker` beside it is an error. The agent responds to questions and corrections and treats clear contextual completion as permission to finish, asking naturally if the intent is ambiguous. `Done for today` may mean pause and resume later. Completion is refused until the conversation was recorded with `interact` and ended; an open interaction cannot be completed. `page`: the operator answers this step on the operator page, an answer sheet over every item of the active items context that `interact --await` serves while the agent waits; with `choices`, each item gets its own choice. Once every item is answered, ww records the answers as the operator's evidence and ends the interaction; applying fields and the resolve/report transitions stays the agent's. Valid only on steps inside `items.steps`, on any number of them. Defaults to `false`. |
| `learnable` | boolean | Opts this step's completed artifact into optional feedback deduction after workflow completion. Independent of `interactive`; defaults to `false` and requires `artifact: true`. |
| `read_feature_maps` | boolean | With `feature_maps` on in the repo `ww.json`, the step's page tells its agent to look code up with `ww features lookup` before searching, and to end its artifact with a `## Feature maps` section of the maps it used and their gaps. Inert while feature maps are off; not inherited by other steps; requires `artifact: true`. Defaults to `false`. |
| `write_feature_maps` | boolean | With `feature_maps` on, the step brings the feature maps up to date with the run's changes: its page lists the maps those changes touch (with their documents), the changed files no map covers, pointers that no longer resolve and the reading steps' gaps, and its completion is refused until each map and file has a `<map or file>: <answer>` line under `## Feature maps` in the artifact and every pointer of those maps resolves. The run's task is then added to each touched map's task list. Place it before any merge step. Inert while feature maps are off; requires `artifact: true`. Defaults to `false`. |
| `choices` | list of choices | Options the operator picks from during an interactive step, `- <label>: <description>`; the label is shown as written. The agent follows the host's actual question-tool schema, using structured options when offered and a text-only question only when required, and otherwise presents a numbered list in chat. An asynchronous answer remains pending until the operator explicitly answers; timeout, dismissal, or preselection is not an answer. The pick must be recorded before the interaction ends. Requires `interactive: true`. |
| `steps` | list of steps | Nested ordered steps. |
| `parallel` | boolean | `true` runs `steps` at once, as branches of one step, instead of one after another; see [Parallel steps](#parallel-steps). Requires `steps`. Defaults to `false`. |
| `artifact` | boolean | Whether agent completion requires an artifact; default `true`. |
| `artifact_from` | name or list of names | Earlier artifact-producing step, or a list of them, whose artifacts are supplied to this step in the order written; a list names no step twice and is never empty. Each name resolves on its own: an earlier sibling, or an earlier step of an enclosing level, the nearest one first. Inside assessment outcomes the assessment itself is eligible, and inside `items.steps` the `items` step, each supplying its own artifact; an enclosing group is not. A plain group, or an assessment named after its outcomes, supplies the artifact of the latest step inside it (inside the chosen outcome) that saved one , and needs some step inside that can save one; when none did, an assessment supplies its own artifact if it saved one, and otherwise the step is told that no artifact is available. An assessment whose outcomes cannot save an artifact supplies its own. |
| `items` | `null`, string, or mapping | Registers a bounded collection of work items, then runs its ordinary `items.steps` once over the collection and checks the collection at its end; see [Items](#items). |
| `handoff_to` | workflow name or `{{variable}}` | Makes the workflow a handoff workflow and ends it by starting that workflow as the task's next run. A workflow has at most one transition, and nothing may follow it: valid only on the last top-level step (with no completion hook applying to it), with `description`, `agent`, `model`, and `reasoning` at most; or on a hook, see [Hooks](#hooks). `workflow` only runs a child, under `children`. The new run uses the target workflow's declared `runtime`, has its run-level `model` and `reasoning` replaced by the target's declared values, and keeps the source run's values for any it does not declare (changing the model without reasoning resets reasoning to `auto`, as in `start-child`). |
| `children` | mapping | Collects child tasks with the step's own action, then runs every child with one workflow, or runs the parent's own stages once per child; see [Children](#children). |
| `handler` | handler name | Copies a root handler definition into this step; the step keeps its own name and any explicit step fields override the copied values. A step with no content of its own, `- fetch_requirements: ~`, and a root handler of the same name copies that handler implicitly. |

`steps`, `items`, and `children` are alternatives. A pure `steps` group
cannot be `interactive: true` because it does not execute its own conversation;
make an executed child step interactive instead. Item and child collectors
remain real steps and may be interactive.

An agent may investigate, edit, test and refine within an ordinary step. It
completes when its requested outcome is ready. Completion checks and automatic
commands with `on_failure: fix` still return failures for repair. No general
workflow repetition or backward transition is supported.

### Learnable artifact sources

An artifact-producing step accepts `learnable: true` or `false` (default
`false`). This is independent of `interactive`; it opts the step's completed
artifact into post-workflow negative-feedback deduction. `learnable: true`
requires `artifact: true`. No deduction step or completion gate is compiled
into the plan. The setting is inherited when referencing a reusable step and
can be explicitly overridden. Saved plans retain it so completed-source
selection does not depend on later workflow edits.

### Children

A `children` step splits the task into child tasks and runs them. Its own
action collects them: the agent records each child with `add-child`, and the
step cannot complete without one. ww then runs every child with
`children.workflow`, one at a time, and the parent continues after the last
child completes.

```yaml
- split-work: Split the feature into stories.
  children:
    description: One child per story.   # optional splitting guidance
    workflow: implementation
```

| Key | Value | Meaning |
| --- | --- | --- |
| `workflow` | workflow name | The workflow every child runs. Required unless `steps` is given; the two are exclusive. |
| `steps` | list of steps | The parent's own stages, run once per child; see [Per-child stages](#per-child-stages). |
| `assignment` | `per_step` | How the per-child stages split into worker assignments; only with `steps`. |
| `description` | non-empty string | Splitting guidance shown to the collecting agent, as `items.description`. |

The run is compiled as a ww-owned item nested under the collecting step,
`<step>/children`, so the step's completion hooks run after every child has
finished. A workflow may contain at most one `children` step; inside
`items.steps` it runs once like any substep. The named workflow must exist and
cannot itself use `children` (child tasks are one level deep). `children`
cannot be combined with the step's own `handoff_to` transition.

`add-child <task> [--id ID] --text TEXT [--project NAME] [--field
NAME=VALUE]...` records a child while the collecting step is active, or, for a
workflow with per-child stages, while any per-child stage of the run is the
active item. A child added once the collecting step has completed is appended:
it takes the next number, and ww expands one more lifecycle for it from the
run's `template_plan`, right after the last planned child's items, with pending
records, in the same locked write that appends the child. Inserting before a
pending child is not supported. Once the run has moved past the last child's
last stage the command is refused ("children can be added until the last
child's stages finish; this run is past them"). `--field` gives the child
custom fields, as `add-item --field` does for items.
`update-child <task> <child> [--text TEXT] [--project NAME] [--field
NAME=VALUE]...` changes a child's text or project while it has not started yet
(status `pending`): during the collecting step, in a per-child stage before the
child runs, and while the parent waits for its children; a started child is
refused with its status. Its custom fields only feed the parent's per-child
stages, so `--field` may change them at any time.

A child's external ID comes from one of two existing routes. The parent can
create the external ticket during the collecting step and record it with
`add-child --id <KEY>`; the child task is then `<parent>/<KEY>`. Or `add-child`
without `--id` records a bootstrap child that obtains its ID from the first step
of its workflow, which must `provide` the variable `task_id` (see below). The
name stays `task_id`: `ww.*` values are supplied by ww, while `task_id` is the
one value the agent supplies. `update-child` never changes an ID.

`start-child <parent> <child> [--workflow NAME] [--runtime single|auto]
[--agent AGENT] [--model MODEL] [--reasoning LEVEL]` can start the child in a different session
configuration from its parent. Omitted options inherit the parent's settings (`--agent` takes
the same vocabulary as `start --agent`, is validated against the child workflow, and is shown by
the child's pages and `status`); any model string is recorded as given; changing the
model without specifying reasoning resets reasoning to `auto`, while repeating
the inherited model preserves its reasoning. These options do not change the
parent or the child workflow's configured step settings. `--workflow` selects
a different child workflow instead of the coordinator's configured target.
The selected workflow must exist and cannot contain `children`; temporary
identity requests require a first-step `task_id` variable in that target.
The selection is frozen before launch and reused on retries without repeating
the flag. A starting or started child cannot change workflows. Under `single`, the
chosen session performs all child assignments without subagents; its actual
host model and reasoning settings remain authoritative, so launch that session
with the requested settings. ww records guidance rather than switching models.

The resolved launch settings are saved before starting the child, including
when it first obtains an external ID. A retry can omit the flags and keeps the
saved settings. Conflicting overrides after launch begins are refused, and
already-started children cannot be reconfigured through `start-child`.

#### Per-child stages

With `steps`, the parent runs a sequence of stages for each child: once
collection completes, ww runs the stages for the first child, then for the
next, strictly one child at a time. Exactly one top-level stage carries `workflow:`; inside
`children` it does not hand off, it starts the current child task with that
workflow and waits for it to finish.

```yaml
- slices: One child per slice of the plan, with the slice's full text.
  children:
    steps:
      - refine: Adjust {{ww.child.text}} to what earlier slices actually landed.
        role: manager
      - implement:
          workflow: task
      - review: Review {{ww.child.git.branch}} against the slice.
        artifact_from: implement
        role: manager
      - land: Merge {{ww.child.git.branch}} into {{ww.git.branch}}.
```

- The stages run in the parent task with the parent's hooks, profiles, rules,
  and roles. They are compiled as templates under `<step>/{child}` and become
  `<step>/child-1/...`, `<step>/child-2/...` when collection completes.
- A stage reads its child as `{{ww.child.id}}`, `{{ww.child.text}}`,
  `{{ww.child.project}}`, `{{ww.child.field.<name>}}`, and extension values
  such as `{{ww.child.git.branch}}`. A stage before the `workflow:` stage runs
  before the child task exists, so it can read only the child's ID, text,
  project, and fields. Unavailable values stop the task before the stage
  starts and identify `update-child ... --field` when a field is missing.
- The `workflow:` stage shows the manager `start-child` for its own child and
  stores the child's workflow summary as its artifact for later stages.
- `start_child` beside `workflow:` lets ww start the child when the stage is
  reached, using settings rendered from the child record. A failed launch
  leaves the stage for operator repair and `next --retry`.
- Earlier stages may update the child before its task starts. In `auto`, the
  parent's manager also dispatches the child's worker assignments. A failed
  child stops the parent for operator recovery.

- The stages run in the parent task and run, with the parent's hooks,
  profiles, rules, and roles; they are compiled as
  templates under `<step>/{child}` that become `<step>/child-1/...`,
  `<step>/child-2/...` when collection completes.
- A stage reads its child as `{{ww.child.id}}`, `{{ww.child.text}}`,
  `{{ww.child.project}}` (empty in the root), `{{ww.child.field.<name>}}`, and
  every extension value of the child's own task as `{{ww.child.<namespace>.<name>}}`,
  for example `{{ww.child.git.branch}}` and `{{ww.child.git.base_branch}}`. The
  exact names are checked when the plan is compiled, and only a per-child stage
  may read them. A stage before the `workflow:` stage runs before the child
  task exists, so it may read only `id`, `text`, `project`, and `field.*`; a
  child extension value there is rejected at compile time. A value that is not
  available yet, such as the branch of a child whose task has recorded none, or
  a field the child does not carry, stops the task before the stage starts
  (`operator_reason: value_unavailable`), as for `{{ww.git.*}}`; for a missing
  field the error names the `update-child ... --field` command that sets it.
- The `workflow:` stage takes a name and an optional `description`, and may be
  written `- implement: {workflow: task}`. It shows the manager the
  `start-child` command for its own child; any other child is refused while it
  waits. Its artifact is the child's workflow summary, so later stages use it
  with `artifact_from: implement`.
- `start_child` beside `workflow:` makes ww start the child itself when
  the stage is reached, so the manager never runs `start-child` by hand:

  ```yaml
  - implement:
      workflow: task                 # the default child workflow, as above
      start_child:                   # every key optional
        workflow: "{{ww.child.field.workflow}}"
        runtime: "{{ww.child.field.runtime}}"
        model: "{{ww.child.field.model}}"
        reasoning: "{{ww.child.field.reasoning}}"
        agent: "{{ww.child.field.agent}}"
  ```

Steps also accept the [named-entry shorthand](#named-entry-shorthand). For
example, `- develop: Implement and test the change.` is equivalent to a step
with `name: develop` and that text in `description`.

To reuse a root handler as an ordinary step, set `handler` beside the step's
name. This is a definition copy, not an additional action: the compiled plan
contains only `some_step`, which uses the copied handler action. The step's
description and explicit handler fields override the copied values. A root
handler can also define a complete step container (`steps` or
`items`); a referencing step inherits that tree and retains its own name as the
outer step identity.

```yaml
handlers:
  - name: handler_name
    argv: [printf, ready]

workflows:
  - name: task
    steps:
      - some_step: Run the shared check for this workflow.
        handler: handler_name
```

For example, a reusable review sequence can retain distinct roles:

```yaml
handlers:
  - review:
      steps:
        - inspect: Review the implementation and record findings.
          profile: code-reviewer
        - fix: Address the findings and verify the result.
          profile: developer
          artifact_from: inspect
workflows:
  - task: ~
    steps:
      - review: ~
```

An extension handler reference can be used directly as a step, for
example `- ext/ww/git/handlers:is-git-clean: ~`. It is resolved and validated
when the workflow plan is compiled, just like an extension handler in a hook.
Such an entry, as a step or as a hook, may carry `workdir` and `args` and no
other key; everything else about the handler is the extension's to define.
`args` is the handler's positional arguments, templates allowed, and must
match the number of arguments it declares:

```yaml
- name: ext/ww/git/handlers:merge-branch
  args: ["{{ww.child.git.branch}}", "Land slice {{ww.child.id}}"]
```

### Items

An `items` step owns a bounded collection of obligations. Its prompt registers
items; its `items.steps` are ordinary steps compiled once over the collection.
Item count changes data, never the number of executable steps or assignments.
Groups, hooks, commands, assessments, profiles, checks, documents, interactive
work and child tasks keep their normal behavior inside the container.

Each container has a context selected by its concrete step path, task and run.
Nested containers introduce independent collections. Commands bind to the nearest
context; explicitly qualified reads can inspect another context or historical run.
IDs and identity/unique field constraints are local to a context. A child workflow
owns its own state; its parent's collections are not implicitly writable.

```yaml
workflows:
  - name: address-feedback
    steps:
      - feedback: Read comments and register one item per source comment.
        items:
          description: Keep related source comments as separate obligations.
          steps:
            - bootstrap: Record each source comment ID.
              saves:
                - item.field.comment_id: Original comment ID for every item.
            - develop: Group related fixes, verify them, and resolve each item.
            - send-replies: >-
                Use {{ww.item.field.comment_id}} to locate each original thread.
                Send the outcome and mark each item reported after confirmation.
              saves:
                - item.field.reply_id: Confirmed reply ID for every item.
      - finish: Summarize the change.
```

The `items` mapping accepts `description`, `steps`, `persistent`, `identity`, and
`unique`. Put normal execution settings on the outer step or its descendants.
`items: ~`, a string splitting prompt, and `steps: []` have an empty body; none
creates a default handler. They still enforce the final collection gate.

New records are unresolved and unreported. Registration includes enough analysis
to identify the obligation; there is no separate analysis state. Records retain
`id`, source text (`item` in stored JSON), `resolved`, `reported`, optional
`actual_solution`, custom string `fields`, `notes`, and `reference_to_id`.
References never copy another item's completion. A rejected suggestion or failed
manual test can be resolved with its actual disposition; acceptance checks still
decide correctness.

```console
./ww items TASK-123 --context feedback
./ww item TASK-123 --context feedback --id comment-1 --get field.comment_id
./ww add-item TASK-123 --context feedback --id comment-1 --text "Requested change"
./ww update-item TASK-123 --context feedback --id comment-1 --field comment_id=123
./ww resolve-item TASK-123 --context feedback --id comment-1 --actual-solution "Fixed and verified"
./ww report-item TASK-123 --context feedback --id comment-1
```

Mutation templates on live pages also carry the current run, role and worker
assignment token. Reporting requires resolution first. `resolve-item --reopen`
clears both markers; `report-item --reopen` clears reporting. Changing obligation
text reopens both. `remove-item` explicitly removes an obsolete record, provided
no other item references it. Mutations are accepted only in the active context,
and verification pages remain read-only. These commands record bookkeeping;
they never send replies or perform the work themselves.

A `saves: item.field.<name>` requirement applies to every item present at that
step's completion. Missing or blank values refuse completion with item/field
pairs. Existing values suffice. Completed requirements are rechecked at the final
boundary, so later additions and cleared fields cannot evade them. Skipped
assessment branches add no requirements. Nested group requirements apply at the
group boundary; inner fields never satisfy outer requirements.

On the operator page (`interactive: page` on an items substep), the operator
answers every item of the context; the answers are recorded as interaction
evidence when the sheet is complete and never set fields or markers by
themselves.

Successful commands retain execution evidence and request missing fields through
an agent continuation. WW neither broadcasts stdout to all records nor reruns
successful side effects to obtain fields. Saving fields never changes markers.

The final built-in boundary runs after the container's descendants and completion
hooks. Every current item must be resolved and reported and satisfy accrued
field requirements. If bookkeeping is missing, complete the displayed boundary
after updating records. Already completed work and hooks remain complete. Setting
a marker does not advance the workflow. Empty collections satisfy the predicates
but still execute all authored substeps. Terminal assessments and handoffs check
all contexts they exit. Force does not waive the collection invariant.

`persistent: true` reuses identities, source text, fields and references in a new
run of the same collection, with fresh resolution/reporting outcomes. Resume and
retry preserve the current run's outcomes. Earlier run evidence remains readable.

Item phases, `items.assignment`, item-only worker settings and the phase
properties `analyze`/`resolve`/`report` do not exist; a plan item with a key ww
does not know is rejected when its state is read.

### Parallel steps

`parallel: true` on a step with `steps` makes the nested steps its
**branches**, which run at the same time, each in a subagent of its own, as
parts of one step. The step is one plan item and one assignment: ww tracks no
branch as a step of its own, and the run's current item stays the parallel
step until it completes.

```yaml
workflows:
  - name: task
    steps:
      - develop: Implement the change.
      - name: review
        description: Merge the three reviews into one list of findings.
        parallel: true
        artifact_from: develop
        steps:
          - security: Review the change for security issues.
            model: claude-opus-5-5
            reasoning: high
          - performance: Review the change for performance regressions.
          - quality: Review readability and tests.
      - fix: Fix the findings.
        artifact_from: review
```

The step is always the manager's (`role: manager` is implied, and
`role: worker` beside it is an error): its performer launches the branches.
Its page lists every branch with its prompt, the model, reasoning, agent and
profile it inherits along the step chain (where none is set, whoever launches
it chooses, as for any subagent), the command that prints the branch's page,
and the branch's artifact once recorded. The step's own `description`, when
given, is the performer's work once the branches are done, such as merging
their findings; without one it reports what each branch found.

In the `auto` runtime the manager launches one worker per branch, all at
once, with the branch's settings. In the `single` runtime the session
launches them as its own subagents: a parallel step is the one place a
`single` session spawns subagents and honours their settings. A branch whose
agent runs headless (`agent: {name, run: headless}`) is no subagent's: ww
starts it itself when the step's page is shown by `next` or `wait`, as many at
once as each agent's `max_parallel` allows (the rest wait as `queued` and
start as `wait` finds room), with the branch's page command as its bootstrap;
`wait` returns once no branch run is going or queued, including the runs of
branches that recorded their artifact while their agent was still exiting.
A headless branch that ends without recording its artifact is offered
`launch <task> --branch <name>` with `--resume` or `--session`, as a headless
step is. Either way the
step's performer completes it once with `complete --role manager` (or
`--role worker` in `single`), with its own artifact and summary.

`instruction <task> --role worker --branch <name> [--json]` prints the page
of one branch of the parallel step in progress: the branch's prompt with the
step's `artifact_from` inputs, the task's requirements and amendments, the
working directory, the step's modes, and the branch's completion command. It
changes nothing. `complete <task> --role worker --branch <name>
--artifact "<Markdown>" [--json]` records the branch's artifact at
`steps/<NN>-<step>/<MM>-<branch>.md` beside the step's own, and returns which
branches are still missing; recording a branch again replaces its artifact,
and the step stays in progress. It takes nothing else a completion does
(`--summary`, `--variable` and the rest are refused) and is refused unless a
parallel step with that branch is in progress. The JSON of the step's page
lists the branches as `parallel_branches`, each with `name`, `description`,
`instruction_command`, `requested_agent`, `requested_model`,
`requested_reasoning`, `profile`, `profile_instruction`, `artifact` (an
absolute path, or `null` until recorded), `requested_run` and `headless` (its
headless run's state, or `null`); a branch's records are kept in its
step's item record as `branch_artifacts`.

The step's own completion is refused while a branch has not recorded its
artifact. Its rules, checks, hooks and attached `assess` apply to the step as
to any agent step, after the branches. `artifact_from` naming the step gives
the step's own artifact and every branch's, in the order the branches are
written; `ww artifacts` lists the branches' artifacts as they are recorded,
with `branch` beside `step`. A goto or repeat that returns to the step starts
its branches over.

A parallel step has at least two branches. A branch is a plain agent prompt:
its own `description` and its `profile`, `agent`, `model` and `reasoning`;
it may not set hooks, rules, `assess`, `verification`, saves, document or
item updates, nested `steps`, `items` or `children`, `interactive`, `role`,
`subagents`, `artifact_from` (the step's applies to every branch),
`artifact: false`, feature-map settings, `workdir`, a handler group, a
command or a transition. A parallel step may not sit in an `items` body or a
child's stages, and an effective `subagents: false` on it is an error, since
its branches run in subagents.

## Handlers

Each root handler, and each step through the same shared shape, accepts:

| Key | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | name | yes* | Identifier; key omitted in shorthand or for an inline hook command. |
| `description` | string | no | Instruction or explanation. |
| `kind` | `skill`, `slash_command`, or `prompt` | no | `skill` requires a discovered agent skill with this name, `slash_command` a discovered slash command, and `prompt` selects plain agent work instead of skill or slash-command resolution. |
| `mcp` | non-empty string | no | MCP connection; `description` supplies its work instruction. |
| `handlers` | non-empty list of handler mappings | no | Ordered, fully automated actions. Members may reference catalog handlers, use inline commands, or nest automated groups. Agent-owned work and actions requiring agent input are rejected. Exclusive with a direct action or step container. |
| `argv` | string list | no | Automatic argument-vector action run by `ww`. |
| `shell` | string | no | Automatic shell action run by `ww`. |
| `args` | string list | no | Positional arguments for `shell`, or, beside only `name` and `workdir`, for the extension handler that `name` references, which must declare exactly that many. Templates are allowed. |
| `env` | string mapping | no | Environment values for `shell`. |
| `assert` | list of conditions | no | Conditions the command output must all meet; see [Commands](#commands). |
| `on_failure` | `fix` or `operator` | no | Automatic shell/argv handlers only. `fix` opens an agent repair assignment after a known failure; completing the repair asks ww to retry the handler. Default `operator` stops for an operator decision. |
| `on_failure_instruction` | non-empty string | no | Optional guidance for shell/argv handlers, included in the repair assignment or a hook failure page. Templates are allowed. |
| `idempotent` | boolean | no | Running the command action again is harmless: an interrupted run is replayed by `next` instead of waiting for an operator. Requires `argv` or `shell`. Defaults to `false`. |
| `action` | mapping | no | The registry form, `{type: <action>, ...}`: selects a registered action by its identifier, with that action's own keys beside `type`. Extensions' actions use it; it cannot be combined with `kind`, `mcp`, `argv`, `shell`, `args`, `env`, `assert`, or `idempotent`, and the core controls (`workflow_transition`, `child_workflow`) are refused as types. |
| `variables` | list of variables | no | What the step hands back, read later as `{{name}}`; see [Variables](#variables). |
| `saves` | list of saved values | no | What an action writes to metadata, documents, or its item; see [Saves](#saves). |
| `agent` | agent name other than `auto`, or `{name, run}` | no | Preferred executor; see [Agents and how they run](#agents-and-how-they-run). |
| `model` | non-empty string | no | Model guidance; `auto` stops inheritance. |
| `reasoning` | non-empty string | no | Reasoning guidance for this action. |
| `workdir` | `task`, `project`, or `root` | no | The directory this action works in; see [Working directory](#working-directory). Defaults to `task`. |

### Automated handler groups

Use `handlers` to declare a reusable sequence that ww executes itself:

```yaml
handlers:
  - build-frontend: ~
    shell: npm run build
  - build-all: ~
    handlers:
      - build-frontend: ~
      - argv: [test, -d, dist]

workflows:
  - name: task
    steps:
      - build-all: ~
```

Unlike `steps`, which can include agent work, this list accepts only automatic
actions requiring no agent-supplied inputs. Named references resolve against
the handler catalog, including later declarations; recursive reference cycles
are errors. Groups can nest. `handlers` cannot be combined with a command,
agent action, `steps`, `items`, or `children` on the same definition.
Use `steps` for sequences that contain manual work or step-specific lifecycles.

Members run in declaration order under the enclosing step or hook's identity.
They do not create nested workflow steps or agent completion assignments.
The group may provide defaults for `workdir`, worker guidance used for repairs,
`on_failure`, and `on_failure_instruction`; each member or referenced definition
can override them. On failure the normal handler policy applies, and a retry
preserves successful earlier members.

A named automated group can also be referenced by a hook. Its members keep
that hook phase and filters; a `before_complete` hook with `on_failure: fix`
compiles eligible members into individual completion checks. Existing hook
`handlers` groups continue to accept their existing action types, including
agent actions: the automatic-only requirement belongs to reusable handler
definitions and inline workflow handler groups.

### Automatic handler repairs

An automatic command step runs when ww reaches it, records its own success,
and advances without an agent completion for that step. With `on_failure: fix`,
a known failure pauses that execution and opens a repair assignment:

```yaml
- build-root-assets: ~
  shell: docker compose exec -T -w /var/www/html/frontend requesttool npm run build
  on_failure: fix
  on_failure_instruction: Fix the reported build errors.
```

The repair page includes the command, failure diagnostics, full output artifact
references, and the optional instruction. The agent fixes the cause and calls
the displayed `complete` command with a repair artifact. ww retries the failed
handler; only its success completes the automated step. When the failure comes
from the environment rather than the work (a sandbox or permission denial, a
network or package-install error, a lock another process holds), the page tells
the agent not to change project files, to fix the environment where it can, to
ask the operator otherwise, and to say in the completion that the cause was
environmental. No state, failure kind or setting records the difference.
Completed preceding steps stay completed. Repair assignments are attached to the
execution; they create no extra workflow steps and invoke no step hooks of their
own.

In the `single` runtime the same session receives the repair immediately. In
`auto`, ww ends the previous assignment and the manager dispatches the repair
with `next`; successive failures of the same handler stay with that repair
worker. The handler's agent/model/reasoning/profile guidance applies to its
repair assignment. Repair artifacts and command output survive reloads and are
available through `artifacts`. JSON repair pages include `handler_repair` with
the item ID, attempt count, limit, instruction, output references and artifacts.
The manager's bootstrap page of a repair carries `repaired_step` and
`repaired_assignment`, the repaired step and the assignment whose worker last
performed it, to which the manager gives the command if it is still
available.

The handler stops for the operator with `operator_reason: fix_limit` after
`limits.fixes` failures (default 3), using the same counting policy as checks.
Before that, `limits.auto_retries` (default 0; a non-negative integer) has ww
retry a handler that reported a failure itself that many times, recording each
failed attempt on the step and listing them on the stop or repair page; an
interrupted handler and one that takes agent-supplied values are never retried
this way. An operator-authorized `next --retry` starts a fresh budget and retries the
handler; `next --force --reason "..."` skips it. An agent that cannot repair it
can use the displayed `fail` command to request an operator decision.

`on_failure: fix` authorizes retry after a known failure without requiring
`idempotent: true`. An interruption with an unknown outcome still follows the
usual automatic-handler recovery rules: only `idempotent: true` permits
implicit replay. These settings apply to automatic steps as well as commands
used in hooks. Existing `before_complete` checks return failures to their
step's worker rather than opening a separate repair assignment.

### Working directory

`workdir` chooses the directory an action works in:

- `task` (the default): the task workspace, which is the selected Git worktree
  when an extension chose one, otherwise the `--project` directory, otherwise
  the project root.
- `project`: the `--project` directory's own checkout, never a worktree made
  from it; the project root for a task started without `--project`.
- `root`: the project root, which holds the configuration and `.ww`.

On a step, `workdir` applies to the instruction's working-directory `cd`, its
`argv` or `shell` action, and `{{ww.task.workspace_dir}}`. Nested steps,
items substeps, and assessment outcomes inherit it unless they set their own.
A step that copies a root handler with `handler` takes that handler's
`workdir` unless the step overrides it.

A hook does not inherit its step's `workdir`. A hook entry's own `workdir`
applies, otherwise that of the root handler it names, otherwise `task`:

```yaml
handlers:
  - name: refresh-shared-config
    argv: [make, shared-config]
    workdir: root

workflows:
  - name: task
    steps:
      - update-shared-notes: Update the git-ignored notes in {{ww.task.workspace_dir}}.
        workdir: root
        hooks:
          after_complete:
            - refresh-shared-config: ~
            - name: lint
              argv: [make, lint]
              workdir: project
```

ww gives a directory outside the task workspace no special Git treatment:
changes made there are not committed by the task and remain for the operator.

### Named-entry shorthand

Workflows, root handlers, steps, and hook handlers may put the name in the first mapping
key and its optional description in the value:

```yaml
handlers:
  - update-yaml-specification: Update specification.md.
  - no-description: ~

workflows:
  - task: The standard development workflow.
    steps:
      - develop: Implement and test the change.
```

The value must be a string or YAML `null` (`~` or an empty value). Null means
that the entry has no description. This is parsed exactly like the corresponding
long form before validation and plan construction. If `name` is present, the
mapping always uses the existing long form and unknown keys remain errors.

An action uses one form: `kind` (`skill`, `slash_command`, or `prompt`),
`mcp`, `argv`, `shell`, or the registry form `action`. These forms cannot be
combined. `kind: prompt` explicitly selects plain agent work. With no explicit
action, `ww` resolves the name as a project skill,
slash command, or ordinary agent prompt, in that order. To run several
commands, use a hook's `handlers` list, one `argv` or `shell` each.

### Variables

`variables` lists what a step hands back, read by later steps as `{{name}}`.
An entry `- name: description` (or `name` with an optional `description`) is a
value the performer supplies with `complete --variable name=<value>`; on an
automatic action it is input the agent supplies before ww runs the command. A
bare string, `- name`, is a value an automatic action returns itself, such as
an extension handler's result:

```yaml
variables:
  - workflow: The workflow name corresponding to one of {{ww.task.workflows}}.
  - reason: ~
```

Names must be unique in the list and may not start with `ww` as their first
dot-separated segment, or with `__`: those are ww's own values. Dots are
allowed in a name.

`{{ww.choices}}` is scoped to the effective current step after reuse and
compilation. Its value is a JSON array of configured choice labels in order,
or `[]` when the step has no choices. It is read-only guidance for instructions
and provided-variable descriptions; it does not validate the value supplied.

Within one completion window, matching supplied-variable declarations (the
same name and description) share one input across handlers, in first-request
order. Conflicting declarations for a name are an error identifying that name
and both plan items. Repeating a supplied `--variable` remains an error.

### Item values

There is no implicitly selected item in a collection-wide step. Agent-facing
`{{ww.item.*}}` references remain visible and produce one lookup template per
field path. Standard paths are `id`, `text`, `resolved`, `reported`,
`actual_solution`, `reference_to_id`, and `notes`; custom paths are `field.<name>`.
Use `item --context <path> --id <id> --get <field-path>` to retrieve one value.
Unknown items and absent fields are errors; stored false and empty values are
returned as such. Ordinary task, document, metadata and child interpolation
continues normally. Profiles and other composed instructions use the same rule.

Unknown/malformed fields and references outside an items context fail validation.
Executable argv, shell, environment, assertions and other machine inputs cannot
contain unresolved item references. Read explicit IDs and process the collection
in application code; WW never chooses the first item or joins values into a scalar.

### Assessments

The full form uses `assess: {assess: <prompt>, ...}`. The former `question`
key remains accepted with a deprecation warning; see
[deprecations](deprecations.md). Both keys together are an error.

Attach an assessment to an ordinary step to put its decision after the work:

```yaml
- code-review: Review the changes thoroughly.
  assess:
    assess: Are there issues?
    repeat_until: negative
    positive:
      steps:
        - fix: Fix the exact findings.
```

The description/action is delivered first, followed by the assessment prompt
and outcomes in the same agent assignment. Commands and groups get a final
agent assessment after their work. Named handler references support the same
attachment. Completion hooks wait until the selected outcome work finishes;
with `repeat_until` they run only after the terminal outcome. The initial
work and start hooks run once. Later local rounds ask only for reassessment,
retain the same session and original context, and repeat the chosen outcome
work. They do not replay the original action or repeat its metadata/document
updates. Standalone assessments keep their existing lifecycle behavior.

The final assessor inherits the ordinary step's profile, model, reasoning,
working directory and subagent policy. `role: manager` may place the decision
with the manager even when WW runs the source command. Assessment prompts use
normal interpolation, including values produced by the source action or group.
Attached reassessment preserves the source change set, rule resolutions and
accumulated check failures, so its rule repair limits apply across rounds.

An assessment may declare `repeat_until: <outcome>`:

```yaml
- assess:
    assess: Are there issues?
    repeat_until: negative
    positive:
      handler: fix-findings
```

After a nonterminal outcome's ordinary steps and lifecycle hooks finish, WW
asks the same assessment again. Only that assessment and its outcome work
repeat; preceding and following workflow steps do not run again. The named
terminal outcome continues after the assessment, after its own work if it
declares any. It may name a standard outcome or a declared custom label.
A nonterminal outcome must declare work: an undeclared `mixed`, for example,
is refused instead of silently exiting or repeating without resolving the
uncertainty. Add a `mixed` branch to investigate before assessing again.

In `auto`, retain the assessment agent session across rounds. Every outcome
assignment containing agent work runs in a separate subagent, with its normal
settings, checks, artifacts and worker token. The manager still runs manager
commands and prepares the assignments. When the assessment agent can delegate,
it launches the outcome worker. If its host tools or subagent policy prevent
that, it asks the manager to launch the worker, passing exactly its findings
unchanged. The manager returns that worker's exact result to the same waiting
assessment agent. This protocol applies to any assessment and outcome steps.
Automatic handlers remain WW-owned and run normally. In `single`, the same
session performs the outcome and the next assessment without subagents.

Pages and worker handoffs expose `repeat_communication`: a stable WW session
key, the one-based round, terminal outcome, exact submitted findings, exact
outcome result texts and artifact references. The manager maps that key to the
host's actual agent ID; it must retain or resume that agent rather than launch
a replacement each round. If the host loses the session and cannot resume it,
report this to the operator. WW stores these messages; the host performs the
agent launches and delivery. No paraphrasing by the manager is needed.

Earlier round records stay in execution history; their artifacts and command
operations have distinct round addresses. `limits.assessments` in `ww.json`
is a positive integer, default 5, counting the initial assessment round too.
After that many nonterminal rounds WW stops for the operator
(`operator_reason: assessment_limit`). The operator may authorize one more
round with `next --retry` or explicitly waive the remaining assessment with
`next --force --reason "..."`; a waiver preserves the actual chosen outcome.

`repeat_until` requires an assessment question and at least one nonterminal
outcome with work, and the assessment must save an artifact. Its outcomes use
ordinary steps or handlers with `role: worker`; `goto` and `stop_workflow`
cannot be combined with repeating outcomes. Nested assessments, task launches
and collection steps inside the repeated region are currently refused. An
assessment may itself be inside an existing items or child context.

`assess` asks the agent to choose a named outcome before work continues. Prefer
`positive` or `negative` when the evidence supports either; reserve `mixed` for
material uncertainty. Select the result with `next --outcome <label>`.

The standard branches may be written beside the inner `assess` as `positive`,
`negative`, and `mixed`, using the same ordinary step shapes as entries under
`outcomes`. Do not combine these direct branches with `outcomes`; use
`outcomes` when custom labels are needed. Omitted standard outcomes retain the
existing behavior of doing no branch work and continuing after the assessment.

```yaml
- assess:
    assess: Does recent development warrant refactoring?
    outcomes:
      positive:
        handler: refactor-plan
      negative:
        steps:
          - record: No refactoring is needed now.
      mixed:
        steps:
          - investigate: Gather the missing evidence.
```

Each outcome is one ordinary step shape: a direct handler/action, `handler`,
`handlers`, or `steps`. These work types remain mutually exclusive. After the
chosen outcome's work, the workflow continues with the step after `assess`.
An outcome may instead be `stop_workflow: true`, alone: choosing it completes
the workflow, skipping everything after it, completion hooks included. Or it
may be a `goto`, alone, which sends the flow to another step (see
[Gotos](#gotos)). At
least one outcome must have work or a goto. The standard answers `positive`, `negative`,
and `mixed` are always accepted: one the assessment does not declare runs
nothing and continues after the assessment, so a gate declares only the outcome
that has work. Any other label must be declared. The compact form, `- assess: <question>`,
accepts `positive` or `negative`; positive continues to the next step and
negative completes the workflow, like an outcome with `stop_workflow: true`.

```yaml
- assess:
    assess: Were conflicts resolved in non-trivial code?
    outcomes:
      positive:
        steps:
          - review: Review the resolutions.
      negative:
        stop_workflow: true
```

The assessment's page lists every outcome with what it does, and the page
after it offers one `next --outcome <label>` command per outcome. An outcome
made of an automatic command runs only after the outcome is chosen: the run
pauses at a pending assessment and no branch executes before then.

An outcome's steps may hold another assessment, of any form and depth, which
pauses for its own outcome in the same way. An outcome that is not chosen
skips the assessments inside it with the rest of its work, and none of them
asks for an outcome.

### Gotos

A goto sends the flow from one step to another: back to a step already run,
so the steps from there run again (a develop and review loop), or ahead past
the steps between. Steps are named by their full path, `develop/fix` for a
substep. Declare the decision and destination in an assessment branch.
WW derives its internal permitted edges from those declarations and
verification failure branches; there is no separate permission configuration.

```yaml
- develop: Implement it.
- review: Review the change thoroughly.
  assess:
    assess: Are there issues that require development work?
    positive:
      goto: develop
```

An assessment outcome may be a goto instead of work, on its own like
`stop_workflow`: `goto: <step path>`, or `goto: [<step path>, <detail>]`.
Choosing the outcome takes its declared edge.

```yaml
- assess:
    assess: Did the review find issues that must be fixed?
    outcomes:
      positive:
        goto: [develop, "Fix what {{ww.goto.from}} found."]
```

The step reached always receives the `--summary` of the step that asked.
The optional `detail` adds instructions after that summary; it never replaces
it. A detail may read only `{{ww.goto.from}}`, the asking step's path; any
other reference, including the removed `{{ww.goto.summary}}`, and this value
anywhere else, is an error. An assessment whose declared
outcomes are all gotos is valid: the standard outcomes it does not declare
continue after it.

Every goto is checked when the plan is compiled: its source is an agent step
and its target a step of the workflow, neither is `init` nor inside
`children`, the target is not the source or inside it, both are in the same
`items` body or both outside every one, and the steps a goto back would run
again hold no `children` step. The plan keeps the checked gotos (`gotos`).

A step shows the goto destinations declared by its assessment branches.
The assessment states the condition and the manager selects its outcome. `complete --goto <to>`
records the completion as usual, artifact and summary included, and refuses a
target the workflow does not allow from that step, a repair, a verification,
a bootstrap completion and a completion that only supplies values. A completion
held for verification keeps the goto until the verifiers pass it.
An assessment must still have its outcome selected. A completion flag cannot
bypass that decision, and choosing another outcome clears a queued request
from that assessment; the authored selected branch determines the route.

ww takes a goto once the step that asked is done, its completion hooks
included; until then it is the run's `pending_goto`. The run records each goto
in `gotos`: `source`, `target`, `direction` (`back` or `forward`), `round`
(how often the run took this edge, this one included), `text` (the detail or
the summary), the asking step's `artifact` and `at`. Going back, every plan
item from the target to the asking step starts over with a fresh record: the
earlier record stays in the run's `execution_history`, the new one carries
`goto_round` (how often a goto sent the flow back over it) and `goto` (the
goto's number in `gotos`), and its artifact of round N is written beside the
first as `<step>-N.md`, hook artifacts as `<hook>-N.md`. Going ahead, the
items between are completed with the result `skipped: goto from <source> to
<target>`. A goto ends the open assignment: the manager dispatches the step it
reached.

The step a goto reached says so on its page: the target that the asking step
sent the flow back, with the round, and that it is not a fresh start; a step
after it that it runs again on the way back; the asking step, on its next
round, that it judges the new work against its earlier result; a step reached
ahead that the steps between were skipped. Each names the reason, the text,
and the asking step's artifact; where the page's previous step result is that
same result, it points there instead. The instruction JSON carries
`goto_targets` and `goto_notice` (`kind`: `target`, `path`, `source` or
`ahead`; `source`, `target`, `round`, `text`, `artifact`).

`limits.gotos` in `ww.json` (default 5) bounds how often a run takes one
edge. Asked once more, ww stops for the operator (`operator_reason:
goto_limit`): `next --retry` takes the goto once more, and `next --force
--reason "<why>"` leaves it untaken and continues after the step that asked.

### Saves

`saves` lists what an action writes: each entry is a prefixed path
and the text saying what to put there. The prefix is the kind and scope of the
value and the rest its storage path; no `ww.` prefix is written, since an
entry can only name something ww manages.

| Entry | Saves | Passed with |
| --- | --- | --- |
| `metadata.<path>` | task metadata at `<path>`, read as `{{ww.metadata.<path>}}` | `complete --metadata <path>=<value>` |
| `project_metadata.<path>` | project metadata shared by every task, read as `{{ww.project_metadata.<path>}}` | `complete --metadata project_metadata.<path>=<value>` |
| `documents.<name>` | a root document, created or edited in place; see [Documents](#documents) | the file itself |
| `item.field.<name>` | A required custom field on every item in the nearest items context. | `update-item --context <path> --id <id> --field <name>=<value>` |

A metadata entry may add `append: true`: the path holds a list, each
completion may pass it once per value or omit it, values are appended to what
is stored, and repeats are dropped. The shorthand form is the usual one:

```yaml
saves:
  - metadata.jira.issue_id: The issue key.
  - project_metadata.last_auto_refactored_at: Save the current timestamp in YYYY-MM-DD HH:mm format.
  - metadata.labels: Every label the issue carries.
    append: true
  - documents.test_cases: Keep one checklist item per case.
  - item.field.bitbucket_reply_id: The ID of the reply you posted.
```

Within one action, paths must be unique, and metadata paths in the same scope
cannot overlap (for example `metadata.jira` and `metadata.jira.issue_id`).
`project_metadata.ww` and every path under it are reserved for ww's own state,
such as `ww.setup.done`, and rejected.
Agent-owned actions supply metadata through `complete --metadata`. Shell and
argv handlers automatically save stdout when they declare metadata in `saves`:

```yaml
handlers:
  - create-github-pr: ~
    argv: [gh, pr, create, --fill]
    saves:
      - metadata.github.pr_url: The pull request URL.
```

The saved value is complete stdout with leading and trailing whitespace
removed; stderr is excluded. Multiline output is one value, and empty output
saves an empty string. Each metadata entry receives the same whole output;
`append: true` appends it as one list element with the usual deduplication.
Metadata is saved only after successful exit and all assertions pass. The
completion and its publication intents are committed before publication;
interrupted publication resumes without replaying the successful command.
`from` is not a supported save option. Documents remain agent-owned.

#### Automatic item saves

A command declaring item fields executes normally. Successful execution is saved;
missing item field values are collected in the subsequent input continuation using
`update-item --context ... --id ... --field ...`. Stdout is never distributed to
items. The final collection check revalidates these requirements for late items.
Resolve and report are always explicit transitions. After an interrupted remote
report, inspect the original service and execution evidence before retrying to
avoid duplicate communication.

## Commands

`argv` and `shell` are root handler keys:

```yaml
name: commit
argv: [git, commit, -m, "{{message}}"]
```

An action uses exactly one form:

| Form | Allowed keys | Rules |
| --- | --- | --- |
| Argument vector | `argv` | Non-empty list of non-empty strings. |
| Shell | `shell`, `args`, `env` | Non-empty shell source; optional string-list `args` and string-valued `env` mapping. |

Templates are allowed in `argv`, shell `args`, and shell `env` values. They are
not allowed in shell source; pass dynamic values through `args` or `env`.

To assert command output, add `assert` beside the action:

```yaml
argv: [git, status, --porcelain]
assert:
  - equals: clean
```

`assert` is a non-empty list of conditions that must all hold: `empty`, which
requires the output to be empty or whitespace, and `{equals: <value>}`, a
non-empty string the whole output must equal:

```yaml
shell: grep -l TODO $WW_STEP_CHANGED_FILES || true
assert: [empty]
```

## Abandoning a run

A task has at most one open run. `start` on a task whose run is neither
`completed` nor `abandoned` is refused, naming the run, `instruction <task>
--role manager` to continue it, and `--abandon-open-run`. With that flag,
whatever the run's workflow, it abandons that run before the new one opens:

1. It refuses, unless `--keep-uncommitted` is given, when `git status
   --porcelain` in the run's workspace (its recorded working directory, else
   the root) lists any path, naming them. The agent asks the operator whether
   to commit them, set them aside, discard them or keep them for the new run.
2. It appends the run plan's `abandon_items` after its items, with fresh
   records under the operation scope `<run scope>:abandon`, moves the cursor
   to the first, clears what the run waited on (active item, input request,
   assignment, pending goto, operator pause, error) and sets
   `abandoned_by` to the starting workflow.
3. It runs them as `next` runs automatic items. When the cursor reaches the
   end, the run's status becomes `abandoned` and `last_error`
   `abandoned by a new start of '<workflow>'`. With `debug.collect` or
   `feedback.collect` on, `abandon_items` end with the report items a finished
   run asks for, compiled with `role: manager` after the hooks: `assess-ww`
   (providing `debug_report`, `none` or the report the operator agreed to)
   and `assess-abandoned-workflow` (providing `feedback_problems` and
   `feedback_improvements`), for a workflow that does not hand off. The
   start then stops at the first, outside the task lock, and returns the
   page `next` gives for it with a notice that the run is being abandoned for
   the starting workflow; another start shows it again. When the last is
   completed, the run is abandoned and its run reports are written as a
   completed run's are.
4. A hook that fails leaves the run `failed` (or `interrupted`) on that item,
   and the start is refused naming the error, `next <task> --retry` and
   `next <task> --force --reason`. Either one runs the rest; the run is then
   abandoned and the start can be made again. While `abandoned_by` is set, a
   start does not run the hooks again or check the workspace.

Every earlier record is kept. A command addressed to an abandoned run is
refused with `run '<run>' of task '<task>' was abandoned by a later start;
work on the current run`; its page shows `## Run abandoned`.

## Hooks

A hooks mapping (workflow hooks; the agent's own hooks are `ww hook`, see
agent-hooks.md) accepts these lifecycle phases, each containing a list:

- `before_start_workflow`
- `before_start`
- `before_complete`
- `after_complete`
- `before_complete_workflow`
- `before_abandon_workflow`

Each hook entry accepts one handler form and optional filters:

| Key | Type | Availability |
| --- | --- | --- |
| handler keys | shared handler shape | All scopes; used directly for a singular hook. |
| `handlers` | non-empty list of handler mappings | All scopes; used only for multiple actions. |
| `steps` | `"*"` or list of step names or paths | Global and workflow step-lifecycle hooks only; unavailable to workflow-boundary hooks. |
| `workflows` | `"*"` or list of workflow names | Global hooks only. |
| `on_failure_instruction` | non-empty string | Optional failure guidance, also accepted on each member of `handlers`; a member inherits the group instruction unless it overrides it. |
| `on_failure` | `fix` or `operator` | `before_complete` hooks only, and not on a workflow transition. `fix` makes the hook a check of the step: a failure rejects the step's completion and returns the step to its worker; see [Rules](#rules). Default `operator`: a failure stops the task for the operator. Also accepted on each member of `handlers`, which inherits the group's value. |

The filter forms are described in
[Workflow and step filters](#workflow-and-step-filters).
Filters must refer to configured workflows or effective steps; the reserved
`init` step is always an effective step. A bare step name such as `fix` matches
that name at any nesting level unless the same selector is also an exact logical
path. Exact paths take precedence, so `steps: [code-review]` selects a top-level
`code-review` wrapper rather than a nested `code-review/code-review` step. Use a
slash-separated path such as `plan-and-fix/fix` to target one specific substep.
Items substeps are compiled once, so their path is the plain step path, for
example `review/fix`.
`before_start_workflow`, `before_complete_workflow` and
`before_abandon_workflow` are workflow boundaries: they run once per workflow
in global then workflow order and cannot be declared at step scope. The
completion boundary follows every step's `after_complete` hooks and precedes
the built-in workflow summary and any handoff transition.
`before_abandon_workflow` runs only when a later `start` on the task abandons
the run (see [Abandoning a run](#abandoning-a-run)). It is compiled into the
plan's `abandon_items`, not its `items`, and must be automatic: a command or
an extension handler that provides no value, with no `on_failure: fix`,
workflow transition or child workflow; anything else is a configuration error
naming the hook.
The other phases run in global, workflow, then step order for each matching step.

For one action, put the shared [handler keys](#handlers) directly on the hook.
A name-only handler references the root catalog; action keys define an inline
handler. Use `handlers` to apply the same filters to multiple ordered handlers.
A hook can reference an automated `handlers` group, expanding its actions in
order under the same phase and filters. It cannot reference a root handler that defines
`steps` or `items`; use such a handler as a workflow step instead.
Every item has exactly the same shape:

```yaml
hooks:
  before_complete:
    - workflows: [task, bugfix]
      steps: [develop]
      handlers:
        - name: update-architecture-documentation
        - name: update-readme
        - name: publish-documentation
          mcp: github
          description: Publish the updated documentation.
```

Grouped and singular hook handlers accept the shorthand too. Hook filters are
not considered handler names, so a singular filtered hook can be written as:

```yaml
hooks:
  before_start_workflow:
    - handlers:
        - ext/ww/git/handlers:is-git-clean: ~
        - ext/ww/git/handlers:start-task-branch: ~
    - check-environment: ~
```

A `handlers` group cannot contain handler action keys at its own level; entries
are mappings and the list cannot be empty. A singular hook can instead declare
a workflow transition with `handoff_to` plus optional `description`, `agent`,
`model`, and `reasoning`. A transition hook belongs only on the
`after_complete` hooks of a workflow's last top-level step, as their last
entry, since nothing runs after a handoff; at global or workflow scope it is
rejected:

```yaml
steps:
  - choose: Choose the next workflow.
    variables:
      - next_workflow: The workflow to run next.
    hooks:
      after_complete:
        - handoff_to: "{{next_workflow}}"
```

### Workflow and step filters

Every construct that filters by workflow or step, hooks, rule groups and
modes, takes the same two keys, `workflows` and `steps`, each either the
string `"*"` (all) or a list of names. Only where a construct may carry a
filter differs.

| Form | Hook | Rule group | Mode |
| --- | --- | --- | --- |
| omitted | every workflow or step | every workflow or step | every workflow or step if the other key is set; with neither key the mode is not automatic |
| `"*"` | every workflow or step | every workflow or step | every workflow or step |
| `[a, b]` | only those names | only those names | only those names |
| `[]` | every workflow or step, like omission | none: the group applies only where a step names it | every workflow or step, as on a hook |

A selector that is a step's path, such as `review/fix`, matches exactly that
step; any other matches every step of that name. Steps inside an assessment's outcomes take its path and the outcome's
name as a prefix (`review/positive/fix`); `ww rules --json` lists every
step a filter can name. `lint` and the compiled plan resolve a filter alike.

`"*"` is never redundant, even where omission already means all. `"*"` inside
a list (`["*", task]`) is an error, and so is any other string: a bare name is
not a list, write `[task]`.

`ww rules --json` renders a filter that admits all as `"*"`.

## Rules

A rule is a sentence a step's agent follows while working. It may carry a
command ww runs when the step completes, a **check**; a failed check rejects
the completion and sends the step back to its worker, up to `max_fixes` times,
except in a [readonly run](#readonly-workflows), which reports it.
Rules are delivered on the page of every agent step they apply to: not `init`,
hooks, or the built-in workflow summary.

### Rule files

A rule file is Markdown: optional YAML frontmatter between a first line
`---` and the next `---`, then the rule's text, which must not be empty. The
text's first sentence is its summary on the step page.

```markdown
---
paths: ["src/**/*.php"]
check:
  shell: find $WW_STEP_CHANGED_FILES -name '*Service.php' -not -path 'src/Service/*'
  assert: [empty]
max_fixes: 5
model: claude-opus-5-5
---
Put every `*Service.php` under `src/Service/<Domain>/`, one class per file.

Controllers must not instantiate services; inject them.
```

| Key | Type | Meaning |
| --- | --- | --- |
| `paths` | non-empty list of globs | The files the rule is about, relative to the step's directory. `*` and `?` stay within a path segment, `**` spans segments, and a glob without `/` matches a file name anywhere. A check whose globs match no changed file does not run, and a rule without a check whose globs match none is not applicable and gets no verifier; a rule with none of `paths`, `contains_in_file` and `contains_in_diff` applies to every change. |
| `contains_in_file` | non-empty list of non-empty strings | Narrows the rule to files whose text contains any of the strings. Each is a plain, case-sensitive substring of the file read as UTF-8 text from the step's directory; there is no regular expression, and `*`, `.` and the like mean themselves. With `paths`, a file must match a glob and contain a string; without `paths`, any changed file containing a string counts. A file that cannot be read as text is not selected. A check whose strings are in no changed file does not run, and a rule without a check is not applicable then, as for `paths`. The step page prints the strings after the globs, as `in file "<string>"`. |
| `contains_in_diff` | non-empty list of non-empty strings | Narrows the rule to files whose changed lines contain any of the strings: the lines the step added or removed, read from the diff between its two tree marks (no context lines; a new file contributes every line, a binary file none). Plain substrings as for `contains_in_file`, and the two keys combine: a file must satisfy each key present. Without git there are no marks and the whole file is read, as for `contains_in_file`. The step page prints the strings as `in diff "<string>"`. |
| `contains` | — | Refused: the error names `contains_in_file` and `contains_in_diff`. |
| `check` | command | `argv`, or `shell` with `args` and `env`, and optional `assert`, as in [Commands](#commands); `command` and `idempotent` are not accepted. An optional `files` lists the project files the command needs, such as the script it runs and every file that script calls, relative to the project root and without a `..` part: a configuration snapshot copies them, and when one is missing where ww reads its configuration, the check is unavailable (see [Running checks](#running-checks)). A check with `files` must reach them there, as `{{ww.root}}/<path>` in `argv`, `args` or `env`, or `"$WW_ROOT/<path>"` in a `shell` source, since it runs in the step's directory, which may be a worktree of a branch without them; one that does neither is refused. |
| `max_fixes` | positive integer | Rejections this check allows; defaults to `limits.fixes` in `ww.json` (3). |
| `agent`, `model`, `reasoning` | string | The worker that verifies the rule; see [Verifying rules without a command](#verifying-rules-without-a-command). |

A rule's identity by wording is the SHA-256 of its text with surrounding
whitespace removed and runs of whitespace collapsed to one space.

### Rule groups

The root `rules` maps group names to their items, as a list or as a mapping:

```yaml
rules:
  php-architecture: [rules/php/]
  docs-style:
    rules: [rules/docs/]
    workflows: [task, bugfix]
    steps: [develop, refactor]
    reasoning: high
  engineering: [php-architecture, docs-style]
```

| Key | Type | Meaning |
| --- | --- | --- |
| `rules` | non-empty list of strings | Each is a group name, else a path relative to the file that declares it: a directory contributes every `*.md` directly inside it, sorted by name; a file, that rule. |
| `workflows` | `"*"` or list of workflow names | The workflows the group applies to; omitted or `"*"`, every workflow, and a workflow's heirs follow it. |
| `steps` | `"*"` or list of step names or paths | The steps it applies to, matched like a hook's `steps`; omitted or `"*"`, every step. `steps: []` applies nowhere on its own: only a step naming the group gets it. See [Workflow and step filters](#workflow-and-step-filters). |
| `agent`, `model`, `reasoning` | string | Defaults for the group's rules; a rule file's own value wins. |

A rule's ID is `<group>/<file stem>`. Two files with the same stem in one group
are an error; a file listed in two groups has an ID in each. A group naming
another includes its rules under that group's IDs; a cycle is an error, as is
an item that names no group and no existing path. An absolute path is accepted
and `lint` reports it as a notice. A later configuration level or import
replaces a group of the same name as a whole.

A configured extension may ship rule groups; they come before the YAML groups,
and a name declared in both is an error.

### Step rules

A step's `rules` is a list. A string names a group, which then applies to the
step whatever its filters say; `"*"` names every group of the configuration
that runs the step, resolved when the plan is compiled, so a built-in
workflow gets the project's groups; else a rule file or directory that exists
relative to the declaring file; else it is the literal text of a rule. A string
shaped like a reference, letters, digits, `_`, `.`, `-` with at most one `/`
and no trailing punctuation, that names neither a group nor a file is an error.
A mapping defines a rule of the step's own:

| Key | Type | Meaning |
| --- | --- | --- |
| `text` | string | The rule. |
| `argv`, `shell`, `args`, `env`, `assert`, `files` | command | Its check; a command without `text` is a pure check, summarised by the command. `files` is as in a rule file's `check`. |
| `max_fixes`, `agent`, `model`, `reasoning` | | As in a rule file. |

One of `text` or a command is required. The step's own rules have IDs
`<step>/<position>`, counted from 1, and `<step>/<file stem>` for a file or
directory entry; a group's rules keep their group IDs.

```yaml
steps:
  - name: develop
    description: Implement it.
    rules:
      - Keep the public CLI unchanged.
      - text: Include "foo" in every file you change.
        shell: grep -L foo $WW_STEP_CHANGED_FILES || true
        assert: [empty]
      - argv: [vendor/bin/phpstan, analyse]
      - rules/one-off/no-migrations.md
      - php-architecture
```

A step receives, in order, the root groups whose filters admit it (none in a
[readonly workflow](#readonly-workflows)), then its own entries; a rule ID reached twice counts once. Its checks are its rules'
commands in that order, then its `before_complete` hooks with
`on_failure: fix`, named `<step>/<handler name>`, or `<step>/<program>` for an
inline command. Such a hook must run a command that asks the agent for no
values; it runs in the step's directory and is not also run as a hook. On a
step with no agent work of its own, it runs as an ordinary hook.

### Running checks

When the step's worker runs `complete`, ww runs the step's checks before
recording anything. Each sees `WW_STEP_CHANGED_FILES`: the files the step
changed, newline-separated and relative to the step's directory, narrowed to
the check's `paths`. A check fails on a non-zero exit or a failed assertion.
In a shell check, a bare `$WW_STEP_CHANGED_FILES` splits on whitespace, so a
path containing a space needs `printf '%s\n' "$WW_STEP_CHANGED_FILES" | xargs -d '\n'`;
an `argv` check receives the variable in its environment only. Each also sees
`WW_ROOT`, the directory ww reads its configuration from (see
[Configuration read from a commit](#configuration-read-from-a-commit)): a
check is defined there and applied in the step's directory, so its own files
are read there even when the step works in a Git worktree of an older branch.
A check gets its tools from `PATH` or the step's directory. `WW_ROOT` holds
only committed files.

A check that cannot run is `unavailable`, never failed: a file its `files`
lists, or one its command reaches as `{{ww.root}}/<path>` or
`$WW_ROOT/<path>`, is missing where ww reads its configuration (tested before
the command runs, since an interpreter given a missing script exits like a
failed check, `python3` with 2; a path built at run time, such as
`$WW_ROOT/tools/*.sh`, is not tested), the command could not be launched (an `argv` program that does not exist),
or the shell exited 126 or 127 because the program was not found or not
executable. The result carries the reason. An unavailable check rejects no
completion, counts toward no `max_fixes`, is not reused from a held
completion, and adds nothing to the rule statistics; the rules it checks,
its own rule or the rules a derived check covers, are judged by a verifier
for that completion, whose page names the check and the reason. The fix
page, the fix-limit and dispute pages, `check` and the step artifact list
unavailable checks apart from the failed ones, as `check unavailable:
<reason>`.

### Verifying rules without a command

A rule without a check of its own is not judged in the step's own
completion: a verification item judges it once the step's work is done. Who
performs that item depends on the runtime. In `auto` the manager hands it to
a new worker, so the rule is judged by someone other than the step's author.
In `single` the same session performs it, as a separate assignment whose
page tells it to read the change as a reviewer would; that is a structured
self-check, not an independent review, and a rule that needs an independent
judge needs `auto` or a check of its own. When the step's worker completes
and the step's checks pass, ww first narrows the step's judged rules by its change set as it narrows checks: a
rule whose `paths`, `contains_in_file` or `contains_in_diff` select none of
the changed files is not applicable, is recorded on the step as such (`not
applicable (no changed file in scope)` in the artifact's `## Rules` section),
and gets no verifier; a rule with none of them applies to every change, even
an empty one. When no
judged rule remains, the completion is recorded at once. Otherwise ww holds
the completion, records nothing yet, and inserts **verification items** right
before the step: agent items ww generates, IDs
`<workflow>:<step path>:verify:<n>`, one per distinct worker among the
remaining rules (the rule's or group's `agent`, `model`, `reasoning`, else
the step's). Each is an assignment of its own, and asks for a verdict on
each of its rules; its page shows each rule's scope and, when the scope
selects fewer than the step's changed files, the changed files in it
(`paths`, `contains_in_file`, `contains_in_diff`, `files` on each
verification rule in `--json`).

When the step begins, each rule without a command resolves once against the
rule-automation store, and the step keeps what it resolved: `converted` when
its wording has a `converted` check, which then checks it and asks no
verifier (subject to its `config` files; see [Rule commands](#rule-commands)),
else `judged`, whatever other status the store gives the wording. A verifier
never writes the store.

A verification item completes with its findings as `--artifact` and one
`--rule-result` per rule, a repeatable JSON object; `complete` refuses a
missing, unknown, duplicate, or malformed one, and the option on any other
step. `--rule-results-file <path>` gives the same objects as one JSON array in
a file (`-`: standard input, for a verifier that may not write files), alone
or beside `--rule-result`; anything but an array of objects is refused. With more than 5 rules the page's completion command names the file
instead of one `--rule-result` per rule.

| `--rule-result` key | Meaning |
| --- | --- |
| `id` | The rule ID; required. |
| `status` | `judged`; any other value is refused. |
| `verdict`, `failures`, `checked` | `pass` with `checked`, a non-empty account of what the verifier checked to pass it, or `fail` with `failures`, each `{file, line?, what}`; `checked` on a fail is refused. |

A failing verdict rejects the held completion as a failed check would, under
`limits.fixes` (default 3) and the rule's `max_fixes`. WW keeps the original
completion held and launches focused repair work using the built-in
`fix-rule-violations` handler. It fixes the reported violations without
repeating the original action. After repair, the same retained verifier
session judges the rules again. Once every selected rule passes, ww records
the held completion as submitted. Verification uses the existing fix
counters across workers and sessions; `limits.assessments` does not cap it.
Reaching a fix limit stops for the operator's retry or reasoned waiver.

No configuration is needed for this behavior. To choose the repair handler:

```yaml
- develop: Implement the change.
  rules:
    - Public functions have tests.
  verification:
    on_failure:
      handler: fix-findings
```

`verification` accepts `agent`, `model`, `reasoning`, `profile`, `workdir`,
`subagents`, `explicit`, and `hooks` for the verifier. Rule-specific worker
settings take precedence. `on_failure` accepts ordinary `handler`, `handlers`,
or `steps` work, with applicable execution settings and hooks:

```yaml
verification:
  model: review-model
  reasoning: high
  on_failure:
    handler: fix-rule-violations
    model: repair-model
    hooks:
      before_complete:
        - argv: [scripts/test]
```

A settings-only override such as `on_failure: {model: repair-model}` keeps
the built-in focused repair action and applies those settings to it.

The repair inherits the originating step's effective agent, model,
reasoning, profile, workdir and subagent restrictions. Explicit repair
settings take precedence, then the source step, then workflow defaults.
Changing the model without setting reasoning uses the new model's default.
The built-in repair has its own focused instructions and lifecycle; it does
not copy the source action or source hooks such as publication or commit.
Custom repair work can declare its own hooks. In `auto`, repair agent work
always gets a separate worker, including when the original step belongs to
the manager.

Each verifier group has a stable session key across rounds. The instructions
and handoff include `repeat_communication` with the absolute path of the findings
artifact (`findings_artifact`, the verifier's findings word for word), the
original `--rule-result` strings of the rules that did not pass
(`rule_results`) and the IDs of those that did (`rules_passed`), the original
work, the selected rules by ID (`rules`), and exact repair results. Keep the verifier alive while a nested worker
repairs. When nested delegation is unavailable or prohibited, the manager
launches the repair worker, forwards the findings unchanged, and returns
its result unchanged to the same waiting verifier. An already launched
repair worker performs its assignment without delegating it again. Each
round keeps durable execution records, unique operation IDs and artifacts.
Verifier hooks belong to that verifier's assignment and finish before its
verdict is settled. A focused repair worker may dispute a reported source
rule with `dispute --rule <id> --reason "<evidence>"`: operator retry resumes
repair, while a waiver applies to the held source completion.

To leave the local verification/repair cycle, `on_failure` may instead be a
standalone goto:

```yaml
verification:
  on_failure:
    goto: redesign
```

It uses normal goto target validation and `limits.gotos`, preserves the
failed verdict and held completion as evidence, and never accepts the held
completion as passed. Do not combine `goto` with repair work.

The verifier judges the listed rules only: its page says it is no code
review and to report nothing outside them, and that a rule saying how to
establish it, such as running a test with the change reverted, is not passed
from reading alone. It judges what the step changed, reading the code around
the diff only as far as a rule needs; a violation in code the step did not
change is left out of its verdicts unless the change brings it about. The round after a failing one judges every rule again;
its page lists first the rules the previous round failed, each with the
failures it gave (`previous_failures` on each verification rule in `--json`),
and asks the verifier to confirm those are fixed before judging the rest.

#### Choosing the rules of later steps

A step that already understands the change, such as an `architect` step
before `develop`, can choose which rules later steps get:

```yaml
- name: architect
  description: Design the change.
  select_rules_for: [develop]
- develop: Implement the design.
```

Each name is a later step of the same workflow, by its own name or its
path, outside `children`; it must name exactly one step. A step in an `items`
body, which is compiled once over its collection, chooses and is chosen for
like any other, so a step there can choose for a later step of the same body;
a step with `items` chooses only after its body, as any step with substeps
does. A step
with agent work of its own is chosen for itself; one with an attached
assessment stands for itself, not for its outcomes' steps, which are named
by their own name or path. A step with `steps` stands
for the agent steps inside it, at any depth, that carry at least one rule: a
substep without any, such as a `plan` substep, is no target and needs no
selection, and a parent with no such substep is refused. Each step chosen
for keeps its own candidates and takes its own `--select-rules` entry, named
by its own name (`implement=...`, `write-tests=...`), so two steps chosen for
may not share one. Compiling the plan refuses a name that is no later step,
names several, or names a step twice; `lint` compiles every workflow's plan
and so refuses the same.

ww compiles a `select-rules` item right after the step's `before_complete`
hooks, with the step's own worker settings, so its assignment carries on
into it: in `auto` the same worker gets its short page, and the manager can
still dispatch it to a fresh worker if that session is gone; the page names
the step's result. It cannot be skipped. Its candidates for each named step
are all that step's rules, those with a check of their own or a converted
check included, but not its `fix` hooks, which are no rules.
`rules candidates <task>` lists them, marking the checked ones `(checked)`.
The worker completes with its reason as `--artifact` and one
`--select-rules <step>=<id>,<id>` per named step; `<step>=` selects none.
In a [readonly run](#readonly-workflows) it may add one
`--select-files <step>=<glob>,<glob>` per named step: the step's rules then
apply to the existing files matching the globs, each whole, instead of the
branch's change set; the selection page says so. `complete` refuses a
missing, repeated or unknown step, an ID that is no candidate, a missing
artifact, `--select-files` outside a readonly run, and either option on any
other item.

When a named step begins, each candidate the selection did not keep is
resolved as left out by the selecting step. The step's page lists only the
rules kept and says how many were left out. A left-out rule with a check of
its own, or with a converted check, is checked by nothing: its check does not
run, and a converted check whose rules are all left out does not run either.
At completion a left-out judged rule is judged only when it is scoped and the
change set reaches its scope, so a change the selection did not foresee is
still verified; in a readonly run, where the selection names what to check,
it is not. Otherwise it is recorded on the step as left out, the artifact's
Rules section reports it as `left out` by the selecting step, and
`rules stats` counts it as `left_out`. `check` names the left-out rules apart.
The latest completed selection for a step counts: when the selecting step
runs again, its new selection replaces the old for a named step that has not
begun yet; a step's fix rounds keep what it began with. Without
`select_rules_for` nothing of this applies.

`discover` (JSON only: `rules_notice`) and the first page of
`start` (JSON: `rules_notice`) say how many declared rules are
`unscriptized` and suggest the `ww-scriptize` skill, which starts
`ww-scriptize-rules`. The notice is left out while
`ww-scriptize-rules` is switched off and when it is the workflow started,
and never blocks anything. `lint` warns with the IDs of those rules and
suggests `ww-scriptize-rules` only while it is switched on. `lint` also
hints at the judged rules with neither `paths` nor `contains_in_file` nor
`contains_in_diff`, which a verifier judges after every step, and at a rule
the local counters
(`rules stats`) show waived, or left out by the change set or a rule
selection, five times or more without ever applying.

#### Guiding checks: `rules.check_guidance`

```json
"rules": { "check_guidance": "<free text>" }
```

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `check_guidance` | string | none | The operator's guidance for building checks, carried as written by `rules --json` (`check_guidance`) for `ww-scriptize-rules` and ww's rule-writing skills; blank text is unset. |

`rules` takes no other key; another key, such as `scripting`, or
a non-string `check_guidance` is an error. Every check is recorded by the
operator, through `rules convert`, with `approved_by: operator`; a store
written by an earlier ww may still hold `auto`.

### The rule-automation store

`ww-rule-automation.json` at the project root keeps the project's converted
checks and what is known about each rule wording. It is meant to be
committed; ww writes it under its own lock, only for the operator's `rules`
commands, and leaves it out of every change set. Verification never edits
it, YAML, or rule files; only the operator's `rules` write commands do. The
operator's commands write it in the checkout. In a Git project, tasks read the
copy committed on `config_ref`, so a recorded check reaches tasks once the
store is committed there.

```json
{
  "schema_version": 1,
  "rules": {
    "9f2a…": {
      "text": "Controllers must not instantiate services; inject them.",
      "status": "converted",
      "interpretation": "No `new *Service(` in src/Controller.",
      "check": "deptrac",
      "approved_by": "operator"
    }
  },
  "checks": {
    "deptrac": {
      "argv": ["vendor/bin/deptrac", "analyse", "--config-file={{ww.root}}/deptrac.yaml", "--no-progress"],
      "assert": null,
      "config": ["deptrac.yaml"],
      "covers": ["9f2a…"],
      "proven": true,
      "status": "converted",
      "proposed_at": "2026-09-29T11:00:00Z",
      "approved_at": "2026-09-29T11:00:00Z",
      "approved_by": "operator"
    }
  }
}
```

`rules` is keyed by the rule's text hash; ww writes its `status` as
`converted`, `not_convertible` or `rejected`, with `reason` for a rejected or
unconvertible rule. `checks` is keyed by check name; ww writes its `status`
as `converted` or `rejected`, `covers` lists rule hashes, and `reason`
explains a rejected one. Only a `converted` check runs. `approved_by`
(`operator` or `auto`) records who approved an entry. A store written while
verifiers proposed checks inside tasks may also hold the rule statuses
`approach_proposed`, `approach_approved`, `interpreted`, `proposed` and
`ambiguous` (with `approach`, `extends` and `candidates`), the check status
`proposed`, a check's `pending` revision, and `proposed_in`, `proposed_run`
and `approved_in` on either map; ww reads them, judges such rules, and never
writes them any more.
ww reads and writes `schema_version` 1 of the store. An unknown key, status,
or `schema_version` is an error.

### Rule commands

| Command | Effect |
| --- | --- |
| `handoff <task> [--run ID] [--assignment TOKEN] [--json]` | Prints the "Handoff to manager" block of an ended assignment again, exactly as `handoff_markdown` gave it to the worker; `--json` prints the block's `to_dict()` (`task_id`, `continuation_task_id`, `assignment`, `steps`, `files`, `files_reproducible`, `summary`, `error`). Without `--assignment` it is the most recently ended assignment of the run. An assignment still open is refused with "assignment <token> has not ended; complete or fail its step first"; an unknown token is refused too. The block is built from saved state: the file list is reproduced only while the assignment is the latest one and its change mark is available, and otherwise reads "Files changed: not reproducible after the assignment ended" (`files_reproducible` false). Read only; not written to the audit log. |
| `check <task> [--json]` | Runs the checks of the step in progress against its change set so far, exactly as `complete` would, and prints the failures in the fix page's shape, or `All checks pass`, plus the rules a verifier judges at completion, narrowed by that change set as completion narrows them: each with its scope and summary as the step page lists it, then the IDs of the scoped ones the change set does not reach yet and of those a rule selection left out (`judged_at_completion`, `judged_out_of_scope` and `judged_left_out` in `--json`), and lists a check that cannot run here apart as `check unavailable: <reason>`. Records nothing: no attempt counts and no output is kept. Exits 1 when a check fails; an unavailable check is no failure. Not written to the audit log. |
| `dispute <task> --rule <id>... --reason "<why>"` | Only while the step is in progress, and only for IDs a rejected completion of it failed: a rule, a `fix` hook, a derived check, or a judged rule. `--rule` is repeated for several checks, with one reason for them all; an ID none failed refuses the whole dispute, and each disputed check gets its own entry in the dispute log. Stops the task with `operator_reason: check_disputed`; the page shows each check's text, command, and last output, and the worker's reason; `disputes` in JSON lists them. `next --retry` lets them all stand, `next --force` waives them all. |
| `rule <task> [--json]` | The rules of the step in progress, as a step page with few rules lists them: each judged rule's ID, scope, first sentence and interpretation, then the IDs of the rules ww checks; `No step is in progress.` otherwise. JSON: `task_id`, `step`, `rules` (as on the page's JSON) and `rules_left_out`. |
| `rule <task> <id> [--json]` | One rule or check of the task as its plan froze it: full text, globs, rule file (or the step's own list), command and assertion, `max_fixes`, the steps of the task that carry it, and for a rule without a command what the rule-automation store knows about its wording. |
| `rules [--json]` | The declared root groups with their filters, verifier hints, and rules (ID, summary, globs, whether it has a check, file, times disputed, its local `stats` counters as `rules stats` lists them), then each step's own rules and the groups it names, then the `targets`: every workflow's steps in tree order, `init` left out, each with its leaf `step` name, its logical `path` (the precise `steps` selector; nested steps, assessment outcomes, collection and per-child stages take their parent's path as a prefix, so a step in an outcome is `<step>/<outcome>/<name>`; an outcome that stops the workflow or goes elsewhere runs no step and is not listed), whether it is `agent_owned` (a nested sequence only holds its steps; an extension or ww-owned action takes no rules; a step that assesses has the agent's decision), and the `groups` reaching it now, by filter or by name, empty for a step that is not an agent's. |
| `rules revoke <check> [--reason "<why>"] [--yes] [--json]` | Shows a `converted` or `proposed` store check, asks, and rejects it, recording the reason, together with the rules whose entries name it, which a verifier judges from then on. Never touches YAML, rule files, or the check's config files; the output says they stay for the operator. `--yes` skips the question; without it and without a terminal, it refuses. |
| `rules stats [--json]` | Every declared rule with the checkout's local counters from `.ww/rules/stats.json`, counted once per settled completion of a step that carried the rule: `applied` (checked or judged), `checked`, `check_failures`, `judged`, `judged_failures`, `waived`, `not_applicable`, `left_out` (by a [rule selection](#choosing-the-rules-of-later-steps)), `last_applied_at`, `last_failed_at` and `last_failure` (`task`, `step`, `kind`: `check` or `verdict`), with `text_hash` the wording last evaluated. The most failing rule first (check plus verdict failures), then the most applied, then by ID; a rule never applied is marked (`never_applied` in JSON). Read-only: not in the audit log. |
| `rules convert <check> --covers <rule-id>... [--assert empty\|equals:<value>]... [--config <path>...] [--proven] [--dry-run] [--yes] [--json] (--check-shell "<sh>" \| --check-argv <arg>... \| --check-argv -- <arg>...)` | `--check-argv -- <arg>...` goes last and takes every argument after `--` as the argv, options starting with `-` included. Shows the check, its command in full, its config files, the rules it covers with each one's current store state, and every other change, asks, and records it in the store as `converted`, approved by the operator. A new name creates the check; an existing one has its command, config, proof and coverage replaced and any pending revision dropped. A covered rule another check covered moves to this one, and that check loses any pending revision and is removed once it covers nothing more. A rule this check covered before and no longer does returns to unscriptized (its entry is removed); a rejection or decline naming the check stays. `--config` paths are relative to the project root and refused when absolute, with a `..` part, or ignored by Git; a check with `--config` paths must reach them as `{{ww.root}}/<path>` in its argv or `"$WW_ROOT/<path>"` in its shell source, or it is refused, since it runs in the step's directory, which may be a worktree of a branch without them. Refuses an unknown or repeated rule ID and a rule with a command of its own. `--dry-run` prints the preview and records nothing. `--json` gives the check, its rules, and the `unscriptized`, `moved`, `dropped_checks` and `dropped_revisions` changes. |
| `rules candidates <task> [--json]` | While a `select-rules` item is in progress: each step it chooses for, with the rules it chooses among (ID, scope, summary), a rule checked by its own command or a converted check marked `(checked)` (`has_command` in `--json`). Read-only: not in the audit log. |
| `rules decline <rule-id>... --reason "<why>" [--dry-run] [--yes] [--json]` | Shows the rules with each one's current store state and every other change, asks, and records them as `not_convertible` with the reason, removing them from any check's coverage (a check left covering nothing is removed): a verifier judges them, and `ww-scriptize-rules` leaves them out. `--json` gives the rules and the same changes as `rules convert`. |
| `rules prune [--yes] [--json]` | Lists the store's orphans, rule entries whose wording no declared rule has and checks that cover only such rules and that no remaining rule names, asks, and deletes them. `--yes` skips the question. |
| `rules add <group> --text "<text>" [--paths <glob>...] [--contains-in-file <text>...] [--contains-in-diff <text>...] [--assert empty\|equals:<value>]... [--id <stem>] [--check-shell "<sh>" \| --check-argv <arg>... \| --check-argv -- <arg>...]` | `--check-argv -- <arg>...` goes last, as for `rules convert`. Creates `<stem>.md` in `--dir <path>`, else in the group's first directory item, else beside the group's last file item; the stem is the first five words of the first sentence in kebab-case unless `--id` gives one. A file no listed directory holds is appended to the group's `rules` list, relative to the declaring file as its other entries are: in `ww-rules.yaml` by rewriting the file whole, in any other file as one added line, checked to change nothing else and refused, naming the line to add by hand, when the list cannot be extended that way (a flow list, an anchor, a tag). Refuses an existing file, a group that lists neither a directory nor a file when `--dir` is absent, and a group an extension ships. Reports each glob's match count and the number of project files containing each string, and warns about a `--contains-in-file` string found nowhere (a `--contains-in-diff` string may arrive with a change, so it only gets the count). `--assert` is repeatable, one condition each. |
| `rules add --group <name> --dir <path> [--workflows <name>...] [--steps <name>...]` | `<path>` is relative to the project root and inside it. Adds the group `{rules: [<path>/], workflows, steps}` to `ww-rules.yaml` and, the first time, `ww-rules.yaml` to the repo file's `imports`; creates the directory. A filter option without a name writes `[]`; `'*'` alone writes `"*"`. |
| `rules edit <id> [--text "<text>"] [--paths <glob>...] [--contains-in-file <text>...] [--contains-in-diff <text>...]` | Replaces a rule file's body, its `paths`, its `contains_in_file`, its `contains_in_diff`, or any of them, keeping every other byte, and reports matches as `rules add` does; warns when the wording's hash changes and names the store entry and approved check that stop matching. Refuses a rule written in a step's `rules` list. |
| `rules move <id> <group>` | Moves the rule file unchanged into the group's first directory, or beside the group's last file item and into its `rules` list as `rules add` lists a file; the rule's ID becomes `<group>/<stem>`. |
| `rules filter <group> [--workflows <name>...] [--steps <name>...] [--all-workflows] [--all-steps]` | Sets a `ww-rules.yaml` group's filters; `--workflows '*'` / `--steps '*'` writes `"*"`, and `--all-*` removes one, which also admits all. Refuses a group declared in another file. |
| `rules promote <check>` | Copies a `converted` store check without a pending revision into the `check` of every rule file whose wording it covers, its `config` becoming the check's `files` (when its command reaches them through the root; otherwise a warning names them), then deletes the check and those rules' entries from the store. Refuses when a covered rule is written in a step's `rules` list or already has a check. |

Every write loads the configuration once the files are written; when it does
not load, or the write would not have its effect, every file is restored and
the command fails with the reason. `--dry-run` validates the same way and
restores every file. Writes print the steps the rule or group reaches and
never commit. `rules --json` gives each rule a `store_check`: the approved
store check that runs for a rule without a command of its own; and a
`scriptize` state: `command` (its own check), `converted`, `not_convertible`,
`rejected`, or `unscriptized`, which a rule with no store entry, or one in an
old store's interim status (`interpreted`, `approach_proposed`,
`approach_approved`, `proposed`, `ambiguous`), has. The text listing names the
same state after each rule a verifier judges.

A converted check applies to a step only when every path in its `config`
exists in the directory the step's checks run in, the task's worktree when it
has one. Otherwise its rules are judged for that step (`missing` on the step's
rule resolution names the first absent file, and the step page and the
verifier page say so), so a check whose configuration is still on an unmerged
branch never runs where that configuration is absent. A config path that is
absolute or has a `..` part, which only a hand-edited store holds, counts as
absent.

`ww-rules.yaml`, next to `ww.yaml`, holds only a `rules`
mapping written by `rules add --group` and `rules filter`, and by `rules add`
and `rules move` listing a file in one of its groups; ww rewrites it
whole and it is composed like any import. While it exists without being
imported, the write commands refuse to use it.

At a `check_disputed` stop the operator answers with `next`:

| Option | Effect |
| --- | --- |
| `--retry` | The check stands: the dispute is cleared, the rejection keeps counting toward `max_fixes`, and the next `next` hands the step back to its worker. |
| `--force --reason "<why>"` | Waives every disputed ID for this step: their checks do not run, or their rules are not verified, when the worker completes again, and the artifact records the waivers. |

At the `fix_limit` stop `--force` waives every check and rule of the step. The
step record keeps its waivers as `checks_waived`, a mapping of ID to reason.
`next --replan` (take the changed workflow definition, rerunning only the
steps and hooks it changed with the rest of their step; confirmed when it
reruns finished steps) and `next --keep-plan` (carry
on with the saved plan) answer the `plan_changed` stop; see
[features.md](features.md#when-the-workflow-changes-mid-run).
`next --yes` confirms `--retry`, `--force`, or a rewinding `--replan`
without the y/N prompt, for an agent carrying out the operator's stated
decision; the effect is still printed, and the audit record notes the
confirmation. `--yes` without one of them is an error. ww asks only at a
terminal: without one and without `--yes` it refuses at once, never reading
an answer from a pipe.

Every dispute is also appended to `.ww/rule-disputes.json`, beside the task
states, so `lint` can list disputed IDs without reading every task:

```json
{
  "schema_version": 1,
  "disputes": [
    {
      "check": "docs/header",
      "text_hash": "348d…",
      "task_id": "TASK-19",
      "run_id": "01-task",
      "step": "develop",
      "reason": "notes.md is a scratch file.",
      "attempt": 1,
      "disputed_at": "2026-09-30T10:00:00Z"
    }
  ]
}
```

`text_hash` is the disputed rule's wording hash, `null` for a hook or derived
check. An unknown key or `schema_version` is an error. The log is history: the
rule-automation store is not touched by a dispute.

## Minimal example

```yaml
workflows:
  - name: task
    steps:
      - develop: Implement the requested change.
      - verify: ~
        argv: [python, -m, pytest, -q]
        on_failure: fix
```

Use `ww-agentic-workflows lint` to validate the complete configuration; it also
warns when `./ww` differs from the launcher this ww writes. Use
`ww-agentic-workflows plan --workflow <name> --agent <agent>` to inspect a
selected workflow's resulting execution plan.


## Recovery limits

`limits.fixes` is a positive integer, default 3, bounding failed checks and
handler repair. A rule's `max_fixes` can override its own check limit.
`limits.auto_retries` is a non-negative integer, default 0, bounding automatic
command retries. `limits.gotos` is a positive integer, default 5, bounding how
often a run takes one goto edge (see [Gotos](#gotos)).
`limits.assessments` is a positive integer, default 5, bounding rounds of one
`repeat_until` assessment, including the initial round.
These limits do not bound an agent's effort within an ordinary
step and do not provide a general repetition mechanism.

`next --force` applies to failed or interrupted recovery,
including check waivers; it cannot terminate ordinary running work.
`next --skip --reason "<why>" [--artifact "<result>"]` passes over the current
item in any state, after the operator confirms it: a step together with the
rest of its own work (its completion hooks, substeps and assessment outcomes),
or a hook alone. Nothing of it runs, no outcome is asked and no goto is taken;
each skipped record is completed with the reason as its result, and the
current item keeps the given artifact, if any. A skip ends the open
assignment, and returns the page for the next item without beginning it. It
is refused at an assessment waiting for its outcome, at a repeat limit, on a
rule verifier or its repair, on an items or children collection, and on a
child workflow that has begun.

Task documents and execution state use schema 1; plan snapshots use schema
2, and a run an older ww started is migrated as it loads.
