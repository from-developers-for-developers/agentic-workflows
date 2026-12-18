# Deprecations and upgrades

This guide lists the configuration ww still reads but is scheduled to
change, and the configuration it no longer reads. It is generated from ww's
configuration migrations: `ww docs upgrade` prints it, and
`ww docs upgrade#<section>` prints the one section that every message about
a construct names. No removal is scheduled unless a section names its
version.

ww reads a deprecated construct by migrating it in memory as it loads each
file, and warns, naming the file, the path to the construct and its line:

```text
ww warning: Deprecated: <file>:<path> (line <n>): <why> (deprecated in ww <version>); run ww migrate to fix. See ww docs upgrade#<section>.
```

A command that names a task shows each warning once for that task, so its
later commands repeat none of them; `ww lint` always lists them all.
Imported, user-level, local and inherited configuration is included, and so
are rule files' frontmatter and the settings files. `ww lint` lists every
construct left, marked `[auto-fixable by ww migrate]`, `[choose with ww
migrate]` or `[manual]`. Once a construct is removed, a file still holding it
is an error naming the removal and its section here. Using both the old and
the new spelling in one place is an error.

## Upgrading

1. `ww migrate` shows what it would change: every construct it finds, with
   its file and line, and a diff of every file it would edit. It changes
   nothing.
2. `ww migrate --apply` makes the automatic changes, editing each file in
   place so its comments and formatting stay. A construct with several
   options is changed once you choose one: at a terminal `ww migrate --apply`
   asks; elsewhere pass `--choose <migration>=<option>`. ww never chooses for
   you.
3. What ww cannot change is left to you. `ww migrate` names each place, why
   it changed, the options and their consequences, what to edit, and its
   section below.
4. `ww migrate --check` exits non-zero while a removed construct is left, and
   `ww migrate --check --deprecations` while anything is.

Stored task state needs no migration: ww reads what an older ww wrote.
`ww migrate --tasks --apply` rewrites it in the current format anyway, after
copying it to `.ww/backups/`.

<a id="assessment-prompt-key-question"></a>

## Assessment prompt key `question`

Migration `assess-question`: deprecated in ww 1.0.0b12; no removal is scheduled. Found in workflow files (`ww.yaml`, the files it imports, `ww.local.yaml` and the user's `ww.yaml`).

Why: An assessment's prompt key question is now assess.

Use `assess` inside the full assessment mapping. The compact `assess: <prompt>` form remains supported. The same applies inside an assessment attached to a regular step, and to the explicit standalone `name: assess` form, whose `question` field becomes `assess` too.

Automatic: `ww migrate --apply` makes the change:

- rename `**.assess.question` to `assess`
- rename `**[name=assess].question` to `assess`

Before:

```yaml
- assess:
    question: Are there issues?
    positive:
      handler: fix-findings
```

After:

```yaml
- assess:
    assess: Are there issues?
    positive:
      handler: fix-findings
```

<a id="workflow-key-restartable"></a>

## Workflow key `restartable`

Migration `workflow-restartable`: deprecated in ww 1.0.0b22; no removal is scheduled. Found in workflow files (`ww.yaml`, the files it imports, `ww.local.yaml` and the user's `ww.yaml`).

Why: Any workflow's unfinished run is now abandoned by start --abandon-open-run.

A start on a task whose run is unfinished is refused; `start --abandon-open-run` abandons that run, whatever its workflow, after the run's `before_abandon_workflow` hooks have run, and stops first when its workspace has uncommitted changes. The choice is made per start, so the key is removed. To clean up after an abandoned run, declare a `before_abandon_workflow` hook.

Automatic: `ww migrate --apply` makes the change:

- delete `workflows[*].restartable`

Before:

```yaml
workflows:
  - name: ww-migrate
    restartable: true
```

After:

```yaml
workflows:
  - name: ww-migrate
```

<a id="settings-key-debug-report"></a>

## Settings key `debug.report`

Migration `debug-report`: deprecated in ww 1.0.0b32; no removal is scheduled. Found in settings files (`ww.json`, `ww.local.json`, the user's `ww.json` and each configured project's own).

Why: Ww no longer sends debug reports anywhere, so debug.report enables nothing.

Debug reports stay on the operator's machine under `.ww/debug/`, one Markdown file each, written only when the operator agrees at the end of a run. `ww debug show <id>` prints one to hand to ww's developers by any channel the operator chooses; there is no `ww debug report` command and no GitHub integration, so the switch is removed. `debug.collect` is unchanged.

Automatic: `ww migrate --apply` makes the change:

- delete `debug.report`

Before:

```json
{"debug": {"collect": true, "report": true}}
```

After:

```json
{"debug": {"collect": true}}
```
