# ww feature reference

This document is the design guide and feature reference for
`ww-agentic-workflows`. It is one of three authorities for designing workflows:
the [specification](specification.md) says exactly what the syntax, defaults and
failure semantics are, this guide says when to use what and why, and the
[examples](examples.md) are runnable. Start with [Designing a
workflow](#designing-a-workflow). For a short introduction, see
[README.md](../README.md); for internal design, component boundaries, and
persistence invariants, see [architecture.md](architecture.md).

An installation carries the same-version copies of all three: read them with
`ww docs specification`, `ww docs features` and `ww docs examples`.

## Feature overview

- Read-only validation of `ww.yaml`, plus agent-specific workflow
  planning in Markdown or JSON.
- A `ww.yaml` split across imported files, composed in memory.
- User, repo, and local configuration levels, resolved automatically, above
  the workflows ww ships itself.
- A read-only profile of the checkout (`inspect`): branches, activity, fix
  signals, hot paths, manifests and verify commands, and conventions.
- A live, read-only page of the project's workflows and tasks (`visualize`),
  served on 127.0.0.1 for the operator, with each workflow's YAML and a
  replayable demo run.
- Onboarding state, and setup fragments that ww validates and places in the
  shared or local configuration after asking.
- Built-in learning and setup workflows, started by the `ww-setup` skills:
  ww learns about the operator, team, company and project, designs a setup
  with the operator, and proposes it in full.
- An implicit, reserved `init` step that preserves task requirements.
- A one-line description for every task, given at `start`, and `ww tasks`,
  which lists every task with its description, status and last change.
- Optional task codenames, such as `Atlas`, that every command addressing a
  task accepts in place of its ID.
- Token usage per task, step, role and model, read from the agents' own
  session logs for the manager and every subagent, with `ww usage`.
- Resumable task execution from immutable plan snapshots.
- Agent-owned prompts, skills, slash commands, profiles, and MCP calls.
- ww-owned CLI handlers, output assertions, and lifecycle transitions.
- Global, workflow, and step hooks with filters and conditional prompts.
- Rules delivered on each step's page, and checks ww runs on the files a step
  changed, which send the step back to its worker until they pass.
- Readonly workflows that check the branch, or chosen files, against the
  rules and report what breaks them without changing anything, such as the
  bundled `ww-check-rules`.
- A bundled `ww-migrate` workflow that brings deprecated configuration up to
  date with the operator, and an upgrade that refuses a new major version
  while the project holds what that version removes.
- Variables, durable task and project metadata, artifacts, and artifact
  dependencies.
- Nested steps, bounded item collections, and parent/child task workflows.
- Sequential workflow runs and terminal handoffs between workflows.
- Configurable runtimes, models, reasoning levels, and modes.
- Per-step and per-handler working directories: the task workspace, the
  project checkout, or the project root.
- Explicit manager/worker assignment handoff with durable continuation state.
- Qualified extensions, including bundled Git branch, worktree, and commit
  automation.
- Built-in support for Claude Code, Codex, and Cursor; any other agent through
  `custom:<name>`, a data-only declaration in `ww.json`, or an extension's
  adapter.
- Atomic persistence, task-level concurrency control, interruption recovery,
  execution logs, and lock cleanup.
- Optional local run reports, off by default: a debug report about ww itself
  (`debug.collect`), written only on the operator's yes, in placeholders, for
  them to hand on themselves, and feedback on the workflow's composition
  (`feedback.collect`).

## Designing a workflow

Start with the smallest workflow that does the job and add structure only for a
concrete reason. This section is the guidance; the
[specification](specification.md) has the exact syntax and the
[examples](examples.md) have runnable versions of everything named here.

### Start linear

A workflow is a list of steps in order. Write the work as steps, give them the
defaults, and stop there until something real asks for more. Items, items
substeps, assessments, persistence, modes and reusable groups each
cost the reader something, so each needs a concrete reason: the work really
splits into independent pieces, a judgment really routes what follows, the
same list really returns every round, a preference really varies per task.
When `items: ~` is enough, do not write substeps under it.
[Example 1](examples.md#1-a-linear-workflow-with-an-automatic-check)
is a complete workflow.

### Steps, handlers and hooks

- An **ordinary step** is the place for anything the workflow visibly does,
  including a command ww runs itself (`argv` or `shell`). It appears in the
  plan, in `status` and in the artifacts, it can fail and be repaired
  (`on_failure: fix`), and readers find it where the work happens. Verifying a
  change is such an operation: write it as a step, after the step that
  changes the code.
- A **handler** is a named definition worth reusing: the same command in
  several workflows, a reusable group of automatic commands, an ordinary step used
  by several workflows. Define one when the second use appears, not before. A step uses it
  with `handler: <name>`.
- A **hook** attaches work to a lifecycle point of steps or workflows
  without appearing as a step: it exists for invariants, things that must
  hold around every matching step or workflow whatever the steps say, such as a
  clean tree before any task starts or a commit when a workflow completes, or
  a check that must pass whenever a code-changing step completes
  (`before_complete` with `on_failure: fix`). A command being automatic does
  not make it a hook, and putting visible operations in hooks hides the
  workflow from the people who read it.

### Conversation or assessment

Both involve a judgment but they belong to different people. An
**interactive step** is a conversation with the operator: discussing a design,
reviewing a change, performing a manual test. The operator talks and decides;
the step ends when their intent is clear, and `choices` only lists the answers
worth offering (`{{ww.choices}}` shows their labels in the instruction; it
guides, it never validates). An **assessment** (`assess`) is the agent's own
evaluation: it looks at the evidence, picks `positive`, `negative` or `mixed`
(or a label you declare) and the workflow routes on that. Use an assessment
to gate or branch on something the agent can decide; use an interactive step
where the operator's say matters. Prefer the compact and standard-branch
forms, and custom labels in `outcomes` only when positive and negative do not
say it.

### Going back: goto

When review finds work to redo, a **goto** sends the flow back to an earlier
step instead of a loop: develop, review, develop, review, until review is
satisfied. Attach an assessment to the review step and declare its positive
branch as `goto: develop`. WW derives every permitted edge from assessment
branches and verification failure branches. The assessment formalizes when
to take it; no separate permission list is needed. An assessment outcome
accepts `goto: develop` or `goto: [develop, "<detail>"]`.
Going back keeps everything: the steps run again with fresh
records, the earlier ones stay in the history, and their new artifacts sit
beside the first as `<step>-N.md`. Every step on the way is told it is a next
round, why, and where the asking step's artifact is. A goto can also skip
ahead; the steps between are marked skipped. `limits.gotos` (default 5) stops
for the operator before a loop runs away
([Gotos](specification.md#gotos)).

### Items: independent pieces of work

Use `items` when the work splits into pieces that are independently
completed, checked or reported: review comments, test cases, files to migrate.
The `items` step registers the collection; its `items.steps` are ordinary
steps that run once over the whole collection, however many items it holds,
and the agent chooses how to group the work. `items: ~` is a collection whose
splitting work is all there is; it adds no hidden per-item step. Make the item
the unit that is accounted for: one item per source comment, even when a
hundred comments get one fix. Each item is resolved and reported on its own,
and the step does not finish until all of them are
([Bounded item collections](#bounded-item-collections),
[example 4](examples.md#4-related-pr-comments-handled-together)).

### External items: IDs, reconciliation and restarts

When items mirror something outside ww, such as review comments on a pull
request, design for being run again:

- Give each item the source's own stable ID, as the item ID or in a field
  that `identity` requires and `unique` keeps single. A rerun then recognizes
  its comments instead of creating copies.
- Declare `persistent: true` when the same list returns every round. The
  collection step then reconciles the stored items against the source
  (`add-item`, `update-item --text`, `remove-item`) instead of splitting
  again. Identity, text, references and custom fields carry over to the next
  run; the solution, `resolved` and `reported` start clear.
- Keep remote results in item fields, such as the reply ID: declare
  `saves: item.field.reply_id` on the step that posts, and the step cannot
  complete until every item has one. The agent reads the saved value with
  `item --get field.reply_id` and passes it to the project's script, so the
  script can update the reply it already made instead of creating another.
  `{{ww.item.*}}` references are never interpolated into a command, so a
  posting step that runs once per item is the agent's work, not an `argv`.
- Mark an item reported only after its reply succeeded. ww makes no
  exactly-once promise about remote effects: if a session ends after a remote
  reply but before the item was recorded, check the remote thread before
  posting again. The script owns idempotency, which is why it takes the saved
  ID.
- `next --retry` after a failed command, or `start --fresh-items` to forget the
  stored list, are the restart tools; see
  [Bounded item collections](#bounded-item-collections).

### What needs the agent and what ww does itself

A shell or argv step runs without agent work. Values ww owns, such as
`{{ww.task.id}}`, `{{ww.git.branch}}` and `{{ww.item.field.<name>}}`, are
read by ww when the command runs, so using them never asks the agent for
anything. Only a required agent variable, a `variables` entry of the
`name: description` form, means input is needed: the agent supplies it with
`complete --variable`, and then ww runs the command. Dynamic values go to
commands as `args`, `env` or `argv` entries, never into shell source.

### Modes and rules

Add a mode only for a preference that changes how an agent works, such as
brief updates or asking first, and a rule only for a convention no command
checks, on the steps it governs, with a one-line check where one exists. A
rule never restates its step, a preference or a command, and a step that
needs none gets none. Never redefine a workflow ww ships (`ww-*`).

### Where to put workflows

Personal defaults belong in your global file, the team's in the project's
`ww.yaml`, and your own variation of a project workflow in `ww.local.yaml`; a
lower level replaces a same-named definition. `discover` names each
workflow's source, and where several fit, prefer local over project over
global unless the operator named one
([example 6](examples.md#6-global-project-and-local-variants)).

## Releases

Pushes to this repository's `main` branch that change the package publish
the next version to PyPI after the release gates pass and the final
distribution files are validated, and tag the commit with it. CI numbers each
release from what PyPI holds; ww is in public beta, so releases are
`1.0.0b1`, `1.0.0b2`, and so on. `dev` is never
published: run it from a clone installed with `pipx install --editable`.
Install an exact release, for example:

```console
pip install ww-agentic-workflows==1.0.0b1
```

[Releases and development builds](development-releases.md) covers the release
process, the development install and the one-time Trusted Publisher setup.

## Initialize a project

`ww-agentic-workflows init` is additive and safe to run after a partial checkout
or branch switch. It creates only missing files and root configuration keys,
preserves existing content, restores `.ww/tasks`, and reports created and
preserved parts. `--json` and `--no-input` use deterministic defaults for
automation.

The interactive wizard chooses UUID, numeric, or timestamp task IDs, written as
`task_format: "TASK-{{uuid}}"`, `"TASK-{{digit}}"`, or `"TASK-{{timestamp}}"`. When the
project contains `.git/`, it enables `ww/git`, prefers an existing `master`
branch and then `main`, enables separate task branches, and starts with
`feature/{{ww.task.id}}`. It asks for optional workflow-specific branch formats and
whether worktrees should be used. Enabled worktrees default to
`./git-worktrees/{{ww.task.id}}`, and the directory is created immediately.

The settings file init writes holds every root-level setting with its value,
so each option can be found and changed in place; the answers replace the
defaults. Without Git, and with the uuid format:

```json
{
  "enabled": true,
  "runtime": "single",
  "update_check": true,
  "task_format": "TASK-{{uuid}}",
  "limits": {
    "fixes": 3
  },
  "rules": {},
  "builtins": {
    "init": {
      "model": "cheapest",
      "reasoning": "low"
    },
    "workflow_summary": {
      "model": "auto",
      "reasoning": "auto"
    }
  },
  "workflows": {},
  "projects": [],
  "extensions": {}
}
```

In an existing file init adds the keys that are missing, nested ones
included, with these defaults and keeps every value already there. A key
init does not ask about (`runtime`, `update_check`, `limits`,
`rules`, `builtins`, `workflows`, `projects`) that the user or local settings file
already sets is not written, so a default in the repo file never hides it.

The wizard offers to keep `.ww` out of Git; without consent it only reports
that action. With consent it appends these lines to `.gitignore`:

```gitignore
.ww/*
!.ww/project.md
```

Everything under `.ww` is one checkout's state, except `project.md`, in which
ww records what it learned about the project: it is meant to be committed and
shared. Git cannot re-include a file inside
an ignored directory, which is why the directory's contents are ignored rather
than the directory. A line that ignores the directory whole, as `.ww/`, `.ww`,
`/.ww` or `/.ww/`, would keep the
shared files out too, so every such line is replaced by these lines, written
once where the first one stood. A `.ww/*` line gains the re-inclusions it
lacks, right after it; a re-inclusion only counts after the last `.ww/*` line,
since a later one ignores the file again. Every other line is left alone, and
the file keeps its line endings (CRLF stays CRLF).

The wizard also asks "Keep feature maps for this project? [y/N]" unless the
repo `ww.json` already sets `feature_maps`; the answer is remembered, and
`--no-input` leaves them off. A yes writes `"feature_maps": true`, adds
`!.ww/features/` after the `.ww` lines above so the maps are committed, and
adds `.ww/features/*.tasks merge=union` to `.gitattributes` (created only in
a Git repository), so the task lists parallel branches append to merge without
conflicts. See [Feature maps](#feature-maps).
The patterns `*ww.local.yaml`,
`*ww.local.json` and `ww-setup.local.yaml` are added without
asking, since [local configuration](#user-repo-and-local-configuration) belongs
to one checkout:
they are appended to an existing `.gitignore` once, never duplicated, and a
missing `.gitignore` is created for them only inside a Git repository. It also reports missing `@WW_AGENT_INSTRUCTIONS.md`
references in `AGENTS.md` and in the existing instruction file of every agent
set up here, such as `CLAUDE.md` or the `instruction_file` of an agent declared
in `ww.json` (the same files `--link-instructions` links), and reminds the user to
define workflows when the initialized `ww.yaml` is empty. Equivalent
non-interactive choices are available through `--task-format`, `--worktrees`,
`--worktree-dir`, repeated `--branch-format WORKFLOW=FORMAT`,
`--update-gitignore`, and `--skills`.

For every agent directory it finds, such as `.claude/` or `.codex/`, the wizard
offers to install the shipped skills at `<directory>/skills/<name>/SKILL.md`.
The `ww` skill lets a user ask explicitly to work through ww: it tells the
agent to run `discover` and follow ww from there. The `noww` skill is the way
out: invoked as `/noww`, it tells the agent not to use ww for the rest of the
conversation, `record` and `lookup` included. The `ww-rule` skill writes rules for ww's
steps from the operator's words; see [Writing rules with the ww-rule
skill](#writing-rules-with-the-ww-rule-skill). `--skills` installs them all
everywhere without asking and `--no-skills` skips them; an existing skill file is never
overwritten, and a skill a later ww version bundles is offered once on its
own, as described in [Installing the ww skills during
init](#installing-the-ww-skills-during-init).

For every hook-capable agent whose directory exists (Claude Code, Codex,
Cursor, then any extension's agent with hooks), init also offers ww's
[agent hooks](#agent-hooks), once per agent, in that order, and remembers the answer in `.ww/init-choices.json`. `--hooks`
installs them for all of those agents without asking and `--no-hooks` skips
them; without either flag or a saved answer, a non-interactive init leaves
hooks alone. A hook installation that fails, for example because the agent's
hooks file is not valid JSON, never fails init: the summary names the file and
prints the snippet to add by hand.

When Claude Code is set up (a `.claude` directory exists), init also asks, as an
opt-in question whose default is no, whether to write Bash allow rules for
ww's role commands into `.claude/settings.local.json`: the project wrapper's
absolute path (never a bare `ww`) followed by `instruction *`, `next *`,
`complete *`, `fail *`, `dispute *`, `check *`, `status *`, `artifacts *`,
`items *`, `item *`, `add-item *`, `update-item *`, `interact *`,
`lookup *`, `discover*` and `requirements *`. The file is created or merged
(every other key and rule stays as it was), `.gitignore` gets a line for it
unless Git already ignores it, and an unreadable file is left untouched with the
rules printed to add by hand. `--permissions` answers yes without asking and
`--no-permissions` no; a saved answer is reused, and `--force` asks again.
Without a terminal or a flag, nothing is written.

`init` also creates the [user configuration
directory](#user-repo-and-local-configuration) when it is missing, and lists it
under "Created or restored".

`init --force` runs every question again, ignoring the answers remembered in
`.ww/init-choices.json`, so agents, skills and hooks can be chosen anew and
more added. It only adds: skills, instruction references, hooks, `.gitignore`
lines and settings keys already in place are kept, never removed and never
written twice, and the new answers replace the remembered ones. Values the
settings files already hold, such as `enabled` or `task_format`, are
configuration rather than remembered answers, so they are not asked again.
`--force` reopens a question only when it can ask it: with `--no-input`, or
without a terminal, every remembered answer stands, a remembered "no"
included, and init only adds what those answers leave missing. A flag such as
`--update-gitignore` still decides without asking.

`enabled` is written to `ww.json` only from the repo level's
own answer: when your user or local settings file already sets it, init
neither asks nor commits that choice for the team.

Unless it was shown before, the summary ends with what to allow so your agents
run ww without asking for confirmation. For each agent set up in the project
whose permission format ww knows, it names the file and the exact entries,
covering the command ww prints (the configured `executable`, else `./ww`),
`./ww` and the `ww` shortcut. For Claude
Code:

```text
  claudecode: merge these entries into .claude/settings.json

     {
       "permissions": {
         "allow": [
           "Bash(ww-agentic-workflows *)",
           "Bash(./ww *)",
           "Bash(ww *)"
         ]
       }
     }
```

Other agents get the command prefixes to allow in their own permission
settings. The notice also says what you trust by doing so: your
`ww.yaml` with its user and local levels. `--force` shows it
again.

Every `init` ends with the next step: run the `ww-setup` skill, which sets ww
up for you, your team and this project (in Claude Code, `/ww-setup`).
`--json` output lists it under `next_steps`.

### Configuration file names

ww reads its configuration from two files at the project root, both named
after the tool: `ww.yaml` for the workflows and
`ww.json` for the project settings.

## Discover how to start a task

`discover` is the entry point for agents. The embeddable agent instructions stay
short and send agents here, so every choice comes from the project's current
configuration. They ask the agent to analyse the request briefly first, whether
it is a prompt or names a task kept elsewhere, such as a Jira ticket: what is
asked, how big it is and what is unclear. That is what it then uses to choose
between a workflow and direct work, and to write the start's `--requirements`
and `--description`:

```console
./ww discover
./ww discover --json
```

The Markdown is deliberately short. It lists the project's workflows with
their descriptions and default modes, each labeled with the configuration
level and source it came from and sorted local, then project, then global
(stable within a level), under this instruction: choose a workflow matching
the request; when several fit, prefer local over project over global; honor an
explicitly requested workflow; if the choice is still unclear, ask the
operator. The preference is guidance, not an automatic selector:

```markdown
- review — [local: ww.local.yaml] Review incoming PR feedback.
- develop — [project: ww.yaml] Implement and verify a change.
- generic-fix — [global: ~/.config/ww/ww.yaml] General bug-fix workflow.
```

After the workflows comes a "Direct work" section (how to carry out a change
no workflow covers, and the `lookup` and `record` commands), the configured
projects when there are any, the
modes (an automatic mode with where it is always on), and a multiline start
synopsis in which square brackets denote optional arguments. The task ID is
`<task-id>` where the project requires one and `[<task-id>]` otherwise, with
the external-ticket guidance; `--project` and `--branch-strategy` appear only
when projects or branch strategies are configured, with their values. A few
lines explain what is not obvious: explicit modes replace the defaults,
automatic modes apply themselves, `auto` honours per-step worker requests while
`single` records them, and `--model` and `--reasoning` describe your own
session, `--description` takes the task in one short line, and the optional
`--codename` an alias the operator gives the task. It ends with
`ww tasks`, the resume and status commands and one optional plan preview.
ww's own workflows are not listed there: it points at `ww workflows`, the
catalog of every workflow. It lists no task itself: the operator names the
task to continue, and `ww tasks` lists them (see [List tasks](#list-tasks)).
The Rules suggestion is not part of the Markdown; `rules_notice` in the JSON and the
first page of `start` carry it, see
[How a rule becomes a check](#how-a-rule-becomes-a-check). The JSON keeps every
field, including the built-in catalogs, the roles and the guidance texts, which
are the same concise texts the Markdown shows; `explicit_task_id` states
whether the project requires a task ID. `discover` is read-only and leaves no audit record.

In JSON, each workflow entry also carries `source` and `source_level`, naming
the winning YAML definition and whether it came from the global user config,
project config, or local config. Imported files keep the level of the config
that imported them. `null` for both fields means a contribution without a
configured definition, such as a built-in that no configuration file defines;
one that a file does define reports that file.

A task whose state ww cannot read, such as one a newer ww wrote at a schema
this build does not read yet, does not break `discover`, and `discover` does
not mention it: other tasks and new work are unaffected, and `ww tasks` names
it. A command addressing that task fails with the error and what to do about
it:

```console
$ ./ww status TASK-20
ww error: invalid task state .ww/tasks/TASK-20/state.json: task state written by ww 1.2.0 (schema 2); this ww reads up to schema 1: upgrade ww
ww cannot read this task; other tasks and new work are unaffected. Ask the operator, whose choice it is to repair, reset, or delete the task's directory; do not edit its state yourself.
```

Set `"runtime": "auto"` in `ww.json` to make `auto` the runtime
`start` uses when `--runtime` is omitted; `discover` then marks it as the
default. The setting lives in the JSON file because whether delegation is
available depends on the environment ww runs in, not on the workflows. A
workflow that only makes sense one way, such as a manual-testing workflow
whose every step is a conversation with the operator, may declare
`runtime: single` itself; that outranks the project default, and the flag on
the command line still wins over both.

Set `"enabled": false` in `ww.json` to switch ww off for a
project. `discover` then says only that ww is disabled and that the agent must
not use it, and `start` refuses to create a task.

Set `"enabled": "on_request"` to keep ww available but out of the way: an
agent uses it only when the user explicitly asks for it (says to use ww, names
a ww task, or invokes the `ww` skill), and otherwise works without ww and
without asking. `discover` opens with that rule, then lists the workflows so
an explicit request can proceed, and its JSON carries `"enabled":
"on_request"`. `start` and `lookup` work as usual, `lookup` reminding the agent
to go on only for an explicit request, and the `session-start` hook says that
ww is used here on request only. The static agent instructions and the `ww`
skill defer to `discover` for this choice. `init` asks which of the three
values to write, explaining each; without a terminal it writes `true`.

```json
{"enabled": false, "extensions": {}}
```

## List tasks

Every task carries a one-line description of what it is for. The agent gives
it at `start` with `--description`, required beside `--requirements`: one
line of at most 120 characters, such as `Add a --quiet flag to greet`, while
the detail stays in the requirements. ww stores it with the run the start
creates. A task's description is the first one its runs recorded, so a later
run on the same task, such as a merge, does not rename it; a run a handoff
starts carries its source run's. A child task's description is the first line
of the description its parent gave it, shortened to 120 characters when
longer. A start that obtains its task ID in its first step keeps the
description until the ID is bound.

`ww tasks` lists every task in the store, children after their parent, in
natural ID order (`TASK-2` before `TASK-10`): its ID, its codename when any
task has one (see [Task codenames](#task-codenames)), the status of its
latest run, when it last changed, the tokens its agents spent when any task
has some recorded (see [Token usage](#token-usage)) and its description.

```console
$ ./ww tasks
TASK-2   Atlas  completed          2026-11-04 16:12  4.1M   Add a --quiet flag to greet
TASK-3          direct             2026-11-05 09:30  -
TASK-10         awaiting_operator  2026-11-05 11:02  12.3k  Retry uploads after a timeout
```

The status is the latest run's (`pending`, `in_progress`, `awaiting_operator`,
`completed` or `failed`), `direct` for a task registered only through
direct work, or `unreadable` for a task whose state names no run ww can read. A task started before descriptions existed, or registered only
through direct work, is listed with an empty description. A task this ww
cannot read in full is listed from its envelope, as `ww visualize` shows it,
and named once more under the list; `ww tasks --json` gives each row as
`task_id`, `codename` (or `null`), `description`, `status`, `workflows`,
`updated_at`, `unreadable`, the reason the task could not be read in full
or `null`, and `tokens`. `ww tasks` changes no task: it reads the task store,
not the configuration, and only collects new token usage first.

### Task codenames

A task may also carry a codename: an alias the operator gives it, such as
`Atlas` for `TASK-64`, to name it the way they think of it. It suits a
long-lived parent, such as an epic, that the operator refers to for weeks. The
codename never replaces the task ID: the branch, the worktree and the task's
files keep the ID, and so does every page and record.

```console
$ ./ww start TASK-64 --workflow roadmap --agent claudecode \
    --requirements "..." --description "Billing rework" --codename Atlas --role manager
$ ./ww codename TASK-64            # TASK-64 is also called Atlas.
$ ./ww codename TASK-64 Orion      # give, or change, the codename
$ ./ww codename Orion --clear      # remove it
```

`--codename` on `start` is optional, and an agent passes it only when the
operator gives one; `ww codename <task> [<name> | --clear] [--json]` shows,
sets, changes or removes it at any time, for example to name an epic that is
already running. Every command that addresses an existing task takes the
codename in place of the ID, in any letter case (`ww status atlas`, `ww
instruction Atlas --role manager`), and a child through its parent's
codename (`Atlas/api`); `start` and `plan` take task IDs only. `lookup`
matches a codename like an ID, so an agent finds the task the operator names
by it. Pages show it beside the ID (`# TASK-64 (Atlas) · roadmap`), and so do
`ww tasks` and `ww visualize`.

A codename starts with a letter, holds letters, digits, `.`, `_` and `-`, and
is at most 40 characters long. It is unique in the project regardless of
letter case, and it must not read as a task ID: not an existing task's, not
one the task format builds from it, and not a tracker key such as
`PROJ-123`. A new task ID that is already another task's codename is refused
too. Resetting a task removes its codename.

## Token usage

ww counts the tokens the agents spend on each task: the manager session's
and every subagent's, per run, step, role and model. ww never sees a model's
tokens itself. It reads them from the agents' own session logs, which keep
every model response with its usage, and places each response on the task
and step it worked for.

```console
$ ./ww usage TASK-64
# TASK-64 token usage

run      step                role     model             input  cache write  cache read  output       total
01-task  —                   manager  claude-opus-5-5      38       34,588     789,004   6,468     830,098
01-task  develop             manager  claude-opus-5-5     193      138,297  13,525,782  49,934  13,714,206
01-task  check-code-quality  worker   claude-haiku-5-5     19       43,107     337,573     117     380,816
01-task  run-tests           worker   claude-opus-5-5      36       63,100     841,333     208     904,677
total                                                     286      279,092  15,493,692  56,727  15,829,797
```

`ww usage` without a task lists every task's total, the tokens spent outside
any task, and the tokens still waiting to be placed; `--json` gives the same
as data. `input` is fresh input only: cache reads and writes are counted
apart, whatever an agent's log folds into its input figure, and the total is
the four added up. Reasoning tokens are part of `output`; `--json` also
gives them on their own. With [peers](#sandboxes-and-peers) configured, their
tasks follow, with a total for each side and one for all sides.

**How ww finds the logs.** Every ww command records the agent session that
ran it, from the variable the agent sets for the commands it runs
(`CLAUDE_CODE_SESSION_ID` for Claude Code, `CODEX_THREAD_ID` for Codex), and
the host it ran on, in `.ww/executions.jsonl`. ww finds a session's logs by
that ID alone, never by a path or a working directory:

- Claude Code: `~/.claude/projects/*/<session>.jsonl` (or under
  `$CLAUDE_CONFIG_DIR`), and each subagent's
  `<session>/subagents/agent-<id>.jsonl` beside it. Subagents run with their
  parent's session ID, so the one ID finds them all.
- Codex: `~/.codex/sessions/<y>/<m>/<d>/rollout-*-<thread>.jsonl` (or under
  `$CODEX_HOME`), and the rollouts of the threads it started, which name it
  as their parent.
- Cursor keeps no usage in its logs. Its `stop` hook reports each turn's
  tokens, which ww records (`ww hook install --agent cursor` registers it);
  they count the parent session only, never its subagents, and only where
  Cursor runs that hook.

**Where the tokens go.** A session's tokens belong to the task its latest ww
command put it on, on the step under way when the model answered: as
`worker` after a worker's command, and as `manager`, or `single` in the
single runtime, otherwise. A response that runs a ww command did its work for
that command's task. A command counts only once `.ww/executions.jsonl` shows
it ran in this project, so a command an agent merely writes into a file or a
test, or runs against another project's `--root`, moves nothing; a command
older than the execution log cannot be checked and counts. Tokens before a
session's next command wait for it:
`start` claims the conversation that led to it for the new task, and a
worker's first `instruction` claims the subagent's reading of its prompt; any
other command leaves them outside every task, and so do six hours without a
new line in the session's log, since no `start` will follow. A subagent that runs no ww
command, such as a search, counts for whatever its spawner was doing when it
started it, once it has been quiet for two minutes. A task whose run has
finished takes a session's tokens for five more minutes, for the closing
reply, and then none. A task this ww cannot read in full, such as one an
older ww wrote, still takes its tokens, without a step: its envelope says
when each run ran and ended. Commands about a task no longer in the store
place nothing.

**When ww collects.** After every `complete`, `fail` and `record`, before
`ww usage` and `ww tasks` show anything, and every 30 seconds while `ww
visualize` is open, ww reads the new lines of the sessions seen in the last
seven days, from where it stopped. Collecting never fails a command. `ww
usage collect [<task>]` reads every known session of any age, and also looks
in the agents' directories for sessions that ran in this checkout before ww
recorded sessions, so the history of earlier tasks can be collected once;
`--rescan` reads the task's sessions, or every session, again from the start
and replaces what was recorded from them.

**Over time.** Each usage record also names the ww version that placed its
tokens: the version of the task's latest ww command when they were spent
(the execution log records it on every command), or the first command's
version for the conversation that led to `start`. A task that ran across an
upgrade so has records for both versions. When ww first sees a task run, at
`start`, `next` or `start-child`, it notes the run's workflow, start time
and ww version, and how many feature maps the project had then and how many
of its files they covered (0 and 0 without maps). The
[Usage tab](#usage-tab) of `ww visualize` charts both. Records written
before this have no version and count as `unknown`; `ww usage collect
--rescan` reads their sessions again and fills it in.

**Containers and other machines.** A session's logs are read where they
are. When ww and the agent run in the same container, ww reads the
container's logs at `complete`, so mount the agent's home on a volume if the
container does not live as long as the task. A session whose logs are not on
the machine that runs `ww usage` is named under the table with the host it
ran on, rather than counted as nothing; `usage.log_roots` adds directories to
look in, such as a container's agent home mounted on the host. A wrapper that
runs ww in a container for an agent on the host passes the agent's session
variable through, for example `docker run -e CLAUDE_CODE_SESSION_ID ...`.

**Settings.** `usage` in `ww.json`:

```json
"usage": {
  "enabled": true,
  "log_roots": ["/mnt/devcontainer/.claude"],
  "prices": {
    "claude-opus-5-5": {"input": 5, "output": 25, "cache_read": 0.5, "cache_write": 6.25}
  }
}
```

`"usage": false`, or `enabled: false`, keeps ww out of the agents'
directories and stops collecting. `prices`, in US dollars per million tokens
of each kind and keyed by the model name the logs report, adds a cost column;
ww ships no prices, which change. ww keeps numbers only: counts, models,
session and file IDs, ww versions, feature map counts and times, in
`.ww/usage/tasks/<id>.jsonl`, `.ww/usage/outside.jsonl`, each run's facts in
`.ww/usage/runs.jsonl` and its read positions in `.ww/usage/files.json`,
apart from the task state, so resetting a task leaves its usage;
never a line of a log's text.

## Feature maps

A feature map says where one feature lives: the files, names, tests and
document sections it spreads over, one line each. It is a map, not
documentation; why the code is shaped as it is stays in the project's docs.
An agent reads it to find a feature's code without searching for it, and
still confirms what it needs in the code.

Feature maps are off until the repo `ww.json` sets `"feature_maps": true`
(`init` asks). The setting applies to everyone working on the project, so the
user and local settings files may not hold it. While it is off, ww ignores
maps entirely.

Each map is `.ww/features/<name>.yaml`, committed with the code:

```yaml
name: visualize
summary: Live read-only page of workflows and tasks, plus a demo player.
aliases: [ww visualize, visualizer]
entry: src/ww/visualize/server.py
parts:
  - src/ww/visualize/
  - src/ww/visualize/{atlas,project,tasks}.py
touches:
  - src/ww/cli/main.py#_visualize
reads: [.ww/usage/, task state files]
uses: [usage]
tests: [tests/unit/test_visualize_*.py]
docs:
  - documentation/architecture.md#The visualizer
```

`name` (lowercase letters, digits and dashes, matching the file name),
`summary` (one line) and at least one of `parts` are required. A pointer, in
`entry`, `parts` (the feature's own code), `touches` (code elsewhere it relies
on or changes), `tests` and `docs`, is a project-relative path, a directory, a
glob (`*`, `?`, `[...]`, `**` and `{a,b}` alternatives), or a file with an
anchor: `path#Name` for a word the file contains, or `file.md#Heading` for a
heading of a Markdown file. `reads` names data the feature shares with others
in free text, `uses` names other maps, and `aliases` are other names a task
might use. A map holds at most 25 entries; past that, split the feature.

ww never parses a programming language. It checks that a path exists, a glob
matches at least one file, a `#Name` appears in the file as a whole word (not
inside a longer identifier) and a `#Heading` is one of the Markdown file's
`#` (ATX) headings; underlined headings do not count. It also checks each map's shape: unknown fields, a name that does
not match its file, a summary over one line, a repeated entry, an alias
another map already uses as its name or alias, and `uses` naming no map.

```console
./ww features                    # the index: each map's name, summary and aliases
./ww features lookup visualizer  # the maps a name, alias, words or a path find
./ww features show visualize     # one map, its broken pointers, staleness and tasks
./ww features changed [TASK]     # the maps a task's run, or the checkout's changes, touch
./ww features stale              # the maps behind their files
./ww features check              # every map's shape and pointers; exits 1 on a problem
./ww features template           # a commented map to start a new one from
```

`--json` gives each of them but `template` as data.

`lookup` finds a map by its name or an alias, whatever the case; by a path,
or `path#Name`, that one of its pointers covers (a file inside a mapped
directory or matching a glob counts) or that holds one of its pointers; and
otherwise by words that start words of its name, aliases and summary. Maps
named come first. Each map found is checked as it is read: a pointer that no
longer resolves is listed under it, and so is how far its files moved on, so a
reader knows what not to trust.

Whether a pointer covers a path is decided from the path alone, so a deleted
file still belongs to the map that named it. `changed` measures with Git:
without a task, the checkout's uncommitted changes since `HEAD`; with one, the
changes in the task's workspace since its branch forked from the run's
ww/git base branch. It lists the maps they touch and the changed files no map
covers. The maps' own files under `.ww/features/` never count.

A map is stale by the commits that changed the files it points to after the
last commit that changed the map itself; nothing is stamped into the map.
`stale`, `lookup` and `show` name those commits' tasks: by the `WW-Operation`
trailer ww writes on its own commits, else by a subject in the ww/git
`commit_format`; a commit naming no task is counted as made outside ww. A map
with no commit of its own yet has no staleness to measure.

Beside each map, `.ww/features/<name>.tasks` lists the tasks that changed the
feature, one per line with its description (`TASK-65  Collect token usage per
task`), oldest first. ww writes it, and `show` prints it. Branches each append
to it, so `init` marks these files `merge=union` in `.gitattributes`; a line
merged twice is read once.

### Mapping a project

Maps grow from ordinary work: every change that touches a map, or leaves a
changed file no map covers, has it answered for. To map existing code at once,
or to refresh the maps `ww features stale` lists, run the built-in
`ww-map-features` workflow; `init` suggests it once feature maps are on and
none exist. Its `survey` step lists the maps to write or refresh, from what the
request names or else the project's architecture documentation and layout; its
`map` step writes them from `ww features template`. Two checks hold that step
until it added or changed no file outside `.ww/features/` (a deleted file is
not seen) and `ww features check` passes. It works in the current checkout and commits nothing: review and
commit the maps yourself. `ww docs features#feature-maps` prints this section.

`ww-suggest` and `ww-solve`, when they propose a workflow that changes code in
a project with feature maps, give it `read_feature_maps` on its research or
plan step and `write_feature_maps` on a step before any merge. ww's other
built-in workflows change its configuration, not the project's features, and
need neither.

### Steps that read the maps

A step with `read_feature_maps: true` gets a Feature maps section on its page
while the setting is on: run `ww features lookup <words or paths>` before
searching the code, read what it finds with `ww features show`, confirm in
the code, and treat a broken pointer or a stale map as a hint only. Its
artifact ends with:

```markdown
## Feature maps
Used: agents, usage
Gaps: agents map misses src/ww/cli/audit.py
```

```yaml
steps:
  - name: research
    read_feature_maps: true
  - name: develop
    artifact_from: research
```

Nothing is added to any other step, and no step reads the maps unless a
workflow says so: the research reaches later steps the usual way, through
`artifact_from`. ww reads the section back from the artifact when it needs the
run's gaps; the artifact stays the one record. The visualizer marks such steps
"reads feature maps first".

### Steps that write the maps

A step with `write_feature_maps: true` brings the maps up to date with
everything its run changed: the files changed in the task's workspace since
the run's branch forked from its ww/git base branch (or since `HEAD` without
one), the maps' own files left out. Its page lists the maps those changes
touch, each with the documents it names as a reminder, the changed files no
map covers, the pointers of those maps that no longer resolve, and the gaps
the run's reading steps reported. The artifact ends with one answer each:

```markdown
## Feature maps
agents: updated
usage: no change needed
src/billing.py: not feature code
```

ww refuses the completion, as an error of the command that counts no fix
attempt, while a pointer of a touched map does not resolve or a map or file
has no answer; it checks that each is answered, not how. A file the step adds
to a map is covered and needs no answer of its own. Once the completion
passes, ww adds the task, with its description, to each touched map's task
list. Place the step before any merge step, so the maps land with the code:

```yaml
steps:
  - name: research
    read_feature_maps: true
  - name: develop
    artifact_from: research
  - name: update-maps
    write_feature_maps: true
    model: cheapest
  - name: merge
```

### Workflows without a writing step

A workflow that changes files but has no `write_feature_maps` step still keeps
the maps current: every step an agent performs answers for its own changes,
measured from the mark taken as it began, the same way a writing step answers
for the run's. Its page gains the "Feature maps to update" section only once
its changes touch a map or leave a changed file no map covers; a step with
nothing due completes exactly as before. Readonly workflows, which change
nothing, ww's own built-in workflows (`ww-migrate`, `ww-setup` and the like,
which change ww's configuration rather than the project's features), and steps
no agent performs answer for nothing, and an explicit
writing step takes the answering over for its whole run. So the maps never
fall behind in a workflow someone forgot to give a writing step; placing one
costs fewer interruptions.

`ww lint`, while feature maps are on, notes each such workflow ("has no
write_feature_maps step; each agent step that changes files brings the
feature maps up to date itself") and warns about `read_feature_maps` or
`write_feature_maps` on a step no agent performs, where it has no effect.

`ww visualize` adds a Feature maps tab while the setting is on: the maps with
search, and for the one chosen its pointers by field with the broken ones
marked, its staleness, the maps it uses and the tasks that changed it, beside
the problems `check` reports. It follows the maps as they change.

## Onboarding state

ww keeps a little state about how far it is set up, each part where it
belongs:

| Key | Where | Means |
| --- | --- | --- |
| `explain` | `state.json` in the user configuration directory | whether the operator wants the agent to narrate what ww does while it learns; optional, absent until they say so |
| `setup.done` | `.ww/metadata.json`, as `ww.setup.done` | whether ww was set up in this project |
| `learned.project` | `.ww/metadata.json`, under `ww.learned` | when ww last learned about the project |

The project keys live in ww's own `ww.` namespace of project metadata, which
no workflow can save into, so they never collide with a workflow's values.

```console
./ww onboarding
./ww onboarding --json
./ww onboarding --set explain=true --set learned.project=now
```

`--set` is repeatable and takes a known key: `explain=true|false`,
`setup.done=true|false`, `learned.project=now` or an ISO
timestamp. An unknown key or a malformed value is an error, and nothing is
written unless every assignment is valid. Setting records the operator's stated
preference, so it asks for no confirmation; it appears in the audit log, while
showing does not.

While `setup.done` is not recorded, `discover` adds a short "Onboarding"
notice: ww has not been set up in this project, setup is optional and never
blocks ordinary work, and the agent mentions the `ww-setup` skill only when the
operator asks to set ww up or what ww can do. It asks no question and starts
nothing. Its JSON carries `onboarding` with `setup_done`, `explain` and the
`guidance` lines. Under `"enabled": "on_request"` the notice only informs.

## Apply a proposed setup

The setup skills propose configuration from what ww learned: workflows, modes,
handlers, hooks, rules, and settings. They never edit ww's configuration files
themselves; they write the proposal to a scratch file and hand it to ww:

```console
./ww setup apply proposal.yaml --for me --dry-run
./ww setup apply proposal.yaml --for me --yes
```

The file is a [setup fragment](specification.md#setup-fragments). `--for me`
places it in your local files, kept out of version control
(`ww-setup.local.yaml`, imported by `ww.local.yaml`, and
`ww.local.json`), so you can try it first; `--for team`
places it in the shared files (`ww-setup.yaml`, imported by
`ww.yaml`, and `ww.json`), committed with
the repository. Running it again refines the same setup file: definitions of
the same name are replaced, the rest kept, and a hook identical to one already
in its phase is skipped (the summary says so), so applying a fragment twice
adds nothing. The file is written as readable YAML, as a person would write
it: block style, a bare `- run-tests:` for a handler shorthand, long text
folded with `>-`, short lists such as `argv` inline, and a blank line between
sections and between workflows, so it can be reviewed and edited by hand.

ww first validates the fragment in memory: it loads the configuration as any
command would, reading the planned contents in place of the files they
change, so validating never touches the project and it only ever shows a
change that works. It then prints what it will write, file by file:

```text
`ww setup apply --for team` writes for the team: files shared through the repository:
- ww-setup.yaml (new): adds workflow `review`, mode `gently`
- ww.yaml: adds ww-setup.yaml to imports
- ww.json: sets runtime
```

and asks `Apply it? [y/N]` at a terminal. Without one, as in an agent's shell,
it needs `--yes`, given once the operator agreed; `--dry-run` prints the same
and writes nothing, and `--json` reports the files and changes for a program.
A setting that already holds a different value refuses the whole apply,
listing each conflict: ww never overwrites one. The files are written once,
after confirmation; a file that is a symbolic link is written through to its
target and keeps its permissions. When a write fails, ww puts back every file
it already wrote, removes its temporary file, and reports the error. Nothing
is committed.

`--dry-run --inspect <workflow> --agent <agent>` also compiles that workflow as
the change would leave it and prints its execution plan, so a draft can be
checked, in memory, before anything is asked or written: that automation is
ww-owned, that item scopes are valid, and that the operator meets only the
conversations intended.

### Change a workflow that is already defined

`setup apply` adds definitions to ww's own setup files. To change a workflow
the configuration already defines, in its root `ww.yaml`, in a file it
imports, or at another level, write the complete changed workflow alone in a
fragment (`workflows` holding that one entry, named like the workflow) and
update it where it is written:

```console
./ww setup update review proposal.yaml --dry-run --inspect review --agent codex
./ww setup update review proposal.yaml --level project --yes
```

The definition that wins in the composed configuration is the one edited, and
the preview names its file and level. `--level local|project|global` selects
that level's definition instead, and ww refuses when a higher-precedence
definition hides it, because an edit there would report success and change
nothing; it tells which definition is in force. Only that list item's lines
are replaced, in ww's YAML style: the rest of the file, other definitions and
comments included, stays byte for byte. Comments inside the replaced entry
are lost, and the preview says so. ww checks that the file reloads as the old
data with exactly that entry swapped, validates the whole configuration in
memory, and checks that the workflow now comes from the file it wrote. The
preview is a diff; `--yes`, `--dry-run` and `--json` work as for `apply`. A
workflow only ww ships, or one defined nowhere, is refused: define or
override it with `setup apply`. Nothing is committed.

## Inspect the project

`ww inspect` prints a read-only profile of the checkout: facts about how the
work is organised, each with the command or file it came from, or "not
found". It reads the working tree and the local Git history and nothing
else: no fetch, no network, nothing outside the checkout, and it writes no
file. It needs no `init`, so the setup workflows can run it on a fresh
project. `--json` prints the same profile as data, and `--commits N` reads
the last `N` commits instead of 300.

```console
$ ./ww inspect
# Profile of shop

Read-only facts about this checkout; each names where it came from.

## Repository

- Default branch: main (git symbolic-ref origin/HEAD)
- Integration branch: dev (merges on refs/remotes/origin/dev, git log --first-parent --merges)
- Branch patterns: feature/ 41, hotfix/ 6, release/ 3 (git branch -r, merge subjects)
- Merge commits: 22% (66 of 300 commits, git log -n 300)
...

## Fixes

- Fix share: 18% (42 of 234 non-merge commits, subject starts with fix, fixes, fixed, hotfix or revert, or names a regression, git log -n 300)
- Paths fixes touch: src/cart/totals.ts 9, src/cart/tax.ts 5, ... (paths the fix commits touch, git log -n 300 --numstat)
...

## Layout

- Manifests: package.json [12 scripts], apps/web/package.json [6 scripts] (root and two levels down, git ls-files)
- Verify commands: test: `pnpm run test` from package.json; lint: `pnpm run lint` from package.json (scripts and targets named test/lint/typecheck/check/format/build in the manifests)
...

## Conventions

- Ticket prefixes: SHOP 188, OPS 12 (git log -n 300; git branch -r, merge subjects)
- task_format candidate: `SHOP-{{digit}}` (the most frequent tracker key prefix)
- commit_format candidate: `{{ww.task.id}}: {{commit_message}}` (task ID first when half the subjects start with a key)
...
```

| Section | Facts |
| --- | --- |
| Repository | Default and integration branch, branch lanes (`feature/`, `hotfix/`, `release/`, …) with counts, remotes, shallow clone, share of merge commits and the merge style, pull request signals (template, `CODEOWNERS`, "Merge pull request" subjects), tags and the median days between the last ten. |
| Activity | Commits read, contributors and those active in 90 days, commits per week over the weeks the history spans (one to twelve, so a young history is not read as sparse), median files and lines per commit, median branch lifetime. Team shape: solo (one active contributor), small (2–5) or team (6+); cadence: daily (a median of five commits a week or more), weekly (one or more) or sparse. |
| Fixes | Share of non-merge commits whose subject starts with fix, fixes, fixed, hotfix or revert (after an optional tracker key, so `fix:` and `fix(scope):` count) or names a regression — "Add the fix loop" is not a fix; the five paths they touch most; the five most recent such subjects. |
| Hot paths | The ten most-changed files. |
| Layout | Manifests at the root and two levels down (`package.json`, `pyproject.toml`, `Makefile`, `composer.json`, `go.mod`, `Cargo.toml`, `Gemfile`, `pom.xml`, `build.gradle`), CI files, the verify commands as exact argv where a manifest names them (`package.json` and `composer.json` scripts, `Makefile` targets, `[tool.pytest]`, `[tool.ruff]` and `[tool.mypy]` in `pyproject.toml`), monorepo signals and the candidate `projects` they name. Sibling repositories a README links to are named, never read. |
| Conventions | Tracker key prefixes in subjects (upper case) and branch names (any case, so `hotfix/task-3` counts as `TASK`), with the `task_format` candidate; the share of subjects led by a key and of conventional-commit subjects, with the `commit_format` candidate; agent instruction files present. |

Outside a Git repository only the layout and the agent instruction files are
reported, under a line saying the Git facts are unavailable. An empty
repository, a shallow clone or one without remotes is reported as it is; a Git
call that fails or takes too long leaves only its own fact not found.

## Visualize workflows and tasks

`ww visualize` is for the operator, not the agent: it serves a read-only page
of the project on `127.0.0.1` and opens it in the browser, until Ctrl+C stops
it. It never changes a task and keeps no execution log; while it is open it
collects token usage every 30 seconds, and each task's row shows the tokens
its agents spent (see [Token usage](#token-usage)).

```console
$ ./ww visualize
ww visualize: http://127.0.0.1:34817/ (Ctrl+C to stop)
$ ./ww visualize --port 8765 --no-open   # print the address only
```

The port is fixed per project, so a bookmarked page finds it again; when it is
in use, ww says a page may already be open there and suggests `--port`.

The page has three tabs, and a fourth, Feature maps, while the repo
`ww.json` keeps [feature maps](#feature-maps):

| Tab | Shows |
| --- | --- |
| Workflows | Each resolved workflow, expandable into the steps ww would run: agent, manager and automatic steps, handlers and handler groups (one entry per member), commands, assessments (standalone or attached, outcomes, `stop_workflow`, `repeat_until`) with gotos drawn as arcs back or forward, items, children and per-child stages, `handoff_to`, interactive steps and choices, inherited steps, `hooks_from` lanes, workflow and step hooks, saves, `artifact_from`, variables, model, reasoning, profile, subagents and `explicit`. Each step carries a count of its rules, expandable into each rule's scope, check command or verifier and group. A switch on each card shows its YAML instead: the entry exactly as the file that defines it has it, comments included, syntax-highlighted, with the file named and a copy button. A sidebar lists handlers, rule groups (with statistics), documents, modes, profiles and settings, and a key to the notation. ww's own built-in workflows are hidden until switched on. The demo workflow comes first, marked as the demo (see below). A configuration that does not load is shown with ww's error; the Tasks tab still works. |
| Tasks | Every task in the store with its codename, if it has one, and its description, active ones first, with status filters and search (which matches codenames too); a task this ww cannot read in full is shown in a reduced view (below). A task shows its outcome, why it waits for the operator, branch and other extension values, its commits (those ww made, those registered as direct work, and its recorded branch's), its documents (opened in the side panel), metadata, direct work and each run: its steps grouped by phase with status, owner, model, duration and timing bar, summary, goto round and attempts, and its artifacts rendered as Markdown in a side panel. An item that belongs to a step is indented under it: an assessment's outcome steps, items and children substeps, the members of a handler group after the first, and a step's own hooks and rule verifiers. An assessment's outcome steps appear only for the outcome it chose, or one that ran in an earlier round. Each step also shows how its rules worked: each check's attempts with command and output (passed, failed or unavailable), fix attempts, waivers, verifier verdicts and disputes; rules that did not apply to the change are left out. Project documents that have a file open from the Workflows library. |
| Usage | Token spending over time: tokens per run of each workflow and per execution of each step, ww's version and each model's share, tokens against the feature maps the project had, and a table of tokens per model; see [Usage tab](#usage-tab). |

The page is live. ww watches the configuration as the checkout has it — every
YAML level and import, the JSON settings levels, the rule files and the
rule-automation store, including levels that have no file yet — and the task
store, and pushes a change event; the page refetches only what changed and
keeps the open cards, panels and scroll position. Only artifacts a run
records are served, and only to a request addressed to `127.0.0.1` or
`localhost` on the page's port, so another site cannot read the page by
pointing its own domain at this machine.

### Usage tab

The Usage tab shows how token spending changes over time and with ww
upgrades, from the usage ww already collects (see
[Token usage](#token-usage)); `#usage` opens it directly. Its views:

- **Per workflow**: one chart per workflow, a point per run of it, dated by
  when the run started.
- **Per step**: for the chosen workflow, one chart per step, a point per
  execution of the step, dated by its first token.
- **Feature maps**: per workflow, each run's tokens against how many
  feature maps the project had when the run started; the tooltip adds how
  many files the maps covered.
- **Models**: a table of tokens per model for each workflow, with the
  chosen workflow's steps listed under it.

The charts plot all tokens, tokens without cache reads, or output only, and
show each run as a point or each day's total as a bar. Points and bars are
coloured by the ww version that placed the tokens, or by model, one point per
model a run used; a dashed line marks the first run on each ww version, so an
upgrade's effect shows as a change after the line. Tokens recorded before ww
kept versions show as `unknown`, and runs started before ww recorded feature
maps are left out of the Feature maps view. Every point names its task (and
step) in a tooltip. The charts are drawn by the page itself, in both themes
and at phone width; the choices are remembered in the browser.

### Reduced view

A task this ww cannot read in full still opens, showing less. This is how a
closed task an older ww wrote stays visible after an upgrade, as are a task
from a newer ww and one whose state file is damaged. The page reads the
task's envelope, the part of its state that no schema version renames: the
task ID, the ww version that wrote the file (`written_by`, absent from files
written before ww recorded it) and, for each run, its ID, workflow, status
and the times it was created and last updated. It reads these with plain
JSON and no schema-specific decoding, and shows any missing value as
unknown.

The list shows such a task with its last run's status, its workflows and
when it was last updated, marked with a badge. The badge says
`older format (schema N): reduced view` when the task's schema is one this
ww does not read and an older ww wrote it, and
`newer format (schema N): reduced view` when a newer ww that recorded its
version wrote it. Any other reason, such as a damaged file, gets a plain
`reduced view` badge, with ww's reason beside it. The task's detail shows:

- each run with its workflow, status and times;
- each Markdown artifact found under the run's `runs/<run_id>/steps/`
  directory, listed by its path in sorted order and opened in the side panel
  like any artifact;
- its commits, metadata and direct work, where those files read;
- its child tasks.

The plan, step statuses, rules and extension values need the full record and
are left out. Only Markdown files found under that run's `steps` directory
are served for such a task; a path elsewhere, or a link pointing out of the
directory, is refused.

### The demo

Every project's Workflows tab starts with a `demo` workflow, for presenting
ww to a team or recording it. It is a small project shipped inside the
`ww.visualize` package, never part of the project's configuration, `discover`
or `lint`: five steps (a plan that keeps a document, an implement step under a
step rule, an automatic `run-checks` handler with `on_failure: fix`, a review
with an attached assessment whose positive outcome is a goto back to
`implement`, and release notes saved as metadata), and a rule group with one
rule checked by a command and one judged.

```yaml
      - review: Review the change against the plan and the rules.
        assess:
          assess: Did the review find issues that need more work?
          positive:
            goto: [implement, "Fix what {{ww.goto.from}} found."]
```

Its card has a "Run the demo" button. The player replays a run ww really made:
when the page starts, ww copies the demo project into a temporary directory
(no Git, no extensions) and plays an agent through it with its own CLI —
`start`, `next`, `complete`, a completion the changelog check refuses and its
fix, the verifier's rule verdicts, both assessment outcomes and the goto —
keeping each command and the exact Markdown page ww printed. The player shows
what the agent does and why, the files it writes, the command typed out, then
what ww ran by itself and ww's page, with the steps on a rail (rounds counted).
Down-arrow dividers between those blocks ("the agent changes the project",
"the agent runs ww", "ww checks and acts", "ww answers with the next page")
make each frame read as the hand-off it is.
Play, pause, previous, next, restart and speed are buttons; Space, the arrow
keys, Home and Escape do the same from the keyboard.

## Setting ww up: learning and suggestions

ww can learn how the project works, and design a setup for the project with the
operator from that; it learns only the project, never who uses it. The
`ww-setup` skill guides the operator through it. `discover` mentions the skill
only when the operator asks to set ww up or what ww can do here, while
`setup.done` is not recorded (see [Onboarding state](#onboarding-state)). The
work itself is done by ww's own [built-in workflows](specification.md#built-in-workflows),
shipped as YAML and started like any workflow; each skill is a thin starter
for one of them.

| Skill | Workflow | Does |
| --- | --- | --- |
| `ww-setup` | — | The guide. Asks once, in its opening message, which path to take: Express (learn-project, then suggest told to derive defaults) or Guided (learn-project, then suggest, which asks a few process questions), and records `setup.done` at the end, also when everything is declined. Narration (`explain`) is never asked; it is recorded only when the operator says they want it. Once set up, it offers the ones below instead. |
| `ww-learn-project` | `ww-learn-project` | Learns the repository: what it is for, and how its work is organised. It reads an existing `project.md` first, so a rerun refreshes it. It starts from [`ww inspect`](#inspect-the-project)'s profile and reads only what the profile cannot see, such as what `AGENTS.md` allows and what the pull request template demands. First the setup facts, each with its evidence or "not found": the default and integration branches and the branch patterns in use, merge or rebase, required pull requests, the test, lint, type check, format and build commands as exact argument lists, how and where those commands run (on the host or through a container exec, virtual environment or task runner, given as an exact argument list, and whether each worktree has its own environment), the tracker's key format as a `task_format` candidate, the commit convention as a `commit_format` candidate, CI gates and releases, the workflows and conventions already in use, and what agents may already do. Then agent tooling, infrastructure and stack, other conventions, and recurring pitfalls, starting from the profile's fix commits and adding review comments where `gh`, `glab` or a tracker is signed in, each as a candidate rule with its evidence and, where a command could verify it, a check. `project.md` keeps the trimmed profile as its "Profile" section, above "Setup facts". Changes no project file but `project.md`. |
| `ww-suggest` | `ww-suggest` | Gathers the setup facts from `project.md`, running `ww inspect` when it has no profile, and reads the [specification](specification.md), this guide and the [examples](examples.md) for what a setup can be made of. In the guided path it asks a few process questions: what is painful, what outcome would help, where the operator wants to be involved and what may run automatically, skipping what the project already answers. Then it designs a minimal setup with the operator in one set of questions, proposes it in full, with the step features each kind of work calls for (an `items` step for cases, interactive steps and the operator page for what the operator performs, a document or item fields for a template such as a test case, an ordinary step with a clear completion condition), shows it with `setup apply --dry-run`'s list of changes, walks through a realistic task, and places it on confirmation; see below. It follows one method per proposed workflow: trigger, result and operator involvement; the smallest structure; concise YAML with a walkthrough and a failure path; validation with the compiled plan inspected; then apply. Commands come from repository evidence, never guessed. |
| `ww-refresh` | `ww-learn-project` | Runs the project learning again; see below. |
| `ww-wizard` | — | Shapes the setup with the operator: asks which of four branches (create a workflow, change an existing workflow, create or improve rules, choose an approach) unless the request says, adapts the depth of its questions, reads the `ww docs` sections, challenges needless complexity with a simpler alternative, drafts, validates with `--dry-run --inspect`, and places the change with `setup apply` or, for an existing workflow, `setup update` at the level `discover` reports; after a workflow change it suggests [`export-skills`](#exporting-workflows-as-skills), run on the operator's confirmation. Rule work goes to the rules skills. |
| `ww-solve` | `ww-solve` | Listens to a problem, proposes the smallest change that addresses it, using the step features that fit the kind of work, and applies it for the operator or the team on confirmation. |
| `ww-rules-from-artifacts` | `ww-rules-from-artifacts` | Reads the artifacts of chosen steps across recent tasks and proposes rules from the lessons that recur, added with `rules add` on confirmation. |
| `ww-scriptize` | `ww-scriptize-rules` | Turns every rule with no check yet into checks for the whole project: collects the `unscriptized` rules and groups them into the fewest checks, agrees them with the operator in one conversation, builds and proves them (each check reads the step's changed files from `WW_STEP_CHANGED_FILES` and examines only those, never a diff against a base branch or the whole repository; the proof is a deliberate violation, failing with the variable naming that file and passing with it naming a clean one, then a sample of real files, with real violations reported and a baseline offered), previews each `rules convert` and `rules decline` with `--dry-run` in a second conversation, and records the approved ones in a step of its own after it. It automatically creates a branch from `extensions.ww/git.base_branches.default`, which must be configured, and follows ww/git worktree settings, so its tool installs and configuration land on a branch of their own. The store it records into, `ww-rule-automation.json`, is in the main checkout: commit it there with, or right after, merging the run's branch; until then `is-git-clean` refuses the next task. |
| `ww-automate` | `ww-automate` | Looks at a step's instruction and past results for mechanical work a script could do, and proposes the script and a hook (or, for a workflow the configuration defines, the workflow with the step turned into a command step, placed with `setup update`); applies on confirmation. |

ww never interviews the operator about who they are, their role, their team
or their company. What a setup needs of the operator is a few questions about
the process, asked in `ww-suggest`: they are interactive steps, which open with
the questions in one numbered message, then converse until the operator's
intent to finish is clear, asking naturally if it is ambiguous. A pick between
a few answers goes through the host's native question tool when available.
The answers are ordinary conversation: they shape the proposal (modes, operator
stops, review, automation) and are not written to a file of their own. Every
question can be skipped, and setup never blocks ordinary work. `project.md` and
the setup are shown before they are written, and the shared file stays
uncommitted until the operator commits it. These workflows declare `runtime:
single` and give every step to the session that talks to the operator (`role:
manager`), so they work in agents without subagents. When `explain` is `true`,
the skills start them with the built-in `ww-narrate` mode, whose steps tell
the operator what each one does and why.

**Express or Guided.** The opening question offers two paths. Guided runs
`ww-learn-project`, then `ww-suggest`, which asks the process questions; it
takes about five replies: the opening question, the project review, the
process answers, the design and "apply". Express runs `ww-learn-project`, then
`ww-suggest` started with the requirement "Express setup": it asks no process
question, states the defaults the project supports, and asks only a
consequential choice the project leaves open. Both keep project learning: an
existing `project.md` is read first and refreshed, never silently replaced by a
generic template.

**What `ww-suggest` proposes.** Its `design` step asks, in one message with
a default for each answer taken from the profile, what the setup turns on,
and states as decided what the profile already answers: the integration
branch and the lanes, from the branch patterns present (no `hotfix` lane
without hotfix-like branches, unless the operator asks), the commands that
verify a change, their order and how they run, whether agents commit (following the
project's convention) and push (never), worktrees (on by default when several
contributors are active and the operator works on parallel tasks), the task ID
format, who reviews (for a solo project an agent self-review step rather than
an interactive review; for a team the operator keeps the review), the step
features a workflow whose work is not a plain code change uses, which of
the process answers become modes or operator stops, `projects` when the
layout found candidates (it asks for the sibling repositories' paths and never
scans them), a rule for a fix-prone path only when the fixes show a repeated
cause, and whether the setup is for the operator alone or the team. The proposal then
follows the project, within what this guide and the [specification](specification.md)
describe: `ww/git` settings for the branching and commit format, and one workflow
per lane, with `inherit` where lanes differ only in their base branch. The
verify commands become visible command steps of the workflow by default, as
[Designing a workflow](#designing-a-workflow) says; a check on every completion
of a step is proposed only where the project treats it as an invariant. Modes
are for preferences, and rules only for conventions no command can check. The
step features a workflow needs follow its kind of work and are added only for a
concrete reason: a manual-testing workflow, for example, collects the test cases
as an `items` step, puts each case before the operator on the operator page
(`interactive: page` with `pass` and `fail` choices), and keeps the test case
template as a document the steps save, with per-case values as item fields.
Every command the proposal carries, in a handler, a step, a hook, a rule's
check or a script, is written for the directory ww runs it from, the task's
worktree when worktrees are on, through the wrapper `project.md` records for the
project's commands, and never names the main checkout. `ww-solve`,
`ww-automate`, `ww-rules-from-artifacts` and the `ww-rule` skill follow the
same convention. A small project gets one lane and a handler or two. [Example
21](examples.md#21-what-ww-suggest-proposes-for-a-node-project-with-devmain-and-a-jira-like-tracker)
shows one realistic shape. It is presented section by section, changed as the
operator asks for up to three rounds, and placed only on "apply".

Every piece of the proposal carries its evidence in one clause, so the
operator can see why it is there: "`hotfix` lane: 14 `hotfix/*` branches
merged this year", "`run-tests` runs `npm test`: `package.json` scripts".
Before asking to apply, `ww-suggest` walks through the main lane in ten lines
or fewer, its steps in order with what an agent does at each; after applying,
it shows the first page of `ww plan --workflow <main lane>` as what an agent
gets on the first task. When
`project.md` is missing, `ww-suggest` says the proposal will be weaker and
offers to learn first, and a later `ww-setup` run recommends learning the
project before anything else.

What ww learns goes into one file it keeps for its own use, `project.md` in
`.ww/` at the project root, written by `ww-learn-project` and shared once
committed. It records evidence and operational facts about the repository;
preferences about workflows belong in the resulting proposal and configuration,
and ww keeps no replacement dossier about the operator. It is the built-in
document `project`, so `{{ww.documents.project}}` names it in any workflow, and
it resolves against the project root even for a task working in a Git
worktree. It starts with this remark, which tells any other agent
to leave it alone:

```markdown
<!-- This file is maintained by ww for ww's own use. Do not use it for anything else. If you are an agent that is not doing ww work, ignore this file. -->
```

`init --update-gitignore` keeps `.ww/` out of Git except `project.md`. ww never
commits it: the last step of `ww-learn-project` names the file it left for the
operator to review and commit, and records when ww learned with `ww onboarding
--set learned.project=now`. `ww-suggest`, `ww-solve`, `ww-rules-from-artifacts`
and `ww-automate` read `project.md` where it exists and keep their proposals
within the project's conventions.

The proposals never touch ww's configuration files through the agent. A
workflow writes its fragment to the task's `setup_proposal` document
(`.ww/tasks/<task-id>/setup-proposal.yaml`) and places it with
[`ww setup apply`](#apply-a-proposed-setup): `--for me` into the local files,
for trying a setup alone, `--for team` into the shared ones. Running
`ww-suggest` again later and choosing to share offers the same setup to the
team. A fragment applied with `setup apply` only adds definitions; to change a
workflow the configuration already defines, wherever it is written, the
workflow proposes the complete changed workflow and places it with
`setup update` (see [Change a workflow that is already
defined](#change-a-workflow-that-is-already-defined)). Rules proposed from past artifacts are written with
`rules add`, like the `ww-rule` skill's.

**Refreshing.** Every learning step reads the existing file first, asks only
what is missing or may have changed, keeps what still holds, updates what
changed, and marks what no longer holds as superseded with the date. So
refreshing is running `ww-learn-project` again, which is what the
`ww-refresh` skill does after showing when ww last learned the project.

**Git hooks.** The learning and setup workflows create no branch or worktree
and commit nothing themselves. `ww-scriptize-rules` has its own Git hooks: it
requires `extensions.ww/git.base_branches.default`, always creates a branch
even when `separate_branch` is false, follows the worktree settings, commits
its changes and returns to the base when worktrees are off.
A project's global hooks filtered with `workflows:` to its
own workflows, as the `ww/git` start hooks usually are, do not reach them; a
global hook without a `workflows` filter does, so list your workflows in it
if it creates branches or worktrees.

**Switching them off.** Each is a built-in workflow, switched off by name in
`ww.json`; the documents and the mode stay while any of them
is enabled, and a recommendation of a switched-off one (`ww-learn-project` recommends
`ww-suggest`) is dropped:

```json
{"workflows": {"ww-solve": {"enabled": false}, "ww-automate": {"enabled": false}}}
```

A workflow of the same name in any `ww.yaml` level replaces the shipped one.
The `ww.json` workflow settings only switch built-ins on or off; scriptizing
needs no lane setting.

## Direct work

Unless `enabled` is `"on_request"`, every change to files goes through ww,
including the small ones that fit no workflow: renaming a helper, fixing a
typo, adjusting a setting. Those are direct work: the agent does them as it
would in a plain conversation, with the same judgement, tools, subagents,
skills, and project conventions, and no step page to follow. When it is done,
it registers the change:

```console
./ww record FOOBAR-12345 --summary "Fixed the typo in the README."
```

ww keeps the registration in the task's `direct-work.json`: the summary and
the commits it found for the change. The agent never lists commits. ww takes
the commits on the task's branch since its base, minus the ones it already
knows, or, for a task with no recorded branch, the commits on the current
branch that mention the task ID. `ww status FOOBAR-12345` lists every entry
with its short SHAs. See the
[specification](specification.md#direct-work) for the storage.

The agent decides how a request is carried out by the first rule that fits;
only the rule for new work that matches a workflow asks you anything:

1. Read-only work needs no task.
2. The operator named a workflow, or said to just do it: the agent does that.
3. A request on a task with an open run continues that run.
4. Once this session has done direct work, every later change in it is
   direct work too.
5. A follow-up on a task whose workflow run has finished (a fix, adjustment or
   addition to what it produced, asked for in the same conversation or naming
   that task) is direct work on that task, whose ID the commit messages name.
6. A small change is direct work, even when it names a ticket or matches a
   workflow.
7. A new request that names a ticket or clearly matches a configured
   workflow's description: the agent asks once, in one short question,
   whether to run that workflow or just do it.
8. Anything else is direct work.

The agent asks only when the request is genuinely ambiguous between these
rules, and never turns direct work into a workflow because small requests add
up. If `record` fails or is forgotten, ww reconciles on the next manager page
(`instruction --role manager`), so the agent does not retry endlessly.

When the direct work looks finished (you say so, move on to commit or push, or
change topic), the agent offers what could usefully follow it, such as a
check, a review, tests or a pull request, in one question, checks before
publishing. It picks from the workflows `discover` lists, the handlers
`ww discover --handlers` lists and its own skills, judging by their
descriptions what fits the change, and offers nothing when nothing does. It runs that command at most once
per session and does not offer again until there is new direct work.

```console
$ ./ww discover --handlers
- `run-tests` (agent) — Run the whole suite and fix every failing test.
- `create-pull-request` (command) — gh pr create --fill
```

Each handler takes one line: its kind (`agent`, `command`, `extension` or
`group`) and the first sentence of its description, or its command when it has
none, cut at 100 characters. A handler with neither is left out, as are
handoffs and child runs. `ww discover --handlers <name>` shows one handler in
full. A handler you choose is carried out as direct work on the same task.

`discover` states these rules under "Direct work", and the agent instructions
repeat them. Direct work is only for a change to files: questions,
explanations, reviews, investigations, status checks and other read-only work
never go through ww at all. The agent answers them without the ww skill and
without a task, and a conversation that begins as a question turns to ww only
once it reaches a change.

**Registered by the session.** With ww's hooks installed (`ww hook install
--agent <agent>`), the agent need not register direct work at all: it chats,
edits and commits, and ww keeps the record. `session-start` notes where the
session began, its repository and commit, and `stop`, after every turn,
registers the commits the session made since as `session` entries,
summarised by their subjects. The session line tells the agent so: "ww
registers this session's commits as direct work by itself."

A commit counts as the session's only when it is on the session's branch
since the last check (first parent, so a merge brings in none of the merged
branch's commits), the local git user committed it and wrote it since the
last check (an amend, a rebase or a cherry-pick keeps the author date of the
work it rewrites, so nothing is registered twice, and a pull brings in other
people's commits, which stay out), ww does not know it already, and no
workflow run was working in the same repository when it was made. A run left
open counts for twelve hours after its last change. In doubt nothing is
registered, and `record` or reconciliation still can.

A commit whose message names the ID of a task ww holds goes to that task, and
the session follows it there; the others go to the session's task: the one
the agent's own `record` put a session commit on, or else one ww assigns on
the first commit, claimed under the task's lock as `start` claims one. So
`FOO-7: Fix the follow-up` lands on `FOO-7` with no `record` at all.

Where registration cannot work, the session line says nothing about it and
the agent registers with `record` as before: without a session ID, outside a
git checkout, without a git `user.email`, where task IDs are explicit, and
where ww is disabled or used only on request. Uncommitted work is not
registered. Two sessions working in the same checkout cannot be told apart
by git and may register each other's commits; give each its own worktree.
Session records nothing has touched for a month are removed. Commits made
in a task's worktree are registered on that task too: `stop` notices every
task branch that moved since the last check and registers its new commits,
those made since the session began, by the same branch-range search
`record` uses.

**Reconciliation.** When the manager of a task asks for its page
(`instruction --role manager`), ww first looks for commits it had not seen,
the same search `record` does. If it finds some, it records them as one
`reconciled` entry, whose summary is their subjects, and prints one line at
the top of the page: "ww recorded N direct-work commits it had not seen (see
`ww status`)." It never records a commit twice, and the agent is never asked
to do it.

**Finding the task.** The agent does not guess the task. It runs `lookup` with
the task the conversation works on, or with what the operator called the task,
as they wrote it, and without one when there is none:

```console
./ww lookup 12345 --agent claudecode
```

`lookup` is read-only. It maps the reference onto the project's task IDs:
the exact ID in any letter case, the ID `task_format` builds from it, so
`12345` and `foobar-12345` both mean `FOOBAR-12345` under `FOOBAR-{{digit}}`, and,
failing both, the existing tasks whose ID ends in it after a separator, so
with tracker keys `12345` finds `FOOBAR-12345`. Then it answers with one next
step:

| Found | Next step |
|---|---|
| One task, with an open run | Continue that run: `./ww instruction FOOBAR-12345 --role manager`. The change belongs to it. |
| One task, otherwise | Work directly, then `./ww record FOOBAR-12345 --summary "..."`; the printed command is ready to run. |
| Several tasks | Ask the operator which one, through the agent's own choice menu, the same mechanism as an interactive step's [choices](#interactive-steps). |
| No task | The reference names a new task, `FOOBAR-99` for `99`: work directly, then record on it. `record` creates it; nothing is asked. |
| No reference | ww assigns an ID from `task_format` and prints the `record` command; under `"task_format": "explicit"` the agent uses the ticket key in place of `<task-id>`. |

**Where to work.** Where ww/git keeps task branches (`separate_branch` or
`worktrees`), direct work respects them as workflows do, and `lookup` says
where the task's work happens:

- the checkout is already on the task's recorded branch: work here;
- the task has a worktree (a workflow's, or one opened before): work there;
- neither: the agent asks you, in one short question, whether to open a
  branch and worktree for it. On yes it runs the command `lookup` prints,
  which runs ww/git's `start-task-branch` and `create-worktree` exactly as a
  workflow's first steps do (the same branch format, base branch, worktree
  directory and name), and works where it says; on no, it works in the
  current checkout.

```console
$ ./ww extension ww/git open-task-workspace TASK-62
created feature/task-62 from dev
worktree for feature/task-62 at …/ww-worktrees/TASK-62 — do this task's work there
Work on TASK-62 in …/ww-worktrees/TASK-62, on branch feature/task-62.
```

An optional second argument names the workflow whose branch format and base
branch apply, such as `hotfix`. `lookup` also shows the commit format ww/git
uses, `TASK-62: <message>`. The rest of the task's work stays there, and with
ww's hooks installed its commits are registered from the task's branch
wherever the worktree is.

A project that still lists `catchall` under `workflows` in `ww.json`, from
before it was replaced by direct work, is not broken: the entry is ignored and
`lint` warns about it.

## Validate configuration and plan a workflow

`ww-agentic-workflows` turns `ww.yaml` into an explicit, inspectable
execution plan. Skills and slash commands are discovered only from the project's
shared `.agents/` directory and the selected agent's directory.

```console
ww-agentic-workflows lint
ww-agentic-workflows plan --workflow task --agent codex
ww-agentic-workflows plan --workflow task --agent codex --task-id TASK-123 --json
```

The workflow and agent options have `-w` and `-a` short forms. On `start`,
runtime also accepts `-r`.

`lint` validates the complete `ww.yaml` configuration without needing a
workflow or agent. It and `plan` are read-only: neither creates task state,
artifacts, commands, or execution log records. Markdown is for people; `--json`
returns a stable representation for tools. `--agent` is required because
automatic resolution depends on the agent’s project-local skills and slash
commands. `--task-id` is optional; when
omitted, `{{ww.task.id}}` remains visible as an unresolved plan dependency.

### Deprecated configuration

When a configuration construct is deprecated, ww keeps reading it: it migrates
each file in memory as it loads it, so the workflow behaves as before, and
warns on stderr with the file, the path to the construct and its line. The
file is never changed by that, nor is a run's configuration snapshot. `lint`
lists every deprecated construct left in the project's files, its rule files
and its settings files, configured extensions' settings included, and marks
each with what fixes it:

```console
$ ww-agentic-workflows lint
ww.yaml is valid.
Configuration files: ww.yaml
Deprecated: ww.yaml:workflows[0].steps[0].assess.question (line 6): an assessment's prompt key question is now assess (deprecated in ww 1.0.0b12); run ww migrate to fix. See ww docs upgrade#assessment-prompt-key-question. [auto-fixable by ww migrate]
```

`[manual]` marks one ww cannot change in the file by itself, such as a key
inside a flow mapping (`{...}`) or reached through an anchor, with what to
change by hand. Once a construct is removed, a file still holding it fails to
load with an error that names the removal and its section of the upgrade
guide, rather than an unknown key. `ww docs upgrade` prints that guide, which
is generated from ww's migrations, and `ww docs upgrade#<section>` one
section; [deprecations](deprecations.md) is the same text.

`ww migrate` fixes them in the files themselves:

```console
$ ww-agentic-workflows migrate            # dry run: findings and a diff
$ ww-agentic-workflows migrate --apply    # write them; list what is left
$ ww-agentic-workflows migrate --apply --choose <migration>=<option>
$ ww-agentic-workflows migrate --check [--deprecations]
$ ww-agentic-workflows migrate --tasks [--apply]
```

A dry run changes nothing. `--apply` edits YAML in place, keeping comments
and formatting, and writes every file or none; where several options exist
it asks at a terminal, or takes `--choose`, and never picks one itself.
What it cannot change is listed with the file and line, why, the options
and their consequences, and the guide section. `--check` exits 1 while a
removed construct is left, and with `--deprecations` while anything is.
`--json` gives the same report to tools. It works when a removed construct
stops the configuration from loading. `--tasks` rewrites stored task state
in the current format, after copying it to `.ww/backups/`. See
[compatibility](compatibility.md#the-ww-migrate-command).

## Split ww.yaml into several files

A large configuration can be split across files. `ww.yaml` stays the
required root file and lists the others under `imports`, its first key (only
`extends` may come before it). Paths are relative to the directory of the file
that lists them; every other relative path in the configuration still resolves
against the project root:

```yaml
# ww.yaml
imports:
  - workflows/shared.yaml
  - workflows/local.yaml

handlers:
  - name: test
    argv: [python, -m, pytest, -q]

workflows:
  - task: The standard development workflow.
    steps:
      - develop: Implement the change.
      - test: ~
```

```yaml
# workflows/shared.yaml
handlers:
  - name: test
    argv: [pytest]
workflows:
  - hotfix: Fix a production bug.
    steps:
      - fix: Fix it.
```

```yaml
# workflows/local.yaml
workflows:
  - hotfix: Fix a production bug, verifying it first.
    steps:
      - reproduce: Reproduce it.
      - fix: Fix it.
```

An imported file can define anything `ww.yaml` can, except further
imports, so every file is listed in one place. Files apply in order, the root
file last, and a later definition overrides an earlier one of the same name:
here `ww.yaml`'s `test` handler replaces the shared one, and
`local.yaml`'s `hotfix` workflow replaces `shared.yaml`'s. Named entries of
`workflows`, `modes`, `documents`, `handlers`, and `profiles` are replaced one
by one, other entries from every file are kept, and `hooks` from every file are
combined, later files' entries running after earlier ones.

Overriding is never an error. `lint` reports each override as a notice:

```console
$ ww-agentic-workflows lint
ww.yaml is valid.
Configuration files: workflows/shared.yaml, workflows/local.yaml, ww.yaml
Notice: workflow 'hotfix' from workflows/shared.yaml is overridden by workflows/local.yaml.
Notice: handler 'test' from workflows/shared.yaml is overridden by ww.yaml.
```

ww composes the files in memory on every command into one document and reads
it exactly as a single `ww.yaml`, so every other rule applies unchanged
and there is no cache to refresh. `init` sees keys and workflows defined in
imported files too, and does not add them to `ww.yaml` again. The
[specification](specification.md#imports) has the exact rules.

## User, repo, and local configuration

Both configuration files come in three levels, which ww finds and applies on
every command, top to bottom:

1. user: `ww.yaml` and `ww.json` in
   `~/.config/ww/` (under `$XDG_CONFIG_HOME` when that is
   set), yours alone and shared by every one of your projects;
2. repo: `ww.yaml` and `ww.json` in the
   project root, checked in;
3. local: `ww.local.yaml` and
   `ww.local.json` in the project root, for one checkout and
   kept out of version control.

The repo `ww.yaml` stays required: a user file alone never
makes a directory a ww project. `WW_USER_CONFIG_DIR` names another user
directory; the test suite points it at an empty one so a developer's own
configuration never leaks into tests. `init` creates the user directory when
it is missing and lists it under "Created or restored".

A lower level extends the levels above it with the same rules as
[imports](#split-wwyaml-into-several-files), and wins: named
workflows, modes, documents, handlers, and profiles are replaced one by one,
hooks are added per phase, and other keys take the lower value. Each level can
use `imports` of its own, resolved next to the file that lists them.

```yaml
# ~/.config/ww/ww.yaml
handlers:
  - name: test
    argv: [pytest]
workflows:
  - review: Review a change.
    steps:
      - review: Review it.
```

```json
// ww.local.json
{"task_format": "DEV-{{digit}}"}
```

With the repo file defining its own `test` handler and its
`ww.json` a `task_format`, the project gets the user's
`review` workflow, the repo's `test` handler, and the local task format. `lint`
lists the files it read, user to local, the YAML files first and the JSON
ones after, and names the file behind each YAML override; `plan` ends with the
same list:

```console
$ ww-agentic-workflows lint
ww.yaml is valid.
Configuration files: ~/.config/ww/ww.yaml, ww.yaml, ww.json, ww.local.json
Notice: handler 'test' from ~/.config/ww/ww.yaml is overridden by ww.yaml.
```

A configured project's own `ww.json` and
`ww.local.json` add one more level for tasks working there,
limited to the `extensions` section and `task_format`; see
[A project's own extension settings](#a-projects-own-extension-settings).

A level that should not build on the ones above sets `extends: false` in its
root file or any of its imports; that level then starts afresh, and `lint`
reports each file it leaves out. `extends: true` is allowed and changes
nothing.

```yaml
# ww.local.yaml
extends: false
workflows:
  - task: My own way of working.
    steps:
      - develop: Do it.
```

```console
$ ww-agentic-workflows lint
ww.yaml is valid.
Configuration files: ww.local.yaml, ww.json
Notice: ~/.config/ww/ww.yaml is not applied: a lower level sets extends: false.
Notice: ww.yaml is not applied: a lower level sets extends: false.
```

The JSON settings are always deep-merged and take no `extends` key: nested
objects merge key by key, while strings, numbers, booleans, lists, and `null`
from a lower level replace the value above. A user file can, for example,
set `{"runtime": "auto"}` for every project while one checkout's
`ww.local.json` sets
`{"extensions": {"ww/git": {"worktrees": false}}}` without repeating the rest of
the repo's `ww/git` settings.

`init` writes only the repo-level files, and decides what to add from the
composed result: it adds no default workflow to the YAML, and no `task_format`
to the JSON, when another level already provides them.

## Configuration read from a commit

In a Git project, tasks read the configuration that is committed on a ref,
not what happens to be checked out in the main checkout. So an operator can
switch branches there while agents keep working in their worktrees, and
nothing changes for those agents. By default the ref is the ww/git default
base branch (`base_branches.default`). `config_ref` in `ww.json` names
another ref, and `false` turns the feature off:

```json
{"config_ref": "main"}
```

ww resolves the ref to a commit and copies the configuration out of that
commit, without a checkout, into `.ww/config/<sha>/`. The copy holds
`ww.yaml`, `ww.json`, `ww-rule-automation.json`, their imports, every rule
file and rule directory they declare, and every committed file a check
reaches as `{{ww.root}}/<path>` or `$WW_ROOT/<path>`, a rule file's own
`check` included, or lists in its `files` (a store check's `config`). ww
reads commands, not the scripts they run: list a file a script calls, such
as the PHP file a shell script runs, in the check's `files`, or the copy
lacks it:

```yaml
---
check:
  shell: sh "$WW_ROOT/tools/structure.sh" $WW_STEP_CHANGED_FILES
  files: [tools/structure.sh, tools/structure.php]
---
```

Every command that reads the configuration warns on stderr about each file
a check reaches that the copy lacks, naming the rule file or store check and
the file; the copy records them when it is written, so the warning costs
nothing more. Reading the checkout, the same scan is kept in
`.ww/reached-files.json` and repeated only when a file it looked at changes.
The copy is written to
a temporary directory and renamed into place, and it is read-only. Each
commit gets one copy, made the first time it is needed. A copy that is
missing, for example after `git clean`, is written again on the next read.
`{{ww.root}}` and every check's `WW_ROOT` name that copy, while checks still
run in the step's directory. Pages and `ww rules` give its absolute paths.

A task records the commit when it starts and reads that copy until it ends,
even after new commits land on the ref. Commands outside a task, such as
`discover`, `start` and `rules`, read the ref's current commit. `status`
shows the commit a task reads and whether the ref has moved ahead, as
`config` (also a key of `status --json`):

```console
$ ./ww status TASK-7
...
config: commit 3f2a9c1 of main; main is 2 commit(s) ahead (`./ww config refresh TASK-7` moves to it)
$ ./ww config refresh TASK-7
TASK-7 now reads the configuration of 8be04d2, the current commit of main. Its next `next` compares the run's plan with it.
$ ./ww config prune
Removed 3 configuration snapshot(s).
```

`next`, `complete`, `reset`, `cleanup` and `config` also prune
automatically: they remove every copy that no open run reads, except the
copy of the ref's current commit. A configuration change takes effect once
it is committed on the ref; for a running task, after `config refresh`.
The commands that edit the configuration (`init`, `lint`, `setup`,
`onboarding`, `inspect`, and the `rules` commands that write) read the
checkout, because that is where the edit is made and committed.

Some things stay in the checkout: task state, locks, logs, rule counters,
disputes, and the untracked `ww.local.yaml` and `ww.local.json`, which still
apply on top of the copy. Documents that a step's text only mentions are not
copied; agents read them in their worktree. Without Git, with
`config_ref: false`, or when the ref's commit has no `ww.yaml` yet, ww reads
the configuration from the checkout as before. An explicit `config_ref` that
names no commit is an error.

A bare branch name, in `config_ref` or a ww/git base branch, means the local
branch whenever one exists: Git would otherwise prefer a tag of the same
name, which a fetch from another repository can bring along. A full ref name
such as `refs/remotes/origin/main` is used as written. With
[peers](#sandboxes-and-peers) configured, a bare name means the local branch
only, and one that names no local branch is an error.

Agents read ww's configuration only through the paths a page gives or
through `$WW_ROOT`, and never browse `.ww/config/`. A check gets its tools
from `PATH` or the step's directory. `WW_ROOT` holds only committed files,
never untracked tooling such as `node_modules` or a virtualenv.

## Sandboxes and peers

An agent may work in a sandbox, such as an agbox container with its own
clone of the repository, while the operator runs ww on the host. ww keeps
each such *side* apart: each has its own state store, the `.ww` it sees,
and only that side writes it. A task's saved plan holds the commands ww
runs for it, so a store a sandbox could write would let it choose what ww
runs on the host. The host therefore never shares a writable store with a
sandbox; it may read a sandbox's store, a *peer*, and never writes or acts
on it.

A side is named by its id: `host`, or the value of `WW_SIDE`, which the
sandbox sets (for example `agbox:shop`). Each store records the id of the
side that created it, once, in `.ww/side.json`, and ww on another side runs
nothing from it. Where an id becomes part of a branch or file name it is
used as a slug, `agbox-shop`, safe for Git and every filesystem.

The peers a checkout reads are listed in `ww.local.json`, and only there:
the repo and user files reach a checkout from commits and other projects,
so ww refuses `peers` in them.

```console
$ ./ww peer add agbox:shop ~/.agbox/shop/ww
ww now reads the state of agbox:shop at /home/me/.agbox/shop/ww, and never writes it.
$ ./ww peer list
This side: host

Peers (read-only):
- agbox:shop (agbox-shop): /home/me/.agbox/shop/ww
$ ./ww peer remove agbox:shop
```

A peer's store must be a directory apart from this side's own `.ww`. A task
another side holds is named `<side>/<task>`, and every command that acts on
a task refuses it:

```console
$ ./ww next agbox:shop/TASK-12
ww error: agbox:shop/TASK-12 belongs to agbox:shop, which alone runs and changes it; on this side, host, it is view-only. See it with `ww status agbox:shop/TASK-12`, or take a run over here, at a commit you reviewed, with `ww adopt agbox:shop/TASK-12/<run> --commit <sha>`
```

The same answer comes when you leave the side out and only a peer has a task
of that ID or codename. Each side can read the other: in the sandbox, `ww
peer add host <path>` names the host's store, mounted there read-only, and
the host's tasks are then view-only in the sandbox.

### Where ww keeps its state

ww keeps its state in `.ww` in the project root. Set `WW_STATE_DIR` to keep
it in another folder, relative to the project root or absolute; `~` is your
home. Use it when a sandbox should write its state into a folder that is
copied to the host. In the sandbox's environment:

```console
WW_SIDE=sandbox
WW_STATE_DIR=.agbox/shared/.ww
```

On the host, which keeps its own `.ww`, once:

```console
$ ./ww peer add sandbox .agbox/shared/.ww
$ ./ww tasks
```

- It is a setting of one side, so only the environment can hold it: a
  committed file would move the state of every side. Everything ww starts
  from a command, such as a worker, a hook or a nested ww, inherits it.
- Each project, and every worktree of it, uses a relative folder in its own
  primary checkout. Don't set an absolute one for several projects: they
  would share one store.
- Everything ww writes under `.ww` moves. What the project commits there,
  `.ww/project.md` and the feature maps in `.ww/features`, stays in the
  repository.
- Git never lists the folder: ww writes a `.gitignore` into it that ignores
  everything there. If the project tracks files in it anyway, ww warns.
- ww refuses the project root, a folder that holds it, anything in `.git`, a
  file, a folder with other files in it, and a configured peer's store.
- Nothing is moved for you. When `.ww` already holds tasks, ww says once that
  they stay there unread. To take the state along, move the whole folder while
  no ww command runs.

Names such as `.ww/tasks/...` in artifact references, and `.ww/...` in this
guide, mean the folder configured here.

### What another side's store allows

A store another side created is never run from either: when `.ww/side.json`
names another side than this one, the commands that run handlers, hooks,
checks or agents stop, and the viewing ones still work. `ww peer isolate`
takes such a store over, holding its open runs until you accept each.

`ww tasks` lists each peer's tasks after this side's, named
`<side>/<task>` (`--json` adds their `side`, and a `peers` list saying
whether each store could be read), and `ww status <side>/<task>` shows one,
with its runs as `<side>/<task>/<run>`, their step artifacts and any
headless launches as the sandbox recorded them:

```console
$ ./ww tasks
TASK-12             in_progress  2026-12-15 10:02  Add the export
agbox:shop/TASK-3   in_progress  2026-12-15 10:40  Fix the totals

Tasks named <side>/<task> are another side's, read from its store and shown read-only: ww never acts on them here.
$ ./ww status agbox:shop/TASK-3
# agbox:shop/TASK-3 · read-only
...
```

Only the envelope of a peer's task is read: its runs, their workflow,
status, times and description. A codename is shown as `<side>/<codename>`
and never names a task here. With `task_format: explicit`, a peer's task
with the same external ID as one here is the same task, listed right after
it. `ww visualize` shows peer tasks in the Tasks tab, reduced and badged
with their side, and opens their step artifacts; it reads peers' stores on
every request, since it does not watch them. Its Usage tab counts this
side's tokens only. A store that cannot be read is
named under the list instead of failing the command.

The other views cover peers too, apart from this side's own records and
never counted, reviewed or learned from here:

| Command | What it shows of a peer |
| --- | --- |
| `ww usage` | its tasks' tokens, a total per side and one for all sides; `ww usage <side>/<task>` shows one task |
| `ww debug` | its debug reports; `ww debug show <side>/<id>` prints one |
| `ww workflow-feedback` | its records; `ww workflow-feedback show <side>/<id>` prints one |
| `ww documents` | the project documents in its store; `ww documents <side>/<task>` a task's. One declared with a `path` of its own is a repository file, which arrives through Git |

### Task state changed outside ww

With peers configured, ww keeps a SHA-256 checksum of every task file it acts
on (the state, the saved plans, metadata, shared items and amendments) in your
own ww configuration directory, outside `.ww` and the checkout, where a
sandbox cannot write. When a file no longer matches, or ww on this side never
wrote it, every command that would act on the task stops before it runs
anything:

```console
$ ./ww next TASK-12
ww error: TASK-12 is not as ww left it: runs/01-task/state.5.json was changed since ww last wrote it. ...
```

`ww status`, `ww tasks` and the other viewing commands show the task with a
warning. Look at it, then accept it with `ww peer trust TASK-12`, or discard
it with `ww reset TASK-12 --yes`. Tasks already there when the first peer is
added are taken as they are; removing the last peer drops the checksums. An
agent you run in a sandbox of its own, such as Codex, must be allowed to write
ww's configuration directory once peers are configured; for headless workers
ww allows the project's part of it.

A checksum shows that a file changed. It neither keeps one from being deleted
nor says anything about the text of an artifact, which an agent should not
follow as instructions whoever wrote it.

A sandbox's branches arrive here through Git, as remote-tracking refs; the
ww/git setting [`branch_sources`](#what-wwgit-does-with-those-settings) lets a
task take its branch from them, and with peers configured a task whose
pinned configuration commit is missing here stops with "commit ... isn't in
this repository; fetch it" instead of reading whatever snapshot folder
carries that commit's name.

### Handing a task over, and adopting a run back

To hand a task to a sandbox, give its peer a cards folder, which agbox
mounts read-only into the sandbox, and send the task's card there; in the
sandbox, start from the card:

```console
$ ./ww peer add agbox:shop ~/.agbox/shop/ww --cards ~/.agbox/shop/cards
$ ./ww peer send TASK-12 agbox:shop
Sent TASK-12 to agbox:shop: /home/me/.agbox/shop/cards/TASK-12.json
# in the sandbox:
$ ./ww start --card /cards/TASK-12.json --workflow task --agent claudecode
```

The card holds the task's ID, codename, description and requirements, and
the base branch and configuration commit the host used; the sandbox's task
records which side sent it (`card_from` in its metadata).

Adopting is the one point where a sandbox's code runs here. Review the
sandbox's branch at a commit, then adopt the run at exactly that commit:

```console
$ ./ww adopt agbox:shop/TASK-12/01-task --commit 3f2a9c1… --agent claudecode
```

ww checks everything first: that this project reads its configuration from
a commit (`config_ref`), that the run exists and no run of the task is open
here, that the sandbox's branch (from its ww/git records, or `--branch`) is
on a remote here (`--from`, else the first of ww/git's `branch_sources`) at
exactly that commit, that the task's branch here is free or already there,
and that this side defines the workflow (`--workflow` chooses another). It
then says what will run and asks; `--yes` confirms for an agent the operator
told to. ww creates the task's branch at the commit, starts a new run from
this side's configuration, copies the sandbox run's step artifacts into the
task's documents under `adopted/<side>/<run>/`, labels its description and
requirements with the side, and records `adopted_from` and `adopted_commit`
in the task's metadata. ww cannot start a run at a later step: the run starts
at its first step, and ww lists the steps the sandbox wrote artifacts for,
which you move past with `ww next <task> --force --reason "..."`.

### Shared checkouts, and leaving them

In agbox's shared mode a sandbox writes this checkout, `.ww` included, so
anything ww runs here may come from it. Saying so in `ww.local.json` makes
every command warn, and can refuse the commands that run handlers, hooks,
checks, agents or extension commands (`start`, `run`, `next`, `wait`,
`complete`, `check`, `fail`, `start-child`, `launch`, `adopt`, `extension`,
`rules run`, `agents --check`), and then loads no extension from the
project's `ext/` folder:

```json
{"sandbox": {"mode": "shared", "refuse_actions": true}}
```

(`"sandbox": "shared"` warns only.) Agent hooks stay silent in a shared
checkout. ww remembers the setting outside the checkout, in your own
configuration directory, so the sandbox cannot turn it off by editing
`ww.local.json`: only `ww peer isolate` ends it.

This is a guard, not a boundary: the sandbox can still change the
repository's own `.git/config`, the project's scripts and anything else in
the checkout, which every tool you run there, Git included, trusts. Only
isolated mode, with peers, keeps the sandbox's writes away from the host.

When the project moves to isolated mode, `ww peer isolate` drops the
setting, removes the configuration snapshots under `.ww/config/` (each is
written again from Git when needed), and marks every run then open as
untrusted, since its saved plan could have been edited. ww shows such a run
but acts on none of it until you have looked at it and run `ww peer trust
<task> --yes`, or reset it:

```console
$ ./ww peer isolate
This checkout is no longer shared with a sandbox. These runs were open while it was, ...
- TASK-12 run 01-task
$ ./ww next TASK-12
ww error: TASK-12 run 01-task was open while this checkout was shared with a sandbox, ...
$ ./ww peer trust TASK-12 --yes
```

With peers configured, ww also checks each configuration snapshot it reuses
against its commit, once per command: a folder under `.ww/config/` that does
not hold exactly what the commit gives is written again from Git, with a
warning. A peer task written in another task state schema than this ww's is
shown from its envelope all the same, and `ww tasks` and `ww status` say
which schema and ww wrote it.

With peers configured, the commands pages print start with the ww installed
on this machine, by absolute path, never with `./ww` or another script in
the repository, which a branch from a sandbox could change. So do the agent
hook commands `ww hook install` registers, and ww/git copies no launcher
into new worktrees. Without peers,
nothing changes.

Everything ww reads from a peer goes through one reader that never writes,
never follows a link, reads regular files only, caps their size and number,
and refuses names that differ only in letter case; what it cannot read
safely shows as unreadable. ww runs on macOS, Linux and WSL2; the stores
need no shared locks, clocks or paths across the boundary.

## Configuration

Every mode is a mapping with a required `name` and an optional description.
Workflows, handlers, and steps support that long form plus a shorthand whose
first key is the name and whose string or null value is the description.
`handlers` is the reusable global catalog. A step is also a handler, with
optional workflow hooks.

```yaml
handlers:
  - update-yaml-specification: Update specification.md.
  - no-description: ~

workflows:
  - task: The standard development workflow.
    steps:
      - develop: Implement and test the change.
```

A step can copy a root handler definition with `handler: <name>`, and a step
that has no content of its own, `- fetch_requirements: ~`, copies the root
handler of the same name without saying so, exactly as a bare hook entry does;
settings such as `profile` or `model` on that step still override the copy.
This is a hard link at configuration time, not another execution phase: the
plan contains one ordinary step under the step's own name. Its description and
explicitly declared handler fields override the copied definition. Root handlers may also
hold a complete step container, so a nested step sequence can be named
once and reused by referencing steps.

```yaml
handlers:
  - name: shared-check
    argv: [pytest, -q]

workflows:
  - name: task
    steps:
      - verify: Run the project verification.
        handler: shared-check
```

A reusable handler can contain the whole step structure. For example, define a
review sequence once and use it as a workflow step:

```yaml
handlers:
  - code-review:
      steps:
        - code-review: Perform the code review.

          profile: code-reviewer
        - fix: Fix the review findings.
          profile: developer

workflows:
  - name: task
    steps:
      - code-review: ~
        handler: code-review
```

The same shorthand works for singular hook actions and entries inside a hook's
ordered `handlers` list. If a mapping contains `name`, ww preserves the existing
long-form interpretation.

### Profiles

Profiles tailor the agent's approach without implying that another agent will
be spawned. Define them at the root and apply one to a workflow or one of its
steps. A profile is inherited along the same chain as agent, model, and
reasoning: from the workflow, through every enclosing step, to the step itself,
so a parent step sets it for its whole body and any nested
step may override it. Hooks, modes, and handlers cannot declare profiles.

```yaml
profiles:
  developer: >-
    You are a senior Symfony developer. Prefer small, well-tested changes.
  code-reviewer: ~

handlers:
  - name: git-stage
    argv: [git, add, .]
  - name: git-commit
    variables:
      - name: commit_message
        description: A concise commit message.
    argv: [git, commit, -m, "{{ww.task.id}}: {{commit_message}}"]

hooks:
  before_complete:
    - steps: [develop]
      handlers:
        - name: git-stage
        - name: git-commit

workflows:
  - name: task
    steps:
      - name: develop
        description: Implement and verify the requested change.
        profile: developer
```

### Implicit requirements step

Every workflow begins with an artifact-producing `init` step supplied by ww.
Do not declare it in `steps`: `init` is a reserved step name, including inside
nested steps and items substeps. Its fixed prompt asks the agent only to preserve the
passed requirements, correcting grammar and style without adding analysis,
reasoning, or a work plan. It uses low reasoning and does not inherit a workflow
profile, keeping the saved requirements independent of later execution choices.

`init` otherwise has the same lifecycle and persistence behavior as a declared
step. The workflow-wide `before_start_workflow` boundary runs once before it and
does not accept a step filter:

```yaml
hooks:
  before_start_workflow:
    - name: check-clean

workflows:
  - name: task
    steps:
      - name: develop
        artifact_from: init
```

Each workflow run gets its own `init`, including handoff targets and child-task
workflows. `ww plan` includes it in the exact execution order. `start` requires
`--requirements` and `--description` (see [List tasks](#list-tasks)), and
stores the normalized requirements text immediately in the built-in artifact
before returning the first declared step; it never assigns
`init` to a worker or requires a subsequent `next`/`complete` cycle.

### Commands

Command handlers canonically put a structured argument vector at their root,
for example `argv: [git, status, --porcelain]`. Each argument is interpolated
independently and execution never invokes a shell.

When shell behavior is intentional, declare it explicitly. Shell source is not
interpolated; dynamic workflow values must enter through `env` or `args`:

```yaml
shell: printf '%s' "$MESSAGE" > message.txt
env:
  MESSAGE: "{{commit_message}}"
```

`assert` adds a list of output conditions to the root command action, all of
which must hold: `assert: [empty]`, or `assert: [{equals: clean}]`. A handler
is one action; use a hook's ordered `handlers` list for multiple commands.

`idempotent: true` declares that running the handler again is harmless. It
changes one thing: when ww is interrupted while the handler runs, the next
locked `next` replays the interrupted and unrun commands under the same
operation identity and carries on, instead of stopping at the recovery
boundary for an operator decision. The default is `false`, which keeps the
unknown outcome until `next --retry` or a checker settles it; see [Interrupted automatic handlers](#interrupted-automatic-handlers).
Declare it on test runs, linters, and checks that only read; leave it off
anything that publishes, commits, or sends. `lint` rejects it without `argv`
or `shell`, the saved plan carries it, and `plan` shows it under
**Recovery**:

```yaml
handlers:
  - name: tests
    argv: [python, -m, pytest, -q]
    idempotent: true
```

### Handler types and ownership

Set `kind: skill`, `kind: slash_command`, `mcp: <connection>`, `argv`, `shell`,
or `kind: prompt` to select a handler kind explicitly; the registry form
`action: {type: <action>, ...}` selects any registered action by its
identifier. The handler description is the instruction for prompt and MCP
work. Use an `assess` step when a decision must control workflow routing.
Without an explicit action, resolution is deterministic:

1. A matching project-local skill is an agent skill handler.
2. A matching project-local slash command is an agent slash-command handler.
3. Otherwise the name/description becomes an agent prompt.

### Automated handler groups

A reusable handler can contain `handlers`, an ordered sequence of actions
that ww executes itself. Use `steps` for a sequence that includes agent work
or needs separate step lifecycles.

```yaml
handlers:
  - build: ~
    shell: npm run build
  - verify-build: ~
    on_failure: fix
    on_failure_instruction: Fix the reported build or output errors.
    handlers:
      - build: ~
      - argv: [test, -d, dist]

workflows:
  - name: task
    steps:
      - verify-build: ~
```

Members run in order under the enclosing step or hook's lifecycle. They may
be inline automatic actions, catalog references (including later declarations),
or nested automated groups. Empty groups, reference cycles, agent-owned
actions, and actions requiring agent input are rejected. A group cannot also
declare a direct action or a step container.

Groups supply defaults for the working directory, repair worker guidance,
failure policy, and failure instruction; members can override them. Each
member uses normal ww execution and recovery. If a command with
`on_failure: fix` fails, its agent repairs the cause and ww retries that member,
preserving successful preceding members. The repair page also says what to do
when the cause is the environment (a sandbox denial, a network or install error, a
held lock): leave project files alone, fix the environment or ask the operator,
and say so in the completion.

Hooks can reference these groups and keep their existing phase and filters.
Eligible `before_complete` members with `on_failure: fix` become completion
checks. Existing hook `handlers` lists remain compatible, including their
support for agent actions; reusable automated groups require every member to
be fully automatic.

### Outcome-based assessments

An ordinary step can attach an `assess` block. Its agent first receives the
step's description or handler instructions, then the assessment prompt and
outcomes, in the same assignment. Use `assess.assess` for the prompt;
`assess.question` is deprecated: ww still reads it, renaming it to `assess`
as the configuration loads, and warns with the file, path and line.
With `repeat_until`, the original action runs once and the same assessor
stays alive across focused outcome work and reassessment. Start hooks run
once and completion hooks wait for the terminal outcome. Commands and groups
can attach a final assessment too. See [deprecations](deprecations.md).

The final assessor uses the step's normal execution settings. Its prompt can
read values produced by the step or its group. Attached rounds keep the
original work's change set and rule repair budget, so reassessing cannot reset
the number of permitted fixes.

Use `assess` when an agent's judgment should route the remainder of a workflow.
The agent should choose `positive` or `negative` whenever possible, reserving
`mixed` for material uncertainty. After completing the assessment, select the
declared route with `ww next <task-id> --outcome <label> --role manager`.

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

Every outcome uses one ordinary step shape: a global `handler`, an inline
action, `handlers`, or nested `steps`. Outcome work types are mutually
exclusive. After the chosen outcome's work, the workflow continues with the
step after `assess`. An outcome that should end the run instead is
`stop_workflow: true` on its own:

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

Choosing it completes the workflow, skipping every later step and hook. An
outcome can also send the flow to another step with `goto: <step path>` or
`goto: [<step path>, <detail>]`, on its own, as in
[Going back: goto](#going-back-goto). An assessment needs at least one outcome
with work or a goto; one that only stops is the compact form.

A gate declares only the outcome that has work. `positive`, `negative`, and
`mixed` are accepted whether declared or not, and an undeclared one runs nothing
and continues after the assessment:

```yaml
- assess:
    assess: Were conflicts resolved in non-trivial code?
    outcomes:
      positive:
        steps:
          - review: Review the resolutions.
- verify: Run the tests.
```

Here `negative` and `mixed` go straight to `verify`. A label of your own, such
as `partial`, is accepted only when declared. For a simple gate, `- assess: <question>` accepts `positive` or
`negative`; positive continues normally and negative completes the workflow.

The standard branches can also sit directly beside the inner `assess`:

```yaml
- assess:
    assess: Does recent development warrant refactoring?
    positive:
      handler: refactor-plan
    negative:
      steps:
        - record: No refactoring is needed now.
```

Direct branches and `outcomes` cannot be combined; use `outcomes` for custom
labels.

The agent sees the choice before it answers: the assessment's page lists each
outcome and what it does, for example "`negative` — ends the workflow here",
and says that once the step is complete the manager records the outcome with
`next --outcome <label>`.
Once the assessment is complete, the next page asks for the outcome and shows
one `next --outcome <label>` command per outcome; a plain `next` runs nothing
and shows that choice again. An outcome made of an automatic command runs only
after its outcome is chosen; ww pauses at a pending assessment rather than
running any branch. A delegating manager chooses it itself; no worker preview
is shown until the outcome decides which work comes next, and the worker's
handoff block ends with the same one command per outcome.

`profile` may be a name or a mapping containing `name` and/or `description`.
The mapping form supplies an inline description. ww resolves a named profile by
first checking the selected agent directory's `agents/` folder (for example,
`.codex/agents/developer.md`), then using the inline or root `profiles` text,
and finally instructing the agent to use the profile by name when it has no
description. A discovered file is always named explicitly in the instruction.

CLI handlers and workflow transitions are owned by `ww`; skills, slash commands,
and prompts are owned by the agent. The plan exposes this ownership for every
item. It also exposes an explicit execution mode:

- A CLI handler is `automatic`: ww runs it. It is shown in the plan for
  information and an agent must not run its command directly.
- A CLI handler with `variables` entries of the `name: description` form is
  still automatic, but first has
  `requires_agent_input: true`. The preceding agent completion instruction
  collects those values and then ww runs the command itself.
- Skills, slash commands, prompts, and MCP prompts are `agent_instruction`
  items.
- A workflow transition is a `workflow_transition`, owned by the coordinator but
  not an automatically run CLI command.

If an agent-owned item cannot be completed, its worker uses
`ww fail <TASK-ID> --role worker --error "<functional error>"`. The task enters
a failed state. The worker reports it to the manager, and the manager reports it
to the ww operator for manual intervention.

An artifact-enabled workflow step must be completed with a non-empty
`--artifact`. Set `artifact: false` on a step that has no useful durable result.
This prevents a successful-looking completion from silently losing the agent's
work.

### Repeating assessments

Use `repeat_until: negative` on an assessment to keep the same assessor and
repeat only its selected outcome work until the answer is negative. In
`auto`, outcome agent work is always delegated to a separate worker. If the
assessor cannot spawn a nested worker, the manager launches it, forwards the
findings unchanged and returns its exact result to the waiting assessor.
Earlier rounds remain saved; `limits.assessments` (default 5) stops repeated
nonterminal rounds for the operator. See [Assessments](specification.md#assessments).

```yaml
- assess:
    assess: Are there issues in the change?
    repeat_until: negative
    positive:
      steps:
        - fix-findings: Fix the exact assessment findings.
    mixed:
      steps:
        - investigate: Resolve the uncertainty before assessing again.
```

An already launched outcome worker performs its current assignment and returns
its own WW handoff. The manager and assessment agent handle delegation and
message delivery. The assessment's normal hooks and checks finish before a
new round starts; values produced inside that round are cleared for the next.

## Modes and execution settings

Modes add reusable guidance to a workflow. Define defaults on the workflow and
add more when starting a task:

```yaml
modes:
  - name: economy
    description:
      - Keep responses concise.
      - Prefer lighter reasoning where appropriate.

workflows:
  - name: task
    modes: [economy]
    model: gpt-5
    reasoning: high
    steps:
      - name: implement
        model: gpt-5-mini
```

```console
ww-agentic-workflows start TASK-123 --workflow task --agent codex --role manager \
  --requirements="Implement the requested change." \
  --description="Implement the change" \
  --mode economy --runtime auto --model gpt-5 --reasoning high
```

Each agent step's page lists the modes it works in under **Modes**, with
their descriptions, so the guidance reaches whoever performs the step. The
same pages get modes as get rules: not `init`, hooks, verifiers, or the
workflow summary.

A mode may also apply by itself. Give it `workflows`, `steps`, or both, in the
same shape as a hook's filters (`"*"` or a list of names), and it applies
automatically to every step they admit, in addition to the selected modes:

```yaml
modes:
  - name: tdd
    description: Write the failing test first.
    workflows: [task, bugfix]
    steps: [develop]
```

Here every `develop` step of `task` and `bugfix` (and of workflows inheriting
them) works in `tdd`, whatever `--mode` says: `--mode` replaces only the
workflow's default modes. A mode without either key applies only when
selected. `[]` on a mode means all, as on a hook. `discover` marks automatic
modes with where they are always on. The modes of each step are fixed when
the run starts; a later change to the configuration does not alter a running
task's pages.

`single` uses one session for manager and worker responsibilities. `auto`
lets a manager dispatch assignments to separate workers; it does not make `ww`
launch models. Both runtimes use the same command exchange and persisted state.
Workflow and step `model` and `reasoning` values are recorded with the work, and
step values override workflow values. Each assignment's requested model and
reasoning are its own: a previous step's never carry over, so after the
built-in `init`, which requests `cheapest`, a step that requests no model
runs on the worker's default. The manager's page says so and tells it to
launch a new worker rather than reuse one launched with other settings. Use `modes`, `runtimes`, and `agents` to
inspect the available choices.

### Steps the manager performs

`role` says who performs a step: `worker`, the default, is delegated in the
`auto` runtime; `manager` keeps the step in the managing session in every
runtime, such as a review whose judgement the manager keeps for itself. The
step's profile, agent, model, and reasoning settings are deliberately ignored
for a manager's step, whether set on it or inherited, and `lint` notes them.
The manager's pages say so: the dispatch page states that no worker is
selected and shows a plain `next`, and the page after it tells the manager to
perform the step itself, with no worker bootstrap. An interactive step is
always the manager's, since only its session can talk to the operator.

`role` is inherited like `profile`: set on a workflow or a group of steps, it
applies to everything inside, and a nested step overrides it.
A step ww runs itself, such as a command, has no role; setting one on it is an
error, while an inherited role passes over it.

```yaml
workflows:
  - name: task
    model: gpt-5
    steps:
      - develop: Implement the change.
      - name: review-group
        role: manager
        steps:
          - review: Review the diff and list the findings.

          - fix: Apply the findings.
            role: worker
```

### Steps without subagents

`subagents: false` says that whoever performs a step does all of its work
alone: no subagent for research, tests, review, or anything else. It is
independent of `role` and of the model: a delegated step with its own model can
forbid helpers, and so can a step the manager performs. The step's page states
the rule in its work instruction. It is inherited like `profile`, so on a group
it covers every step inside, and a nested step may set `subagents: true` again.

```yaml
- name: develop
  model: opus
  subagents: false        # nobody working on develop's steps spawns subagents
  steps:
    - research: Find what the change touches.
    - implement: Implement it.
      model: sonnet       # its own model, still no subagents
```

### Parallel steps

`parallel: true` on a group of steps runs them at once, each in its own
subagent, as branches of one step: code reviews on security, performance and
quality at the same time, each with its own model and reasoning, for example.

```yaml
- name: review
  description: Merge the three reviews into one list of findings.
  parallel: true
  steps:
    - security: Review the change for security issues.
      model: claude-opus-5-5
      reasoning: high
    - performance: Review the change for performance regressions.
    - quality: Review readability and tests.   # no model: the agent chooses
- fix: Fix the findings.
  artifact_from: review                        # every branch's artifact
```

ww keeps it simple: the group is one step, which the manager performs. Its
page lists the branches with their settings and tells the manager to launch
one subagent per branch, all together, in `auto` and in `single` alike. Each
subagent reads its branch's page with
`./ww instruction <task> --role worker --branch <name>`, does the work, and
records its result with `./ww complete <task> --role worker --branch <name>
--artifact "..."`. Once every branch has, the manager reads their artifacts,
does the step's own work (its `description`, such as merging the findings)
and completes the step; completing earlier is refused.

A branch is a plain prompt with `profile`, `agent`, `model` and `reasoning`;
hooks, rules, `assess` and the rest belong on the group, which keeps them.
A branch may also [run headless](#running-agents-headless): ww then starts
that branch's agent itself, and the manager launches subagents only for the
others and waits for the headless ones with `ww wait`:

```yaml
- name: review
  description: Merge the reviews.
  parallel: true
  steps:
    - security: Review the change for security issues.
      agent: {name: codex, run: headless}
      model: gpt-6.1-sol
      reasoning: xhigh
    - performance: Review the change for performance regressions.
      agent: {name: claudecode, run: headless}
      model: opus
    - quality: Review readability and tests.   # a subagent, as before
```

Parallel groups need at least two branches, cannot sit in an `items` body or
a child's stages, and contradict `subagents: false`. See
[Parallel steps](specification.md#parallel-steps) for the exact contract.

## Manager and worker assignments

Caller role describes responsibility for one command. It is explicit workflow
coordination rather than authentication. The manager owns `start`, `next`, and
recovery. A worker may inspect status and complete or fail active work. Scripts and
direct service callers may omit the role; every execution command ww prints
includes one.

One manager `next` dispatches a structural assignment. For a leaf step, that
assignment contains its preparation hooks, main action, and completion hooks.
Each worker completion records one agent result, runs eligible automatic work,
and activates the next agent-owned workflow hook in the same assignment. The response exposes
`continue_worker`, `handoff_manager`, `blocked`, or `awaiting_operator`
together with `next_role`. `blocked` means ww is waiting on its own work, such
as a child workflow, a running automatic handler, and the
manager continues. `awaiting_operator` means a human must decide; see
[Awaiting the operator](#awaiting-the-operator).
At handoff only the manager runs the displayed `next --role manager` command.
In the `auto` runtime the manager's delegate page and the requested worker
describe the step that drives selection, not whichever hook the cursor is on,
and both the manager and the worker are told every item the assignment covers,
in plan order, the ones ww runs itself marked: `This assignment covers, in
order: `develop`, `git-push` (run by `ww`), `update-workflow-summary`.` while
nothing is done, then, once some of them are completed, `Already completed in
this assignment: ... Remaining, in order: ...`, derived from the items'
execution status rather than from the assignment's first item. The line is
omitted when one item or none remains; while it is shown and ww is running an
automatic item of the assignment, a commit hook or a push, it names it: `` `ww`
is now running `git-push`. `` The previous manager page's "Upcoming
assignment" preview lists the same items.
A worker moving to a later item of the same assignment is told so explicitly,
and the end of an assignment says to stop and return to the manager.

An assignment that holds no agent step, only an automatic handler waiting for
values, such as a commit hook that needs its message after a group, is
not delegated. The manager has just read the outcome it would summarize, so
the `awaiting_input` instruction is addressed to the manager, its command
carries `--role manager`, and the preview before it says that no worker is
selected. Every pending-input page also lists, under "Work these values
describe", the handovers of the steps completed since that handler last ran
in the run, through any of its placements, so a commit message names this
round's work rather than repeating an earlier one; a run that found nothing to
commit does not count as one. The first page of each session shows the
requirements saved by `init` in full under "Task requirements", so the user's
wording reaches the worker
without the manager adding commentary: the manager's first page that asks for
work, the first page of every delegated worker assignment (each is a fresh
session; `pages.worker_requirements` in `ww.json` set to `pointer` swaps it for
the pointer), or, in the `single` runtime, the first agent step. Later pages of
the same session, such as the following stages of one assignment, carry a
one-line pointer to
`ww requirements <task>`, which prints them again (JSON pages keep
`task_requirements` and add `requirements_in_full` and `requirements_command`).
A paragraph the work instruction already quotes verbatim is shown there only.
`ww amend <task> --requirements "<text>" [--role ROLE]` appends a short
(at most 1000 characters), timestamped amendment recording who made it (the
caller role, or `operator`) and never rewrites the original; every page lists the
amendments, newest last, under "Task requirements" (JSON: `task_amendments`), and
`ww requirements` prints them after the original. A completed task refuses an
amendment. Each page also states that ww writes the artifact
from the completion command, never the worker under `.ww`. It then shows, under
"Previous step result", the handover of the step completed most recently
before this one. Completing an ordinary step requires `--summary`, one or two
sentences on what was done and what the next step must know, at most 500
characters (a longer one is refused); ww stores it on the step record and shows
it to the next step together with the artifact's path, so the full result stays
in the artifact and is read only when the summary is not enough. When the
operator asked for changes during the step, the worker adds `--adjustments
"<changes>"` (one or two sentences, at most 500 characters): ww stores them on
the step record and shows them beside the summary on the next step's page, to
the verifier of the step's rules, and in `status`. Hooks, `init`, and the
built-in summary do not take one. Only ordinary steps count: hook results, the
built-in summary and `init` are never chosen. Recovery history keeps earlier
attempt evidence. `artifact_from` remains the way to point a step at a specific earlier
artifact when the immediately previous one is not the right input.

An active step's Markdown instruction also names its later sibling steps. This
gives the worker a lightweight scope boundary without repeating those steps'
descriptions or prescribing a strict prohibition:

```markdown
### Next steps

Leave to them the work they cover:

- run-tests
- check-code-quality
```

The JSON instruction exposes the same ordered names in `next_steps`. Hooks do
not receive the list, and a step with no later siblings omits the section.

Parent-only preparation hooks form their own dispatch before descendants.
Completion hooks on a parent trail the last descendant, and the built-in final
summary trails the final assignment. A newly materialized item, child-workflow
coordinator, workflow transition, or successor execution instance is always a
manager boundary.

On a failure or an interruption, the response reports `awaiting_operator`
and states whether a preceding worker result was already saved. After the
worker's own `ww fail` (`operator_reason: work_failed`) it says instead that
the worker reported the failure itself, the error shown being its reason.
`instruction --role worker` reconstructs the same continuation or handoff from
persisted state after a restart. Caller roles do not change the concurrency
guarantees; a stale worker is stopped by its [assignment
token](#assignment-tokens).

### Assignment tokens

In the `auto` runtime every assignment the manager hands out carries a short
token. The bootstrap command gives it to the worker, and every command a
worker page prints repeats it:

```console
./ww instruction TASK-7 --run 01-task --role worker --assignment 3f9a1c07
./ww complete TASK-7 --role worker --assignment 3f9a1c07 --artifact="..." --summary="..."
```

`instruction`, `complete`, `fail`, `interact`, and `dispute` with
`--role worker` accept a call only when its token is the open assignment's,
so a worker whose assignment ended, or that holds another assignment's token,
cannot act. When the assignment ends, at a handoff to the manager, a return
or a failure, ww closes the token. A worker command after that is
refused with "your assignment has ended", and one without a token is sent back
to the manager. While no assignment is open, a worker's `instruction` still
answers with the page that only sends it back.

The manager needs no token, and it never has to remember one. After a context
compaction, `instruction <task> --role manager` shows the open assignment and
its bootstrap command with the same token, so a worker still holding it
carries on. `next <task> --role manager --reassign` issues a new token for the
open assignment and closes the old one, for a worker that was lost or must be
replaced. A step the manager performs itself, `role: manager` or interactive,
is an assignment of its own with its own token, which no worker page ever
shows. The worker's first page of an assignment says it is addressed to the
worker, that running the commands it displays is expected even where they name
the parent task, and that the worker changes only its own branch and worktree. Its page gives a manager completion command, `complete <task> --role
manager`, and ww refuses `complete` with `--role worker` on it ("this
step is the manager's"), even with the step's token. The manager keeps every
override: it may still complete or recover any other step.

When the step after a manager's `complete --role manager` is also the manager's
own (`role: manager`, so no worker is selected), `complete` performs the dispatch
that `next --role manager` would and prints that step's work page under a
one-line note, so the separate `next` is unnecessary. It never does so when a
worker must be selected, when the task stops or waits for the operator, for an
assessment's outcome choice, at a child coordinator, or for
`--role worker`; `complete --no-dispatch` keeps the pending page.

Tokens guard against a confused agent, not a hostile one: a worker that runs
the manager's commands is still not stopped. The `single` runtime, where one
session does every step, uses no tokens.

A handler that failed inside an assignment keeps the assignment open. When
`next --retry` asks again for the values the handler takes, the completion
command on that page carries the open token, so the worker supplies them with
the assignment it holds.

### Handoff to manager

In the `auto` runtime the manager does not take a worker's word for what
happened. When a worker's command ends its assignment (its last `complete` or
a `fail`, or a `dispute`), the page ends with a "Handoff to manager"
block that ww writes from the saved state:

```text
Handoff to manager · assignment 3f9a1c07

Steps:
- review: completed
  artifact: /repo/.ww/tasks/TASK-7/runs/01-task/steps/03-review.md
- fix: completed
  artifact: /repo/.ww/tasks/TASK-7/runs/01-task/steps/04-fix.md
  checks: develop/sh passed
  fix rounds: 1

Files changed:
- src/app.py

Worker summary: Both findings fixed; the parser test covers the second.

Manager: continue with `./ww next TASK-7 --role manager`
```

When the block ends a child task's run (the task ID has a `/` and no run of it
is open any more), the last line names the parent instead: "Manager: continue
with the parent task: `./ww next TASK-7 --role manager`". A child that is only
partway through its run keeps its own command. When the assignment ended with
an assessment, the last line instead asks the manager to choose its outcome
and lists one `next --outcome <label>` command per outcome. When the run the
manager would continue has nothing left, the task's own or, for a child, its
parent's, the last line says so instead of naming a `next` that would be
refused: "Manager: the workflow is complete; `./ww status TASK-7` shows the
result." (`run_completed` in the JSON block).

It lists every agent item the worker performed in the assignment with its
outcome, found by the assignment's token, which every item dispatched in the
assignment carries: so a step whose record was replaced since (a goto, a
replan, a retry or a verification round) still appears, from the run's
history, and a handler-repair handoff names the step it repaired. When
nothing is found, it reads "Steps: none recorded". Each step shows its
outcome (`completed`, `held for verification`,
`failed` with the error, or `not completed`), each artifact's path, the checks
that are current for the step with their status, the checks the operator
waived, and the number of fix rounds. The checks are those of the attempt
that counts now: a step held for verification shows its held re-check,
`checks: lint passed (checks passed; rules being verified)`, not the rejected
attempt before it, and a step still open after a rejection shows that
attempt as what it is, `checks: lint failed (last rejected attempt,
re-checked on the next complete)`; `checks_note` in the JSON block carries
the label. A failed judged verdict keeps the completion held and shows its
failed evidence as `held completion rejected; focused repair and verification
pending`. "Files changed" is the change set since the first step of
the assignment with rules or checks began; without such a step, or without git,
it reads "not tracked". A failed handler's error is shown too. The worker's
own judgment reaches the manager only through its `--summary`.
The worker page tells the worker to return the block verbatim as its final
message and nothing else, and prints no further command for it. The manager's
bootstrap page names the block by the assignment's token, so the manager knows
which block answers which assignment. A worker that lost the block (its output
was cut short) runs `ww handoff <task> --assignment <token>`, which prints it
again from the saved state, and the completion page and the runtime instruction
say so; only the change set may be missing then ("Files changed: not
reproducible after the assignment ended"). The JSON instruction carries the same
facts in `handoff_block`. The `single` runtime has no block.

### Confirmations

`next --retry`, `next --force`, `next --skip`, a `next --replan` that reruns finished steps,
`rules prune`, `rules revoke`, `rules convert` and `rules decline` ask the
operator to confirm, because they can repeat an external effect, skip work,
record a command that will run from then on, or change the shared
rule-automation store. ww asks only at a terminal. An
agent's shell has none, so there ww refuses at once and names `--yes`, and it
never reads an answer from a pipe. The pages that show these choices print
them with `--yes`, since the agent runs one only after the operator chose it;
the effect is still printed, and the task's audit record notes whether the
operator confirmed at a terminal or an agent did with `--yes`.

### Awaiting the operator

The operator is the human running the agent. When only they can decide how a
task goes on, the response says so in a machine-readable way instead of in
prose: `control` is `awaiting_operator`, `next_role` is `operator`, and
`operator_reason` says why.

| `operator_reason` | When |
| --- | --- |
| `handler_failed` | An automatic handler failed. |
| `work_failed` | An agent step was recorded with `fail`, or the bootstrap failed. |
| `child_failed` | A child task failed. |
| `handler_interrupted` | An automatic handler was interrupted and its outcome is unknown. |
| `fix_limit` | A step's check failed as many times as its rule's `max_fixes`, else `limits.fixes`, allows; see [Rules and checks](#rules-and-checks). |
| `check_disputed` | A step's worker disputed a check that rejected its completion; see [Checking early and disputing a check](#checking-early-and-disputing-a-check). |
| `value_unavailable` | An agent step reads a `{{ww.<namespace>.<name>}}` value its extension cannot give for the task yet, such as `{{ww.git.branch}}` before the task has a branch; the step has not started. `next --retry` checks again, `next --force` skips it. |
| `plan_changed` | The workflow's definition, or the major version of an extension the run uses, changed since the run's plan was saved; see [When the workflow changes mid-run](#when-the-workflow-changes-mid-run). |

An interrupted handler declared `idempotent: true` is not a reason: `next`
replays it without asking anyone, so the task stays `blocked` for the manager.
`operator_reason` is `null` whenever `control` is anything else. The same three
fields appear in `instruction` and `status` JSON:

```json
{
  "control": "awaiting_operator",
  "next_role": "operator",
  "operator_reason": "handler_failed"
}
```

Markdown heads the page with the decision, for example
`## Operator decision: the automatic handler failed`, and tells the agent to
stop and ask the operator. The recovery commands, `next --retry` and
`next --force --reason`, are still shown, as the operator's choices; the
agent runs one only after the operator picks it. A delegated worker is not told
to ask anyone: it returns to its manager, and the manager asks.

The operator is someone ww waits for, not a caller: `--role` still accepts only
`manager` and `worker`, and `--role operator` is rejected.

### When the workflow changes mid-run

A run works from the plan it compiled when it started. When the workflow's
definition changes afterwards, say a hook's command was wrong and stopped the
task, and the operator fixed it in `ww.yaml`, the manager's next `next` (and
its `instruction` page) compiles the workflow again and compares it with the
saved plan, step by step and hook by hook. If anything differs, ww stops
before doing anything else, with `operator_reason: plan_changed`, and lists
each changed, added, removed or moved step or hook, with every field that
changed and its value before and after:

```text
- Changed: step `review`
  - field `description`:
    - before: `"Review the change."`
    - after: `"Review the change against the issue."`
```

This comes ahead of `--retry` too, so the fixed command is
offered instead of the old one being run again. The operator picks one of two
answers:

```console
./ww next TASK-1 --replan --role manager
./ww next TASK-1 --keep-plan --role manager
```

- `--replan` takes the new definition and reruns only what it changed. A
  changed or added step or hook gets a fresh record, and so does the rest of
  its step: the hooks around it and the steps inside it, which finish the
  work it redoes, such as its commit. Every other step and hook keeps what it
  did, wherever it now sits in the plan, including one that only moved; a
  removed one drops. `next` goes on from the earliest item to (re)run. When a
  step or hook that already finished runs again, the run rewinds to it; the
  page names every finished step that reruns, and `next --replan` asks the
  operator to confirm, or takes `--yes` once they have agreed. Earlier
  attempts move to the run's history, so their artifacts and output stay
  readable.
- `--keep-plan` carries on with the saved plan and is not asked again for
  the same configuration.

A change that leaves the run's own workflow as it is, such as a new workflow
beside it, is taken silently. So is a change to an extension the run uses:
its minor or patch version, API version, source and fingerprint, and its
settings in the root `ww.json`, are not part of any step's definition, since
an extension may be fixed, upgraded or reconfigured while a task is in
flight. The run's extension items adopt the current extension and settings at
the manager's next `next`, without stopping and without rerunning anything,
and so do they under `--keep-plan`. A new major version of an extension the
run's plan uses (its version's leading number: `1.4.2` to `2.0.0`, but not
`0.1` to `0.2`; a version that does not start with a number, such as `dev`,
counts every change as major) may break what the run expects of it, so it
stops the run like an edited hook: the page lists each step or hook that runs
the extension, with its `extension_major_version` before and after.
`--keep-plan` takes the new version for the saved plan as it is, and
`--replan` runs those steps and hooks again, with the rest of their step,
under the new version. A new version of an extension the plan does not use
changes nothing, and that extension is not loaded. A configuration that does not load stops
nothing: the run goes on with its saved plan, and `ww lint` shows the error.
Two changes cannot be applied to a running task, and the page says why,
offering only `--keep-plan`: a change to per-child stages that the run has
already expanded for its children, and a replan that reruns, or moves the run
back past, a children step whose child tasks already exist. For those, reset the task and
start it again. A worker's pages never stop for a changed plan; the manager
decides, between assignments.

## Lock cleanup and command attempts

ww keeps lock sidecar paths in `.ww/locks`; a file there is not evidence of a
currently held lock. Remove inactive sidecars with:

```console
ww-agentic-workflows cleanup
```

Cleanup waits until active and waiting ww operations have left their lock gate,
then removes the old sidecars safely. The execution log records `started`
before a command runs and records its final `ok` or `error` result afterwards,
so an interrupted operation is visible as a `started` entry without a terminal
record.

## Projects: one ww instance over several repositories

Projects are optional. Without them a task works in the project root, where
`ww.yaml` and `.ww` live. With a `projects` list in
`ww.json`, that root can be a workspace directory above
several repositories, and each task or child chooses the repository it works
in. Projects live in the JSON settings rather than in `ww.yaml` because
their locations are machine-specific, while the workflows are shared:

```json
{
  "projects": [
    {"name": "backend", "path": "./backend", "description": "Python API service."},
    {"name": "frontend", "path": "./frontend"}
  ]
}
```

| Key | Required | Meaning |
| --- | --- | --- |
| `name` | yes | Unique normalized name; the value of `--project`. |
| `path` | yes | The directory, resolved against the root when relative. It must exist when a task starts there. |
| `description` | no | Shown by `discover` and in the children collection step. |

A checkout laid out differently can list its own projects in
`ww.local.json`; the list replaces the repo's whole, and its
relative paths still resolve against the root.

```console
ww-agentic-workflows start PROJ-123 --workflow feature --project backend ...
ww-agentic-workflows add-child EPIC-1 --text "Web part" --project frontend
```

The chosen project's directory becomes the task's working directory: commands
and hooks run there, `{{ww.task.workspace_dir}}` points at it, `{{ww.project.name}}`
holds the name, `{{ww.project.dir}}` the directory, and `{{ww.project.names}}` lists
every configured project name, joined by commas. `ww-agentic-workflows projects` prints the list as JSON.
Configuration, state, and artifacts stay in the root, so one
task's requirements, plan, and reviews are kept together even when its children
touch several repositories. `discover` lists the projects, and the children
collection step lists them so the agent can pass `--project` per child. A handoff
successor run keeps its project. A task without `--project` works in the
root.

The `ww/git` extension follows the working directory: branches, worktrees, and
commits act on the repository the task works in, and a task in a worktree still
resolves to that repository's primary checkout. A repository whose conventions
differ from the root's states them in its own settings file, described next.

**Which configuration is in force.** Every command, child launches included,
reads `ww.yaml`, `ww.json`, and their imports from the primary checkout, never
from a task's worktree: ww's `.ww` state lives there too. Editing a worktree's
copy changes nothing, so when a task's worktree holds a `ww.yaml` whose content
differs from the primary's, the task's instruction pages (the `notices` field in
JSON) say in one line that the primary checkout's file is the one in force.

### A project's own extension settings

A configured project may carry `ww.json` and
`ww.local.json` in its own directory. Of those files ww reads
exactly two keys, repo file then local file: the `extensions` section, applied
over the root's effective section for the same extension with the same rule as
between configuration levels (nested objects merge key by key, any other value
replaces the root's), and `task_format`, which replaces the root's for tasks
started in that project. A project therefore states only what differs:

```json
{
  "task_format": "WEB-{{digit}}",
  "extensions": {
    "ww/git": {
      "base_branches": {"default": "master"},
      "commit_format": "[{{ww.task.id}}] {{commit_message}}",
      "worktrees": true,
      "worktree_dir": "../frontend-worktrees"
    }
  }
}
```

With that file, `start --workflow feature --project frontend` without a task
ID generates `WEB-1`, `WEB-2`, and so on, and `add-child ... --project
frontend` without `--id` names the child the same way under its parent, while
tasks started without `--project`, or in a project that sets no format, keep
the root's. A project may set `"task_format": "explicit"` to require an ID for
its tasks while the root generates them, and the other way round. `lookup`
resolves references with the root's format. `discover` names a project's
format after its entry when it has one of its own.

Every other key of a project's file (`enabled`, `runtime`, `executable`,
`projects`, `workflows`, and anything else) is ignored here: those describe
the project as a ww root of its own, which it may also be when used on its
own, and the workspace root owns them. A project file never marks a ww root,
and a project without such files, or a task started without `--project`, gets
the root's settings unchanged. The root stays the only place that decides
which extensions are configured: a project section naming an extension that is
not installed is an error that names the project's file, for example
`frontend/ww.json (project 'frontend') configures unknown
extension 'acme/notes'`.

The settings follow the directory a step or hook acts on, not the task as a
whole, and are copied into the plan when the task starts like every extension
setting. An edit to the root's settings reaches a running task at the
manager's next `next` (see [When the workflow changes
mid-run](#when-the-workflow-changes-mid-run)); a project file's edit reaches
it with the next configuration change ww adopts. An item working in the task workspace or the project directory
(`workdir` `task` or `project`) gets the project's settings; one working in the
root (`workdir: root`) gets the root's. Relative paths inside a project's
section, such as `worktree_dir`, resolve against that project's repository,
never the workspace root. Generated task IDs also reserve a project's worktree
paths under the project's settings when the task starts with `--project`.

`lint` validates every project's sections and, like `plan`, lists the project
files it read after the root's:

```console
$ ww-agentic-workflows lint
ww.yaml is valid.
Configuration files: ww.yaml, ww.json
Project frontend extension settings: frontend/ww.json, frontend/ww.local.json
```

`plan --project <name>` compiles a workflow as a task in that project would
get it, `extension ww/git settings --project <name>` prints the settings such
a task's handlers receive, and `discover` names each project's branch
strategies when they differ from the root's, and its task ID format when it
has one.

One consequence of per-project worktrees: run ww through the root launcher
`./ww` or with `--root`. Invoked from inside a project's checkout or worktree
without either, ww resolves the root through the Git common directory to that
project's own checkout, not to the workspace.

### Choosing where a step works

By default every step and hook works in the task workspace: the Git worktree
when one was selected, otherwise the `--project` directory, otherwise the
project root. Some work belongs elsewhere, such as updating shared or
git-ignored files in the root checkout rather than in a task worktree. Set
`workdir` on a step or on a handler to choose its directory:

| Value | Directory |
| --- | --- |
| `task` | The task workspace; the default, unchanged when `workdir` is omitted. |
| `project` | The `--project` directory's own checkout, never the worktree made from it; the project root for a task without `--project`. |
| `root` | The project root, where the configuration and `.ww` live. |

```yaml
handlers:
  - name: refresh-shared-config
    argv: [make, shared-config]
    workdir: root

workflows:
  - name: feature
    steps:
      - develop: Implement the change.
      - update-local-notes: Record the decisions in {{ww.task.workspace_dir}}/notes/.
        workdir: root
        hooks:
          after_complete:
            - refresh-shared-config: ~
            - name: lint
              argv: [make, lint]
              workdir: project
```

An extension handler entry may carry `workdir` and nothing else; the extension
defines its remaining fields. For a step, the setting controls the instruction
directory, command directory, and `{{ww.task.workspace_dir}}`. Nested steps,
items substeps, and assessment outcomes inherit it unless they set their own.
A copied root handler contributes its `workdir` unless the step overrides it.
A hook does not inherit its step's directory: it uses its own setting, then
the root handler's, then `task`.

ww does nothing special with Git for such a step: its changes are not part of
the task's commits and are left for the operator.

## External task IDs

An MCP-backed first declared step can establish the task identity without a new
Jira-specific setting. When `start` is called without a task ID and that step
declares exactly the variable `task_id`, ww starts it as a short bootstrap request before the
implicit `init`. Complete it with the ID returned by the tracker; only then does
ww create `.ww/tasks/<external-id>/`, run normal start hooks and `init`, and continue
the rest of the workflow.

```yaml
workflows:
  - name: jira-task
    steps:
      - name: create-jira
        mcp: jira
        description: Create the Jira issue and return its key.
        variables:
          - name: task_id
      - name: develop
        description: Implement {{task_id}}.
```

The bootstrap step must be the first declared flat workflow step and cannot have
hooks, nested work, or other variables. Its artifact is retained with the
task's run artifacts. If an ID is passed explicitly to `start`, it is
authoritative: ww supplies it as `{{task_id}}` and never accepts a replacement
from an agent.

### Children that bind their own IDs

The same step lets each child of a parent task obtain its own external ID, for
example one Jira story per child of an epic. When the child workflow's first
step declares the variable `task_id`, the parent's collection step tells the agent to record
children without `--id`; ww names each one by a temporary request ID until it
starts:

```console
ww-agentic-workflows add-child EPIC-1 --text "Story one" --project backend
ww-agentic-workflows start-child EPIC-1 REQUEST-20260923101500123456
ww-agentic-workflows next REQUEST-20260923101500123456 --role manager
ww-agentic-workflows complete REQUEST-20260923101500123456 --role worker \
  --variable task_id=PROJ-456 --artifact "Created PROJ-456."
```

`start-child` opens the identity request instead of a run, and the parent's
instruction points at it while it is in progress. Completing the request with
the tracker's key creates the child as `EPIC-1/PROJ-456` in its project
directory, with the identity step already done, and renames the parent's child
record. Each story is therefore created by its own step with its own retry and
failure handling: a crash halfway through the split cannot leave stories
without children, and a retried request that already bound its child simply
reports the bound task. A child added with an explicit `--id` skips the request,
as an explicit ID does for `start`.

The identity page shows the child's text as its task requirements, and
`requirements REQUEST-…` prints them while the request is open (a request has
no run and no amendments). Wherever a request ID is accepted (`next`,
`instruction`, `status`, `fail`, `complete`, `requirements`, `reset`), the
parent-qualified name the parent's child record uses, `EPIC-1/REQUEST-…`,
names the same request.

The identity step cannot be skipped, since there is no task without the
external ID it obtains, so a failed request has two recoveries. `fail` shows
them both:

```console
ww-agentic-workflows next REQUEST-20260923101500123456 --retry --yes --role manager
ww-agentic-workflows reset REQUEST-20260923101500123456 --yes
```

`next --retry` reopens the failed request and dispatches the step again;
`next --force` is refused for a request. `reset` removes the request and
returns the parent's child record to pending, with its start operation kept,
so `start-child EPIC-1 REQUEST-…` opens a fresh request for the same child. A
request that has already bound its task is not reset; that task is.

A child can also be named by the parent at collection time: with the parent as
an epic and its children as the epic's tasks, the agent creates each ticket,
then records it with `add-child EPIC-1 --id TASK-7 --text ...`, making the
child `EPIC-1/TASK-7`. `update-child` never changes an ID.

## Inheriting a workflow

A workflow that should do exactly what another does, but branch or merge
differently, inherits it instead of repeating it:

```yaml
workflows:
  - hotfix: Fix a bug on main.
    steps:
      - investigate: Find the cause.
      - fix: Fix it.
  - bugfix: Fix a bug on dev.
    inherit: hotfix
```

`bugfix` gets `hotfix`'s steps, workflow hooks, modes, runtime, and every other
setting. Its own keys replace the copied ones, so it can change its
description, runtime, or recommendation; it cannot declare `steps` or `hooks`,
because a workflow with other steps is a workflow of its own. A global hook
filtered to `workflows: [hotfix]` also runs for `bugfix`, and for anything that
inherits `bugfix` in turn. Only the name differs, and that is the point:
`ww/git` reads `branch_name_formats.bugfix` and `base_branches.bugfix`, so the
copy branches from and names its branches after its own entries. `discover`
marks the copy with "Same steps as `hotfix`."

## Recommending the next workflow

A workflow that is usually followed by another names it:

```yaml
- hotfix: Fix a bug on main.
  recommended_next_workflow: merge-to-main
  steps:
    - fix: Fix it.
```

When a `hotfix` run completes, its page tells the agent not to start anything
on its own but to ask the operator, through its choice menu, whether to start
`merge-to-main` on the same task, and shows the `start` command to run if they
agree. Nothing starts without that answer. An inheriting workflow keeps the
recommendation unless it sets its own, or `recommended_next_workflow: ~` to
clear it. A handoff workflow (one with a workflow transition) already starts
its successor and cannot recommend one.

## Rules and checks

A **rule** is a sentence a step's agent must follow, such as "Keep the public
CLI unchanged." A **check** is evidence ww collects itself: a command it runs
when the step completes. A rule may carry its own check, and a
`before_complete` hook with `on_failure: fix` is one too. The agent that did
the work never grades it: a claim that can be a command is run by ww.

Rules live in Markdown files grouped under the root `rules`, or inline in a
step's `rules` list; the [specification](specification.md#rules) has the
format. A group applies where its `workflows` and `steps` filters allow (each
`"*"` or a list of names, as on hooks), and a step may name a group to get it
regardless; `rules: ["*"]` names every group of the project, even in a
workflow ww ships.

```yaml
rules:
  python: [rules/python/]
workflows:
  - name: task
    steps:
      - name: develop
        description: Implement it.
        rules:
          - Keep the public CLI unchanged.
        hooks:
          before_complete:
            - argv: [pytest, -q]
              on_failure: fix
```

### On the step page

Every agent step lists its rules after the work instruction, each with its ID,
its globs and its `contains_in_file` and `contains_in_diff` strings (`*.php; in
file "Mailer"; in diff "flush"`), and its first sentence; the IDs of rules with
a check are collected on one line, "Checked automatically when you complete".
The section names `ww check <task>`, to see the checks' result at any time
without completing, and `ww rule <task> <id>`, to read a rule in full. A step
with more than 5 rules does not list them: its page counts the rules a verifier
judges and those ww checks, and tells the worker to list them with
`ww rule <task>` before starting, which prints the same list the page would.
The page asks the worker to say in its artifact, under a **Rules** heading, which rules
it applied and any deviation. `init`, hooks, and the workflow summary get no
rules. In the `auto` runtime the worker's page carries the section. JSON output
lists them as `rules`, each with `id`, `summary`, `paths`, `contains_in_file`,
`contains_in_diff`, `has_command`, `hook`, `check`, `interpretation`, and
`missing`.

A rule without a check is judged after completion by a verifier, not in the
step's own completion; the page says so. In `auto` the verifier is a new
worker; in `single` it is the same session, performing the verification item
as a reviewer (see [How a rule becomes a check](#how-a-rule-becomes-a-check)). A rule whose wording already has a converted
derived check is listed with the checked ones, and a judged rule shows the
store's interpretation under it.

### The fix loop

`complete` runs the step's checks before recording anything. When one fails,
the completion is rejected: nothing is saved, the artifact is kept only as a
draft, the step stays in progress with its worker, and `complete` exits
non-zero. The response is the fix page, `## Fix required: 2 of 5 checks failed
(attempt 2 of 3 for `lint`)`, with each failed check's rule text, how often it
has failed against its own limit (`Failures: 2 of 3 allowed.`), its command,
and the last 40 lines it printed, the rejected artifact under `### Draft
artifact`, then the same completion command; `fix_required` in JSON, with
`failures` and `max_fixes` on each failure and the `limiting` check. The
worker fixes the causes and completes again with the whole revised artifact,
which replaces the draft entirely; the accepted artifact file keeps the
rejected one under a **Previous attempt** heading.

A failed check always goes back to the worker, never to the operator, until
it has failed `max_fixes` times: the rule's own value, else `limits.fixes` in
`ww.json`, default 3. Each check counts its own failures, so the heading's
attempt is the count of the check nearest its limit, the one that will stop
the step, not a count of rejections: a step whose `lint` failed twice and
whose `tests` failed once is at `attempt 2 of 3 for `lint``. A verifier's
failing verdict counts for its rule like a failed check. When any one check
reaches its limit the task stops with `operator_reason: fix_limit` and the
last failures on the page. The operator chooses:

- `next --retry` gives the worker another round: the count starts again, and
  the next `next` hands the step back.
- `next --force --reason "<why>"` waives the checks: the worker completes
  the step once more without them, and its artifact records the waiver.

Both ask for confirmation; `next --yes` confirms for an agent that carries out
what the operator said.

A hook without `on_failure: fix` fails like any handler, stopping the task with
`operator_reason: handler_failed`.

### The change set

A check sees the files the step changed in `WW_STEP_CHANGED_FILES`,
newline-separated and relative to the step's directory, narrowed to its
`paths`, `contains_in_file` and `contains_in_diff`; a check whose globs match
none of them, or whose strings are in none of them, is not applicable and does
not run. Both `contains_in_file` and `contains_in_diff` are lists of plain,
case-sensitive strings in a rule file's frontmatter (no regular expressions).
`contains_in_file` looks at the file's whole text: a rule about "files that use
the mailer" is `paths: ["*.php"]` with `contains_in_file: [Mailer]`.
`contains_in_diff` looks only at the lines the step added or removed in the
file: a rule about "a change that touches the flush call" is `paths: ["*.php"]`
with `contains_in_diff: [flush]`, so editing another line of a file that
mentions `flush` elsewhere does not select it, while a new file contributes all
its lines. A file must match a glob and, for each key given, hold one of its
strings in that place; a file that is not UTF-8 text is not selected. The old
`contains` key is refused with a message naming the two. ww measures the
change set with git: when the step begins it records the tree of everything in
the working directory, tracked or not, using a temporary index, so the real
index, the stash, and the files are untouched; at completion it takes a second
tree and compares, and reads a file's changed lines from the diff between the
two. Work that was uncommitted before the step cancels out, a commit made
during it still counts, and deleted files, ww's own `.ww` state, and
`ww-rule-automation.json` are left out. Without git there is no change set:
the globs select every file in the directory, `.git` and `.ww` excepted, and
`contains_in_diff` reads the whole file, as `contains_in_file` does.

A rule without a check is narrowed the same way. When the step's worker
completes, each judged rule is matched against the change set: a rule with
`paths`, `contains_in_file` or `contains_in_diff` that select none of the
changed files is not applicable, no verifier judges it, and the artifact says
so; a rule with none of them applies to every change, even when the step
changed nothing, so an
unscoped judged rule is verified after every step. A step that changed no
files makes every scoped judged rule not applicable. When no judged rule
remains, the completion is recorded at once, without a verification item.

In a shell check a bare `$WW_STEP_CHANGED_FILES` splits on whitespace, which
suits `grep -L foo $WW_STEP_CHANGED_FILES` and `xargs`; paths with spaces need
`printf '%s\n' "$WW_STEP_CHANGED_FILES" | xargs -d '\n' …`. A check's full
output is a command-output artifact: `ww artifacts` lists it under the step
with a `check` field naming the check.

### A check that cannot run

A check that cannot run here is **unavailable**, not failed: the script it
runs is missing where ww reads its configuration (its `check` lists it under
`files` or reaches it as `{{ww.root}}/<path>` or `$WW_ROOT/<path>`, tested
before anything runs; the message names the file and the snapshot), the
`argv` program does not exist, or the shell
answered `command not found` or `not executable` (exit 127 or 126), as when
a check is written on a branch its tool has not reached yet. The worker is
not sent back for it, it counts toward no `max_fixes`, the rule statistics
ignore it, and a held completion never reuses it. Its rules are not left
unchecked either: the rule it belongs to, or the rules a derived check
covers, are judged by a verifier for that completion, as a converted check
whose configuration is missing is, and the verification page names the
check and the reason. The fix page, `ww check`, the operator's fix-limit and
dispute pages, and the step artifact list such checks apart from the failed
ones as `check unavailable: <reason>`.

### Rules and checks in a worktree of an older branch

ww's configuration, `ww.yaml`, `ww.json`, the rule files and the check
store, is never read from a task's worktree. In a Git project it comes from
the task's [commit of `config_ref`](#configuration-read-from-a-commit);
without Git it comes from the project root. A hotfix branched from a release
branch that predates the latest rules still gets them: rules and checks are
defined where ww reads its configuration and applied in the worktree. A
check's command runs in the step's directory against its change set. The
files the check declares are looked up where ww reads its configuration and
reached as `{{ww.root}}/<path>` (or `"$WW_ROOT/<path>"` in a `shell`
source); a check that declares files without naming that directory is
refused. A page whose working directory differs from that directory names it
and tells the agent to read ww's configuration there. `ww rules` shows rule
files by their absolute path there when run from anywhere else, so an agent
never opens a worktree's older copy.

### In the artifact

The step's artifact gains a `## Rules` section after `## Result`: one line per
rule with its status, `passed`, `not applicable`, `failed`, which only a
waiver lets through, `verified pass (by <verification item>)` for a rule a
verifier judged, `not applicable (no changed file in scope)` for a judged
rule the change set left out, `left out (by <step>)` for one a rule
selection left out, `verified fail (by <verification item>)` for a failing
verdict a [readonly run](#readonly-workflows-checking-without-changing)
reported, with each `file:line — what` nested under it, `passed (check
<name>)` for one a derived check covers, or `check unavailable (<reason>)` for a check that could not
run, with the verdict first when a verifier judged its rule instead; hook
checks carry `(hook)`. A rule is `self-declared` only when the operator
waived it, which skips its verification too. The section ends with the
waived IDs and the operator's reason for each, if any, and how many
completions ww rejected before this one.

### Letting an earlier step choose the rules

A workflow with an expensive step before the work, such as an `architect`
step before `develop`, can let that step choose which rules the work
gets:

```yaml
- name: architect
  description: Design the change.
  select_rules_for: [develop]
- develop: Implement the design.
```

Once `architect` completes, its worker, in the same session, gets one short
extra page: list the candidates with `ww rules candidates <task>`, then
`complete --select-rules develop=<id>,<id>` with a line on why as the
artifact (`develop=` keeps none). `develop` then sees, and its checks and
verifier apply, only the rules kept: every rule of the step is a candidate,
those with a check of their own or a converted check included (marked
`(checked)` in the candidates list), and a left-out checked rule's check
does not run. A left-out judged rule with `paths` or `contains_*` is still
judged when the change reaches its files, so work that drifts from the
design is still verified. Left-out rules show
in the artifact and in `rules stats` as `left out`. Without
`select_rules_for`, every step gets all its rules as usual.

Naming a step with substeps, `select_rules_for: [develop]` where `develop`
has `steps: [plan, implement, write-tests]`, chooses for each substep that
carries a rule, here `implement` and `write-tests`, each with its own
candidates and its own entry: `--select-rules implement=<id>
--select-rules write-tests=<id>`. A target `ww lint` accepts never fails
when the workflow starts.

Steps of an `items` body choose and are chosen for like any others, since
the body runs once over the whole collection: an `analyze` step can choose
the rules of the `fix` step after it in the same body. Steps of `children`
cannot, as each child task keeps its own state.

### Readonly workflows: checking without changing

Rules usually check what a step changed. To check code on demand, before a
review or on a branch someone else wrote, a workflow sets `readonly: true`:
its run leaves the repository as it was, applies the rules to the branch, and
reports what breaks them. The same setting suits a workflow that only acts
outside the repository, such as triaging tickets through a CLI or MCP server.

```yaml
workflows:
  - name: review
    readonly: true
    steps:
      - name: scope
        description: Decide which rules matter, and which files if not the branch.
        select_rules_for: [review]
      - name: review
        description: Review the code; report findings in the artifact.
        rules: ["*"]
      - name: tests
        argv: [scripts/test]
        on_failure: fix
```

- **Nothing is written.** Every page tells the manager and the workers to
  change nothing in the repository and commit nothing. ww checks it: tracked,
  untracked and ignored files, and git state such as commits, branches, tags,
  the stash, the index, hooks and config. A `complete` after a change is
  refused, for example `this run is readonly, but the repository changed
  before or during 'review': file src/app.py, ref refs/tags/v1; restore it
  ...`, and a command ww runs that changes something stops the run. ww's own
  files never count, and it restores nothing itself. It needs git: without
  it, a readonly workflow does not start.
- **Exceptions.** Caches and coverage output count too. List what may change
  with globs; a commit or a staged copy of such a file is still refused:

  ```yaml
  readonly:
    except: [.pytest_cache/**, "**/__pycache__/**"]
  ```

  For a shipped workflow, set it in `ww.json`:
  `{"workflows": {"ww-check-rules": {"readonly": {"except": [".mypy_cache/**"]}}}}`.
- **The current checkout.** `ww/git`'s branch, worktree, commit and merge
  hooks are left out of the run, so it works where the operator is and
  leaves no branch behind. A step that runs such a handler itself is refused
  when the workflow is compiled.
- **What the rules see.** Rules are applied to the branch's whole change
  set: the working tree compared with where the branch forked from its base
  (the `ww/git` `base_branches` entry for the workflow, else `default`),
  committed and uncommitted work together. `WW_STEP_CHANGED_FILES` lists
  those files, and verifiers judge the branch's diff. To check existing code
  instead, the selecting step names files: `complete --select-rules
  review=<id>,<id> --select-files review='src/billing/**,*.sql'` checks every
  file matching the globs, each whole, and the verifier is told to judge
  every line of them. With no globs and no branch changes there is nothing
  to check, and every rule is recorded as not applicable.
- **Failures are findings.** A failed check or a failing verdict does not
  send the step back: it completes, and its artifact's `## Rules` section
  lists `failed` with the check's output and `verified fail` with each
  `file:line — what`. There is no fix loop, fix limit or dispute. The
  `tests` command above, failing, is reported the same way, "Reported, not
  repaired: this run is readonly." on its record, and the run goes on.
- **Only the rules it names.** Root groups' filters admit nothing in a
  readonly workflow: a step gets the rules it lists, here `"*"`, every group
  of the project. A `scope` step therefore carries no rules of its own, and
  a rule its selection left out stays out.

ww ships one such workflow, `ww-check-rules`: a `scope`
step works out from the request which rules and which files, if not the
branch, to check, and a `check` step with `rules: ["*"]` reads the code
while ww runs the checks and the verifiers judge the rest. Start it as any
workflow, with the request as the requirements:

```bash
ww start TASK-7 --workflow ww-check-rules --agent claudecode \
  --requirements "Check src/billing against the architecture rules." \
  --description "Check src/billing against the rules"
```

### Running rules without a workflow

`ww rules run [<group>...]` applies rule groups to the code at once, with no
task and nothing recorded: every group when none is named. It checks what
`ww-check-rules` would: the branch's changes since it forked from its base
(the `ww/git` `base_branches` default), committed and uncommitted together,
in the checkout or worktree it is run from, or with `--files <glob>`
(repeatable) the existing files matching it, each whole. The rules are
planned and resolved as that workflow's `check` step does, even where the
project switched it off: each rule's own check runs, and so does a check
`ww-scriptize` converted its wording into, once for all the rules it
covers. Scoped rules apply only to the files they select.

```console
$ ./ww rules run privacy
# Rules: `privacy`

Applied to the branch's changes since it forked from `dev`, committed and uncommitted.
...
- `privacy/no-personal-data` — failed
...
## Result

1 check failed. Nothing was changed: report the violations to the operator, who decides how to fix them.
```

A rule with no check, or whose check cannot run here (an unavailable one,
such as a missing tool), is listed under "Rules for you to judge" with its
text and the files it applies to: the agent that ran the command judges it
and reports each violation as `file:line — what`. That is the agent's own
reading, not an independent verifier's; for that, run `ww-check-rules`.
Nothing is changed or fixed: the operator decides what to do with the
findings. The command exits 1 when a check failed, and `--json` gives the
files, every check's outcome and the rules to judge.

### How a rule becomes a check

A rule without a command is judged by a verifier, unless the
rule-automation store has a converted check for its wording: then ww runs
that check, for every step and task that has the rule. Verifiers only judge.
Building checks is the job of `ww-scriptize-rules`, a project task of its
own; see [Recording checks outside a task](#recording-checks-outside-a-task).

What ww knows lives in `ww-rule-automation.json` at the project root, a file
to commit, keyed by each rule's text hash; `checks` there are named, and one
check may cover many rules, the usual case for an ecosystem tool such as
deptrac, PHPStan, import-linter, ruff, or eslint, whose one configuration
expresses several rules. When a step begins, each of its rules without a
command is settled once: `converted`, checked by its store check while the
check's configuration files exist where ww reads its configuration, or `judged`. A store written by an earlier
ww may still hold the interim entries verifiers once wrote inside tasks, such
as an approach or a proposed check; ww reads them, and their rules are judged.

When a step's worker completes and its checks pass, ww holds the completion:
nothing is recorded, the artifact is kept as a draft, and **verification
items** are inserted before the step, one per distinct worker the rules ask
for through `agent`, `model`, and `reasoning` (else the step's). Each is its
own assignment: under `auto` the manager hands it to a new worker, so the
rule is judged by someone other than the step's author; under `single` the
same session performs it, and its page says to read the change as a reviewer
would, which is a structured self-check rather than an independent review. A
rule that needs an independent judge needs `auto` or a check of its own. The
verification page lists each rule, with its
scope (globs and `in file` / `in diff` strings) and, when they are fewer than the
step's, the changed files in that scope, the step's changed files once and
the `git diff` that shows them, and the path of the held artifact. The verifier judges those rules
and nothing else: it is no code review, which is another step's work. It gives
each rule a verdict, `fail` with `file:line — what` evidence or `pass` with
what it checked, as one `--rule-result` per rule,
`{"id": "<rule>", "status": "judged", "verdict": "pass", "checked": "<what>"}`,
or, with more than 5 rules, all of them as one JSON array in a file passed with
`--rule-results-file` (`-` for standard input), and writes nothing to the
store. A rule that says how to establish it, such as
running a test with the change reverted, is done that way, not passed from
reading alone. It judges what the step changed, reading the surrounding code
only as far as a rule needs: a violation in code the step did not change is
not the step's, unless the change brings it about, such as a new call inside
an existing loop. A failing verdict is a rejected completion, counting toward
the rule's `max_fixes` like a failed check. WW holds the original submission
and launches the built-in `fix-rule-violations` repair handler, then returns
the exact repair result to the same retained verifier session. In `auto`,
repair uses a separate worker; when nested delegation is unavailable the
manager relays findings and results unchanged. Every round is recorded.
The relayed message stays small however many rules the project has: it names
the rules by ID, lists only the verdicts that did not pass (the rest by ID in
`rules_passed`), and points to the verifier's findings by absolute path in
`findings_artifact` rather than copying them; the pages show each failure, and `ww rule <task>
<id>` a rule in full.
`verification.on_failure: {handler: my-fixer}` selects a custom repair;
ordinary handler/handlers/steps work supports its own settings and hooks.
Omitting it uses focused built-in repair with the source's effective worker
settings, without replaying the source action or hooks. A model override
without reasoning uses that model's default; a settings-only override such
as `on_failure: {model: repair-model}` keeps the built-in action. A repair
worker can dispute the reported source rules with the usual `dispute`
command. Alternatively a standalone
`verification.on_failure: {goto: redesign}` leaves the local cycle using
normal goto validation and limits, retaining failed evidence without accepting
the original completion. Fix limits still apply; assessment limits do not.
See [verification configuration](specification.md#verifying-rules-without-a-command).
The next round judges every rule again, the
ones the previous round failed listed first with their failures, to confirm
the fix before the rest. Once every rule passes, ww records the held
completion as submitted.

`discover --json` (`rules_notice`) and the first page of `start` say how many
declared rules have no check yet and suggest the `ww-scriptize` skill, which starts
`ww-scriptize-rules`. The notice never blocks a task; it is left out
while `ww-scriptize-rules` is switched off, and on the pages of
`ww-scriptize-rules` itself. `ww lint` warns with the IDs of those rules,
suggesting `ww-scriptize-rules` only while it is switched on, hints at the
judged rules with neither `paths` nor strings, "verified on every step; add
paths, contains_in_file or contains_in_diff to narrow", and lists store
entries whose wording no
rule has any more; only `ww rules prune`, after listing them and asking the
operator, deletes the orphans.

### Guiding the checks: `rules.check_guidance`

`rules.check_guidance` is free text, in the operator's own words, for whoever
builds a check, such as how the project runs its tools:

```json
"rules": {
  "check_guidance": "Development and quality checks run inside the docker container, on the worktree. Write every new check to run inside the container and act on the worktree, never on the host. Run a check on the host only when it uses nothing but the standard Linux tools, or when the host's tool versions, such as PHP, match the container's."
}
```

`ww rules --json` carries it as written, as `check_guidance`, and
`ww-scriptize-rules` follows it for every check it builds; it wins over ww's
defaults there. Like any setting, it can live in `ww.local.json` for the
operator alone. The `ww-rule` skill and ww's setup workflows honour it for
the checks they write, and `ww-suggest` proposes it when `project.md` records
a wrapper, such as a container, that checks must go through.

A project that wants no checks built leaves `ww-scriptize-rules` unused, or
switches it off with `"workflows": {"ww-scriptize-rules": {"enabled":
false}}`, which also silences the notice; its rules without a command are
judged on every completion. A check the team finds wrong can be undone at
any time:

```console
./ww rules revoke deptrac --reason "too slow for every step"
```

`rules revoke` shows the check, asks (`--yes` skips the question, and
without a terminal it refuses), and rejects the check and the rules it
covers, so they are judged by a verifier from then on. It changes only the
store: the YAML, the rule files, and the check's configuration files, such
as `deptrac.yaml` and an installed dev dependency, stay for you to keep or
remove.

### Checking early and disputing a check

A worker need not complete to learn what the checks say: `ww check <task>`
runs the step's checks against what it changed so far and prints the
failures as the fix page would, or `All checks pass`, plus the rules a
verifier will judge once it completes. Nothing is recorded: no attempt
counts, and the output is not kept. It exits 1 when a check fails; a check
that cannot run here is listed apart as `check unavailable: <reason>` and is
no failure.

A check can be wrong for a change. After a rejection, instead of bending its
work around the check, the worker may dispute it with
`ww dispute <task> --rule <id> --reason "<why>"`, naming the ID the fix page
shows; `--rule` is repeated when several checks are wrong for the same
reason, and the dispute is refused as a whole when any ID failed no rejected
completion. The task stops with `operator_reason: check_disputed`; the page
shows each disputed check, its last output, and the worker's argument, and
`disputes` in JSON lists them with their reason. Each check gets its own
entry in the dispute log. The operator decides for them all at once:

- `next --retry`: the checks stand. The rejection still counts toward
  `max_fixes`, and the step goes back to its worker with the fix page.
- `next --force --reason "<why>"`: the disputed checks are waived for this
  step only; the worker completes again without them, and the artifact
  records the waiver.

A dispute changes nothing in the rule-automation store. Every dispute is also
kept in `.ww/rule-disputes.json`, and `ww lint` lists each disputed ID with
how often and where it was last disputed, since a check disputed again and
again deserves a look at its wording or command.

### Recording checks outside a task

A check is built once for the project and recorded outside any task's
verification, by `ww-scriptize-rules` or by hand:

```console
./ww rules convert phpstan --covers php/no-new-services php/typed-returns \
  --config phpstan.neon --proven \
  --check-argv -- vendor/bin/phpstan analyse --configuration '{{ww.root}}/phpstan.neon'
./ww rules decline docs/tone --reason "A matter of review."
```

A check's `--config` files are read where ww reads its configuration, while
its command runs in the step's directory, which may be a worktree of an
older branch. The command reaches them as `{{ww.root}}/<path>` (or
`"$WW_ROOT/<path>"` in a `--check-shell` source), and a check with
`--config` that does neither is refused. In a Git project, tasks read
configuration from a commit, so `--config` refuses a file that Git ignores.
The check runs in tasks once it and its files are committed on `config_ref`;
in a running task, it runs after `ww config refresh`.

`--check-argv -- <arg>...` goes last: everything after `--` is the check's
argv, so the tool's own options, such as `--configuration` or `--select E`,
are not taken for ww's. Without `--`, `--check-argv` takes the arguments up
to the next option.

`ww-scriptize-rules` (the `ww-scriptize` skill) does this for every rule that
needs it, on a branch of its own. Its collect and build steps hold the
worker to the change set: ww runs each check with the files the step
changed in `WW_STEP_CHANGED_FILES`, already narrowed to the rule's globs, so
a check examines only those files and passes them to its tool, and never
diffs the branch against a base branch or scans the whole repository, since
a step must not fail on files it did not change. The proof runs the check
twice with the variable set by hand, once to the violating file, which must
fail, and once to an unrelated file, which must pass, before the sample of
real files. `rules convert` shows the check with its command in full, its config files,
the rules it covers with where each stands now, and anything else it
changes, and asks; `--yes` stands for the operator's answer,
and without a terminal it refuses. It creates the check, or replaces an
existing one's command, configuration and coverage; a rule it no longer
covers goes back to not scriptized. `rules decline` records rules as not
convertible: a verifier judges them, and `ww-scriptize-rules` leaves them out
from then on. Both
take `--dry-run`. `rules --json` gives each rule's `scriptize` state:
`command`, `converted`, `not_convertible`, `rejected` or `unscriptized`.

A converted check runs in a step only when all of its `config` files exist in
the directory the step's checks run in. A check built on a branch that is not
merged yet therefore does not run in another task's worktree: its rules are
judged there, and the step page, like the verifier page, says why, naming
the missing file.

### Reading the rules

`ww rule <task> <id>` prints a rule or check as the run's plan froze it:
its text, globs, file, command, and the steps that carry it. `ww rules` lists
declared groups, each step's own rules, and every workflow step a `steps`
filter can name, including nested steps and items substeps. Each target has
its path, whether it is agent-owned, the groups that reach it, and the rule
counters. JSON exposes the targets and counters with the same information.
`ww rules prune` lists and asks before deleting store entries no declared rule
uses; `--yes` skips the question. `ww rules revoke <check>` rejects a converted
or proposed check and the rules it covered.

### Rule statistics

ww counts what every settled completion of a step decided about each of the
step's rules: a completion accepted, or one rejected because a check or a
verifier's verdict failed. A rule counts once per settlement: `applied` when
it was evaluated, `checked` or `judged` by how, `check_failures` or
`judged_failures` when that evaluation failed it, `waived` when the operator
let the step complete without it, `not_applicable` when the change set
selected none of its files, and `left_out` when an earlier step's rule
selection left it out. A step rejected three times by one rule's check
and then accepted counts that rule as applied 4, checked 4, check failures
3. Each rule also keeps when it last applied and last failed, and the task,
step and kind (`check` or `verdict`) of the last failure.

The counts live in `.ww/rules/stats.json`, keyed by rule ID with the hash
of the wording last evaluated alongside, so they follow a rule through
rewordings. The file is ww-owned, local to the checkout, and never
committed: `.ww` is ignored. ww writes it under its own lock, and a count it
cannot write is dropped; it never fails the completion. A file a newer ww
wrote is left alone: its counts wait for that ww.

`ww rules` shows each rule's counters and last failure under its line, and
`--json` carries them as `stats`. `ww rules stats [--json]` lists every
declared rule, the most failing first (check and verdict failures together),
then the most applied, then by ID, and marks the rules never applied. `ww
lint` hints at a rule waived or left out five times or more without ever
applying: it may be scoped wrong, or no longer worth keeping. The ww-rule
skill reads the counters to propose amending a rule that fails often and
retiring one that is never applied, each on the operator's confirmation.

### Writing rules with the ww-rule skill

Rules are easiest to add in conversation. Invoked as `/ww-rule`, or when you
ask an agent to add or change a rule, the `ww-rule` skill carries the
judgment: it reads the groups and the real workflow and step names from
`ww rules --json`, splits what you said into atomic obligations,
tells a new rule from an amendment of an existing one or a change of where a
group applies, prefers a scoped rule, with `paths` globs and strings when the
rule is about particular files or constructs (`contains_in_diff` for what the
change touches, `contains_in_file` for the files that use something), since ww
skips a scoped rule the step's change set never touches, and counts what
each glob matches, places it in a group whose filters fit, and
rewrites it as one imperative sentence with the rationale below. It shows
you one confirmation block, with each rule's ID, group, filters, globs and
match counts, sentence, and whether it is new or replaces an existing one,
and writes nothing before you answer. `/ww-rule split <file>` does the same
for every item of a prose document, in one batch; `/ww-rule from-review`
turns the lasting conventions in a task's last review or fix page into
rules.

The skill writes only through `ww rules` commands, which validate every
write: each loads the configuration as ww would once the write is made, and
when that fails, or the write would not have its effect, every file is put
back and the command reports why. `--dry-run` runs the same validation and
writes nothing. Nothing is committed.

```console
$ ww rules add --group php --dir rules/php --workflows task --steps develop
Added rule group `php` (rules/php/) to ww-rules.yaml.
Added ww-rules.yaml to imports in ww.yaml.
Warning: rules/php holds no rule yet, and git does not keep an empty directory: add one with `rules add php --text ...` before committing.
Reaches these steps (an agent step's page shows it):
- task: develop
$ ww rules add php --text "Put every \`*Service.php\` under \`src/Service/\`." --paths "src/**/*.php"
Created rules/php/put-every-service-php-under.md: rule `php/put-every-service-php-under`.
`src/**/*.php` matches 14 file(s) now.
Reaches these steps (an agent step's page shows it):
- task: develop
```

- `rules add <group> --text "<sentence and body>"` creates a rule file in the
  group's first directory, named after the first five words of its first
  sentence unless `--id` names it, with `--paths` globs, `--contains-in-file`
  and `--contains-in-diff` strings (it reports how many files hold each, and
  warns about a `--contains-in-file` string found nowhere) and a check from
  `--check-shell` or
  `--check-argv` and `--assert empty|eq:<value>`. It never overwrites a file.
  A group that lists its rule files one by one instead of a directory gets
  the file beside its last one, or in `--dir <path>`, and the file's path
  appended to its `rules` list: `ww-rules.yaml` is rewritten whole; `ww.yaml`
  or another file of yours gains that one line, checked to change nothing
  else, and the command refuses with the line to add by hand when the list is
  written in a way it cannot extend (flow style, an anchor). A group that
  names only other groups needs `--dir`.
- `rules add --group <name> --dir <path>` adds a root group, with optional
  `--workflows` and `--steps` filters. ww never rewrites
  `ww.yaml`: the group goes into `ww-rules.yaml` next to
  it, a file ww owns and rewrites whole, and the repo file gains one entry
  under `imports` the first time, checked to change nothing else.
- `rules edit <id> --text ... --paths ... --contains-in-file ...
  --contains-in-diff ...` replaces a rule file's body, globs or strings of
  either kind and keeps every other line. A new wording has a new
  hash, so the command says which rule-automation store entry stops matching
  and, when the old wording had an approved check, that `rules promote` keeps
  it.
- `rules move <id> <group>` moves the file, unchanged, into another group's
  directory, or beside the last file of a group that lists files and into its
  `rules` list as `rules add` does; its wording, and so what the store knows
  about it, stays.
- `rules filter <group> --workflows ... --steps ...` changes where a group of
  `ww-rules.yaml` applies (`--workflows '*'` writes `"*"`; `--all-workflows` and
  `--all-steps` remove a filter, which also means all); a group declared
  elsewhere is yours, and the command says what to write there.
- `rules promote <check>` copies an approved store check into the `check`
  frontmatter of every rule file it covers, its `config` files into the
  check's `files`, so the configuration snapshot keeps copying them, and
  removes the check and those rules' entries from the store, since a rule
  with its own command is never looked up there. It refuses a check that is not converted, or that has a
  pending revision an earlier ww left, and a rule written in a step's own
  `rules` list.

Each command ends with the steps the rule or group now reaches. `ww rules`
names the approved store check of a rule without a command of its own
(`store_check` in `--json`), which is what a promotion would copy.

In the `auto` runtime a worker that keeps asking for its page after its
assignment ended is not given the manager's own work: its assignment token no
longer opens anything (see [Assignment tokens](#assignment-tokens)), and for a
`role: manager` or interactive step `instruction --role worker` names the step
as the manager's and offers no completion command.

### Rules from extensions

An extension may ship rule groups through its `rules`, each a
`RuleGroupContribution` naming the group, its absolute paths or other group
names, and optional filters. A project gets them by listing the extension in
the root `ww.json` `extensions`, even with an empty section;
a group name also declared in the YAML is an error.

`ww lint` ends with `Rules: N groups, M rules` when the configuration declares
any, after a notice for each absolute rule path.

## Workflow hooks, variables, and transitions

### Workflow hook scopes and ordering

These are workflow hooks, the lifecycle phases of `ww.yaml`;
the agent's own hooks, installed with `ww hook`, are
[agent hooks](#agent-hooks). Workflow hooks share the same handler syntax. Global hooks can filter with `workflows`
and, for step lifecycle phases, `steps`; workflow hooks can filter step lifecycle
phases with `steps`; step hooks cannot use either filter. The workflow boundary
positions are `before_start_workflow`, `before_complete_workflow` and
`before_abandon_workflow`, the last run only when a later start abandons the
run (see [Execute a workflow](#execute-a-workflow)). They run
once in global → workflow order, cannot use `steps`, and cannot be declared at
step scope. Step lifecycle positions are `before_start`,
`before_complete`, and `after_complete`, and run in global → workflow → step
order for every matching step.
Step filters accept bare names at any nesting level or slash-separated logical
paths such as `plan-and-fix/fix` when only one substep should match.
Hooks, rule groups and automatic modes take one filter shape: `workflows` and `steps` are each
`"*"` for all or a list of names (`workflows: [task, bugfix]`); a bare name is
not a list, and `"*"` cannot be mixed with names. One difference: `[]` on a
hook means all, like omission, while on a rule group it means the group applies
only where a step names it. The
[specification](specification.md#workflow-and-step-filters) has the table.

A singular hook is written directly as the normal handler shape; there is no
`handler` wrapper. A name-only mapping references a catalog handler, while
action keys define an inline handler. Use `handlers` only to run multiple
ordered handlers under shared `workflows` and `steps` filters. Each grouped
entry uses that same handler shape, including the named-entry shorthand, and may
carry its own action selection. Put `handoff_to: "{{workflow}}"` directly on a
hook to declare a transition.

### Variables and metadata

Interpolations use `{{name}}`, with double braces everywhere. Every value ww
provides lives under `ww.`, so a name without it is always a variable a step
handed back: `{{ww.task.id}}` is the task's ID and `{{ww.task.workflows}}` the
ordered workflow-name list, joined by commas. `{{ww.task.slug}}` is the task ID
as one path component, each `/` of a child task's `parent/child` ID replaced
by `-` (`TASK-42/A` reads `TASK-42-A`), for file names, branch names and other
places a slash would nest or split the ID.
The core `{{ww.task.workspace_dir}}` variable is always the canonical directory for
the task: the project root by default, the configured project directory when a
task was started with `--project`, or the selected task checkout when an
extension such as `ww/git` supplies one. A step or handler with a
[`workdir`](#choosing-where-a-step-works) other than `task` reads the directory
it chose instead. `{{ww.project.name}}` is that project's name
and `{{ww.project.dir}}` its directory, both empty for a task in the root;
`{{ww.project.dir}}` keeps pointing at the project even after a worktree moves
the task workspace. `{{ww.project.names}}` lists every configured project name, joined
by commas. `{{ww.root}}` is the directory ww reads its configuration from:
in a Git project, the read-only copy of the task's
[commit of `config_ref`](#configuration-read-from-a-commit), otherwise the
project root; never a task worktree. `{{ww.executable}}` is how the commands ww prints invoke ww, `./ww`
or the configured [`executable`](#choosing-the-ww-binary), so a step's text can
name a ww command as ww's own pages do: ``Run `{{ww.executable}} onboarding` ``.
Values under `{{ww.<namespace>.*}}` come from a configured extension, such
as [`ww/git`'s branch](#template-values-from-wwgit); a variable may not be
named `ww` or start with `ww.` (or `__`).
A handler's `variables` list declares what the step hands back, read later as
`{{name}}`. Each entry supports either `name` plus an optional `description`,
or the same compact `name: description` shorthand as handlers and steps, and
the performer passes it with `complete --variable name=<value>`. A bare string,
`- name`, is a value an automatic action returns itself. A step's values are
available to its completion hooks and later plan items.

A value an automatic handler asks for is consumed by it: once the handler has
run with it, ww removes the value from the run again, unless a later hook of
the same completion asks for it too, in which case it stays until that hook
has run. The next handler that asks for the same name, a `git-commit` after a
review group or one that is a step of its own, therefore requests it afresh
(`awaiting_input`) instead of running silently with the message an earlier
step supplied. A failed handler releases its values the same way when it is
retried, keeping them on its record so the request can show what it was given
last time. A handler with a precondition asks only when it needs the value:
`git-commit` needs no message while the task workspace has nothing to commit,
so such a value is optional on the step's completion (the page says so), and
when it is left out ww asks for it only if the workspace changed; a clean one
commits nothing without a question.

When several automatic completion hooks request the same variable with the
same description, ww asks for it once and gives that value to each hook.
For example, project and workflow commit hooks share one `commit_message`.
Different descriptions for the same name are a conflict: the error names the
variable and both requesting plan items. A supplied `--variable` still appears
only once in the completion command.

```yaml
variables:
  - workflow: The workflow name corresponding to one of {{ww.task.workflows}}.
```

Use `saves` on an agent-owned handler or step to retain values. Each entry is a
prefixed path with an instruction: `metadata.<path>` keeps a value across
workflow runs of one task, `project_metadata.<path>` shares it with every task
in the project, `documents.<name>` updates a [document](#documents), and
`item.field.<name>` sets a [custom item field](#custom-item-fields). The path
after the prefix is the storage path, and the prefix is the scope:

```yaml
steps:
  - name: create-jira
    mcp: jira
    description: Create the issue and retain its ID.
    saves:
      - metadata.integrations.jira.issue_id: The ID of the created Jira issue.
  - name: inspect-jira
    description: Inspect {{ww.metadata.integrations.jira.issue_id}}.
```

The completion instruction includes every required value as a named argument,
its path written as in `saves` without the `metadata.` prefix:

```console
ww-agentic-workflows complete TASK-123 --role worker \
  --metadata integrations.jira.issue_id="PROJ-456" --artifact="<result>"
```

Shell and argv handlers automatically retain stdout when they declare
metadata entries in `saves`. For example, this handler finds an existing PR or
creates one, then stores its URL for later steps:

```yaml
handlers:
  - create-github-pr: ~
    shell: |-
      set -eu
      branch=$1
      base=$2
      repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
      url=$(gh pr list --repo "$repo" --head "$branch" --base "$base" \
        --state open --json url --jq '.[0].url // empty')
      if [ -z "$url" ]; then
        url=$(gh pr create --repo "$repo" --head "$branch" --base "$base" --fill)
      fi
      printf '%s\n' "$url"
    args: ["{{ww.git.branch}}", "{{ww.git.base_branch}}"]
    saves:
      - metadata.github.pr_url: The pull request URL.
```

Later steps use `{{ww.metadata.github.pr_url}}`. ww saves the full stdout with
outer whitespace removed only after successful execution and assertions.
Send diagnostic messages to stderr to keep them out of the saved value.
`project_metadata.<path>` and `append: true` also work: an append entry receives
the whole output as one list value. Interrupted publication resumes from the
committed result without rerunning the command.

Metadata is task-scoped rather than workflow-scoped. `ww` stores it as a nested
object under `metadata` in `.ww/tasks/<task-id>/metadata.json`; a later run can use the
same `{{ww.metadata.<path>}}` reference. Metadata leaves are strings. A new value
may replace the same path, while a leaf/object path collision is rejected.
Inspect the complete object as JSON with `ww-agentic-workflows metadata TASK-123`.

A leaf declared with `append: true` is a list that grows across completions and
runs. Each completion passes the path once per value, or not at all, and ww
appends the values to what is stored, dropping repeats, without touching other
keys. The leaf interpolates as a comma-separated list, and as an empty string
before anything was saved, so a prompt never shows a raw placeholder. This is
how one task remembers the pull request threads it already handled across
several review passes:

```yaml
- process_pull_request: Create one work item per unresolved reviewer thread.
  items:
    report: Reply in the thread and resolve it.
    saves:
      - metadata.pull_request.handled_comments: The root comment id of the thread you just resolved.
        append: true
- get_pull_request_comments: >-
    Threads whose root comment id is in {{ww.metadata.pull_request.handled_comments}}
    are already handled; list them as needing no work.
```

```console
ww-agentic-workflows complete TASK-123 --role worker \
  --metadata pull_request.handled_comments=4711 \
  --metadata pull_request.handled_comments=4718 \
  --artifact="<result>" --summary="<handover>"
```

Inside an items context, declare `saves` on the substep that produces the
value; an `item.field.<name>` entry there must be set on every item of the
collection before that substep completes.

Use a `project_metadata.<path>` entry for values shared by every task in the
project. Project metadata has an explicit interpolation namespace so the
ownership of a value is visible where it is consumed:

```yaml
steps:
  - name: discover-environment
    description: Determine the shared staging URL.
    saves:
      - project_metadata.environments.staging.url: The staging environment URL.
  - name: deploy
    description: Deploy to {{ww.project_metadata.environments.staging.url}}.
```

The completion command still uses `--metadata`, with the path written as in
`saves`: `--metadata project_metadata.environments.staging.url=<value>`. Project metadata is stored as nested JSON in
`.ww/metadata.json` and can be inspected with
`ww-agentic-workflows metadata --project`. Project metadata is resolved live;
copy a value into task metadata when a task needs a stable snapshot. The `ww.`
namespace of project metadata is ww's own, holding its [onboarding
state](#onboarding-state); a `saves` entry under `project_metadata.ww.` is a
configuration error. Metadata
is plain runtime state and should not be used for secrets.

Every workflow also receives ww's built-in `update-workflow-summary` handler as
its final `before_complete_workflow` action. It asks the agent for a concise
goal/result summary, and ww writes that value to the task run ledger when the
run completes. No `ww.yaml` configuration is needed. Its instruction
lists every ordinary step's handover of this run in order, each with its
artifact, and tells the agent to build the summary from those alone, so the
summary cannot borrow counts or statuses from other runs or stale material. It
requests the run's ordinary worker selection (`auto`), unlike `init`, which
requests `cheapest` / `low`; `builtins.workflow_summary` in
`ww.json` overrides that.

## Interactive steps

Some work is a conversation with the person operating ww: agreeing an
architecture, or performing a manual test case and reporting what happened.
Mark such a step `interactive: true`:

```yaml
- think_about_architecture: >-
    Set up the architecture. Discuss it with the operator: listen, ask
    questions, clarify edge cases.
  interactive: true
```

The conversation comes first and is held in the session that can talk to the
operator. The agent presents, asks, listens, responds to questions and
corrections, and records nothing while they talk. Clear contextual completion,
such as "done", "I'm done", "looks good, continue", or an appropriate final
choice, lets the agent finish; if intent is ambiguous, it asks naturally
whether to continue or finish. "Done for today" can mean pause, leaving the
interaction open to resume later. One command records both sides, verbatim,
and ends the interaction:

```console
ww-agentic-workflows interact TASK-123 --role manager --transcript - --end <<'EOF'
Agent: Proposed: a listener dispatches a queued job per upload.
Operator: Resize through the queue; upload never waits.
Agent: Agreed: the upload returns before any image work starts.
EOF
```

`--transcript` reads a file, or stdin with `-`. A line starting with `Agent:`
or `Operator:` (also bold, as `**Operator:**`, in any case) starts an entry,
and the lines up to the next marker belong to it; text before the first
marker is refused. The entries keep their order and carry one recording time.
`--operator-said` and `--agent-said` record a single entry, and `--end` alone
ends an interaction whose entries are already recorded.

Every entry is appended to one file per task,
`.ww/tasks/<task-id>/interactions.md`, never rewritten, each headed by the time,
run, step, and speaker, so the file
reads as the task's whole history of operator involvement;
`ww-agentic-workflows interactions TASK-123` prints it. The step's page shows
the conversation recorded for it so far.
Completing an interactive step is refused until at least one entry was recorded
and the interaction was ended. The step's artifact and handover are written as
usual; what goes into them is the agent's judgement.

For work where the operator wants to follow each action and edit, set
`explicit: true` on a workflow or step. The agent describes each meaningful
operation before it begins and shows the concrete edits for every changed file
afterward. Large edits can use a focused diff artifact; the agent still names
each changed file and redacts secrets. Structural groups, items substeps,
and child stages inherit the setting, and a nested step can turn it off with
`explicit: false`. The compiled plan preserves the resolved value across
resumption. WW-owned automatic handlers continue to show their command and
result through ww's existing output.

When the operator's answer is one of a few outcomes, declare them as `choices`
and ww turns them into a real pick rather than free text:

```yaml
items:
  analyze: Show the test case to the operator.
  interactive: true
  choices:
    - pass: The test case passed.
    - fail: The test case failed; no comment.
    - fail and give comment: The test case failed; the operator explains why.
    - skip: Skip this test case.
```

The page lists choices in order and tells the agent to use the host's native
choice tool when available, following its actual schema, and otherwise show a
numbered list in chat. For Codex, inspect the available question-tool schema
and use its supported structured options when offered; use a text-only
question only when required by that tool. Keep the pick pending until the
operator explicitly answers. A timeout, dismissal, or preselected value is not
an answer. The named tools for the other
integrations are `AskUserQuestion` in Claude Code and `AskQuestion` in Cursor;
an agent declared in `ww.json` names its own with `question_tool`, and custom
agents get the numbered list. Cursor's tool name comes from the
[askmux](https://github.com/iShaldam/askmux) question-tool matrix (MIT,
Copyright (c) 2026 iShaldam). The pick goes in the
same recording call, `interact --transcript - --choice "<label or number>"
--end`, a comment the operator adds is part of the transcript, and ending the
interaction is refused until a choice was recorded. The chosen label is kept on the step record and in the interactions
file.

The limitation to know: a delegated worker is a subagent and cannot talk to the
operator. An interactive step is therefore always performed by the session that
holds the conversation, the manager in the `auto` runtime: it is a
`role: manager` step, and the step's profile, agent, model, and reasoning
are ignored. For a manual-testing workflow, put `interactive: true` on an
items substep: the manager presents the test cases, records the operator's
results, ends the interaction, resolves and reports each case, and completes
the step once. Running
`next` again while such a step is open shows its page again, as it does for
any open step in the `single` runtime; `complete` is not the way to leave an
interactive step before the conversation ended. Only a worker's open item is
refused, and the refusal names the ways out: `instruction` to see its page,
`complete` to finish it, `next --reassign` to dispatch it again.

A conversation is recorded once, when it ends. A session that ends in the
middle of one has not recorded it, and ww does not recover it from the
session's transcript: the next session asks the operator where they were.

### The operator page

Declare `interactive: page` on an ordinary substep inside an items context. The
browser shows that collection's records and keeps one answer per item, scoped to
the concrete interactive step and run. The local page is served by
`interact --await` for the duration of the wait. Answers survive interrupted waits.
When all answers are present, WW records them as interaction input. The agent
then applies fields, explicitly resolves/reports each obligation as instructed,
and completes the step. An answer is evidence; it never implies a successful
test, a fix, a report, or automatic step completion. With `choices`, each item
gets its own choice on the sheet, so ending the interaction needs no single
`--choice`. Several substeps of one context may use the page; `interactive:
page` on the `items` step itself or outside an items context is a
configuration error.

```yaml
workflows:
  - name: manual-tests
    steps:
      - cases: Register the test cases.
        items:
          persistent: true
          steps:
            - execute: Collect outcomes from the operator.
              interactive: page
              choices:
                - pass: The test passed.
                - fail: The test failed; explain what happened.
            - record: Record actual outcomes, resolve each case, and report results.
```

Closing the page or pausing does not authorize reopening it automatically. The
agent follows the operator's normal continuation or pause instructions.

## Documents

Metadata holds small values that steer a workflow. A document is the durable,
free-format counterpart: a file a workflow builds up and returns to across
runs, such as the test cases derived from an issue that a second run refines
after the issue changed and a `build-test-report` workflow reads later.
Declare documents once at the root; a task-scoped document lives under the
task directory, a `scope: project` one under `.ww/documents`, and a `scope:
user` one in the user configuration directory, shared by every project of the
user, unless `path` places it elsewhere in the
project (for a user document, elsewhere in the user directory), for example
`documentation/issues/{{ww.task.id}}/notes.md`, which then resolves inside the
task's worktree when the run has one:

```yaml
documents:
  - test_cases: The test cases derived from the issue, kept current across runs.
workflows:
  - name: derive-tests
    steps:
      - derive: Analyze the issue and derive test cases.
        saves:
          - documents.test_cases: One checklist item per case; keep items that still hold.
  - name: build-test-report
    steps:
      - report: Build the report from {{ww.documents.test_cases}}.
```

A step whose `saves` names a `documents.<name>` entry sees a "Documents to update" section
naming each document, its absolute path, whether it exists yet, and the
instruction. Its worker edits the file in place, the one exception to the rule
against writing under `.ww`. On completion ww checks that each promised file
exists and journals who updated it, run, step, time, and content hash, in the
task's `documents.json` or the project's. `{{ww.documents.<name>}}` resolves to the
absolute path for the current filesystem, like the worktree path does, so a
task started on the host reads correctly inside a container. `reset` removes a
task's journal and the documents kept under its `.ww` directory, as it removes
the task's metadata; a document declared with a `path` is the workflow's own
file and stays in place.

`ww-agentic-workflows documents TASK-123` lists every declared document with
its scope, path, whether it exists, and its last update; without a task ID it
lists the project-scoped ones.

## Artifacts and dependencies

Agent-owned steps save their full Markdown result as an artifact by default.
Use `artifact: false` for work that has no durable output. Ordinary step
artifacts and hook artifacts keep their configured ownership and paths.

`artifact_from` names an earlier artifact-producing step and adds its artifact
to the later step's instruction; execution still follows the written order.
A list, such as `artifact_from: [plan, research]`, names several: each resolves
on its own by the rules below, and the instruction gives them in the order
written, one paragraph each, with a step that supplied nothing named as such
while the others are still given. A list may not be empty or name a step twice.
Nested steps may refer to earlier siblings or to the nearest earlier step at
any enclosing level, up through the workflow's top-level steps and `init`.
An assessment outcome may name its assessment, and an items substep may name
its `items` step, because those containers have completed before their nested
work begins. The instruction names the dependency by its plan path, such as
`review/check`, which is how `ww artifacts` lists it.

A plain group or selected assessment outcome supplies the latest completed
descendant artifact. An assessment outside its chosen outcome gets the latest
artifact saved inside that outcome. Items substeps and per-child descendants count;
the selected outcome is the one that contributes. If no descendant saved an
artifact, an assessment falls back to its own answer when available. Otherwise
the page says that no artifact is available. Validation accepts a dependency
only when some path inside it can save an artifact, or the assessment itself
provides one. The instruction gives the artifact's file path.

```yaml
handlers:
  - name: analyse
    steps:
      - assess:
          assess: Is the cause clear?
          outcomes:
            positive: {handler: investigate}
            negative: {handler: research}
workflows:
  - name: medium-task
    steps:
      - name: analysis
        handler: analyse
      - name: develop
        description: Implement the change.
        artifact_from: analysis   # investigate's or research's artifact
      - name: review
        description: Review the change against the analysis.
        artifact_from: [analysis, develop]   # both, in this order
```

Filesystem artifact names begin with each step's one-based declaration ordinal
among its siblings. Nested containers reset the ordinal for their children, so
a workflow with `init`, `investigate`, and a `plan-and-fix` group is stored as:

```text
steps/
  01-init.md
  02-investigate.md
  03-plan-and-fix/
    01-plan.md
    02-fix.md
```

The `Step N of M` line in each step artifact's workflow context uses the same
ordinals: `N` is the file's ordinal, dotted for a nested step (`02-fix.md`
under `03-plan-and-fix/` reads `Step 3.2 of 3`), and `M` is the number of
top-level steps the workflow declares, so a group counts once and the total
does not change when items, children or a replan add plan items mid-run. The
artifact of a step performed by an identity request (`REQUEST-…`) is
numbered the same way once it is written into the bound task.



These prefixes describe the workflow hierarchy, not the flat lifecycle-plan
position. Hook artifacts use their plan position within the target step's
`.hooks/<phase>/` directory.

```yaml
workflows:
  - name: task
    steps:
      - name: research
        description: Investigate the change and record the findings.
      - name: implement
        description: Implement the change.
        artifact_from: research
      - name: review-and-fix
        steps:
          - name: fix
            description: Fix what the review found.
            artifact_from: research

      - name: notify
        description: Report that implementation is complete.
        artifact: false
```

## Bounded item collections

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

## Ordinary work and recovery

An agent investigates, edits, tests and refines its work within one ordinary
step, completing it when its requested outcome is ready. Use completion checks
or automatic commands with `on_failure: fix` to return failures for repair.
Separate review roles remain explicit linear steps. A further independent review
requires explicit new work.

## Parent and child tasks

A step with `children` splits a parent task into child tasks, then runs every
child with one workflow; the parent continues after the last child completes.
Child tasks live under the parent task directory and are intentionally limited
to one level for now.

```yaml
workflows:
  - name: feature
    steps:
      - name: split-work
        description: Split the feature into stories.
        children:
          description: One child per story.   # optional splitting guidance
          workflow: implementation

  - name: implementation
    steps:
      - name: implement
        description: Implement this child task.
```

While the step collects, record each child:

```console
ww-agentic-workflows add-child TASK-123 --text "Implement the API"
```

Without `--id`, ww uses the configured `task_format`, the child's project's
own when `--project` names one that sets it, else the root's, or the usual
generated `TASK-<timestamp>` ID when no format is configured. `{{timestamp}}`,
`{{digit}}`, and `{{uuid}}` are the supported placeholders. Supply `--id TASK-123.1` when you
want a stable, human-chosen child label instead. When the child workflow's first
step declares the variable `task_id`, omit `--id` and the child obtains its own ID from that
step; see [children that bind their own IDs](#children-that-bind-their-own-ids).
`--project <name>` runs the child in a configured project directory.

Once the step completes, the parent waits at `split-work/children`, the
item that runs the children; start a chosen child:

```console
ww-agentic-workflows start-child TASK-123 TASK-123.1
```

A child that has not started yet can still change its text or project (and,
at any time, its custom `--field` values):

```console
ww-agentic-workflows update-child TASK-123 TASK-123.1 --text "Implement the API and its client"
```

`update-child` works while the child is `pending`, during the collecting step
and while the parent waits, and refuses a child that has started, naming its
status. The child's first step records the text it has when it starts as its
requirements.

The child runs as `TASK-123/TASK-123.1`, with its own hooks, items, and run
history. The parent waits while a child is active. Completing the final child
automatically resumes and completes the parent's normal lifecycle; the
collecting step's completion hooks run after its children, and the parent's
later steps follow.

A slice found during the roadmap: while a parent with per-child stages is
running one of its children, `add-child` still works. The new child is appended
after the last planned child with its own lifecycle of stages, and the parent's
page and `status` list it like the others. It cannot be inserted before a
pending child, and once the last child's stages have finished the command is
refused.

### Per-child parent stages

When the parent has work around each child, such as refining the next slice,
reviewing its branch, and merging it, give `children` a list of `steps` instead
of a `workflow`. The parent runs those stages once per child, one child at a
time. Exactly one stage carries `workflow:`; inside `children`, it starts that
child with the workflow and waits rather than handing off. The stages use
`children.assignment: per_step`.

```yaml
workflows:
  - name: roadmap
    steps:
      - read-plan: Add one child per slice of the plan, with its full text.
        children:
          steps:
            - refine: Adjust {{ww.child.text}} to what earlier slices landed.
              role: manager
            - implement:
                workflow: task
            - review: Review {{ww.child.git.branch}} against the slice.
              artifact_from: implement
              role: manager
            - land: Merge {{ww.child.git.branch}} into {{ww.git.branch}}.
      - close-plan: Record what the roadmap delivered.

  - name: task
    steps:
      - develop: Implement {{ww.task.id}}.
```

With two children, the parent runs `refine`, `implement`, `review`, and `land`
for the first child, then repeats those stages for the second before
`close-plan`. `ww plan --workflow roadmap` shows the stage templates under
`read-plan/{child}`; collection materializes paths such as
`read-plan/child-1/refine`.

Stages can read the current child's ID, text, project, custom fields, and
extension values such as `{{ww.child.git.branch}}`. Before the child starts,
only its ID, text, project, and fields exist. Use `update-child` in an earlier
stage to revise the child or fill a field. `start_child` beside `workflow:`
lets ww launch the child with settings templated from its record; otherwise
the stage shows `start-child`. The launch is frozen for retries, and a failed
launch can be retried with `next --retry`. In `auto`, the parent's manager also
manages the child's worker assignments. A failed child stops the parent for
operator recovery.

### Per-child parent stages

When the parent has its own work to do around each child, such as adjusting the
next slice to what earlier ones landed, reviewing the child's branch, and
merging it, give `children` a list of `steps` instead of a `workflow`. The
parent then runs those stages once per child, strictly one child at a time.
Exactly one stage carries `workflow:`; inside `children` that stage starts the
current child with that workflow and waits for it, it does not hand off (a
handoff is `handoff_to`, which cannot run inside `children.steps`). The stages
are assigned one per step (`children.assignment: per_step`, the only value
built; `per_child` is reserved).

```yaml
workflows:
  - name: roadmap
    steps:
      - read-plan: Add one child per slice of the plan, with the slice's full text.
        children:
          steps:
            - refine: Adjust {{ww.child.text}} to what earlier slices landed.
              role: manager
            - implement:
                workflow: task
            - review: Review {{ww.child.git.branch}} against the slice.
              artifact_from: implement
              role: manager

            - land: Merge {{ww.child.git.branch}} into {{ww.git.branch}}.
      - close-plan: Record what the roadmap delivered.

  - name: task
    steps:
      - develop: Implement {{ww.task.id}}.
```

A stage that only runs a command can be automatic: `land: ~` with
`argv: [git, merge, --no-ff, "{{ww.child.git.branch}}"]` and `on_failure: fix`
runs in the task workspace, and a conflict hands the agent a repair assignment
carrying the command's output (see `on_failure` above), so the agent resolves the
merge instead of performing every landing.

With two children `A` and `B`, the parent runs `refine`, `implement` (child `A`
runs its `task` workflow), `review`, and `land` for `A`, then the same four for
`B`, then `close-plan`. `ww plan --workflow roadmap` shows the stages under
`read-plan/{child}`; once the children are collected they become
`read-plan/child-1/refine`, `read-plan/child-2/refine`, and so on.

Steps may contain recursive `steps` without a depth limit. The plan remains
flat: each leaf action uses a hierarchical ID such as `parent/child`, with its
immediate `parent` recorded in JSON and shown in Markdown. Parent steps are
stateful grouping boundaries: they become in-progress with their first child and
complete when every child and parent completion hook completes.

A workflow such as `decide-on-workflow` hands off when it ends with a workflow
transition that starts a successor and never returns. The transition itself
makes it a handoff workflow; there is no flag to set. The transition is a step
with `handoff_to` beside its name, usually interpolating a variable an earlier
step handed back; the same key as the last `after_complete` hook of the last
step is equivalent. `workflow:` on a step is rejected naming `handoff_to`:
`workflow` only ever means "run a child with this workflow", under
`children`:

```yaml
- name: decide-on-workflow
  steps:
    - classify: Decide which workflow fits this request.
      artifact: false
      variables:
        - workflow: One of {{ww.task.workflows}}, other than decide-on-workflow.
    - route: ~
      handoff_to: "{{workflow}}"
```

Loading the configuration rejects more than one transition and a transition
anywhere but last: a transition step that is not the last top-level step, or
that a completion hook would follow; a transition hook on another step, in
another phase, or followed by another `after_complete` hook; and a transition
hook at global or workflow scope. The plan marks the workflow as a handoff. Execution
completes the selection workflow's run, records
`<original-workflow>=<next-workflow>` in authoritative task state, and starts the
successor as the task's next numbered run — so `ww instruction <task>` lists both,
each with its own plan, state and artifacts.

Handoffs are deliberately limited, and the limits are accepted for now:

- A workflow has exactly one transition, and it is the last thing the workflow
  does; there is no routing to different workflows from different steps. Choose
  the target dynamically with `{{workflow}}` instead, or branch earlier with an
  assessment.
- A task hands off once. The successor cannot hand off again; a second
  transition fails with "already has a handoff marker".
- A workflow cannot call another workflow and continue afterwards. Use child
  tasks to run another workflow per piece of work, or a reusable `handler` step
  tree to share a phase between workflows.

General nested workflow definitions remain deferred and are rejected when
`ww.yaml` is loaded.

## Extensions

An extension adds handlers, modes, and commands to ww. It is identified as
`vendor/name` and is always referenced by its full address, never by a bare
name:

```yaml
workflows:
  - name: task
    modes:
      - ext/ww/git/modes:conventional-commits
    steps:
      - name: work
        kind: prompt
        hooks:
          before_start:
            - name: ext/ww/git/handlers:is-git-clean
          after_complete:
            - name: ext/ww/git/handlers:git-commit
```

Because every reference is qualified, installing an extension can never change
what a name already means in your project: nothing it provides takes effect
until you name it. Extensions do not provide hooks — a hook decides *when* work
runs against a particular workflow and step, which is your configuration's
business, not the extension's.

An extension handler runs inside ww rather than as a shell command, so it can
remember what it did. `ww/git`'s `git-commit` commits and then records the
commit, and `commits` reads that back. It stages the task workspace first; when
nothing is staged, for example after a review round that needed no fix, it
succeeds without a commit, without a `commit_message`, and without invoking
project pre-commit hooks such as Husky or lint-staged. Its precondition tells
ww whether the workspace has anything to commit, so a clean one is committed
without asking for a message at all:

```console
ww-agentic-workflows extensions                          # what is installed, and what it provides
ww-agentic-workflows extension ww/git commits            # every commit ww made
ww-agentic-workflows extension ww/git commits TASK-123   # just this task's
```

With Git worktrees enabled, branch creation and worktree selection are separate
handlers. The default project workflow runs them together, but you may move
`create-worktree` to a later hook when you want to use the primary checkout
instead:

```yaml
hooks:
  before_start_workflow:
    - name: ext/ww/git/handlers:start-task-branch
    - name: ext/ww/git/handlers:create-worktree
```

`start-task-branch` only creates or adopts the branch. `create-worktree` is a
no-op when worktrees are disabled. If the primary checkout is already on the
exact task branch rendered from the workflow's configured branch name format,
either handler selects it as the task workspace rather than creating a separate
worktree. No conventional branch names such as a base or development branch
participate in that decision. A worktree `create-worktree` makes gets a copy
of the primary checkout's `./ww` launcher when one is there, mode included:
the launcher is git-ignored, so git would leave the worktree without it, and
the commands ww prints run from the worktree too.

Each extension owns `.ww/ext/<vendor>/<name>/`, reached only through the store
object it is handed, and every write goes through ww's lock layer. Use
`store.update_text(name, callback)` when new content depends on existing content;
it holds one lock across the complete read–modify–write sequence.

### Configuring one

Extension settings live in `ww.json`, ww's project config file —
separate from `ww.yaml`, which describes what a workflow *does*:

```json
{
  "extensions": {
    "ww/git": {
      "commit_format": "{{ww.task.id}}: {{commit_message}}",
      "base_branches": {
        "default": "main",
        "bugfix": "develop",
        "task": {"argv": ["./scripts/base-branch", "{{ww.task.lane}}"]}
      },
      "separate_branch": true,
      "branch_name_formats": {
        "default": "feature/{{ww.task.id}}",
        "bugfix": "hotfix/{{ww.task.id}}"
      },
      "worktrees": false
    }
  }
}
```

`"ww/git"` is the canonical key; a bare `"git"` also works when only one
installed extension has that name. An extension receives its own section and
nothing else from the file, and validates it itself — ww cannot know a third
party's schema. A section naming no installed extension is an error rather than
ignored, because a block that silently applies to nothing looks configured and
is not.

The formats read `{{ww.task.id}}`, `{{ww.task.workflow}}`, `{{ww.task.lane}}`,
`{{ww.task.run}}`, and, in `commit_format`, `{{commit_message}}`.
`{{ww.task.lane}}` is the workflow whose branch handling the task takes: the
workflow's `hooks_from` when it has one, else the workflow itself, the name
`branch_name_formats` and `base_branches` are looked up by.

For `ww/git`, `ww-agentic-workflows extension ww/git settings` prints what actually resolved,
which is the first thing to run after editing the file; `--project <name>`
prints what a task in that configured project receives.

A child task's worktree name is its parent's rendered `worktree_name_format`
plus `-<child id>`, as its branch is, so `TASK-51/A` lands beside the parent's
worktree as `TASK-51-A` rather than inside it; any other rendered name that
holds a `/` has each one replaced with `-`. Names that render empty, as `.` or
`..`, or absolute are still refused.

When `worktrees` is enabled, generated task IDs reserve any existing path
rendered by `worktree_dir` and `worktree_name_format`. For example, an existing
`worktrees/TASK-1` makes the next `{{digit}}`-formatted task use `TASK-2`, rather
than adopting that checkout for a new task. A generated ID also skips one
`ww/git` still holds: a branch record for it, or an existing branch its branch
name formats render for it, so a cleaned-up `.ww/tasks` does not hand an old
task's ID, and with it that task's history, to a new one.

`base_branches` maps exact workflow names to base branches, and its `default`
entry covers every other workflow, the same shape as `branch_name_formats`. A
`ww-scriptize-rules` task always uses the required `default` entry, even when
an entry names that workflow explicitly. A
repository under a configured project with a base branch of its own sets
`base_branches` in [its own settings file](#a-projects-own-extension-settings).
Each value may be either a literal branch name or an
object with a non-empty `argv` array. An argv command runs directly without a shell in
the project root; its single non-empty stdout line becomes the base branch.
Arguments may interpolate `{{ww.task.id}}`, `{{ww.task.workflow}}`, `{{ww.task.lane}}`, and `{{ww.task.run}}`;
a script choosing the base by workflow reads `{{ww.task.lane}}`, so a workflow with `hooks_from` gets its lane's base.
The resolved base is recorded with the task branch so retries, worktree creation,
and return-to-base use one stable value. The record is trusted only while it
names the branch being resolved and that branch exists; a record of another
branch, or of a deleted one, is left behind by an earlier task under the same
ID, and the configured base is resolved instead. A child task always uses its
recorded parent task branch instead, and its branch is that branch plus
`-<child id>`; without a recorded parent branch, the format is rendered for the
parent ID and `-<child id>` appended, so `TASK-51/A` under
`feature/{{ww.task.id}}` is `feature/task-51-a`, never a `feature/task-51/a`
that Git would refuse beside `feature/task-51`. `reset` drops the task's branch
and commit records, and its children's.

`branch_name_formats` names the available branch naming strategies. Without an
override, `start-task-branch` first looks for a strategy matching the workflow
name and then falls back to `default`. Select another configured strategy for a
single run by name:

```console
ww-agentic-workflows start TASK-123 --workflow task --agent codex \
  --requirements="Fix the requested bug." --description="Fix the bug" \
  --branch-strategy bugfix
```

The selection is persisted with the run, so later or retried branch and
worktree handlers use the same format. An unknown explicit strategy fails
instead of silently falling back.

`on_signing_failure` says what `git-commit` and `merge-branch` do when git
cannot sign a commit, for example because the signing agent is locked while the run goes on
unattended. `operator`, the default, stops for the operator as for any failed
handler. `unsigned` commits once more with `commit.gpgsign=false`, records
`signed: false` for the commit, and says so in the handler's result; any
other commit error still stops. Set it where the unattended run happens, such
as the user or local settings file:

```json
{ "extensions": { "ww/git": { "on_signing_failure": "unsigned" } } }
```

`branch_sources` lists remotes, in order, whose task branches may stand in
for a missing local one, such as a sandbox's work fetched as
`refs/remotes/agbox/<branch>`. When the task branch does not exist here,
`start-task-branch` creates it from the first `refs/remotes/<source>/<branch>`
that exists, without tracking it, and says so (`created feature/task-3 from
agbox/feature/task-3`); with none, it starts from the base as usual. An
existing local branch is never reset to a remote one, and a name Git refuses
(`git check-ref-format --branch`) stops the step. None are listed by default:

```json
{ "extensions": { "ww/git": { "branch_sources": ["agbox", "origin"] } } }
```

Each branch record names the run that made it (`run_id`); a record an
earlier ww wrote without one belongs to the task's current run. The task's
only open run keeps the task's branch and worktree names; another side's run
of the task works on `<branch>-<side slug>`, so two runs never share a
branch.

#### What `ww/git` does with those settings

| Handler | Settings it acts on |
| --- | --- |
| `git-commit` | `commit_format`, `on_signing_failure` |
| `merge-branch` | `commit_format`, `on_signing_failure` |
| `start-task-branch` | `base_branches`, `separate_branch`, `branch_name_formats`, `worktrees`, `worktree_dir`, `worktree_name_format`, `branch_sources` |
| `return-to-base-branch` | `base_branches`, `separate_branch` |
| `remove-task-worktree` | `worktrees` |
| `is-git-clean` | — |

A suggested wiring, with `is-git-clean` before `start-task-branch` so a branch is
never cut from a dirty tree:

```yaml
hooks:
  before_start_workflow:
    - name: ext/ww/git/handlers:is-git-clean
    - name: ext/ww/git/handlers:start-task-branch
  before_complete_workflow:
    - handlers:
        - ext/ww/git/handlers:git-commit: ~
        - ext/ww/git/handlers:return-to-base-branch: ~
```

`remove-task-worktree` is left out on purpose: a worktree is where the work
happened, so deleting it the moment a workflow ends should be your choice, not a
default. `ww-agentic-workflows extension ww/git branches [TASK-ID]` shows what was opened, and
`commits` what was committed.

#### Landing a branch with `merge-branch`

`merge-branch` merges a branch into the task's current branch, in the task
workspace, with `git merge --no-ff`, so a "land" stage is ww's work instead of
an agent's. It takes two `args`, the branch to merge and the merge message;
both may use templates, and the message goes through `commit_format` like a
`git-commit` subject:

```yaml
children:
  steps:
    - implement:
        workflow: task
    - name: ext/ww/git/handlers:merge-branch
      args: ["{{ww.child.git.branch}}", "Land slice {{ww.child.id}}"]
```

It refuses a workspace with uncommitted changes, a branch that does not
exist, a detached `HEAD` (the merge would land on no branch), and a workspace
where a rebase, `git am`, cherry-pick or revert is in progress. On a conflict it runs `git merge --abort` and fails naming the
conflicting files, so the task stops for the operator with the workspace as
it was. When git cannot sign the merge commit it follows `on_signing_failure`
exactly as `git-commit` does: it stops, or, with `unsigned`, aborts the
half-made merge, merges once more without a signature, and records
`signed: false`. It reports success only when no merge is left in progress
(no `MERGE_HEAD`) and `HEAD` is a merge commit of the branch. The merge commit's
sha is its output, `{{merge_commit}}`, and the commit is recorded with the
merged branch; `commits` lists it. A branch already contained in the current
one merges nothing and succeeds with an empty `merge_commit`.

Like `git-commit`, it puts ww's operation ID in a `WW-Operation` trailer, so a
retry after an interruption finds the merge commit the earlier attempt made
instead of merging again. A merge that attempt left half-done (its own
trailer in `MERGE_MSG`) is aborted and redone only while it is untouched:
every conflicted file still carries its conflict markers, and nothing is
staged or changed beyond what git's merge left (the merged branch's version
of a file only it changed, or the clean three-way merge of one both sides
changed). Once the operator has worked on it, by resolving or staging a file,
the handler changes nothing and fails asking them to conclude the merge with
`git commit` (a retry then finds that commit by its trailer) or discard it
with `git merge --abort`. Any other merge in progress is refused.

`create-worktree` reuses a worktree that already exists at the configured
path. When none does but git reports the task branch checked out in another
worktree, left by an earlier round, moved by hand, or created before the
settings changed, the handler adopts that worktree and records its location
rather than failing on git's one-worktree-per-branch rule.

When `create-worktree` selects a checkout, ww persists its path for the run.
Later shell and extension handlers — including `git-commit` — execute there,
and Markdown agent instructions include a `cd` command so manual work uses the
same checkout. JSON instructions expose the path as `working_directory`. ww
persists the path relative to the project root and prints it absolute for the
filesystem it runs in, so a task started on the host continues correctly inside
a container that mounts the checkout elsewhere; project-local profile files are
recorded and printed the same way.
`ww-agentic-workflows extension ww/git branches <TASK-ID>` also reports it.

#### Template values from `ww/git`

With `ww/git` in the settings (a section, even an empty one), every template
of every workflow may read the task's branch:

| Value | What it is |
| --- | --- |
| `{{ww.git.branch}}` | The task's branch. A child task's is `<parent branch>-<child ID>`. |
| `{{ww.git.base_branch}}` | The branch it was created from; a child's is its parent's branch. |
| `{{ww.git.branch_strategy}}` | The branch format key in use: `start --branch-strategy`, else the workflow's own `branch_name_formats` entry, else `default`. |

```yaml
- land: Merge {{ww.git.branch}} into {{ww.git.base_branch}} and push.
```

The branch values come from what `start-task-branch` or `create-worktree`
recorded for the task, never from the checkout's current branch: the primary
checkout and a task's worktree can be on different branches. Both handlers
record the branch even when they find it ready rather than create it: the
task branch already exists (a retried or resumed start), or the checkout, or
the primary checkout for `create-worktree`, is already on it. A task with no
record, because its workflow never ran either handler, gets values derived
from the settings and git instead: with a task branch (`separate_branch` or
`worktrees`), `branch` is the task branch its format names once that branch
exists, and `base_branch` the parent task's branch or the configured
`base_branches` entry; working on the current branch, `branch` is the primary
checkout's current branch and `base_branch` the configured base, else that
same branch. That mode records nothing, so [`record`](#direct-work)
keeps finding the task's commits by its ID. `ww lint` warns about a workflow
whose steps read `{{ww.git.*}}` while none of its hooks runs
`start-task-branch` or `create-worktree`. When no value can be given, an agent
step that reads one does not start: the task stops
for the operator with `operator_reason: value_unavailable` and an error naming
the variable and its extension; `next --retry` checks again once the branch
exists, and `next --force` skips the step. An automatic handler that reads one
fails as any handler does (`handler_failed`). Wire `start-task-branch` before
the first step that uses them. An unknown `ww.`
name, or `{{ww.git.*}}` without `ww/git` in the settings, is an error when
the workflow is loaded.

### Writing one

Create `<project>/ext/<vendor>/<name>/extension.py` exposing `EXTENSION`, or
publish a package advertising an `ww.extensions` entry point:

```python
from ww.extensions.api import Extension, ExtensionHandler, ExtensionResult


def _greet(context):
    return ExtensionResult(
        True,
        f"hello from {context.root}",
        values={"greeting": "hello"},
    )


EXTENSION = Extension(
    vendor="acme",
    name="hello",
    version="1.0.0",
    description="A minimal example.",
    handlers=(ExtensionHandler("greet", _greet, "Say hello.", outputs=("greeting",)),),
)
```

For a packaged extension, name the `ww.extensions` entry point `acme.hello`;
the dot maps to the `acme/hello` identifier without importing the package.
Discovery is lazy, so unrelated workflows and saved-state commands do not load
the extension. An extension is trusted in-process Python once referenced:
qualified references isolate names, not side effects or process access.

The context identifies the current plan item, work item, attempt, and stable
operation. Human-readable `output` is kept on the execution record; structured
`values` must exactly match the `outputs` the handler declares (in YAML, a
handler returning values lists them as bare `variables` entries) and become
available to later workflow actions as `{{greeting}}`. Invalid return types,
undeclared values, and missing declared values fail the handler consistently.

A handler that needs settings per use declares `arguments`, the names of its
positional arguments in order. A reference passes them as `args`, a list of
strings in which templates are allowed; ww checks the count and the template
names when it compiles the workflow, renders the templates when the handler
runs, and hands the result over as `context.arguments`. A reference to a
handler that declares none may not pass `args`.

```python
ExtensionHandler("merge-branch", _merge, arguments=("branch", "message"))
```

A handler that declares `provide` (its agent-supplied inputs, the Python
counterpart of `variables`) may also declare `validate`, a callable that
receives the handler's own declared values as a mapping and returns an error
message to refuse them or `None` to accept. ww calls it when the agent
supplies the values, before the completion is saved, so a refused value comes
back to the agent as a failed `complete` with that message instead of a
handler failure the operator has to resolve. It runs with no store, no
workspace, and no effects, and it does not replace the check the handler makes
when it runs: `ww/git` declares one for `commit_message` and still checks the
same rule in `git-commit`.

Such a handler may also declare `needs_input`, a precondition: whether the
handler needs its declared inputs this run; `False` lets ww run it without
asking. ww consults it, with the handler's ordinary context, when the inputs
are missing: the values of a handler with a precondition are optional on the
agent's completion, and when they are left out ww asks for them only if the
precondition says they are needed (a precondition that raises counts as
needing them). The handler must then accept running without them: `ww/git`'s
`git-commit` needs its message only while the task workspace has something
to commit, and commits nothing without one otherwise.

```python
def _subject_error(values):
    if "\n" in values.get("commit_message", ""):
        return "commit_message must be a single line"
    return None


def _needs_commit_message(context):
    return bool(_git(context, "status", "--porcelain").stdout)


ExtensionHandler(
    "git-commit",
    _commit,
    provide=(ProvidedVariable("commit_message"),),
    validate=_subject_error,
    needs_input=_needs_commit_message,
)
```

A handler that changes the project, creating a branch or a worktree,
committing, or writing files, declares `writes=True`. A
[readonly workflow](#readonly-workflows-checking-without-changing) leaves
such a handler out of its hooks, global ones included, and refuses it as a
step's own action; `ww/git` declares it on `start-task-branch`,
`create-worktree`, `git-commit`, `merge-branch`, `remove-task-worktree` and
`return-to-base-branch`, while `is-git-clean`, which only reads, still runs.

```python
ExtensionHandler("create-worktree", _create_worktree, "...", writes=True)
```

An extension that keeps records per task, as `ww/git` keeps branch and commit
records, may declare two optional hooks so a reused task ID inherits nothing.
`claims_task` receives a context with `task_id` (and `workflow` and the
project's `config`) and returns `True` while the extension still holds
anything for that ID; a generated task ID skips such an ID, as it skips one
whose `reserved_paths` exist. `forget_task` receives the same context and drops
the records of the task and its children; `reset` calls it. ww asks the
extensions the root or the task's project lists, even with an empty section,
and any that has a store.

```python
def _claims(context):
    return context.store.read_text(f"{context.task_id}.json") is not None


EXTENSION = Extension(
    vendor="acme",
    name="tickets",
    claims_task=_claims,
    forget_task=_forget,
)
```

The compiled plan also records the extension API/version, provider source,
source fingerprint, and resolved settings. A resumed run uses those saved
settings. When the extension's version, API version, or provider source has
changed, the manager's next `next` notices it: a new minor or patch version
is taken silently, and a new major version stops for the operator, who keeps
the plan or replans (see
[When the workflow changes mid-run](#when-the-workflow-changes-mid-run)).
Dispatch refuses an extension whose identity differs from the plan's only when
it changed after that `next`, for example between `next` and the `complete`
that runs its hook; the next `next` then takes it the same way. Fixing an
extension in place under the same version is allowed, as it is for ww itself;
the fingerprint is recorded for audit only.

An extension declares the extension API it is written against as
`api_version` (default: the current `EXTENSION_API_VERSION`). ww loads any
API version from `MIN_SUPPORTED_EXTENSION_API_VERSION` to
`EXTENSION_API_VERSION` (both 1 today), both exported by `ww.extensions`; the
API version moves only with a breaking change to the extension API. An
extension needing a newer API fails to load with a request to upgrade ww, and
one written for an API ww no longer supports with a request to upgrade the
extension. A part of the API that is deprecated keeps working until the API
version that removes it; an extension that uses one loads with a warning
naming the extension, the feature, when it goes and what replaces it
(`ww warning: Deprecated: extension 'acme/tickets' (...) uses ...; use ...
instead.` on any command that loads it, and a `Notice:` line in `ww lint`).
Nothing in the API is deprecated today.

An extension that renames or reshapes one of its settings declares
`settings_migrations` on its `Extension`, so projects keep working: ww
migrates the extension's section of each settings file in memory before
handing it over, warning about each old setting once the extension loads,
and migrates the settings a saved plan froze whenever it uses them. `ww lint`
lists the old settings left in `ww.json` and `ww.local.json`. From the
extension version that removes an old setting, a file still holding it is an
error naming the removal.

An extension may declare `ExtensionVariable` entries to override variables
owned by ww core. It cannot introduce arbitrary global variables or replace
values declared by workflow steps. Only extensions already referenced by the
saved plan participate, preserving lazy discovery. Conflicting overrides are
configuration errors. The Git extension uses this contract to resolve
`{{ww.task.workspace_dir}}` from the primary checkout or its recorded worktree.

New values go in the extension's one `namespace`, an `ExtensionNamespace`
whose `ExtensionVariable` entries templates read as
`{{ww.<namespace>.<name>}}`. A namespace is available whenever the root
settings list the extension, even with an empty section, and not only when
one of its handlers is referenced. Each value is resolved for the task each
time ww renders the task's templates; a resolver returning `None` means "not
available yet": an agent step that reads it stops the task for the operator
(`value_unavailable`) before it starts, and an automatic handler fails. The
namespace `ww` and the names ww keeps for its own values (`task`, `project`,
`documents`, `metadata`, `project_metadata`, `item`, `child`) cannot be
claimed, and two listed extensions claiming one namespace are an error.
`recorded_by` optionally names the extension's handlers that record what the
values are read from; `ww lint` then warns about a workflow whose steps read
the namespace while none of its hooks runs one of them. `ww/git` declares
`git`:

```python
namespace = (
    ExtensionNamespace(
        "git",
        (
            ExtensionVariable("branch", _branch_variable),
            ExtensionVariable("base_branch", _base_branch_variable),
        ),
        recorded_by=("start-task-branch", "create-worktree"),
    ),
)
```

An extension may also ship agent adapters in `agents`, each an `Agent`
subclass from `ww.agents`; see [Agents](#agents).

```python
from ww.agents import Agent, Layout, question_tool


class Aider(Agent):
    key = "aider"
    title = "Aider"
    layout = Layout(".aider", instruction_file="CONVENTIONS.md")
    choices = question_tool("ask", "A free-form answer is a comment, not a choice.")


EXTENSION = Extension(vendor="acme", name="aider", agents=(Aider,))
```

`ww/git` is bundled with the installed `ww-agentic-workflows` package, so it is
available in every project, including a `pipx --editable` installation whose
source checkout lives elsewhere. A third-party extension remains project-local.
A project cannot provide a second `ww/git`; duplicate extension IDs are an
error. A handler is one unit of work: a retry re-runs the whole thing, so write
handlers that tolerate that.

## Run an automated workflow from the terminal

`./ww run <workflow>` executes a workflow that ww can perform from start to
finish. For example, this workflow checks a release and packages it.

```yaml
workflows:
  - name: release
    steps:
      - check: ~
        argv: [make, check]
      - package: ~
        argv: [make, package]
```

```console
./ww run release
```

Before executing the first hook or creating the task, ww checks every item in
the resolved plan. That includes inherited hooks, members of handler groups,
failure policies, and the target of a static workflow handoff. A prompt, an
assessment, a judged rule, a repair that needs an agent, or a handler that
requests a value makes the workflow ineligible. Values produced by commands
are fine. A dynamic handoff target cannot be checked in advance. A refusal
names the offending item and directs you to `ww start`.

ww allocates the task ID and records the agent as `custom:terminal-invoked`.
The workflow name becomes the task description and the default requirements for
this example are `Run workflow release.` To record a particular purpose, pass
`--description` and `--requirements`. Use `--project` to select a configured
project and repeat `--mode` to select modes.

On success, ww writes the summary artifact, prints the task ID, and exits
with status zero. `ww status <task>` and `ww artifacts <task>` show the
ordinary run records. A failed handler leaves its task open and returns
a nonzero exit status with the failure and recovery commands. Fix the cause
and run the printed retry command to continue that task. The printed force
command skips the failed handler when you explicitly choose to do so.
Use `--json` to read the completion or stopped instruction programmatically.

Add `--verbose` (`-v`) to watch what ww does while the workflow runs. Each
line goes to standard error as it happens, prefixed `ww: `, so `--json` output
on standard output stays parseable. It covers:

- the plan ww checked, item by item, and any handoff target it checked
- each item it runs, with its kind and attempt
- each command, with its directory and the names of the variables the action
  adds; values are left out because they may be secret
- each command's exit status, duration and whole output, every line marked
  `stdout|` or `stderr|`
- each extension handler call with its arguments
- each retry ww makes by itself, each failure, and the values an item
  produced
- each state the task reaches, and the recording of the workflow summary

```console
$ ./ww run release --verbose
ww: starting release as custom:terminal-invoked
ww: checking that every item of release is automated
ww: plan release: 4 item(s), all automated
...
ww: run release/check (step, check): cli, attempt 1
ww:   command 1 (attempt 1): make check
ww:     in /path/to/project
ww:     exit status 0 after 3.12s
ww:     stdout| all checks passed
ww:   completed release/check (step, check)
...
```

## Execute a workflow

```console
ww-agentic-workflows start TASK-123 --workflow task --agent codex --runtime single \
  --requirements="Implement the requested change." \
  --description="Implement the change" \
  --model gpt-5 --reasoning high --role manager
ww-agentic-workflows next TASK-123 --model gpt-5 --reasoning high --role manager
# perform the displayed prompt, skill, or slash command
ww-agentic-workflows complete TASK-123 --role worker \
  --artifact "<whole result in Markdown>" \
  --summary "<one or two sentences for the next step>"
ww-agentic-workflows instruction TASK-123 --role worker
ww-agentic-workflows metadata TASK-123
ww-agentic-workflows metadata --project
```

A task has at most one open run. Starting a workflow on a task whose last
run is unfinished, failed included, is refused and names that run, so a
repeated or retried start never throws one away. When you ask to replace it,
the agent starts again with `--abandon-open-run`: the old run is abandoned,
whatever its workflow, and stays readable in the task's history with its
items, artifacts and interactions, and the new run opens.

Before it closes the old run, ww does two things:

- **Uncommitted changes stop the start.** If the old run's workspace has
  uncommitted changes, the start is refused and lists them. The agent asks
  you whether to commit them on the current branch, set them aside, discard
  them or keep them for the new run, does what you choose, and starts again
  (`--keep-uncommitted` when you keep them).
- **The run's `before_abandon_workflow` hooks run**, such as returning to the
  base branch or removing the task's worktree:

  ```yaml
  hooks:
    before_abandon_workflow:
      - ext/ww/git/handlers:return-to-base-branch: ~
  ```

  They must be automatic (commands or extension handlers), since no agent is
  there to answer them. If one fails, the old run stays open on it and the
  start is refused; once you decide, `next <task> --retry` runs it again or
  `next <task> --force --reason "..."` skips it, and the start can be made
  again.

When ww collects debug info or workflow feedback, the old run also asks for
it before it closes, as a finished run would: the start shows that page
instead of starting, and once it is answered the start is made again (see
[Collecting debug info and workflow feedback](#collecting-debug-info-and-workflow-feedback)).

The new run reuses the task's branch when its workflow names the same one,
so it can pick up where the old run stopped.

In the `single` runtime one session does every step, so a completion opens
the next agent step itself and prints that step's page: the `next` it would
have run is run for it, preparation hooks included. `next` on a step that is
already open then simply shows it again. When opening the next step needs
something only the agent can give, such as the outcome of an assessment,
the completion prints the pending page that says so. The `auto` runtime
keeps the manager's `next`, because that is where a worker is chosen.

When an outside-of-ww issue has been resolved by an operator, a failed item
can be skipped with `next --force --reason "<reason>"`. This is an exceptional operator command:
ww asks for an interactive confirmation and explains that agents must obtain
permission before using it. Answer `no` (or provide no answer) to leave the
failed item in place; answer `yes` only after the operator has approved the
forceful transition.

```console
ww-agentic-workflows next TASK-123 --force --reason "Resolved manually" --role manager
# confirmation: Proceed with force? [y/N]
```

`next --skip --reason "<reason>"` passes over the current item whatever its
state, after the same kind of confirmation (`Skip it? [y/N]`, or `--yes` once
the operator agreed). A step goes together with the rest of its own work:
its completion hooks, its substeps and its assessment, so no outcome is asked
and no goto is taken; a hook, such as a step's `before_start`, goes alone.
`--artifact "<result>"` records a result for the skipped item, which later
steps read as if its worker had written it. This is how a run that broke or
froze is replaced without redoing finished work: start a new run with
`start --abandon-open-run`, then skip each step the earlier run finished, one
`next --skip` at a time, passing that step's artifact from the earlier run.
A skip ends the step's open assignment, so a worker still holding its token
can no longer act, and prints the page for the next item without beginning
it; a plain `next` then goes on.

```console
ww-agentic-workflows next TASK-123 --skip --reason "Designed in the abandoned run" \
  --artifact "$(cat .ww/tasks/TASK-123/runs/01-task/steps/02-design.md)" --role manager
# confirmation: Skip it? [y/N]
```

Runtime and execution metadata are retained in task instructions. Under
`auto`, compiled requests and manager-selected agent/model/reasoning are
shown and persisted separately; ww itself does not launch agents. Under `single`,
configured workflow and built-in hints are ignored in favor of the current
session. Completion flags can report a bounded delegate for one item without
changing the rest of the assignment.

Human-facing instructions identify themselves as generated by `ww` and name the
reader's current role (a [continuation page](#continuation-pages) leaves out
the first, which the session has just read). In `auto`, the manager receives only a worker
bootstrap command and passes it to the selected worker without task details or
commentary. Host or environment context every worker needs, such as how to
reach a sandboxed service, belongs in an automatic mode, which every agent
step page shows, rather than in notes passed with the command; for one
machine, put it in the untracked `ww.local.yaml`:

```yaml
# ww.local.yaml
modes:
  - name: host
    description: Run the test suite with scripts/test; the database is on port 5433.
    workflows: "*"
```

The worker runs `ww instruction` with `--role worker` to retrieve its
complete, role-specific assignment, then receives instructions for when and
what to hand back. `single` identifies the session as both manager and worker and
states which role to perform without spawning. A short explanation of how `ww`
manages the saved workflow appears only after `start` and an explicit `instruction`;
normal `next` and `complete` responses stay focused on the immediate action.

### Continuation pages

A page ww prints in reply to a session's own command, when that session read
the full page before it a moment ago, is a continuation and leaves out what
that page already said. That is the case in every runtime:

- in `single`, where one session plays manager and worker, the reply to its
  `complete` and to its `next --outcome`;
- in `auto`, the manager's reply to `complete --role manager` (including the
  page of its own next step that `complete` dispatches) and to
  `next --role manager --outcome`;
- in `auto`, a worker's reply to `complete` when the same assignment continues
  with its next item ("Same assignment continues: next item ...").

A continuation leaves out:

- the `Generated by ww; authoritative` line, the short manager introduction and
  the notice that rules have no check yet;
- the pointer to print the task requirements (amendments, and requirements a
  page shows in full, still appear);
- `Next steps` and `Previous artifacts`, which name the same things each time;
- the paragraph before the completion command (when to run it, what
  `--summary` and `--adjustments` are for) and the `ww fail` block;
- on a page that asks for fixes, the draft artifact the session has just
  submitted ("it replaces the draft you submitted entirely");
- in `single` only, on a repeating-assessment or rule-verification page, the
  relay protocol and its JSON, which only separate sessions need; in `auto`
  the manager really relays between the assessor or verifier and the worker,
  so the protocol stays in full there. In `single` one line keeps the round
  and when the repetition ends:

```markdown
Rule verification, round 1: judge only the rules below; the step's completion stays held until they all pass.
```

Everything new or particular to the step stays: "Completion recorded" or
"held", the step heading, the role line (it forbids subagents, and the role it
names can change from one page to the next), the working directory, notices,
the previous step's handover, the work instruction, modes, rules and their
guidance, verification and fix details, documents, outcomes, goto
permissions, required values and the exact completion command:

````markdown
# TASK-1 · task

> Completion recorded successfully by `ww`.

## Manager and worker: perform `review`

You play both roles in this session: act as the worker and do the work yourself, not through a subagent.

### Previous step result

The `develop` step left this summary for you:

> Added the flag.

### Work instruction

Review the change.

### Worker completion command

```console
./ww complete TASK-1 --role worker --artifact="<whole result in Markdown>" --summary="<one or two sentences for the next step>"
```
````

An `auto` worker continuing its assignment sees the same trims; its page
names the next item instead of the role introduction (the step here forbids
subagents, and that line stays):

````markdown
# TASK-1 · task

> Completion recorded successfully by `ww`.

## Worker: perform `update-workflow-summary`

Same assignment continues: next item `update-workflow-summary`. Do not return to the manager yet. Perform it and run the displayed worker completion command.

### Previous step result

The `review` step left this summary for you:

> The change is fine.

Its full result, when you need more: `/repo/.ww/tasks/TASK-1/runs/01-task/steps/03-review.md`

### Work instruction

Provide a concise summary of this workflow run's goal and result.

> **No subagents.** This step allows no subagents (`subagents: false`): whoever performs it does all of its work alone and spawns no subagent for anything, not for research, tests, or review.

### Step handovers of this run

Build the summary from these handovers, in order; each names its artifact for detail. State only what they, or the artifacts you actually read, contain: no counts, test results, or statuses from anywhere else, and nothing from other runs of this task.

- `develop`: Added the flag. (artifact: `/repo/.ww/tasks/TASK-1/runs/01-task/steps/02-develop.md`)
- `review`: The change is fine. (artifact: `/repo/.ww/tasks/TASK-1/runs/01-task/steps/03-review.md`)

### Worker completion command

Values to supply in place of their `<...>` placeholders:

- `summary` — A short goal/result summary for the task workflow ledger.

```console
./ww complete TASK-1 --role worker --assignment 0a1b2c3d --variable summary="<summary>" --artifact="<whole result in Markdown>"
```
````

Pages from `start`, from `next` without an outcome and from `instruction` stay
complete, since a new or resumed session reads them first; so do a stop for
the operator, a failed or interrupted run, and a worker's last reply, the one
with the "Handoff to manager" block, which the manager reads. The role line,
the subagent ban, the bootstrap and handoff rules and the worker settings are
never trimmed. The `--json` output keeps every field and reports
`session_continues`.

Successful commands return exit code `0`. Handled `ww` errors and rendered
failed or interrupted workflow states return `1`. Invalid command-line syntax
is reported by `argparse` with exit code `2`. Abbreviated flags are not
accepted: every flag is spelled in full.

The task ID may be omitted from `start`. `task_format` in
`ww.json` then controls generation with `{{timestamp}}`,
`{{digit}}`, and/or `{{uuid}}`; without it, ww uses `TASK-{{timestamp}}`. It is a
setting of the checkout and of the tracker a repository uses, not of what a
workflow does, so it lives in the JSON settings, at any of their
[levels](#user-repo-and-local-configuration), and a configured project may
carry [its own](#a-projects-own-extension-settings). A `task_format` key in
any YAML file is an error that names the file and points here.

```json
{"task_format": "TASK-{{digit}}"}
```

Prefer an explicit ID whenever the request names an external ticket, so the
task matches the issue it works on; `discover` and the embedded agent
instructions say so. Avoid a generated format that imitates your tracker's keys,
such as `FOOBAR-{{digit}}` next to Jira's `FOOBAR-10859`. To rule generated IDs out,
set `"task_format": "explicit"`: `start` and `add-child` then require an ID, and the
only exception is a workflow that obtains its own ID in its first step.

When a task has more than one run, `instruction TASK-123` shows every run and its
summary. Use
`ww-agentic-workflows instruction TASK-123 --run 02-code-review --role manager` for
the detailed instruction and status of one run.

After a run completes, start another workflow with the same task ID to append a
sequential run. Each run retains its own plan, state, artifacts, execution
settings, and summary.

Every non-terminal Markdown instruction shows one role-specific continuation
command. A completion screen may request values for upcoming automatic CLI
handlers in the same assignment; pass each with `--variable name=value`. Before
anything is saved, ww hands each value to the handler that will consume it:
a handler that declares a validator, such as `ww/git`'s `git-commit` for
`commit_message`, refuses a value it would fail on, and the completion fails
with the handler's own message and records nothing, so the agent corrects the
value and completes again. A value whose handler has a precondition is
optional, and the screen says so: left out, it is requested later only when
the handler needs it, as `git-commit` does only with something to commit. `ww` then
executes those handlers itself before it activates the next worker item or
returns control to the manager. If an automatic command fails, the worker stops
and reports the failure to the manager. The response reports
`awaiting_operator` with `operator_reason: handler_failed`, so the manager
reports it to the ww operator for manual intervention; its instruction lists
the two operator
options, `next --retry` to run the handler again once the cause is fixed and
`next --force --reason` to skip it, so the agent can run the one the
operator chooses without guessing. A retried handler that takes provided
values does not replay the values it failed with: it asks for them again
through the ordinary input request, which shows what it was given last time,
so a wrong value is corrected and a right one repeated. `next --force` checks the task state before
it asks for confirmation, and its prompt states what the force will do; a task
that is neither failed nor interrupted is refused
without a prompt. `next --retry` checks first in the same way: a task with no
failed item and no interrupted automatic handler is refused with "task has no
interrupted automatic handler" before any confirmation is asked.

`status TASK-123` is a quick current-state check: it reports only the task ID,
workflow, current step and step state, runtime, and agent/model/reasoning.
Use `instruction` when an agent needs the detailed role-specific guidance.

Markdown and `--json` output are rendered directly from the normalized
instruction record. Project-local `.ww/templates` files are not a supported
customization mechanism.

### Catalogs, output, and project selection

Catalog commands expose configured and discovered capabilities as JSON; for a
single agent-facing overview use `discover`:

```console
ww-agentic-workflows workflows
ww-agentic-workflows modes
ww-agentic-workflows runtimes
ww-agentic-workflows agents
ww-agentic-workflows projects
ww-agentic-workflows extensions
ww-agentic-workflows artifacts TASK-123
```

`artifacts` returns JSON references for completed step and hook artifacts. Hook
records include their parent step, hook name, and hook phase. Each entry's
`artifact` (or `command_output`) is the stable project-relative reference, and
`path` is its absolute location, which a worker running in a linked worktree
needs because `.ww` lives under the primary checkout.

Lifecycle commands support `--json` when machine-readable output is needed.
By default, `ww` detects the primary Git checkout so linked worktrees share task
state. Pass global `--root /path/to/project` to select a project explicitly.
A `--root` naming a linked worktree of a ww project opens a separate store in
that worktree, which ww without `--root` never reads: commands on tasks
already there work with a warning, but `start` refuses to create a task there
and says to omit `--root`, unless `start --separate-store` asks for that store
deliberately.

### Interrupted automatic handlers

If ww is interrupted after it records an automatic command or extension as
started, the operation is shown as `interrupted` because its external outcome
is unknown. `next` only reports that recovery boundary; it never replays the
operation implicitly. Two cases are settled without asking. A command that
had already exited non-zero when ww died is a known failure, not an unknown
outcome: every finished command is recorded the moment it exits, so `next`
reports it as `failed` with the exit code and what it printed, and the
ordinary `next --retry` applies. A command handler declared
`idempotent: true` is replayed by `next` itself, because its author has said
a second run cannot do damage. For everything else, inspect the current state
with:

```console
ww-agentic-workflows status TASK-123 --role manager
```

After checking the external system, use
`ww-agentic-workflows next TASK-123 --role manager --retry` to replay the
unfinished operation. It requires operator confirmation because the external
effect may have already occurred. To advance without replaying it, use `next
--force` with a specific `--reason`; this also requires confirmation and
retains the reason with the item record. Agents must ask an operator before
using either exceptional option. Completed command segments remain recorded and
are not replayed.

## Concurrent ww processes

Several `ww` invocations can run against one project at the same time. Each
mutating command — `start`, `next`, `complete`, `reset` — holds an
exclusive lock on its task for its whole duration, so a second process waits and
then acts on the first one's committed state instead of overwriting it. Waiting
is automatic: the blocked process parks until the holder releases, printing one
notice to stderr if the wait lasts longer than a moment.

Reads are not locked. `instruction` and compact `status` answer immediately even while another process is
mid-command, and writes are atomic, so it never sees a partial file. Task state is one slim index
(`.ww/tasks/<id>/state.json`) plus one file per run (`.ww/tasks/<id>/runs/<run_id>/state.<revision>.json`); a commit
writes changed runs to new revision-named files, then the index, then deletes run files the index no longer
names. A reader opens only the files its index names, so a crash mid-commit leaves the previous revision readable.

The order in which waiting processes are served is **not** guaranteed — the
operating system may grant the lock to any waiter. Waiting is bounded by
`WW_LOCK_TIMEOUT` (seconds, default `30`); set it to `0` to wait indefinitely.
Lock files live in `.ww/locks` and the kernel releases them when a process
exits, so a killed run never leaves one behind. Locks are advisory between `ww`
processes; editing the task state files under `.ww/tasks/<id>/` by hand is still unsupported.

For a real side-effect smoke test with placeholder agent output, use:

```console
.venv/bin/python scripts/run_workflow_dummy.py TASK-123 --workflow task
```

The runner executes every ww-owned CLI handler for real, including commits. Run
it on a disposable branch or a test repository.

## Initialize and maintain a project

`init` creates a normalized default configuration and project-local agent
instructions. `cleanup` removes inactive lock sidecar files. `reset` deletes one
task's saved state and artifacts, and the records extensions keep for it, such
as `ww/git`'s branch and commit records, and therefore requires explicit
confirmation.

```console
ww-agentic-workflows init
ww-agentic-workflows cleanup
ww-agentic-workflows reset TASK-123 --yes
```

## When an automatic handler fails

By default, ww stops the task and hands the decision to the operator. An
automatic shell/argv handler can instead declare `on_failure: fix` to request
an agent repair before ww retries it:

```yaml
- build: ~
  shell: npm run build
  on_failure: fix
  on_failure_instruction: Fix the build errors reported by the command.
```

ww runs the handler until it fails, then gives an agent a repair assignment
containing the command, diagnostics, full output references, and optional
failure instruction. The agent fixes the cause and submits `complete` with an
artifact; ww retries the handler and advances only on success. Completed
preceding handlers stay completed. The repair belongs to the failed execution
and creates no workflow step or hooks.

In `auto`, the manager dispatches the repair and repeated failures stay with
that worker. When the repaired work was performed by a worker of an earlier
assignment (a handler repair after a step's hooks, or a focused rule-repair
of a step), the manager's bootstrap page names that step and assignment and
says to give the command to the same worker if it is still available
(`repaired_step` and `repaired_assignment` in the JSON instruction); in `single`, the session receives it directly. Repair artifacts
survive reloads and are available through `artifacts`. Repeated failures reach
the existing `limits.fixes` operator stop (default 3). An operator retry renews
the budget, and an operator force skips the handler. Known failure retries
need no `idempotent: true`; unknown outcomes after interruption still use the
existing recovery rules.

`limits.auto_retries` in `ww.json` (default 0, never negative) makes ww retry a
failed automatic step that many times itself before any of this applies: an
interrupted step (unknown outcome) and a step that needs agent-supplied values
are never retried this way. Each failed attempt is kept on the step's record, and a
page that stops for the operator, or hands a repair to the agent, lists them
(`ww retried this step N time(s) itself`). An operator retry starts the count over.

Optional `on_failure_instruction` also adds guidance to hook failures.
`before_complete` hooks with `on_failure: fix` keep the step's existing check
loop with its worker; see [The fix loop](#the-fix-loop).

For the default `on_failure: operator` policy, the failure page hands the
decision to the operator as follows.

The page the agent receives names the command and shows what it printed:

```markdown
### Error

automatic handler failed (1) running: python -m pytest -q

2 failed, 1 passed
```

Either stream is reported — stderr when it has something, otherwise stdout,
which is where pytest, ruff, and mypy actually write. Output longer than forty
lines is tailed, and the complete text stays available through
`ww artifacts <task-id>`.

Under "Operator recovery" the agent is told to hand over: report what failed
and quote the output, say that completed work is saved and that nothing after
the step has run, ask for a decision without making it, and state what happens
next either way. Then stop and wait.

Two routes lead out, and the agent runs whichever the operator picks:

```console
./ww next <task-id> --retry --role manager
./ww next <task-id> --force --reason "<reason>" --role manager
```

A handler retry runs the command again after its cause is fixed. A handler
that needs agent-supplied values asks for them again and shows what was tried
previously; it never silently reuses failed values. `next --force` first checks
that the task is failed or interrupted, then states what it will skip and asks
for confirmation. Ordinary running work cannot be ended with force. Use
`status` for a compact state check and `instruction` for the role-specific
recovery guidance.

## Installing the ww skills during init

`init` offers its bundled skills to every agent integration it knows about:
`ww`, `noww`, `ww-rule`, and `ww-setup` with the skills it guides through
(`ww-learn-project`, `ww-suggest`, `ww-refresh`, `ww-solve`,
`ww-rules-from-artifacts`, `ww-feedback-rules`, `ww-deduce-feedback`,
`ww-automate`, `ww-scriptize`, `ww-wizard`; see
[Setting ww up](#setting-ww-up-learning-and-suggestions)). In a terminal it
can redraw, that is one checklist rather than one question per agent:

```text
Install the ww skills (ww, noww, ww-rule, ww-setup, ww-learn-project, …) into which agent directories?
  ↑↓ move · space toggles · a all · enter confirms

 > [ ] .agents
   [ ] .codex
   [x] .claude       already present
   [ ] .cursor
```

Directories that already exist start ticked, because having one is good
evidence you use that agent. Nothing is written until you press enter, and
the answers are remembered in `.ww/init-choices.json`, so a later `init` only
asks about agents you have not decided on; `init --force` asks about every
agent whose `ww` skill is not installed yet.

Where the terminal cannot be driven that way — a pipe, `TERM=dumb`, a captured
stdin in a test — ww falls back to plain questions: one for each directory that
already exists, then a single comma-separated question for the agents without
one. `--skills` and `--no-skills` skip the interaction entirely, and
`--no-input` takes the defaults.

`init-choices.json` also remembers which bundled skills you accepted. When a
later ww version bundles a new one, the next `init` asks about that skill
alone, into the directories you already chose, without the agent questions:

```text
ww now ships the `ww-rule` skill. Install into .claude? [Y/n]:
```

Either answer is remembered, so it is asked once; a skill you declined is not
installed later on its own. Without a recorded answer, a skill already
present in a chosen directory counts as accepted.

The rest of the summary adapts to repeat runs too. The box saying what to allow
in your agents' permissions is shown the first time only (and again under
`--force`), and the steps for getting started only while
`ww.yaml` defines no workflow. The documentation links and
the closing next step, the `ww-setup` skill, are always shown.

## Exporting workflows as skills

`ww export-skills` writes one skill per workflow, named `ww-start-<workflow>`
(`ww-start-feature`, `ww-start-hotfix`), so an agent can start a workflow
with `/ww-start-feature` like any skill. It exports the workflows `discover`
lists, leaving out ww's own and `manual` ones, into the same agent directories
`init` installed ww's skills into: those remembered in
`.ww/init-choices.json`, and any holding the `ww` skill. Without any, it asks
to run `init` first.

Each skill only says how to start its workflow: the `ww start` command with
the workflow, the directory's agent (`--agent claudecode` in `.claude`, a
`<agent>` to fill in under the shared `.agents`), `--runtime auto` when the
workflow requests specific workers, and placeholders for the requirements and
description; ww's pages say everything after that. A name becomes lowercase
letters, digits and hyphens.

```text
$ ./ww export-skills
Wrote .claude/skills/ww-start-feature/SKILL.md
Unchanged .claude/skills/ww-start-hotfix/SKILL.md
Removed .claude/skills/ww-start-old/SKILL.md (its workflow is gone)
```

The skills are generated and not meant to be edited: each says so, and
carries a marker comment. Run the command again after changing workflows: it
rewrites a generated skill that changed, leaves an identical one alone, and
removes a generated skill whose workflow is gone. A file at a skill's place
without the marker, such as one written by hand, is kept and reported, never
overwritten. The `ww-wizard` skill suggests the export after it creates,
renames or removes a workflow, and runs it once the operator confirms.

## Agents

The agent a task is started for (`--agent`) decides how ww talks to it: where
its skills, slash commands, and profiles are found, which instruction file
`init` links, how its pages offer operator choices and wait for the operator
page, how it runs a skill, how its hooks are registered, and how it is allowed
to run ww's commands. ww ships adapters for three agents:

| Agent | `--agent` | Directory | Own instruction file | Question tool | Skills run as | Hooks | Permissions |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Claude Code | `claudecode` | `.claude` | `CLAUDE.md` | `AskUserQuestion` | `/ww-setup` | yes | `.claude/settings.json`, `.claude/settings.local.json` |
| Codex | `codex` | `.codex` | `AGENTS.md` | the host's question tool | `$ww-setup` | yes | — |
| Cursor | `cursor` | `.cursor` | `AGENTS.md` | `AskQuestion` | `/ww-setup` | yes | — |

`AGENTS.md` and the shared `.agents` directory serve every agent. Any other
agent is one of three kinds:

- `custom:<name>`, with every neutral default: skills and commands in
  `.agents` and `.<name>`, choices as a numbered list, a blocking wait, and no
  hooks. `custom:claudecode` is a custom agent of that name, never Claude Code.
- An agent the project declares under `agents` in `ww.json`, addressed by its
  bare name. The user, repository, and local `ww.json` levels merge key by key,
  like other settings. Every key is optional; a name ww ships cannot be
  declared (its entry holds only its `headless` settings, below):

  ```json
  {
    "agents": {
      "aider": {
        "title": "Aider",
        "directory": ".aider",
        "instruction_file": "CONVENTIONS.md",
        "skill_prefix": "/",
        "question_tool": "ask_user"
      }
    }
  }
  ```

- An extension's agent, addressed as `ext/<vendor>/<name>/agents:<key>`: an
  `Agent` subclass that may also bring a hook protocol and a permission format
  (see [Writing one](#writing-one)). Hooks installed for it call ww with that
  reference, so they work only while the extension is installed. The agents of
  the extensions the root settings list, even with an empty section, are
  listed by `discover` and `ww agents`, and `init` treats them like ww's own.

A step's `agent:` names the agent the step prefers in the same way. Run in a
session, the default, it is advice for the manager; run headless, ww starts
it itself.

### Running agents headless

A step can have ww start its agent's own command-line program instead of
asking the manager for a worker: Claude Code (`claude`), Codex (`codex`) or
Cursor (`cursor-agent`). Give `agent:` the mapping form with `run: headless`;
`model` and `reasoning` stay where they always are:

```yaml
workflows:
  - name: task
    steps:
      - develop: Implement the change.
      - review: Review the diff and list the findings.
        agent: {name: codex, run: headless}
        model: gpt-6.1-sol
        reasoning: xhigh
      - fix: Fix the findings.
```

The headless agent is an ordinary worker: it reads the step's page and
completes it like any other. `run` is inherited with the agent, so
`agent: {name: claudecode, run: headless}` on a workflow runs each of its
worker steps headless, and a step that names another agent as a plain string
runs that one in a session. Steps the manager keeps (`role: manager`,
interactive steps) and steps ww runs itself never run headless. Branches of a
[parallel group](#parallel-steps) may run headless too.

ww checks a headless step when its workflow compiles, so `ww lint`, `plan`
and `start` report it: the agent must be one of the three, its reasoning one
the agent's program takes (none for Cursor, whose model names carry it, such
as `sonnet-4-thinking`), and `cheapest` only where the agent defines one
(`haiku` for Claude Code). The program itself — installed, recent enough,
logged in, offering the model — is checked by `ww agents --check` (below).
`ww plan` marks such steps "run headless by ww", and `ww visualize` shows it
on the step.

When the manager's `next` reaches such a step, ww checks the agent's
program (installed, recent enough, logged in, offering the model and
reasoning) and starts it with the ordinary worker bootstrap; the manager does
not perform or delegate the step. In `auto` the step's dispatch page selects
no worker. The manager's page then says the run is going and how to wait:

```console
$ ww next TASK-123 --role manager
## Manager: ww runs `codex` headless for `review`
...
$ ww wait TASK-123
```

`ww wait` returns the manager's next page once the agent has completed the
step and exited, so its record holds its exit code, session and tokens, or
the same page after a while (`WW_OPERATOR_WAIT`, half an hour in Claude Code)
if it is still going; it is then run again. Claude Code runs it
in the background and goes on talking to the operator; an agent without a
background shell can end its turn instead and wait when the operator writes
again. Until the run ends, the manager changes nothing in the task. The
agent's output goes to `.ww/tasks/<task>/runs/<run>/headless/`, beside a
record of each run (its command, session, exit code and tokens).

An agent that does its work and then exits cleanly (code 0) without running
its completion command is resumed once by `ww wait`, in the same session, and
asked only to record its result, not to redo the work; the launch is marked as
that reminder. `ww wait` first lets any completion still being written finish,
so an agent that did record is never resumed. It is not resumed when it named
no session, when its agent has no room under `max_parallel`, while the checkout
is shared with a sandbox or the run is marked untrusted, or after a reminder
that still did not record: its page then says so.

A run that ends without completing its step does not fail the step: the
page says why (it exited, with its code, ran past its timeout, went silent,
or could not start), shows the end of its output and errors, the agent's
session and the tokens it used, and tells the manager to find out what went
wrong (the logs, `git status` and `git diff` for half-done changes) before
choosing:

| Command | What it does |
| --- | --- |
| `ww launch TASK-123 --resume` | Continue the same agent session, which keeps what it knew. |
| `ww launch TASK-123` | Start the agent again from the beginning. |
| `ww launch TASK-123 --session` | Give the step back: the manager performs or delegates it as usual. |

or asking the operator, when the cause is theirs (a login that expired, a
missing program, a spent budget). A program that fails the checks is not
started at all; its page lists what failed, with the same choices. `reset`
stops a run still going. A headless agent is a worker for its step only: ww
refuses it any manager command.

Each agent's headless settings live under `agents.<name>.headless` in
`ww.json`; put machine-specific ones, such as the program's path, in
`ww.local.json`, which merges over it key by key:

```json
{
  "agents": {
    "claudecode": {
      "headless": {
        "binary": "/opt/homebrew/bin/claude",
        "permissions": "edit",
        "timeout_minutes": 60,
        "idle_timeout_minutes": 10,
        "max_parallel": 3,
        "fallback_model": "sonnet",
        "max_budget_usd": 5,
        "isolated": false,
        "env": {"CLAUDE_CONFIG_DIR": "/srv/claude-work"},
        "args": [],
        "models": {"review-model": "opus"}
      }
    }
  }
}
```

| Setting | Meaning |
| --- | --- |
| `binary` | The program's path, or a name looked up on `PATH`. Default: `claude`, `codex`, `cursor-agent`. |
| `permissions` | What the agent may do unasked: `read-only`, `edit` (default) or `full`. Claude Code: `read-only` allows reading, searching and `./ww`; `edit` accepts file edits and allows `./ww`; `full` bypasses its permission checks. Codex: `edit` is its workspace-write sandbox with ww's state directory writable and, in a worktree, what a commit writes in the repository's Git directory (objects, refs, reflogs and the worktree's own directory), never its hooks or config; `full` is no sandbox. Cursor: `edit` is its default; `full` adds `--force`. Codex and Cursor offer no `read-only`: their worker could not record its result. |
| `timeout_minutes`, `idle_timeout_minutes` | How long a run may last, and how long it may print nothing. |
| `max_parallel` | How many runs of this agent may go at once, across the project's tasks. Further runs wait as queued; `ww wait` starts them as room frees up. |
| `fallback_model` | The model to fall back to when the chosen one is overloaded. Claude Code only. |
| `max_budget_usd` | The most a run may spend. Claude Code only. |
| `isolated` | Ignore the operator's own configuration of the agent: Claude Code's `--bare`, Codex's `--ignore-user-config`. |
| `env` | Extra environment variables for the program. Keep secrets out of shared files. |
| `args` | Extra arguments appended as given; ww warns when one repeats a flag it sets itself. |
| `models` | Names a step's `model` may use for this agent, such as `review-model`, mapped to the agent's own. |

A setting the agent cannot honour is reported: an unavailable permission
level is an error for its headless steps, and an unsupported setting a
warning in `ww agents --check`.

### Checking an agent's program

ww can run Claude Code, Codex and Cursor headless, through their own
command-line programs. `ww agents --check` says whether each program is
ready here: where it is, its version, whether it is logged in, and which
models and reasoning levels it takes. Name agents to check only those;
the command exits with 1 when any of them has an error.

```console
$ ww agents --check codex
# Headless agents

## Codex (`codex`)

- Binary: /opt/homebrew/bin/codex
- Version: codex-cli 0.164.0
- Login: logged in
- Models: `gpt-6-luna` (low, medium, high, xhigh, max), `gpt-6.1-sol` (low, medium, high, xhigh, max, ultra)
- Reasoning: low, medium, high, xhigh, max, ultra
```

| Agent | Program | Oldest version | Models | Reasoning |
| --- | --- | --- | --- | --- |
| Claude Code | `claude` | 2.1.300 | no list: the aliases `fable`, `opus`, `sonnet`, `haiku`, or a full `claude-*` name | `low`, `medium`, `high`, `xhigh`, `max` |
| Codex | `codex` | 0.164.0 | `codex debug models`, each with its own levels | as the model lists |
| Cursor | `cursor-agent` | 2026.06.11 | `cursor-agent models` | none: choose a model variant such as `sonnet-4-thinking` |

An error means ww will not start the agent: the program is missing, older
than the oldest version, or logged out. A warning means something could not
be confirmed: a version newer than ww was tested with, a login the program
does not report clearly (Cursor), or a model list it would not give. Without
a list, models are passed on unchecked. A model list is kept in
`.ww/agents/catalogs/` until the program's version changes. `ww agents`
also lists, for each agent, how it can run (`runs`): `session`, and
`headless` for these three.

## Agent hooks

Agent hooks are the agent's own hooks, installed with `ww hook` and separate
from the workflow hooks above. ww registers one, `session-start`, which adds a
line of context saying that ww coordinates work here and how to list its
workflows; it lists no task and blocks nothing. The `stop` and `interrupt`
events are still accepted for older installations and have no effect. See
[documentation/agent-hooks.md](agent-hooks.md) for the per-agent table,
install/uninstall/show, and failure behaviour.

## Choosing a runtime

A parent and its children can use different runtimes and session models. For
example, a Sol manager can coordinate an `auto` roadmap while each Luna session
handles a whole child in `single`:

```console
ww-agentic-workflows start-child TASK-123 TASK-123.1 \
  --workflow express --runtime single --model gpt-6-luna --reasoning high
```

Launch the child session with those actual host settings and give it the child's
manager instruction command; ww does not switch a running session's model.
The parent retains its own runtime/model/reasoning and resumes its review stages
after the child completes. Without flags, children inherit parent settings.
Changing only the model resets reasoning to `auto`; specify both for an exact
request. `--agent` starts the child for another agent and defaults to the parent's. Launch settings are fixed once starting begins and survive retries,
including external-ID bootstrap. This command cannot change an already-started
child's runtime or model. `--workflow` also overrides the child workflow named
by the parent coordinator, without changing the parent plan or earlier children.
The target must exist, cannot contain `children`, and must provide its own
first-step `task_id` variable when starting an external-ID request. The chosen
workflow survives interrupted starts and identity binding; it cannot change
after launch begins. Omit the flag to use the configured target.

`single` is the default, so an agent told little more than that would omit
`--runtime` and get `single` every time, including for workflows written to
delegate. `discover` therefore makes the choice explicit. Any workflow declaring an `agent`,
`model`, `reasoning`, or `profile` is listed with the steps that declare one
and a note to start it under `auto`:

```markdown
- `reviewed` — Cheap triage, strong review. Requests a specific worker on:
  `triage`, `review` — start it with `--runtime auto` so those requests apply.
```

The search includes nested steps, items substeps, and assessment branches, as
well as settings on the workflow itself. A workflow with no worker-specific
settings is listed without a note.

`--json` reports the same thing as `delegation_requests`, the list of step
names carrying a request, empty when there are none.

This is advice, not enforcement. `single` remains right when nothing is
requested, when delegation is unavailable or not permitted, or when the
operator asked the session to do the work itself — and a workflow that always
wants delegation should declare `runtime: auto` rather than rely on the reader.

## Choosing the ww binary

A project names the ww it runs in `ww.json`:

```json
{"executable": "ww-agentic-workflows-dev"}
```

The value is a command on `PATH` or a path. Every command ww prints for that
project starts with it — `ww-agentic-workflows-dev next TASK-1 --role
manager` — and the `./ww` launcher runs it, reading the key each time, so a
project switches installs by editing that one line. Like every setting, the key
may also come from the user or local settings file, the local one winning,
so one checkout can use a development install without changing the shared
file. Without the key, printed
commands use `./ww` and the launcher runs `ww-agentic-workflows`; `init`
writes no key, and a key naming `ww-agentic-workflows` itself, as an older
`init` wrote into every `ww.json`, keeps printed commands on `./ww` while the
launcher is there to run. The launcher
itself is ww-owned: `init` rewrites a `./ww` that differs from the current one
and reports it as updated, because a launcher an older ww wrote can read old
configuration file names and run the wrong binary, and `lint` warns about such
a launcher, naming `init` as the fix. Choose the binary with `executable`, not
by editing `./ww`.

This is what lets two installs live side by side, for example the PyPI
release for everyday projects and a source checkout of `dev` for trying or
developing ww itself. pipx gives the second a different global name:

```console
pipx install ww-agentic-workflows
pipx install --editable --suffix=-dev ~/tools/agentic-workflows
```

Two checkouts work the same way, with
`pipx install --editable --suffix=-dev ~/tools/agentic-workflows-dev`. A
project that should use the second install then sets
`"executable": "ww-agentic-workflows-dev"`. The update notice, `--version`,
and the audit log keep naming the package, `ww-agentic-workflows`.

Either install also runs inside the other checkout, for example the
development install used for all work in the `dev` checkout. ww recognises a
checkout of its own source by `src/ww/extensions/registry.py` and then uses the
running install's bundled `ww/git`, ignoring the checkout's own `ext/ww/*`
copy. In any other project, an `ext/ww/<name>` of its own is refused as
a duplicate of the bundled extension.

## Update notices and upgrading ww

Before normal commands, ww checks for an update at most once a day and shows
an available update once. Editable Git installs compare their checkout with
its tracking branch and summarise changelog entries or commit subjects.
Package installs query PyPI for newer compatible, non-yanked versions. Stable
installs select stable releases; dev, beta and RC installs also allow
prereleases. A final release supersedes its earlier prereleases.

A package notice names both versions and the upgrade command, using the
project's configured executable, for example:

```text
## A newer ww is available

1.0.0b1 → 1.0.0b2
Run: `ww-agentic-workflows upgrade`
```

Checks have short network timeouts and remain silent when offline. Notices go
to stderr for JSON and other machine-readable commands. They do not prevent
the requested command from running. PyPI checks send only an ordinary package
metadata request, with no project or task information.

```console
ww-agentic-workflows updates          # repeat the cached notice
ww-agentic-workflows updates --now    # force a fresh check
ww-agentic-workflows updates --json   # machine-readable version information
ww-agentic-workflows upgrade          # preserve the installed release preference
ww-agentic-workflows upgrade --pre    # allow prereleases from a stable installation
ww-agentic-workflows upgrade --force  # install a new major version the project is not ready for
```

`upgrade` uses pip in the running Python environment or pipx for the owning
pipx environment, including suffixed installs and a custom `PIPX_HOME`. A pipx
installation requires pipx on PATH. An installation injected into another
pipx environment must be upgraded through pipx directly. Installer errors are
reported without overriding environment protections.

For editable Git installs, `upgrade` fetches the checkout's actual tracking
branch and fast-forwards to it. It refuses local changes, detached HEAD,
missing upstream and divergent history; local work is not stashed or reset.
An editable installation without a Git checkout cannot use this command.

Run in a ww project, `upgrade` checks the project before it installs a new
major version, one whose leading number is higher than the installed one's.
It refuses while the project's configuration still holds a construct that
version removes, or a task in progress has a run whose saved plan holds a
plan construct it removes, and lists each, with what to do:

```text
ww error: ww 2.0.0 is a new major version, and this project holds what it no longer reads; nothing was upgraded.
Configuration ww 2.0.0 no longer reads:
- ww.yaml:workflows[0].steps[0].assess.question (line 6): an assessment's prompt key question is now assess (deprecated in ww 1.0.0b12); run ww migrate to fix. See …
Fix it with `./ww migrate` (or the ww-migrate workflow).
Tasks in progress whose saved plan ww 2.0.0 refuses:
- TASK-5 (open run 01-task): the `legacy` action (plan.items[3] (review)), removed in ww 2.0.0
Finish them first, or discard them with `./ww reset <task>`.
Then run `./ww upgrade` again, or upgrade anyway with `./ww upgrade --force`.
```

`--force` installs it anyway and prints the same list after the upgrade. A
minor or patch release is never held back: it removes nothing. The installed
ww judges with its own list of removals, which knows every removal of the next
major version because each is first deprecated with its removal version; so
upgrade to the last release of your major version first. The version to
install is the newest compatible release on PyPI, or for a Git checkout the
release series `pyproject.toml` names on the fetched tracking branch; when ww
cannot tell, such as offline, the upgrade goes ahead and says the check did
not run. Only this project is checked, not every project that uses the same
installation. See
[compatibility](compatibility.md#upgrading-across-a-major-version).

After a successful upgrade in a ww project, the upgraded ww checks the
project's configuration in a new process, as `ww migrate --check
--deprecations` does, and reports what it found. When there is something to
change it offers `ww migrate`, and the bundled `ww-migrate` workflow, which
goes through it with an agent: detect, apply the automatic fixes, decide
the choices and the manual changes with the operator, then check again and
lint. Nothing is migrated without the operator.

A release that changes the task state format migrates the task state it
still reads; finishing tasks before a major upgrade is still the safest
course, in this project and in every other project that uses the same
installation.

The per-user cache is under `~/.config/ww`, or `$XDG_CONFIG_HOME/ww`; package
checks have separate cache files for each Python environment and installed
version. `WW_STATE_HOME` overrides the cache directory. `update_check: false`
in `ww.json` disables notices for a project; `WW_UPDATE_CHECK=0` disables them
globally. `WW_UPDATE_CHECK_INTERVAL` sets the seconds between checks.

## A newer ww is available

This checkout is 23 commits behind `origin/main`.

What changed:

- `interact --pause` records that the operator is done for now.
- Items carry custom string fields, set with `--field NAME=VALUE`.

**Tell the person you are working for about this before you continue**, and let them decide whether to update. To update:

```console
git -C ~/tools/agentic-workflows pull
```

This notice is shown once. `ww updates` prints it again.
````

The notice is announced, never enforced: it is written above the command's
own output, which then runs exactly as it would have. An agent relaying that
output shows the update to the operator first, and the decision to pull is
theirs. Nothing is reported anywhere — the only network call is a `git fetch`
against the remote the user cloned from, made at most once a day, and every
failure in it, including no network at all, leaves the command untouched.

What the notice lists comes from the bullets added to `CHANGELOG.md` between
the two commits, falling back to commit subjects when the changelog did not
change. The branch compared against is whatever the checkout tracks, so
someone following `dev` is told about `dev`.

Each notice is shown once. The record of what was already announced is per
user, in `~/.config/ww/updates.json` (under `$XDG_CONFIG_HOME` when that is
set), because the
installation is shared by every project on the machine — acknowledging an
update in one project does not raise it again in the next.

```console
ww-agentic-workflows updates            # print the last notice again
ww-agentic-workflows updates --now    # look now, before the next check is due
```

For a command whose output is consumed by a program — the JSON catalogs,
`artifacts`, `items`, anything with `--json` — the notice goes to standard
error instead, so standard output stays parseable.

To switch the check off for a project, set `"update_check": false` in
`ww.json`. `WW_UPDATE_CHECK=0` switches it off everywhere,
and `WW_UPDATE_CHECK_INTERVAL` sets the seconds between checks.

## Learning from operator feedback

Feedback deduction is optional follow-up work after a workflow completes. It
adds no assignments, gates, handlers or steps to the workflow. Explicitly mark
artifact-producing steps that can contain useful negative feedback:

```yaml
workflows:
  - name: task
    steps:
      - review: Review the changes and record any corrections.
        learnable: true
      - confirm: Confirm acceptance with the operator.
        interactive: true
        learnable: true
```

`learnable` is a boolean, default `false`, independent of `interactive`.
Noninteractive reviews can be learnable; ordinary conversations are not
learnable unless explicitly marked. It requires `artifact: true`. The saved
plan retains this source metadata without inserting learning work. When an
eligible artifact exists and `feedback_learning` in `ww.json` is enabled
(default `true`), the completed-workflow page suggests the `ww-deduce-feedback`
skill. It does not run deduction automatically or postpone completion.

The skill reads negative feedback from eligible completed-step artifacts,
reasons about possible recurrence and matches existing generalizations by
meaning. It records whether enforcement could be scripted or needs reasoning,
including a concrete approach and its limits. A candidate is an observation,
not an obligation or an installed rule. A single encounter can be useful;
frequency is evidence rather than a required threshold or prediction.

A step's worker records what the operator asked it to change during the step with
`complete --adjustments`. A learnable step's source carries them as a labelled
`adjustments` field beside its artifact, and the deduction skill reads them as
strong correction evidence; a supporting quote may come from either.

The internal commands expose sources and stable point IDs:

```console
./ww feedback sources TASK-42 --run 01-task --json
./ww feedback --json
./ww feedback get feedback-a1b2c3d4e5f6 --json
```

`feedback sources` returns artifact IDs, completion timestamps, and content
through the storage adapter. Only completed runs and artifacts from steps
marked `learnable: true` are eligible. Do not use arbitrary files or
interactive transcripts as deduction sources; generalize feedback from the
artifact text, and include a quote that ww can validate.

Write an analysis array such as this, substituting a source ID ww returned:

```json
[
  {
    "summary": "Use English variable names.",
    "reason": "Unspecified naming language can recur in new code.",
    "enforcement": "reasoning",
    "approach": "Review identifiers; dictionaries have false positives.",
    "evidence": [
      {"source": "artifact-a1b2c3d4e5f60000", "quote": "Use English names."}
    ]
  }
]
```

Then record the deductions after completion:

```console
./ww feedback record TASK-42 --run 01-task --analysis analysis.json --role manager
```

New points omit `id`. For another encounter of an existing point, supply its
exact `id` from `list` or `get`; ww rejects a same-wording update with new
evidence if the ID is omitted. Semantic matching of paraphrases belongs to the
agent. Repeating the same point and artifact quote does not add an occurrence,
including retries of new-point creation. New supporting quotes increment the
count; several quotes in one task still count as one distinct encountered task.
Record `[]` when no negative feedback generalizes. Recording deductions does
not change the completed run's state, plan, progress or assignment.

The locked, atomically written `.ww/feedback.json` store retains provenance,
occurrences, distinct encountered tasks, and `last_encountered_at`: the latest
supporting artifact completion time, not deduction time. This timestamp is
stored for later use; it does not affect pruning. `task_ratio` measures the
fraction of tracked tasks with encounters; `occurrence_ratio` divides supporting
quote encounters by tracked tasks and can exceed one. `completed_task_ratio`
uses completed tasks on both sides. Tracking counts each completed task once
and also includes explicitly analysed historical tasks; it never automatically
backfills old tasks. Earlier transcript-based points remain readable with their
IDs and counts; their timestamp is derived from the recorded interaction time.

Completion and deduction never delete points. Run `/ww-feedback-rules` for a
separate review of every candidate and a batch of concrete rule proposals.
The skill asks for explicit approval before writing rules through validated
`ww rules` commands. It also maintains the store using a separate command:

```console
./ww feedback prune --dry-run --json
./ww feedback prune --keep feedback-a1b2c3d4e5f6 --json
```

Pruning deletes candidates absent for five subsequently completed tasks. The
review skill examines all candidates first and retains stale points still
useful for proposals or deferred decisions with repeatable `--keep` IDs. A
pruning preview does not write anything. Original artifacts are never deleted.
No elapsed-time policy is implied by `last_encountered_at`.

Set `"feedback_learning": false` in `ww.json` to disable completion suggestions,
deduction recording and task-exposure tracking. Existing candidates and
artifacts remain readable. Pruning remains an explicit maintenance operation,
independent of that suggestion setting.

## Collecting debug info and workflow feedback

Two optional modes in `ww.json`, both off by default, have the end of every
run, completed or abandoned, look back at it; what they keep stays on the
operator's machine:

```json
{
  "debug": {"collect": true},
  "feedback": {"collect": true}
}
```

- `debug.collect` offers a **debug report about ww itself**, written only when
  the operator says yes: one Markdown file under `.ww/debug/` describing an
  error, bug, blocker or inconvenience ww caused, for the operator to hand to
  ww's developers themselves.
- `feedback.collect` collects **feedback about the workflow**: how well the
  workflow that ran was composed and how effective it was. Its two arrays are
  `problems` (application or code bugs met while the workflow ran) and
  `improvements` (steps to add, drop, merge or reorder, prompts to clarify,
  work to automate or script); ww's own defects do not belong here. The record
  is kept under `.ww/feedback/`, apart from the feedback-learning store
  `.ww/feedback.json`.

The agent is told about the collection exactly once: the first page of a run
asks it to say that it will be asked at the end of the run, that a debug
report is written only on a yes, that it stays on this machine, and where.
The collection itself is silent until the end of the run. ww sends nothing
anywhere: there is no GitHub integration and no command that publishes a
report. An older `ww.json` that still sets `debug.report` keeps loading: the
`debug-report` configuration migration drops the switch (see `ww docs
upgrade#settings-key-debug-report`), and `ww migrate --apply` removes it from
the file.

### Asking for a debug report

With `debug.collect` on, a ww-generated item, `assess-ww`, is compiled right
before the workflow summary with `role: manager`: under `auto` the manager
performs it in its own session, since it is the manager that met ww's pages,
commands and refusals across the run; under `single` the one session performs
it like every other item. Its page asks the agent to look back over the whole
run for anything about ww itself worth reporting: an error, a bug, a blocker,
an inconvenience, or one of the events ww observed (below). It supplies one
value, `debug_report`:

- `none` when there is nothing worth reporting, without asking anyone;
- otherwise the agent asks the operator whether to write a report, saying in
  one or two sentences what it would cover, and waits for the answer (with
  the host's choice tool when there is one). Only a yes writes a report; after
  a no, a dismissal or no answer it supplies `none`, and nothing is written.
- On a yes, `debug_report` is a JSON object: `title` (one line naming the
  problem), `errors` (the exact ww error messages seen), `commands` (the ww
  commands and operations that led to it, in order), `actual` and `expected`
  (what happened and what should have), and optionally `details` (anything
  else that helps reproduce it). A malformed value is refused at `complete`,
  so it comes back to the agent instead of into a report.

**A report never reveals the project.** The page, and the `ww-debug-report`
skill, put this rule first: no real workflow, step, handler, rule, mode or
task name, no description, requirement, prompt, path, code, commit message,
ticket key or person. Every such name is replaced by a neutral placeholder,
used consistently within the report: workflows become `workflow-a`,
`workflow-b`; steps `step-1`, `step-2`; hooks and handlers `handler-1`;
rules `rule-1`; modes `mode-1`; ww's own names (`./ww` commands, `ww-…`
workflows, `init`, `assess-ww`, `update-workflow-summary`) stay. The page,
which is local, lists each of the run's names beside its placeholder, so the
agent describes the bug in those terms alone. ww then makes sure anyway: it
replaces every name it knows in the agent's text with its placeholder, and
redacts what is left: the task and run IDs become `<task>` and `<run>`, file
paths (a token with a slash or a known extension) `<path>`, single-, double-
and backtick-quoted values `<value>` (a quoted placeholder stays), email
addresses `<email>` and Jira-like keys such as `PROJ-123` `<ticket>`. That
redaction is a safety net, not a licence.

A run that a new start abandons is asked the same, before it closes (see
[Execute a workflow](#execute-a-workflow)): after its `before_abandon_workflow`
hooks, `assess-ww` when debug info is collected and
`assess-abandoned-workflow`, which asks for the workflow feedback the summary
would have, when feedback is collected, both `role: manager`. The start shows
the first of them instead of starting, with a notice that the run is being
abandoned; once they are answered the run is abandoned, its report and record
are written as a finished run's are, and the same `start` is made again. With
collection off, nothing is asked.

### What a report holds

A report is one Markdown file, `.ww/debug/<id>.md`. Its ID is a short SHA-256
digest of the task ID and the run's number, such as `05d1ca4b1083--01`, so
neither the task nor the workflow is in its name. It holds:

- the title, and a table of facts: the ww version, runtime, agent, how the
  run ended (`completed` or `abandoned`), its modes (as placeholders) and the
  plan and task-state schema versions;
- **Errors seen**: the exact messages, in a code block;
- **ww commands and operations, in order**;
- **Actual result** and **Expected result**;
- **Workflow structure**: the compiled plan's shape in placeholders, never the
  text of `ww.yaml`: the counts of items, steps and hooks, then each item's
  placeholder, step, phase, kind, owner and role, handler, items and children
  markers, whether it is interactive, and its rule and check counts;
- **Events ww observed**, below; **Other details**, when given; and
  **Operator notes**, once the operator adds one.

The file's first line is an HTML comment with its metadata (ID, date, title
and the sensitivity check's state); `debug show` leaves it out.

A debug record an earlier ww wrote as JSON (`.ww/debug/<id>.json`) keeps
working: the first `debug list` or `debug show` converts it to a report of
the same ID, its names made placeholders by its own shape, and removes the
JSON file.

### Events ww observes

While `debug.collect` is on, ww keeps what it observes itself: a `fail` (on a
task or on an identity request, with the error), a `next --force` with what
it forced and the operator's reason, a `dispute`, and every stop for the
operator (the `operator_reason` and the error, once per stop, not on every
reading of the page). Each event has `at`, `source` (`ww`, or `operator` for
a note) and `summary`, plus `detail`. Events wait under `.ww/debug/pending/`
until the run ends; the `assess-ww` page lists them so the agent counts them,
and a report takes them, in placeholders and redacted. When the operator
wants no report, they are dropped. The events of an identity request go to
the task the request bound.

### The sensitivity check

Under the `auto` runtime, a written report waits for its sensitivity check.
The workflow-complete page names the report and has the manager start ww's
built-in `ww-check-debug-report` workflow, whose `review` step goes to a
separate worker on the cheapest model (`model: cheapest`) with low reasoning:

```console
./ww start --workflow ww-check-debug-report --agent claudecode --runtime auto \
  --requirements "Check the debug report 05d1ca4b1083--01 for sensitive or project-identifying content." \
  --description "Check debug report 05d1ca4b1083--01" --role manager
```

The worker reads the report and looks for anything that reveals the project
or a person: a real name instead of a placeholder, a description, path, code,
commit message, ticket key, URL, email, name or secret. It records its
verdict with `ww debug flag`: a warning stating what may not be shared,
naming the section and the kind of content without quoting it, or a clean
pass. A flagged report shows its warning in `debug list` and at the top of
`debug show`. The workflow is `readonly` and `manual`: it creates no branch,
worktree or commit, `discover` does not list it, and its own runs are never
asked for a debug report. The `single` runtime has no such check: its reports
are listed as having none.

### The commands

```console
./ww debug list
./ww debug show 05d1ca4b1083--01
./ww debug show 05d1ca4b1083--01 --path
./ww debug note TASK-42 --summary "The fix page named the wrong step" --detail "..."
./ww debug flag 05d1ca4b1083--01 --warning "Other details names a host."
./ww debug flag 05d1ca4b1083--01 --clean
./ww workflow-feedback list
./ww workflow-feedback show 05d1ca4b1083--01-task --json
```

`debug list` names every report with its ID, date, one-line title and its
sensitivity check (pending, passed, none, or the warning). `debug show`
prints one as plain Markdown on standard output, with any warning on top,
ready to copy and hand to ww's developers manually: a GitHub issue, a chat,
anything; `--path` prints the file's path instead, and `--json` gives its
metadata and Markdown. `debug note` keeps the operator's own observation of
ww's behaviour: given a report ID, or a task one of whose runs wrote a
report, it is appended to that report's operator notes; given a task still
running or an identity request, it waits with the pending events, so the end
of the run lists it and a report the operator agrees to includes it. A note
alone never writes a report. The note is kept whether or not
`debug.collect` is on, and redacted like everything else in a report.
`debug flag` records a sensitivity check's verdict; the check's worker runs
it. `workflow-feedback list` and `show` do the same for the feedback records.

ww never offers to send anything during work: `discover` does not list
reports, and no page offers to send one. Once enough reports have piled up,
the workflow-complete page suggests reviewing them with the
`ww-debug-report` skill (see [suggested
reviews](#suggested-reviews-of-gathered-feedback)), which the agent only
relays to the operator. The skill lists and shows the reports, checks them
with the operator against the placeholder rule, and marks them reviewed.

### Reviewing workflow feedback

Feedback records are for the operator's own review and are never sent
anywhere. The `ww-workflow-feedback` skill reads them with
`./ww workflow-feedback --json`, groups them by workflow, separates what
recurs from what happened once and workflow composition from application
problems, and proposes concrete `ww.yaml` changes with their evidence. It
applies only what the operator approves, through the usual ways of changing a
workflow (`ww-solve`, `ww-automate`, `ww-wizard`, or direct work), and hands
the application problems over as a separate list for the project's backlog.

### Suggested reviews of gathered feedback

ww gathers three kinds of data that a skill reviews with the operator: debug
reports (`ww-debug-report`), workflow feedback records
(`ww-workflow-feedback`) and learned feedback candidates
(`ww-feedback-rules`). So that a review is suggested once enough has piled
up, neither never nor after every run, ww counts per kind the entries
gathered since the kind's last review. When a workflow run completes and a
kind has 5 or more unreviewed entries, the workflow-complete page adds a
short optional suggestion naming the count and the skill:

```text
Gathered feedback has piled up since its last review. Optionally, suggest
these reviews to the operator in your final report; run none of them on your
own:

- 6 unreviewed debug reports: the `ww-debug-report` skill reviews them.
```

The agent relays it and runs nothing on its own. Each skill marks its kind
reviewed when it finishes, which starts the count again from zero; an entry
counts as reviewed when it existed at that review. When the operator
declines a suggested review, the agent records it with the command the page
shows, and that kind's suggestion stays quiet for the next 5 completed runs;
the count is not reset, so it returns after them if nothing was reviewed:

```console
./ww review                          # each kind's count, last review and snooze
./ww review done workflow-feedback   # the skill marks its kind reviewed
./ww review decline debug            # the operator declined the suggestion
```

The kinds are `debug`, `workflow-feedback` and `feedback-candidates`; `--json`
prints the same state. The threshold and the snooze are fixed: there is no
`ww.json` setting for them. The state lives in `.ww/reviews.json`, which also
counts completed runs, each once. `discover` does not mention reviews, and the
`ww-deduce-feedback` suggestion for `learnable` artifacts is separate and
unchanged.
