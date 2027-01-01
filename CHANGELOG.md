# Changelog

Releases are published to PyPI from `main`, numbered by CI, as public betas
from `1.0.0b1` on; `dev` is not published. Sections are dated by the day the
change landed, newest first. Pulled a week ago? Read down to that date and stop. What may
change between two releases, and what ww does not promise yet, is in
[documentation/limitations.md](documentation/limitations.md).

## 2027-01-01

- Added: `ww usage`, `ww debug`, `ww workflow-feedback` and `ww documents` also show other sides' records, labelled and read-only, and `ww usage` adds a total per side and for all sides.
- Added: with peers configured, ww keeps a checksum of every task file it acts on in the user's configuration directory and stops, before running anything, when one was changed outside ww; viewing commands warn, and `ww peer trust <task>` accepts the task as it is.
- Changed: a task another side owns is refused with its owner and what to do instead, also when it is named without its side; nothing runs any more from a store another side created, which `ww peer isolate` takes over.

## 2026-12-30

- Fixed: an `assess` nested in another assessment's outcome now pauses for its own outcome, and only the chosen branch runs; before, `next` ran its branches one after the other without asking. `7342bc7`

## 2026-12-28

- Changed: the agent instructions and the `ww` skill have the agent analyse the request briefly, whether a prompt or a ticket it names, before it runs `ww discover`. `c2c0523`
- Changed: `readonly` workflows now fail a run that changes anything, ignored files and git state included, and need git; list paths that may change under `readonly.except` (in `ww.json` for a shipped workflow). `1746566` The project root and every configured project's repository are compared.

## 2026-12-18

- Changed: a deprecated configuration construct is warned about once per task: the first command that names the task shows each warning, with a line saying so, and the task's later commands repeat none of them; a command that names no task still shows them all, and `ww lint` lists them all.
- Added: `complete --rule-results-file <path>` takes a verification's verdicts as one JSON array in a file, or from standard input with `-`; with more than 5 rules the verifier's page names it instead of one `--rule-result` per rule.
- Changed: a step page with more than 5 rules no longer lists them: it counts the rules a verifier judges and those ww checks, and tells the worker to list them with `ww rule <task>`, which now, without an ID, prints the step's rules as a page with few rules lists them (`--json` too).
- Changed: the rule-verification message on manager pages, worker pages and handoff blocks no longer grows with the number of rules. It names the rules by ID (`rules`), keeps only the `--rule-result` strings that did not pass (`rule_results`), lists the passed rules by ID (`rules_passed`), and points to the verifier's findings by absolute path in `findings_artifact` instead of copying them (`findings` is gone); the pages still show each failure, and `ww rule <task> <id>` a rule in full.

## 2026-12-17

- Added: a headless worker that ends cleanly without running its completion command is resumed once by `ww wait`, in the same session, and asked only to record its result; if it still does not, the manager's page says it was reminded and offers the usual choices. The page that hands a step to a worker also tells the manager to send a worker that returns without its handoff block back to record its result, rather than reassigning the step.

## 2026-12-15

- Fixed: a checkout shared with a sandbox stays shared, and `refuse_actions` stays set, until `ww peer isolate`, since ww now remembers the setting in the user's configuration directory, out of the sandbox's reach; `refuse_actions` also refuses `wait`, `extension` and `agents --check` and loads no project extension from `ext/`; agent hooks answer nothing in a shared checkout; `ww peer isolate` removes every configuration snapshot, never following a link there; task state reached through a symbolic link is unreadable, so a linked task cannot escape the untrusted marks; peers' text reaches the terminal without control characters; and with peers the session-start hook names the installed ww.
- Fixed: a path an agent writes into ww's store no longer makes ww run a program or write outside the store. ww runs git only in the project root or a worktree the project's repository lists, never in a task worktree or session directory merely recorded under `.ww/`, and its `git log` never shows signatures, which runs `gpg.program`; token usage skips a task ID from the execution log that is not a valid ID instead of writing a file outside `.ww/usage/`.
- Fixed: a launch record a sandbox wrote into a shared `.ww` no longer makes ww signal a process or write a file of its choosing. ww reads a record only when its task, run and ID name the file it is in, and writes it back only there; a lock counts only when it is the run's own file, never a symbolic or hard link to another; and while the checkout is shared with a sandbox, or for a run marked untrusted, `reset`, skipping, reassigning or abandoning signals nothing and names the process groups to stop by hand.
- Added: with peers, ww rebuilds a configuration snapshot that does not match its commit and says when a peer task uses another state schema; `sandbox` in `ww.local.json` warns about, or refuses actions in, a checkout still shared with a sandbox, and `ww peer isolate` holds the runs open while it was shared until `ww peer trust`. `3c6a3d6`
- Added: `ww peer send` hands a task to a sandbox as a task card, which `ww start --card` starts there, and `ww adopt <side>/<task>/<run> --commit <sha>` takes a sandbox run back as a new run here at exactly the reviewed commit, after checking everything and asking. `d3cceea`
- Added: ww/git's `branch_sources` lets a task take its missing branch from another side's remote, such as an agbox sandbox's, never resetting a local branch; branch records name their run, and with peers configured a task whose pinned configuration commit is missing here stops and says to fetch it. `cc79a9c`
- Added: `ww tasks`, `ww status <side>/<task>` and `ww visualize` show other sides' tasks, such as an agbox sandbox's, named `<side>/<task>` and read-only. `f1cd6ff`
- Added: peers, other sides' ww state stores such as an agbox sandbox's, which ww reads but never writes or acts on (`ww peer add|list|remove`, `ww.local.json` only); a bare `config_ref` or base branch name now means the local branch before a same-named tag. `ebc2c79`

## 2026-12-08

- Fixed: a workflow whose last step is a handler reference, such as `ext/ww/git/handlers:git-commit`, no longer gets stuck at its final completion with "step ordinals must match the step path"; a task already stuck this way continues by running `complete` again. `next --retry` now refuses a task with nothing to retry before asking for confirmation. `6c49af0`

## 2026-12-04

- Added: `scripts/test` takes `WW_VENV`, an environment to use instead of `.venv`, so a sandbox that shares the checkout with another platform keeps its own; the checks always import the checkout's own `src`, so one environment serves every worktree. `agbox.yaml` builds such an environment, the `ww` CLI at the host's version and gitleaks into the agbox sandbox.
- Changed: debug reports about ww itself stay local and need the operator's yes. With `debug.collect` on, the end of a run, completed or abandoned, asks the operator whether anything ww did is worth a report, saying in a sentence or two what it would cover; only a yes writes one, as a Markdown file under `.ww/debug/` holding the workflow's structure, the exact errors, the ww commands in order, the actual and expected result, the ww version and runtime. It names the project's workflows, steps, handlers, rules and modes only by placeholders (`workflow-a`, `step-1`, `handler-1`, ...), and ww's redaction stays as a safety net. `ww debug list` shows each report's ID, date, title and warning; `ww debug show <id>` prints it as plain Markdown to hand to ww's developers yourself (`--path` prints its file). Under the `auto` runtime the new built-in `ww-check-debug-report` workflow has a cheap worker check each report for sensitive or project-identifying content and flag it with a warning (`ww debug flag`). Removed: `ww debug report`, the GitHub issue integration and the `debug.report` switch, which a configuration migration drops from an existing `ww.json`; earlier JSON debug records are converted to reports when read, and the `ww-debug-report` skill now lists, shows and reviews them locally.
- Added: once 5 debug records, workflow feedback records or learned feedback candidates have piled up since their last review, the workflow-complete page suggests reviewing them with `ww-debug-report`, `ww-workflow-feedback` or `ww-feedback-rules`, naming the count; the agent relays the suggestion and runs nothing. Each skill marks its kind reviewed with the new `ww review done <kind>`, which resets the count; `ww review decline <kind>` records that the operator declined, which snoozes that suggestion for the next 5 completed runs, and `ww review` shows each kind's state. The numbers are fixed; the `ww-deduce-feedback` suggestion is unchanged.
- Fixed: a failing automatic handler ran twice within one `next`, its external effects included, in both runtimes: the drain that hands the assignment on ran the failed command again after `next`'s own. It now runs once per `next`; the next `next` retries it as before. `0028d02`
- Added: `ww run <workflow> --verbose` (`-v`) reports on standard error, line by line as it happens, what ww does: the plan it checked, each item it runs, every command with its directory, exit status, duration and whole output, each extension handler call, retries, failures, the values items produce and each state the task reaches.
- Added: `ww rules run [<group>...]` applies rule groups at once, without a task or workflow: to the branch's changes since it forked from its base, committed and uncommitted, in the checkout or worktree it runs in, or with `--files <glob>` to existing files whole. It runs each rule's check and the checks `ww-scriptize` converted, reports what failed (exit 1), and lists the rules without a usable check, with the files they apply to, for the agent that ran it to judge; it changes and fixes nothing. `--json` gives the same report. `85e8452`
- Added: `ww export-skills` writes one `ww-start-<workflow>` skill per workflow `discover` lists (such as `ww-start-feature`), into the agent directories `init` installed ww's skills into. Each skill only gives the `ww start` command for its workflow, with the directory's agent and `--runtime auto` where the workflow requests specific workers, and says it is generated and not for manual editing. A rerun rewrites only the skills it generated, removes those whose workflow is gone, and keeps a hand-written file of the same name. The `ww-wizard` skill suggests the export after a workflow change and runs it once the operator confirms. `f6e0267`
- Added: `next --skip --reason "<why>"` passes over the current item in any state, once the operator confirms it (or `--yes` after they agreed): a step goes with its completion hooks, substeps and assessment, so nothing of it runs, no outcome is asked and no goto is taken; a hook goes alone. `--artifact` records a result for the skipped item, so a run that broke or froze can be replaced with `start --abandon-open-run` and the new run can skip the steps the old one finished, carrying their artifacts over. A skip ends the step's open assignment and shows the next item without beginning it. `481f3e8`
- Fixed: a judged rule on a `parallel: true` step no longer makes its verifier a parallel step that waits for the branches and can never complete; the verifier is a plain agent step, and it also no longer inherits the step's rule selections or feature-map writing. `664ec89`
- Fixed: after an assessment outcome's `goto` in `auto`, the step the run reaches again is dispatched with an assignment of its own, instead of being left in progress for a worker without a token that nothing could complete or reassign. `2689039`
- Fixed: a worker's step left in progress in `auto` with no assignment open, as an earlier ww left it after such a `goto`, no longer deadlocks the run: the manager's `next` and `next --reassign` both dispatch it with a fresh assignment, instead of each naming the other. `65a5e71`
- Fixed: `next --force` past a failed rule verifier waives the rules it judged for the step it verifies, so the held completion is recorded, its artifact naming the waiver, instead of the same verifier being dispatched again. `2aa936f`
- Fixed: a replan that runs a parallel step again, such as after its rules changed, keeps the artifacts of the branches defined as before; only changed branches run again. `5a8253d`, `415b73e`
- Fixed: an amendment recorded after ww accepted and held a step's completion is marked on every later page as not reflected in that step's artifact, and `amend` says so. `e42d5a3`
- Changed: `setup apply --for team` reminds the operator to commit the files to the configuration ref, since `plan` and `start` read the committed configuration. `e71c4ee`
- Changed: after a compaction, the session-start hook tells a session that already started or recorded a task to keep it without running `discover` again; and `ww status` of a task that never ran a workflow shows only the task and its direct work (`--json` is unchanged). `6f2043f`, `3942509`

## 2026-12-03

- Fixed: a failure recording a turn's tokens no longer fails the stop hook; a stored run without a revision is reported as unreadable instead of failing an assertion; and the usage chart colours a key it does not know as unknown. `7db2a59`
- Fixed: usage collection rewrites its state only when it changed, so an open visualizer no longer reloads its task list every 30 seconds; the state no longer stores each agent log's path or working directory, as its documentation always said; and each log keeps its last 1,000 ww commands rather than all of them. `6e53dcc`
- Fixed: `open-task-workspace` checks its task ID, and no task ID segment may start with `-`, since IDs reach git command lines; the git calls that register direct work pass refs after `--end-of-options` and time out instead of hanging a hook. `7fcc186`
- Fixed: a debug or feedback record leaves the machine with the project's own workflows, steps and handlers named by stable pseudonyms, the step each reported error or event names included, since a name can say what the project is about; ww's own names, such as `fix-rule-violations`, stay readable, and the records kept in `.ww/` keep the real names for `ww debug list` and `show`. `ee0fdd0`, `8a88c2a`, `3e936b3`
- Fixed: `ww migrate --apply` keeps a file's line endings (the one most of its lines use, when they are mixed), refuses to write a file edited since it was read, and creates its temporary file new instead of writing through whatever is at its name; and the upgrade check reads a configuration that does not load from its files, instead of failing with the error that stopped it loading. `79639a0`, `e9f4cc6`
- Fixed: a feature map's task list takes the task only once the writing step's completion is recorded, not when a later check still refuses it, and each list is written whole under a lock, so concurrent completions no longer lose an entry. `4af2614`
- Fixed: a start's codename is checked again and written with its run under the codename lock, so a clash no longer leaves a committed run behind a failed start; and a task ID written in another letter case names the task as it is stored, so on a file system that ignores case both spellings share one lock. `ba4256a`
- Fixed: abandoning a run closes the step it stood on as failed rather than leaving it in progress; a changed workflow no longer stops a run being abandoned, and it is never replanned; the check for uncommitted changes reads renamed and unusually named files correctly, and skips a run whose workspace is gone instead of checking the project root. `fb52dc0`
- Fixed: headless runs. A run whose supervisor died (ww stopped, a crash, a restart) is recorded `lost` instead of going on forever, and ww signals a process only while it holds its run's lock, so a process ID the system gave to another program is never stopped. The supervisor always records how a run ended, and its timeouts hold after the agent closes its output. Reassigning a step, forcing past it or abandoning its run stops its headless agent, without overwriting an end the run recorded by itself just before, and one lock lets only one launch at a time check and start, so no step is launched twice and no agent runs past `max_parallel`. Launches made in the same second keep their order, agent logs are readable by their owner only, and a session ID that does not look like one is never put on a command line. `ed45a5b`, `00dca79`
- Fixed: a Codex worker with `edit` permissions in a worktree may write only what a commit needs in the repository's Git directory, and only the folders of it that exist, no longer its `hooks/` or `config`, which Git runs or reads outside the sandbox. `0a26358`, `a7f500e`
- Fixed: a transcript line with an unreadable time is skipped, rather than stopping usage collection for good. `0ff565b`
- Fixed: a feature-map pointer such as `src/**.py`, an unbalanced `{` group or one expanding past 64 patterns is reported as malformed instead of crashing `ww features` and map-writing steps; a `{..,x}` alternative or a symbolic link can no longer point outside the project; and a map's staleness is reported as unknown when git fails, not as up to date. `2c755cf`
- Fixed: a configuration that nests YAML aliases no longer makes every ww command hang: the deprecation check and the reached-files scan walk a shared subtree once. The reached-files scan also skips values too long to be file names, so long prose no longer stops it from warning or keeping its record. `949d4fe`
- Fixed: `ww upgrade` installs exactly the release it checked the project against; offline, it stays within the installed major version unless `--force`; and when nothing newer exists it says so and installs nothing. `3de6297`
- Fixed: the session hooks register commits only from a checkout or worktree of this project's repository; a task branch that moved through a pull or a rebase registers only the local user's commits written since the last check; and commits another session registered meanwhile are not appended twice. `ad645c4`
- Changed: a start on a task whose run is unfinished is refused and names the run; given `--abandon-open-run`, it abandons that run whatever its workflow, not only for a `restartable` one, so a retried or repeated start can never throw away a run by accident. Abandoning runs the run's new `before_abandon_workflow` hooks first (automatic handlers only; a failure keeps the run open and refuses the start until `next --retry` or `next --force`), and stops first when the run's workspace has uncommitted changes, which the agent settles with the operator (`start --keep-uncommitted` keeps them). With debug or feedback collection on, the abandoned run asks for its reports first, as a finished run does. `restartable` is deprecated and ignored; `ww migrate --apply` removes it. `1318c3a`, `44ac3fc`, `fbe6709`

## 2026-12-02

- Added: direct work respects ww/git's task branches and worktrees: `lookup` says to work in the checkout when it is on the task's branch, in the task's worktree when it has one, and otherwise has the agent ask whether to open them, which `ww extension ww/git open-task-workspace <task>` does as a workflow would; commits in a task's worktree are registered on it by the session hooks. `25b6f31`
- Added: with ww's hooks installed, the agent no longer registers direct work: a new `stop` hook registers the session's own commits after each turn as `session` entries, each on the task its message names or else on the session's task, and `record` is only for a better summary. Amended or rebased commits are not registered twice, and where registration cannot work (no `user.email`, explicit task IDs) the session is not told it does. Run `ww hook install --agent <agent>` to add the `Stop` hook to an existing installation. When offering what could follow finished direct work, the agent also considers its own skills. `1bdf335`
- Changed: `discover` no longer lists the tasks this ww cannot read (nor `unreadable_tasks` in its JSON); a command addressing such a task adds to its error that other work is unaffected and that repairing, resetting or deleting the task is the operator's choice. `c574351`
- Changed: for a new request that names a ticket or clearly matches a workflow, and is more than a small change, the agent asks once whether to run that workflow or just do it, instead of starting the workflow. `c574351`
- Added: when direct work looks finished, the agent offers the workflows or handlers that could usefully follow it, in one question; `ww discover --handlers` lists the handlers one short line each, and `ww discover --handlers <name>` shows one in full. `b5254a7`
- Changed: `discover` and the `ww` skill give the agent an ordered list of rules for choosing between a workflow and direct work, and it no longer offers "run `<workflow>`" or "just do it, register afterwards" as a choice. A follow-up on a task whose workflow run has finished, any small change, and every change after a session's first direct work is direct work; the agent asks only when the request is genuinely ambiguous. Existing projects keep their installed skills; `init --force` or copying the bundled one picks up the new wording. `1805f68`

## 2026-11-28

- Added: `ww run <workflow>` checks every step and hook before executing a fully automated workflow to completion and prints the task ID and recovery command if it stops. `abef8c7`
- Fixed: a manager's `next` ran one handler-only step and stopped, so a chain of steps ww performs entirely by itself needed one `next` per step; it now runs the whole chain and stops at the first step that involves an agent, or at a failure or a wait. `28a9e56`

## 2026-11-19

- Fixed: `ww wait` returned the next page as soon as a headless agent completed its step (or recorded its branch's artifact), while the agent was still exiting, so its run showed as `running` without its exit code or tokens and the next step's run could start beside it; it now waits, within `WW_OPERATOR_WAIT`, until those runs have ended. `4f2d2f4`

## 2026-11-18

- Fixed: the configuration snapshot left out the scripts a rule file's `check` reaches as `$WW_ROOT/<path>` or `{{ww.root}}/<path>` or lists in `files`, so those checks failed with "No such file or directory"; snapshots an earlier ww wrote are written again. `rules promote` now writes the store check's `config` into the rule's `check.files`, a check whose command reaches a file missing where ww reads its configuration is unavailable (judged instead, counting against no fix limit) rather than failed, and every command warns on stderr about each file a check reaches that is missing there. A file a script calls must be listed in the check's `files`. `dbb5366`

## 2026-11-10

- Fixed: `ww wait` could return while a headless run was still completing its step, with a page telling the manager to run `next` instead of the next step's page. `317e032`
- Added: `ww visualize` gains a Usage tab charting tokens per workflow run and per step execution over time, coloured by ww version (marking each upgrade) or model, against the project's feature map count, with a table of tokens per model; usage records now name the ww version that placed them. `bc5ffaa`

## 2026-11-09

- Added: `agent: {name: codex, run: headless}` has ww start a step's or parallel branch's agent (Claude Code, Codex or Cursor) itself, after checking its program, model and reasoning; `ww wait` waits for it, a run that ends without completing its work says why and `ww launch` resumes, restarts or hands it back; settings such as the program's path, permissions, timeouts and `max_parallel` go under `agents.<name>.headless`, and `ww agents --check` shows each program's state. `8b1387d`
- Added: `parallel: true` on a group of steps runs them at once, each in its own subagent with its own model and reasoning, as one step that completes once every branch has recorded its artifact. `1dc16ba`
- Added: the built-in `ww-map-features` workflow writes feature maps for existing code or refreshes stale ones, changing nothing outside `.ww/features/`; `init` suggests it while no map exists, and `ww-suggest` and `ww-solve` give proposed code workflows the feature-map settings. `4ed195e`
- Added: in a workflow with no `write_feature_maps` step, each agent step whose changes touch a feature map or leave a file no map covers brings the maps up to date before it completes, and `ww lint` notes such workflows and warns about feature-map settings on steps no agent performs. `77c521c`
- Added: `write_feature_maps: true` on a step brings the feature maps up to date with its run's changes: its page lists the maps they touch, the files no map covers, broken pointers and the research's gaps, its completion waits until each is answered for and every pointer resolves, and the task joins each touched map's task list. `5cdc545`
- Added: `read_feature_maps: true` on a step tells its agent, while feature maps are on, to look code up with `ww features lookup` before searching and to end its artifact with the maps it used and their gaps; `ww visualize` marks such steps. `8f9658f`
- Added: `ww features lookup` finds feature maps by name, alias, words or path and says which pointers no longer resolve and how many commits changed the map's files since it did; `changed [TASK]` lists the maps a run's or the checkout's changes touch and the files no map covers, `stale` lists the maps behind their files, `show` prints the tasks that changed a feature, and `ww visualize` gains a Feature maps tab. `22cb362`
- Added: feature maps, `.ww/features/<name>.yaml` files pointing from a feature to the paths, names, tests and documents it spreads over, turned on by `feature_maps` in the repo `ww.json` (init asks); `ww features` lists, shows, checks and templates them, verifying that every pointer still resolves. `6f80c41`
- Added: `artifact_from` accepts a list of step names, such as `[plan, research]`; the step's instruction gives each one's artifact in that order and names any that supplied none. Runs an older ww started migrate as they load. Breaking: older builds refuse the runs this version writes. `5845270`
- Added: `ww usage` shows the tokens the manager and every subagent spent per task, step, role and model, read from Claude Code and Codex session logs and Cursor's `stop` hook; `ww tasks` and `ww visualize` show each task's total, and `usage` in `ww.json` switches it off, adds log directories or prices models. `b7f3100`

## 2026-11-06

- Added: optional task codenames, set with `start --codename` or `ww codename`, accepted in place of the task ID by every command that addresses a task and shown beside the ID in `ww tasks`, `ww visualize` and pages. `9f743be`

## 2026-11-05

- Added: `start` requires `--description`, the task in one line of at most 120 characters; `ww tasks` (and `--json`) lists every task and child with its description, status and last change, and `ww visualize` shows the description. `e652e73`
- Added: `ww migrate` (dry run, `--apply`, `--check`, `--tasks`) and the bundled `ww-migrate` workflow fix deprecated configuration, which `lint` lists; older task state migrates on load, a minor or patch extension upgrade no longer strands open runs, `upgrade` refuses a major version the project is not ready for, and `ww visualize` opens tasks it cannot fully read in a reduced view. Breaking: older builds refuse the rule store this version writes. `71c8b73`

## 2026-11-02

- Added: `readonly: true` workflows check the branch, or files named with `complete --select-files`, against the rules and report failures without changing anything or creating a branch, worktree or commit; the built-in `ww-check-rules` does this on request, `rules: ["*"]` names every group, and `select_rules_for` can also leave out checked rules. `b36f3f6`
- Changed: ww supports Claude Code (`claudecode`), Codex (`codex`) and Cursor (`cursor`); `gemini`, `antigravity`, `deepseek`, `kimi` and `grok`, Antigravity's hooks included, are gone and work as `custom:<name>`, and `custom:claudecode` is no longer Claude Code. Any other agent can be declared under `agents` in `ww.json` or added by an extension as `ext/<vendor>/<name>/agents:<key>`; init's closing examples name the agent set up in the project, and init's summary reports the same instruction files it links. `d479570`

## 2026-10-19

- Fixed: rule groups, hooks and modes can filter by steps inside an assessment's outcomes, by name or by path (`review/positive/fix`); `lint` accepted only names that existed elsewhere, while the plan applied them anyway. `ww rules --json` lists these steps, and a handler group that assesses as agent-owned. `select_rules_for` naming a step with an attached assessment no longer reports that it names several steps. `3cceb6b`

## 2026-10-17

- Changed: in `auto`, pages that answer the manager's own `complete` or `next --outcome`, and a worker's `complete` when its assignment continues, leave out what that session just read; the specification now states what rule verification guarantees in each runtime. `c797522`

## 2026-10-16

- Changed: in the `single` runtime, the page that answers the session's own `complete` or `next --outcome` leaves out what the session just read, such as the relay JSON and the `fail` block; the demo player marks each hand-off with an arrow. `900856a`
- Added: `ww visualize` shows each workflow's YAML as its file has it, indents nested items under their step in the Tasks view, and includes a demo workflow with a player that replays a run ww really recorded. `06a4cc9`
- Added: `ww visualize` opens a live, read-only browser page of the project's workflows and tasks, including how each step's rules and checks worked. `0c93976`
- Fixed: `{{ww.git.*}}` resolve without a branch record; extension updates and settings edits no longer stop a run with `plan_changed`, and `--replan` reruns only changed steps. `start` refuses a `--root` at a worktree without `--separate-store`; handoff, failure, model and repair-worker wording on manager pages is clearer. `c048dca`
- Added: steps can attach assessments with retained reassessment; goto edges come from declared branches.
  `assess.question` is deprecated in favor of `assess.assess`, with migration warnings. `5110bd9`

## 2026-10-15

- Changed: rule verification retains its verifier and delegates focused repairs until all rules pass. Customize repairs or leave verification with `verification.on_failure`. `e819b59`

- Added: `assess.repeat_until` retains the assessor and repeats selected outcome work until the named outcome, saving every round. Auto uses separate outcome workers and exact manager relays when needed; `limits.assessments` bounds rounds (default 5). `18b55ec`

- Changed: a goto always passes the source step's summary, with any custom detail added after it. Removed `{{ww.goto.summary}}`; details may still read `{{ww.goto.from}}`.

## 2026-10-14

- Added: goto, a light way back to an earlier step (develop, review, develop, review) or ahead past others. Assessment outcomes declare `goto: <step>` or `goto: [<step>, <detail>]`, with detail able to read `{{ww.goto.from}}`. ww takes it once the asking step and its hooks are done: going back, the steps run again with fresh records while the earlier ones stay in the history and their new artifacts are kept as `<step>-N.md`; going ahead, the steps between are skipped. Every step on the way is told it is a next round, why, and where the asking step's artifact is. `limits.gotos` (default 5) stops for the operator when one goto is asked once more (`operator_reason: goto_limit`). `e31f2c9`
- Fixed: a step's "Previous step result" could name an earlier round's record over a newer one completed in the same second.

## 2026-10-13

- Changed: `WW_AGENT_INSTRUCTIONS.md` is cut to about a fifth: a worker started with `./ww instruction ... --role worker` follows its page and never runs `discover`; any other session runs `./ww discover` once, right before its first file change, never for questions, reviews or status. The rules it dropped are on the pages where they apply: worker pages now show the `ww fail` command, and `discover` says that every file change goes through ww where it is enabled. The session-start hook says the same. A project's existing copy is kept; replace it to adopt the new text.
- Changed: the verifier page tells the verifier to judge what the step changed, reading the code around the diff only as far as a rule needs, and to leave out violations in code the step did not change unless the change brings them about.
- Changed: `select_rules_for` works inside an `items` body: a step there may choose rules, and may be chosen for, from the same body or from before it; only `children` still refuse it.
- Breaking: a verifier's `pass` must say what it checked, `"checked": "<what>"` in its `--rule-result`; a pass without it is refused. The verifier page now says to judge the listed rules only, not to review the code, and to carry out what a rule says establishes it, such as a run with the change reverted.
- Changed: the verification round after a failing one lists first the rules the previous round failed, each with its failures, so the verifier confirms the fix before judging every rule again (`previous_failures` in `--json`).
- Changed: `--root` at a linked git worktree of a ww project warns that it opens a separate task store there; a task command run without `--root` that finds no task names the current worktree's own store when it holds the task.
- Fixed: `select_rules_for` naming a step with substeps no longer fails when the plan compiles; it chooses for each substep, at any depth, that carries a judged rule, each with its own `--select-rules` entry. `ww lint` now compiles every workflow's plan, so it refuses every target that starting the workflow would. `b2e0f13`
- Added: `select_rules_for` lets a step choose, right after its own work, which judged rules named later steps get and are verified against; left-out scoped rules are still judged when the change reaches their files. `5fa8a45`
- Fixed: a step's change set could miss a file rewritten with content of the same size right after the index was written, so its checks and verifiers skipped that file. `f5ce429`
- Changed: a task command given `--root` at a git worktree, where no task state lives, now says the state is in the primary checkout and to omit `--root`.
- Changed: `ww-scriptize-rules` never rewords or splits rules; a rule that needs it is left unscriptized, to be reworded and merged before a later run.
- Changed: `ww check` narrows the judged rules by the change set so far, as completion does, and lists each with its scope and summary; the scoped ones the change does not reach yet are named apart. In `--json`, `judged_at_completion` holds rule objects and `judged_out_of_scope` is new.
- Releases are numbered automatically: each push to `main` that changes the package publishes the next version of `pyproject.toml`'s series (`1.0.0b2`, `1.0.0b3`, …) and tags it `v<version>`; a documentation-only push releases nothing. `32f0ce7`
- Releases move to `main`: every push to `main` publishes the version in `pyproject.toml` to PyPI once, starting with the first public beta, `1.0.0b1`; pushes to `dev` only run the checks, and development builds are installed from a clone with `pipx install --editable`.

- Breaking: in a Git project, tasks read ww configuration committed on `config_ref` (default: the ww/git base branch), pinned when each run starts, so branch switches in the main checkout no longer affect them; new `ww config refresh <task>` and `ww config prune`, and `ww status` shows the pinned commit. `6335767`

## 2026-10-12

- Breaking: ww configuration, rule files and check files are always read from the project root, also for a task in a worktree of an older branch; checks still run in the worktree and reach their files as `{{ww.root}}/<path>` or `"$WW_ROOT/<path>"`, and a check declaring files that does neither is refused. `8b4c445`

## 2026-10-09

- Fixed: a crash during a commit can no longer wedge a task; run state is written to revision-named files (`runs/<run_id>/state.<revision>.json`), the index is published last and unnamed files are removed afterwards, so a reader always sees one consistent revision. `{{ ww.item.id }}` with spaces is accepted again; completing a children step commits once; boundary auto-completion no longer swallows unrelated state errors.
- Breaking: schema versions are reset to 1 (task state, plan snapshots, compiler `plan-v1`); a plan item with an unknown key is rejected. The `agent_hooks` project setting, `update-item --resolved/--reported`, and the unused `Instruction` item fields are removed.
- Breaking: task state is stored as a slim index plus one state file per run (schema 3); older single-file task state is refused without migration. `b040625`
- Breaking: `items` steps run their `items.steps` once over the collection, with explicit `resolve-item`/`report-item`, all-item field saves and a completion gate; item phases and per-item assignments are gone, and older task state is refused. `be68e83`
- Remove workflow loops and their command/settings; old run schemas are refused without migration. `c0cddf9`

## 2026-10-08

- Changed: a check that cannot run (missing declared `files`, program not found, exit 126/127) is reported
  `check unavailable` and its rule is judged instead of the step being rejected; the fix page counts each
  check's own failures against its own limit; `dispute --rule` is repeatable; `next --force --reason` ends a
  running loop between its items; the handoff block shows the checks of the current attempt and, at the end
  of a run, points at `status`; pages print `./ww` unless `ww.json` names another binary and task worktrees
  get the launcher; the rule key `contains` is replaced by `contains_in_file` and `contains_in_diff`; debug
  records hold only redacted ww data under a digest ID, the debug questions go to the manager in `auto`,
  and ww never offers to send them. `9b73d79`
- Added: a rule without a check is narrowed by the step's change set like a check is, so a rule scoped with
  `paths` or `contains` that no changed file matches is reported `not applicable` and spawns no verifier, a
  step whose judged rules are all out of scope completes without a verification item, and the verifier page
  shows each rule's scope with the changed files in it; ww keeps per-rule counters (applied, checked, judged,
  failures, waived, not applicable, last failure) in the local `.ww/rules/stats.json`, shown by `rules` and
  the new `rules stats`, and `lint` hints at unscoped judged rules and rules never applied. `b4fcc17`
- Fixed: after a worker's assessment, the handoff block lists one `next --outcome <label>` command per
  outcome and a plain `next` shows the choice again instead of failing; `git-commit` no longer asks for a
  message when the task workspace has nothing to commit, the message is optional on the step's completion,
  and the "steps completed since" list of a commit request counts earlier commit placements; `next` on an
  open interactive step shows its page again, and the refusal for a worker's open item names `instruction`,
  `complete` and `next --reassign`; `rules add` and `rules move` work with a group that lists its rule files
  one by one; `rules --json` lists every workflow's steps with the path a `steps` filter can name, loop bodies
  and per-item stages included, which the `ww-rule` skill now reads; the assignment coverage line also names
  the items ww runs itself, marked `(run by ww)`, and the upcoming-assignment preview lists them. `d38e52e`

## 2026-10-07

- Fixed: a rejected completion's artifact is shown on the fix page and kept as a previous attempt in the
  accepted artifact; a commit handler after a review loop asks for a fresh message instead of reusing the
  earlier one; `{{ww.task.slug}}` gives a child's ID without its slash and `ww/git` no longer nests a child's
  branch under its parent's; a failed identity request shows its text and its recoveries (`next --retry`,
  `reset`) and accepts `PARENT/REQUEST-…`; the assignment coverage line separates completed from remaining
  items; `Step N of M` labels match artifact file numbers; with `debug.collect` on, ww records its own
  stops, `fail`, `next --force` and `dispute` in the debug record, and `debug note` keeps an operator's
  observation. `3d97fa2`

## 2026-10-06

- Added: three `ww.json` switches, off by default: `debug.collect` keeps a local record per run of how ww itself
  behaved (`.ww/debug/`), `debug.report` makes `discover` offer to publish them as GitHub issues through the new
  `debug report` command, each shown and confirmed first, and `feedback.collect` keeps a local record of how the
  workflow was composed (`.ww/feedback/`), read with `workflow-feedback`; skills `ww-debug-report` and
  `ww-workflow-feedback` cover the agent side. `4f11e89`

## 2026-10-05

- Fixed: in the `auto` runtime, a worker's `loop --continue` below the loop's limit left the task stuck: the
  continue ended the assignment yet opened the next round's first step for a worker that no longer held a
  token, so the worker's next command was refused and the manager's `next` reported a step in progress. The
  continue now ends the assignment with its handoff block, and the manager's `next` dispatches the first step
  of the next round as a new assignment.
- Removed: the session-start task list, stop reminders, interruption records and transcript recovery, and the
  `interrupted` command. Hooks, events and `agent_hooks` keys stay accepted. `5414a34`
- Added: `add-child` is accepted while a per-child stage of a roadmap-style parent is active, not only while the
  collecting step is. The new child is appended after the last planned child with its own expanded lifecycle;
  once the last child's stages have finished the command is refused. `00338d9`
- Added: `ww handoff <task> [--run ID] [--assignment TOKEN] [--json]` prints the handoff block of an ended assignment
  again, for a worker whose output was cut short; the completion page and the `auto` runtime instruction name it.
  The change set is reproduced only while the assignment is the latest one, otherwise the block says so. `aae3ed2`
- Fixed: when a child task's run has completed, its handoff block names the parent task's `next` command
  ("Manager: continue with the parent task: ...") instead of a command that fails because the child is completed;
  a child partway through its run keeps its own. The handoff JSON carries `continuation_task_id`. `6b6669c`
- Fixed: a child task's `ww/git` worktree is named like its branch, the parent's rendered `worktree_name_format`
  plus `-<child id>` (`ww-worktrees/TASK-51-A`), so it no longer lands inside the parent's checkout as untracked
  content; any other rendered name holding a `/` has each one replaced with `-`. Worktrees already created inside
  a parent's are not migrated. `6b6669c`
- Fixed: the continuation line of a requested-worker page names the flags (`--selected-agent`, `--model`,
  `--reasoning`) whose values follow the request. `6b6669c`
- Changed: ww's own roadmap workflow's `fix` step tells the worker to prefix its commits with the child ID, as the
  child's own commits are. `6b6669c`

- Added: direct work replaces the `catchall` workflow. A change no workflow fits is made as in a plain
  conversation and registered afterwards with `record <task> --summary "<text>"`, which appends an entry to
  the task's `direct-work.json` with the commits ww finds itself (the task's recorded branch since its base,
  minus the commits ww already knows; without a recorded branch, the current branch's commits that name the task
  ID). A task needs no run, and `lookup` no longer asks before a task ww has not seen. When the manager asks for
  a task's page with `instruction --role manager`, ww records any commits it had not seen as a `reconciled` entry
  and prints one line at the top of the page, so a forgotten or failed `record` is made up for. `status` lists the
  entries and short SHAs. The agent instructions, the `ww` and `noww` skills and `discover` now say: propose a
  matching workflow with "just do it, register afterwards" as the alternative, otherwise work directly and ask
  nothing, judge each prompt on its own, and never ask again on a task once direct work was chosen. Existing
  projects keep their installed skills; `init --force` or copying the bundled ones picks up the new wording.
- Removed: the `catchall` workflow, its `discover` section (`catchall` is gone from the JSON, `direct_work`
  replaces it) and the `lookup` menu. A `catchall` entry under `workflows` in `ww.json` is ignored and `lint`
  warns about it, instead of failing.
- The repair page for a failed automatic handler now says what to do when the cause is the environment rather than
  the work (a sandbox or permission denial, a network or package-install error, a held lock): change no project
  files, fix the environment or ask the operator, and say in the completion that the cause was environmental.
- A rule file can narrow a rule to files by content with `contains`, a list of plain, case-sensitive strings (no
  regular expressions) in its frontmatter: a file must match a `paths` glob, if any, and contain one of the
  strings. A check whose strings are in no changed file is not applicable, a converted check covering several
  rules takes the union of their strings, and the step page prints the strings beside the globs. `rules add` and
  `rules edit` take `--contains <text>...` and report how many project files hold each string. Rules written in a
  step's own `rules` list still take no `paths` or `contains`.
- `complete` and `loop` take `--adjustments "<text>"` for the changes the operator asked for during a step. ww
  stores it on the step record, shows it in `status`, beside the summary on the next step's page and on the
  verifier's page, and hands it to feedback deduction as a labelled `adjustments` field; a repair completion
  refuses it. Every worker step page now asks the worker to record such requests in the artifact and in the flag.
- A workflow can set `manual: true`: `discover` and `lookup` leave it out, `start` still accepts it, and `inherit`
  does not copy the setting. A workflow named `manual` in the `- name: description` shorthand must now use the
  `name:` key.
- A handoff now gives the new run the target workflow's declared `runtime`, and replaces the run-level `model` and
  `reasoning` with the target's declared values, keeping the source run's values for what the target does not
  declare.
- The specification and features now describe how a child gets its external ID.
- The `ww` skill and agent instructions now say ww is only for development: reviews, questions, investigations,
  status checks and other read-only requests never invoke the skill or start a task. Existing projects keep their
  installed skill; `init --force` or copying the bundled one picks up the new wording.
- Install ww from PyPI: `pipx install --pip-args=--pre ww-agentic-workflows`, then `ww-agentic-workflows upgrade`
  for newer snapshots. The editable source checkout remains the way to run `main` or work on ww itself.
- `interact --await` no longer occasionally ends as closed and shuts the operator page down when the tab reloads or
  keeps polling right after a closing notice. `5215692`
- Pushes to `dev` publish CI-checked development snapshots to PyPI once Trusted Publishing is configured;
  testers can install or pin `1.0.0.devN` packages, and keep them beside a stable install with
  `pipx install --suffix=-dev`. `5b5bc6a`
- `upgrade` updates pip, pipx and editable Git installs while preserving the installed prerelease preference;
  package installations now show cached PyPI update notices and their actual version. It does not refuse
  while tasks are open: read this changelog before upgrading a project with work in progress. `6e7e6a0`
- The task requirements now print on the first page of each session: under `auto` every delegated worker assignment's first page carries them in full (its later stages and the manager's later pages carry the pointer), instead of only the task's first agent page. New `pages.worker_requirements` in `ww.json` (`full`, the default, or `pointer`) keeps the text off worker first pages.
- Fix: `start-child --model X` was recorded on the child but `ww status` and the child's pages showed
  `auto`, because a step's unset model (`auto`) shadowed the task's model. The given model and
  reasoning now show wherever the child is described.
- New `start-child --agent <agent>`: starts the child for another agent (same vocabulary and validation
  as `start --agent`), recorded on the child and inherited from the parent when omitted.
- New `start_child` beside `workflow:` on a per-child stage: ww starts the child itself when the stage is
  reached, from templates over the child's record (`workflow`, `runtime`, `model`, `reasoning`, `agent`;
  an omitted or empty value inherits), through the same code as `start-child`. A launch failure stops the
  stage for the operator. Rejected anywhere else. `next` on a parent whose launch failed now reaches
  `--retry` instead of repeating the failure page. Instruction pages and JSON gain `notices`.
- Pages print the task requirements in full once, on the first instruction that asks for work; later pages
  carry a one-line pointer to the new `ww requirements <task>`. A paragraph the work instruction already
  quotes is not printed twice. JSON keeps `task_requirements` and adds `requirements_in_full`,
  `requirements_command` and `task_amendments`.
- New `ww amend <task> --requirements "<text>"` appends a timestamped, short amendment recording the caller
  role, never rewriting the original; every page lists amendments newest last. Refused on a completed task.
- New `limits.auto_retries` in `ww.json` (default 0): ww retries a failed automatic step that many times
  before the repair assignment or operator stop applies. Each failed attempt is recorded on the step and
  listed on the page that stops or hands out the repair.
- Agent instructions, the `ww` skill and the `awaiting_operator` page now say that a standing operator
  authorization for routine repairs (dependency installation, formatting, retries) covers stops of that kind:
  the agent applies it without asking again and asks only for a material decision or an action outside it.
  Every other stop behavior is unchanged.
- `complete --role manager` now dispatches the manager's own next step (`role: manager`, no worker to
  select, nothing stopped, no assessment outcome to choose) as `next --role manager` would, printing its work
  page under a one-line note. `--no-dispatch` keeps the old behavior.
- Documented that configuration is read from the primary checkout only (child launches included), and a
  task's instruction pages now carry a one-line notice when its worktree holds a `ww.yaml` that differs from
  the primary's, saying which one is in force.
- The worker's first page of an assignment now states that it is addressed to the worker, that running the
  commands it displays is expected even where they name the parent task, and that the worker changes only its
  own branch and worktree.
- The stop hook gives no reminder to a manager whose task has a child task or a delegated assignment in
  progress: it is waiting, not stopping short. An ordinary in-progress step still reminds.
- `init` for Claude Code offers, as an opt-in question defaulting to no (`--permissions` /
  `--no-permissions` to answer), Bash allow rules for ww's role commands through the project wrapper's
  absolute path in `.claude/settings.local.json`: created or merged without touching other keys, and kept out
  of Git.

## 2026-10-04

- Breaking: saved plans from before `items` pass identity (snapshot schema 1) are no longer read; finish or
  reset in-flight tasks before upgrading.
- Retired onboarding keys (`learned.me|myrole|team|company`) and retired built-in workflow names (`ww-learn`,
  `ww-express`) now get the plain unknown-key and unknown-workflow errors, with no replacement message.
- Validation and `lint` now reject `item_phase` where it would silently do nothing: on an `assess` step
  itself (an assessment compiles no item operation, so the pass gate and automatic reporting never saw
  it) and on any step outside a per-item stage, including through a reusable handler used there. Put
  `item_phase` on the outcome steps that do the work.
- New `ww-wizard` skill, installed by `init`: it helps you create a workflow, change an existing one, create or
  improve rules, or choose an approach, adapting its questions to the request and challenging needless
  complexity. It reads the `ww docs` sections, inspects the project, validates drafts with the compiled plan,
  places changes through ww, and hands rule work to the rules skills. `742a898`
- New `ww setup update <workflow> <file> [--level local|project|global]` changes a workflow the configuration
  already defines, wherever it is written (root YAML, an import, any level). It edits the definition in force,
  refuses an edit that a higher-precedence definition would hide, replaces only that list item and keeps the
  rest of the file and its comments, and shows a validated diff first. `setup apply` and `setup update`
  accept `--dry-run --inspect <workflow> --agent <agent>` to print the compiled plan the change would leave. `742a898`
- `ww-suggest` follows one method for each proposed workflow (trigger, result and operator involvement; smallest
  structure; YAML with a walkthrough and a failure path; validation with the compiled plan inspected; apply),
  derives test commands from repository evidence only, and does not ask again for an edit already approved.
  `ww-solve` changes an existing workflow with `setup update`. `742a898`
- The specification, features guide and examples are the three authorities for workflow design, and they
  describe what the item, assessment and interactive features actually do. The features guide opens with
  "Designing a workflow" (start linear; steps, handlers and hooks; conversation or assessment; items and
  shared analysis; external comment IDs, reconciliation and restarts; what needs the agent), the examples
  begin with six short runnable ones that the tests parse, compile and run with fake commands, and
  `ww docs specification|features|examples` prints the same-version document from any installation (wheels
  carry copies of the canonical files; `scripts/check_distribution.py` checks they match). Skills and
  built-in workflows point at those documents instead of carrying their own recipes, and the blanket rule
  to put every verification command in completion hooks is gone. `0ae0753`
- An assessment outcome made of an automatic command waits for the chosen outcome; completing the
  assessment used to run it at once. `0ae0753`
- When a manager (auto runtime) chose an assessment outcome made of an automatic command, `ww next` showed
  the first step of the unchosen branch; it now continues after the assessment. `d9834bb`
- Setup learns the project, not the operator. The profile interviews are retired: `ww-learn` and `ww-express`
  and their documents `me`, `myrole`, `team` and `company` are gone from the built-ins, `ww-learn` is no
  longer installed by `init`, and `learned.me|myrole|team|company` can no longer be set (old values stay in the
  files, ignored). `ww-learn-project` also records the project's purpose and refreshes an existing
  `project.md`; `ww-suggest` asks a few process questions (pain, wanted outcome, involvement, automation) in
  the guided path, and an express setup (`ww-suggest` told "Express setup") derives defaults from the
  project; `ww-refresh`, `ww-solve`, `ww-rules-from-artifacts` and `ww-automate` read only `project.md`.
  Starting a retired workflow names its replacement. `init` writes only `!.ww/project.md` beside `.ww/*`,
  existing lines and files stay untouched. `discover`'s Onboarding notice is a single optional line that
  neither interrupts work nor asks about narration. `925747e`
- A shell or argv handler in a per-item stage can declare `saves: item.field.<name>`: its whole
  trimmed stdout is saved on the stage's item, and a `report` stage then marks only that item
  reported in the same commit, so an automatic reply handler needs no agent bookkeeping. Nonzero
  exit, failed assertions or empty output never report the item. Automatic collection-field saves
  are rejected; idempotency of remote effects stays with the project's handler. `63953e8`
- Per-item stages, instructions and automatic `argv`/`shell` actions alike, can read
  `{{ww.item.processed_item}}`, `proposed_solution`, `actual_solution` (the resolution text),
  `resolved`, `reported` and `reference_to_id` besides the ID, text and custom fields, always
  fresh from the item's current record. Booleans render `true`/`false`, unset values empty; an
  item value used with no bound item is a clear context error. `b23d4ef`
- A workflow may hold several sequential `items` passes over its one collection, also inside
  loops: each pass expands only its own stages, right after its collection step, for the items
  recorded by then, and a looped pass expands again each round. Leaving a pass requires only what
  its stages declare (analysis, solution and `resolved`, or `reported`), instead of every item
  being resolved and reported, so an analysis pass can lead into one batch fix. An empty
  collection now finishes a pass without stages instead of being refused. An `items` step nested
  in another's per-item stages is rejected. Expanding a schema 1 plan writes it as schema 2. `04f4189`
- Item passes are validated and gated more strictly. A later pass that sets `persistent`, `identity` or
  `unique` differently from the first declaration is rejected by `lint`; `saves: item.field.*` is accepted
  only on an `items` step itself or inside per-item stages, and rejected elsewhere. A pass that ends in an
  assessment is left only after its outcome is chosen. A pass-gate stop has its own operator reason,
  `pass_incomplete`: record what is missing with `update-item`, then `next --retry`; `next --force` is
  refused there. `e221674`
- Groundwork for several sequential `items` passes over one collection; a workflow still may
  hold only one `items` step. Every `items` declaration is now a pass with a stable identity (its
  step path) carried by its collection item and per-item stages in the plan. `persistent`,
  `identity` and `unique` are modeled as unset until declared, and `items: {steps: []}` is
  recorded in the plan as collect-only, apart from the `items: ~` shorthand. Plan snapshots are
  schema 2; schema 1 snapshots still load, with their one pass derived and their digest unchanged,
  and a replan, or the expansion of an items pass, upgrades them. Older ww builds cannot read schema 2 snapshots. `48c662a`
- `discover` JSON guidance fields (`task_id`, `runtime_guidance`, `modes_guidance`,
  `model_and_reasoning`, the catch-all `guidance`, runtime descriptions) now carry the same concise
  text the Markdown shows, and `explicit_task_id` states whether the project requires a task ID. `48c662a`
- `discover` Markdown is concise: a start synopsis with optional arguments in brackets, project
  workflows labeled and sorted local, then project, then global, and a pointer to `ww workflows`
  for ww's own. Its JSON keeps its structure; only the guidance fields above changed. A layered `workflows: null` no longer breaks composition,
  and the roadmap's start-child page mentions `--workflow`. `0075d12`
- Interactive steps accept natural conversational completion and keep async choices pending
  until the operator answers. `a282452`
- `start-child --workflow` selects a different workflow for a pending child and preserves it
  across interrupted launches and identity binding. `9dcffd4`

- `start-child` accepts runtime, model and reasoning overrides, preserving them across retries
  and identity bootstrap. `8caadc7`

## 2026-10-03

- Shell and argv handlers automatically save successful stdout when metadata is declared in `saves`;
  the redundant `from: stdout` option is removed. `a50a797`
- Shell and argv handlers can save successful stdout as task or project metadata with `from: stdout`,
  including append lists and downstream interpolation. `8817cfc`

- Feedback deduction is suggested after workflow completion from `learnable: true` artifacts, with ID-based updates and last-encounter times.
  Candidate pruning is now explicit during separate rule review. `920e8fe`
- Interactive steps learn feedback candidates with recurrence tracking and automatic expiry; disable with `feedback_learning: false`.
  The new `ww-feedback-rules` skill proposes rules for explicit operator approval. `220127c`
- Reusable handlers support ordered `handlers` groups of automated actions, including nested groups and catalog
  references, with normal failure repair and recovery; agent-owned members are rejected. `d762384`
- Automatic shell/argv handlers support `on_failure: fix` agent repairs with bounded ww retries;
  `on_failure_instruction` adds failure guidance to handlers and hooks. `b15df81`

## 2026-10-02

- Completion hooks sharing a variable now request it once instead of blocking the transition;
  conflicting requests name the variable and both sources. `7d10159`
- `ww-scriptize-rules` automatically branches from the required ww/git default base and follows its worktree settings;
  `hooks_from` is removed from ww.json workflow settings. `3d3b243`
- Setup proposals run verification commands through automatic hooks without duplicate agent prompts or loops;
  agents receive failures to fix and ww reruns the checks on completion. `1b610bb`
- Breaking: verifiers only judge. A rule without a command is checked by its converted store check or gets a
  `pass`/`fail` verdict; the in-task approach and prepare stages, `--check-result`, the `rules_proposed` stop, `next
  --approve`/`--approach`/`--pick` and the "Rules converted in this run" report are gone. `rules.scripting` is refused
  as an unknown key: delete it from `ww.json` or `ww.local.json`. `discover` and `start` say how many rules have no
  check yet and suggest the `ww-scriptize` skill; `lint` lists them. Earlier task records still load, their undecided
  rules read as judged, but a task stopped at `rules_proposed` does not load: decide its proposals before upgrading, or
  reset it with `ww reset <task> --yes`.
- `ww-scriptize-rules`, started by the `ww-scriptize` skill, scriptizes every rule with no check yet as a project task,
  on the lane `ww.json` names with `hooks_from`, taking its hooks, branch format and base branch; `ww-suggest` proposes
  it. `rules convert` and `rules add` take `--check-argv -- <arg>...`, so a tool's own options stay its own. `5a277b4`
- `ww rules convert <check> --covers <rule-id>...` records an approved check in the rule-automation store, and `ww
  rules decline <rule-id>... --reason` records rules as not convertible, each after the operator's confirmation, so
  checks can be scriptized outside a task. `ww rules --json` gives each rule its `scriptize` state. A converted check
  now runs in a step only where all of its `config` files exist; elsewhere its rules are judged, naming the missing
  file. `a49d1f3`
- A running task takes a changed workflow: `next` stops at `plan_changed` showing what changed, and `--replan` applies it
  (rerunning finished steps after confirmation) while `--keep-plan` ignores it. `5622971`
- A reused task ID no longer inherits a dead task's `ww/git` state: a recorded base is trusted only for the same
  branch while it exists, else `base_branches` is resolved; `reset` drops the task's branch and commit records (an
  extension's new `forget_task` hook); and a generated ID skips one an extension still holds (new `claims_task` hook),
  for `ww/git` a branch record or an existing task branch. `b3acd6f`
- `init` rewrites a `./ww` launcher that differs from the current one and reports it as updated, since one an older ww
  wrote reads old config names and runs the wrong binary; `lint` warns about it. Choose the binary with `executable`. `b3acd6f`
- Breaking: `rules.approval` is gone; `rules.scripting` (`true` by default, or `false` for no scripting) replaces it, and the operator approves every approach and check. Replace `"approval"` in `ww.json` or `ww.local.json`. `7fe8ab9`
- `rules.check_guidance` takes your own words for the verifier that scripts a rule, such as where checks run; the verifier page, the `ww-rule` skill and the setup workflows follow it. `7fe8ab9`
- Commands ww's agents write follow the project's way of running commands: `ww-learn-project` records where and how
  they run (host, container exec, virtual environment or task runner, per worktree or not) in `project.md`, and
  `ww-suggest`, `ww-solve`, `ww-automate`, `ww-rules-from-artifacts`, the `ww-rule` skill and the rule verifier write
  every handler, hook, check and script for the step's directory (the task's worktree when there is one) through that
  wrapper, never naming the main checkout. The verifier page says where checks run and proves a prepared check there. `76f391e`
- `ww-suggest` and `ww-solve` fit each workflow to its kind of work without being asked: `items` steps for cases,
  interactive steps and the operator page (`interactive: page`) for what the operator performs, such as manual tests,
  documents and item fields for a template such as a test case, and loops for work repeated until a condition holds. `76f391e`
- `ww setup apply` and the `ww rules` commands write readable YAML: block style, no anchors or `null`, long text
  folded, and blank lines between sections and items. `4d0b30c`
- `ww-setup` offers an express path: `ww-learn-project`, then `ww-express` infers the operator's profile, role, team
  and company from the repository (their own commits, the other authors, the remote organisation and public site) and
  asks for one confirmation, then `ww-suggest`. Guided keeps the interviews.

## 2026-10-01

- Interactive steps are talk-first: the agent converses, the operator says `ww done`, and one
  `interact --transcript - --end` records both sides; when a Claude Code or Codex session ends mid-conversation, the
  `interrupt` hook recovers the exchange from the agent's transcript into the record.
- `ww inspect [--json]` prints a read-only profile of the checkout — branches and lanes, activity and team shape
  (cadence over the weeks the history spans), fix commits and hot paths, manifests with their verify commands, monorepo
  signals, tracker and commit conventions — each fact with its evidence.
- The setup is built from that profile: `ww-learn-project` starts from it, reads only what it cannot see, keeps it in
  `project.md` and turns repeated fixes into candidate rules; `ww-suggest` designs the setup with the operator in one
  message whose defaults come from the profile (lanes that exist, review by team shape, `projects` when the layout
  finds some) and proposes a complete one — ww/git branching, handlers with the project's commands, workflows per
  lane, modes, rules only for what a command cannot check — each piece with its evidence, a walkthrough of the main
  lane, and the first plan page once applied. A first setup takes about seven replies and learns the project first, so the
  interviews confirm what its profile shows instead of asking; a later `ww-setup` run offers what was not learned
  yet.
- Breaking: the task document (schema 2) stores an expanded plan item as what differs from its template item; the
  step texts stay once per run in `template_plan`. Finish or reset tasks before upgrading.
- Breaking: persisted formats restart at schema 1 and ww reads no earlier one; the migrations, old-name hints
  (configuration keys, template names, CLI flags, `workflows.yaml`/`agentic-workflows.json`, the machine level) and the
  extension `upgrade_settings` hook are removed. Finish or reset in-flight tasks and re-run `init` before using this
  build.
- Breaking: `max_rounds` and `max_fixes` in the settings file are `"limits": {"rounds": N, "fixes": N}`.
- Breaking: the configuration files are `ww.yaml`, `ww.json`, `ww.local.yaml` and `ww.local.json`, and the user
  configuration directory is `~/.config/ww/` (or `$XDG_CONFIG_HOME/ww`). Rename yours.
- `session-start` lists only tasks updated within `agent_hooks.recent_days` (3), notes a task left in progress with no
  recorded end as a probably closed session, and `agent_hooks.check_unfinished: false` switches the scan off.
- `init` writes every root-level setting with its default to `ww.json`, and adds the missing ones to an existing file.
- The `stop` hook no longer reminds about an interactive step whose conversation is still open: the session stops so
  the operator can answer. An interruption during such a conversation says to pick up the recorded conversation
  rather than to check `git status`.
- `ww-learn` also learns the operator's role in this project into `.ww/myrole.md`, personal to the checkout and
  git-ignored; `ww-suggest`, `ww-solve`, `ww-rules-from-artifacts` and `ww-automate` take every learning file into
  account.
- Development: `scripts/test` creates or reuses `.venv` and runs ruff, mypy and pytest; the tests run in parallel
  through pytest-xdist (`-n 0` runs them serially). The code is formatted with `ruff format`, checked by `scripts/test`
  and CI.

## 2026-09-30

- ww learns and suggests: built-in workflows `ww-learn` (interviews the operator about themselves, their team and
  company), `ww-learn-project` (tooling, trackers, stack, conventions and recurring pitfalls, not features),
  `ww-suggest` (a gentle starting setup, for you first, shared if you choose), `ww-solve`, `ww-rules-from-artifacts`
  and `ww-automate`, in `onboarding.yaml`, with the documents `me` (user directory), `team`, `company` and `project`
  (`.ww/<name>.md` at the project root), each starting with ww's "maintained by ww" remark, and the `ww-narrate`
  mode. Proposals go through `ww setup apply` or `ww rules add`; nothing is committed. `init` installs the `ww-setup`
  guide and the `ww-learn`, `ww-learn-project`, `ww-suggest`, `ww-refresh`, `ww-solve`, `ww-rules-from-artifacts` and
  `ww-automate` skills (existing projects are offered them once). Switch any off with `"workflows": {"<name>":
  {"enabled": false}}`; a built-in's recommendation of a switched-off workflow is dropped. `{{ww.executable}}` names
  how printed commands invoke ww, for step text.
- `ww setup apply <file> --for me|team [--dry-run] [--yes] [--json]` places a proposed fragment (workflows, modes,
  profiles, documents, handlers, hooks, rules, plus `settings` for the JSON file): the YAML into `ww-setup.yaml`
  (imported by the repo file) or `ww-setup.local.yaml` (imported by the local file, created if missing), settings
  merged key by key into the matching JSON file, refusing any conflicting value. A second apply merges by name and
  skips a hook already in its phase. ww validates the plan in memory, without touching the project (`--dry-run` never
  writes), shows the change, asks (or takes `--yes`), and only then writes, through symbolic links and keeping file
  permissions; a failed write puts every file back.
- Onboarding state: `ww onboarding [--json]` shows, and `--set KEY=VALUE` records, `explain` and `learned.me` (in
  `state.json` in the user directory) and `setup.done`, `learned.team|company|project` (in `.ww/metadata.json` under
  ww's reserved `ww.` namespace, which `saves: [project_metadata.ww...]` may no longer use). Until `setup.done`,
  `discover` tells the agent to offer the `ww-setup` skill, and until `explain` is recorded, to ask once whether to
  narrate what ww does while it learns (`onboarding` in JSON; information only under `"on_request"`).
- `init --update-gitignore` writes `.ww/*` with `!.ww/team.md`, `!.ww/company.md`, `!.ww/project.md`, so the shared
  learning files can be committed; every line ignoring `.ww` whole (`.ww/`, `.ww`, `/.ww`, `/.ww/`) is replaced by
  them once, in place, and the file keeps its line endings. `ww-setup.local.yaml` joins the always-ignored local
  patterns. `init` no longer adds a ww/git setting next to its former name (it names the rename instead), and writes
  `enabled` to the repo file only when no user or local file sets it.
- Built-in workflows: ww ships workflows as YAML in `ww/assets/workflows/`, a level below the user level; any level's
  workflow, document or mode of the same name replaces a built-in one, and `"workflows": {"<name>": {"enabled":
  false}}` switches off any of them. `catchall` is now one of these files, unchanged in behaviour. `discover` lists
  the others under "ww's own workflows" (`builtin_workflows` in JSON). Documents take `scope: user`: a file in the user
  configuration directory (`<name>.md`, or a `path` inside it), shared by every project.
- `init --force` asks every question again, ignoring `.ww/init-choices.json`, so agents, skills and hooks can be added
  later; it only adds, never removing or duplicating skills, links, hooks, `.gitignore` lines or settings keys. With
  `--no-input` or no terminal it asks nothing, so the remembered answers stand. The
  permission notice now names, per agent, the exact file and entries (Claude Code: `permissions.allow` in
  `.claude/settings.json` with `Bash(./ww *)`-style patterns), and init ends by pointing to the `ww-setup` skill.
- Breaking: the machine configuration level is now the user level. Its files are `ww-agentic-workflows.yaml` and
  `ww-agentic-workflows.json` in `~/.config/ww-agentic-workflows/` (or `$XDG_CONFIG_HOME`), named by
  `WW_USER_CONFIG_DIR`; a leftover `.machine.yaml`/`.machine.json` or a lone `WW_MACHINE_CONFIG_DIR` is an error naming
  the replacement. `init` creates the user directory and updates a `./ww` launcher written for the machine level.
- `limitations.md` notes that some agents' safety layers (Claude Code's auto mode) refuse edits to the workflow files
  the agent runs under; the agent prepares a script or patch for the operator instead.
- ww/git `merge-branch` lands a branch with `git merge --no-ff`: refuses a dirty workspace, a detached `HEAD` and a
  rebase, cherry-pick or revert in progress, aborts a conflict and fails naming the files, follows
  `on_signing_failure`, and records the merge commit. A retry redoes its own interrupted merge only while untouched; a
  resolution the operator staged is kept, and they are asked to `git commit` or abort it. Extension handler references
  take positional `args` (templates allowed). A `git-commit` retry now finds its commit behind newer ones.
- `artifact_from` may name a group, or an assessment from a step after it: the step gets the artifact of the latest
  step that ran inside it in its current round (the chosen outcome's; inside a loop, never an earlier iteration's), the
  assessment's own artifact when the outcome saved none, or is told that none is available.
- Shorter instruction pages: about 17% fewer tokens across the common pages (up to 42% on an operator stop), with
  every gate kept; repeated guidance is said once, and golden page tests pin the wording. `8158548`
- Agent hooks have their own guide, [documentation/agent-hooks.md](documentation/agent-hooks.md), and agent
  limitations are collected in `limitations.md`. `1e2a7a9`
- Breaking: the v1 names. YAML: `assignment` (`together` / `per_item` / `per_round` / `per_step`), `variables`, `saves`
  (`metadata.<path>`, `project_metadata.<path>`, `documents.<name>`, `item.field.<name>`), `item_phase`, `artifact_from`,
  `max_rounds`, `kind`, `interactive: page`, `handoff_to`, `before_start`, `persistent`, `assert: [empty]`; `command`
  is removed. Every ww template value is under `ww.` (`{{ww.task.id}}`, `{{ww.metadata.x}}`, `{{ww.item.text}}`, ...),
  with double braces in `task_format` and document paths. CLI: `start --requirements`, `complete --summary`,
  `next --force --reason`, `interact --operator-said/--agent-said/--end`, `--text` on item and child commands,
  `start-child`, `updates --now`, `init --task-format`. ww/git: `separate_branch`, `commit_format` only. Old names are
  rejected with their replacement; saved tasks and rule approvals are migrated. Upgraded tasks, plans and the
  committed `ww-rule-automation.json` are written back in the new formats, which older ww builds cannot read: upgrade
  the whole team together. `5579c0a`
- Per-child parent stages: `children: {steps: [...]}` runs the parent's own stages once per child, around one
  `workflow:` stage that runs the child; loops inside repeated stages now run once per child or item. `f3f853c`
- `children` is one mapping on the collecting step, `children: {workflow: <name>}`; `children: ~` and
  `workflow_per_child` are removed, and `update-child` edits a child before it starts. `f432434`
- Templates can read the task's branch: `{{ww.git.branch}}`, `{{ww.git.base_branch}}` and `{{ww.git.branch_strategy}}`;
  a step reading one before it exists stops for the operator (`value_unavailable`). `fceddfa`
- Worker handoffs are written by ww: a delegated worker's last page ends with a "Handoff to manager" block to return
  verbatim, and a worker can no longer complete the manager's step. `e2b2efd`
- The `handoff` workflow flag is removed: a `workflow:` transition on the last step declares a handoff workflow, and
  a transition anywhere else, including a global or workflow hook, is rejected at load. `271fb7b`
- Fewer rule stops: `"rules": {"approval": "operator" | "check" | "auto"}` lets ww approve verifier proposals; each
  run lists its "Rules converted in this run", and `ww rules revoke <check>` undoes one. `9695d46`
- `"enabled": "on_request"`: ww stays available, but agents use it only when the user explicitly asks; `init` now
  asks which of `true`, `"on_request"` or `false` to write. `ad03eef`
- Modes reach the agent: every agent step page lists its modes (before, their guidance was never shown), and a mode
  with `workflows` / `steps` applies automatically where they match. `5deed4f`
- One filter shape: hook and rule group `workflows` / `steps` take `"*"` or a list of names; a bare name or `"*"`
  mixed with names is now an error, and `rules add` / `rules filter` accept `'*'`. `8539f30`
- One task whose state ww cannot read no longer breaks `discover`, the agent hooks, `lookup` or `interrupted`;
  `discover` lists it under "Unreadable tasks". `a85b2a2`
- Owned assignments: in the `auto` runtime each assignment carries a token that the worker's commands must present
  (`--assignment`), so a worker whose assignment ended can no longer act; `next --reassign` issues a new one. `role:
  manager | worker` says who performs a step and is inherited like `profile`; `subagents: false` now means the
  performer spawns no subagents for anything, so YAML that used it to keep a step with the manager must say `role:
  manager`. ww asks for confirmation only at a terminal and otherwise names `--yes`, which the pages now print on
  recovery commands and the audit record notes. `ww/git` gains `on_signing_failure: unsigned` to commit unsigned when
  signing fails. Incompatible: plan schema 15 and execution state 10, so finish or reset open tasks before updating.
  `25c130a`
- Writing rules: a new bundled skill, `ww-rule`, which `init` offers once, turns the operator's words into rules
  (atomic rules, amendments, globs with their match counts, placement by real workflow and step names, one
  confirmation) and writes them only through new validated commands: `ww rules add <group> --text`, `rules add
  --group <name> --dir <path>`, `rules edit <id>`, `rules move <id> <group>`, `rules filter <group>` and `rules
  promote <check>`, which copies an approved store check into the rule files it covers. Each write is undone when
  the configuration would no longer load, `--dry-run` only validates, and nothing is committed. New groups go into
  a ww-owned `ww-rules.yaml`, which the repo file imports; `ww-agentic-workflows.yaml` gains only that import
  line. `ww rules --json` names each rule's approved store check (`store_check`). `a134340`
- Rule commands: `ww check <task>` runs the active step's checks without completing or recording anything;
  `ww dispute <task> --rule <id> --reason "<why>"` asks the operator to overrule a check that rejected the
  completion (`operator_reason: check_disputed`; `next --retry` lets it stand, `next --force` waives it for that
  step); `ww rule <task> <id>` shows a rule in full; `ww rules` lists the groups and their rules, and `ww rules
  prune` deletes orphan store entries after asking. `next --yes` confirms `--retry`, `--force` or `--approve`
  without the prompt. After a verifier's completion records the held step under `auto`, the verifier's assignment
  ends and the manager dispatches what follows; `instruction --role worker` no longer offers a worker the
  manager's own `subagents: false` or interactive step. `ww lint` lists disputed checks, and the step page and the
  fix page name `check`, `rule` and `dispute`. `complete` alone exits non-zero on a fix page. Incompatible: plan
  schema 14 (rules keep their file) and execution state 9 (waivers per check, disputes), so finish or reset open
  tasks before updating. `f0ed6bc`
- Rules without a command are now judged after completion by a separate verification item, never by the step's
  worker: ww holds the completion, a verifier gives a verdict (a failing one is a fix round counted in `max_fixes`)
  or proposes how to check the rule, and after the operator approves the approach and then the prepared command
  (`operator_reason: check_proposed`; `next --approve`, `--approach`, `--pick`, or `--force`), the command is kept
  in `ww-rule-automation.json` at the project root and runs for that rule wording from then on. `complete` gains
  `--rule-result` and `--check-result` for verifiers; `ww lint` lists orphan and pending store entries.
  Incompatible: plan schema 13 and execution state 8, so finish or reset open tasks before updating. `7c40e11`

## 2026-09-29

- Rules: a root `rules` mapping of Markdown rule files and a step `rules` list deliver sentences to each agent
  step's page; a rule's `check`, and a `before_complete` hook with `on_failure: fix`, run when the step completes
  on the files it changed (`WW_STEP_CHANGED_FILES`, measured with git), and a failure sends the step back to its
  worker up to `max_fixes` times (`ww-agentic-workflows.json`, default 3) before `operator_reason: fix_limit`.
  `assert` gains `operator: empty`. Incompatible: plan schema 12 and execution state 7, so finish or reset open
  tasks before updating. `e39e2e4`

## 2026-09-28

- A ww install now also runs inside another checkout of ww's own source, such as a development install used in the `dev`
  checkout, instead of failing with "extension 'ww/git' is provided more than once". `4cb51aa`
- The stop hook now reminds a session only about its own agent's tasks or the task whose worktree it works in, never a manager about a step delegated to a worker; hook messages name a hook step by itself and its step. `7a004a2`
- `ww hook install --agent <agent>` (Claude Code, Codex, Cursor, Antigravity; `--local` for Claude Code) adds hooks that list unfinished tasks at session start, remind once about an open step, and mark interrupted sessions; see `ww interrupted`. `784f805`
- `task_format` moves from `ww-agentic-workflows.yaml` to `ww-agentic-workflows.json` (any level); a
  YAML `task_format` is now an error naming the file, `init` writes it into the JSON, and a configured
  project's own JSON may set the format for IDs generated with `--project`. `ecbbe17`
- A configured project's own `ww-agentic-workflows.json` and `.local.json` now supply its `extensions`
  settings over the root's for work done there; `ww/git` `project_base_branches` is gone, and `plan`,
  `extension`, `lint`, and `discover` show what a project gets. `191ef5b`
- Steps and handlers accept `workdir: task | project | root` to run their work in the task workspace
  (default), the `--project` checkout rather than its worktree, or the ww root. `3073b8d`
- `depends_on` in a loop body, group substep or per-item stage can now name an earlier
  artifact-producing step of an enclosing level, not only an earlier sibling. `d685543`
- When a task needs the user, ww now reports `control: awaiting_operator`, `next_role: operator` and an
  `operator_reason` in instruction and status output, instead of `blocked`. `07d34ec`
- A fresh `init` no longer writes a default workflow or `task_format` that a machine or local
  configuration file already provides. `6f30237`
- ww also reads `ww-agentic-workflows.machine.{yaml,json}` from `~/.config/ww-agentic-workflows/` and
  `ww-agentic-workflows.local.{yaml,json}` in the project; lower levels extend or override (`extends: false` opts out). `c39d4d0`
- `workflows.yaml` and `agentic-workflows.json` are now `ww-agentic-workflows.yaml` and
  `ww-agentic-workflows.json`; ww stops on the old names, and `init` renames them. `c65a0ef`
- `workflows.yaml` can import other YAML files listed under `imports`; later files
  override earlier ones, and `lint` notes each override. `6287457`
- A project can name its ww binary with `"executable"` in
  `agentic-workflows.json`; printed commands and `./ww` use it. `3c5f1a0`
- `--version` and the `init` welcome now say that ww is in beta, linking what
  is not promised yet. `cdda55d`
- Tasks saved by another ww version load again, and `init` offers a new skill
  once and repeats its setup notes only when they apply. `a381d2d`
- Plan and instruction JSON no longer carry the always-null `gate_prompt`
  field; the handler decision gate it held could not be configured. `690a69b`
- An assessment outcome can be `stop_workflow: true`, ending the run when
  chosen; before, only the compact form's `negative` could.
- An assessment with declared outcomes now accepts `positive`, `negative`, and
  `mixed` even when it does not declare them; an undeclared one runs nothing
  and continues, so a gate needs no placeholder branch.
- Assessment pages now list the outcomes and what each does, and the page
  after an assessment offers one `next --outcome` command per outcome instead
  of a plain `next` that ww refused. A repeated `next` after choosing no
  longer asks for the outcome again.
- A workflow can `inherit` another: it copies its steps, hooks, and settings,
  including global hooks filtered to it, and differs only by name, and so by
  its `ww/git` branch and base entries.
- `recommended_next_workflow` offers a workflow when a run completes; the
  agent asks the operator through its choice menu and starts it on the same
  task only on confirmation.
- `ww/git`: `base_branch` is replaced by a `default` entry in `base_branches`,
  as in `branch_name_formats`. A config still using `base_branch` is refused
  with a pointer to the new form.
- A hook that names a handler defining a `loop`, `steps`, or `items` is now
  rejected; it used to run as a one-word prompt without its loop.
- Every project now has a `catchall` workflow, provided by ww rather than
  `workflows.yaml`. It records a change to files that no workflow covers: one
  `work` step, performed by the session that received the prompt exactly as
  it would work without ww. `discover` lists it apart, with when to use it:
  only when files are about to change, never for questions or read-only
  work, and always through `lookup` below. The agent instructions and the
  `ww` skill say the same, and the skill now triggers before any change.
  Switch it off with
  `"workflows": {"catchall": {"enabled": false}}` in `agentic-workflows.json`,
  or replace it by defining a workflow of that name. A project whose
  `workflows.yaml` defines no workflow is no longer rejected.
- New `lookup [<task>] --agent <agent>`, the catch-all's entry point. It maps
  what the operator called the task onto the project's IDs (`12345` or
  `foobar-12345` is `FOOBAR-12345` under `task_format: FOOBAR-{digit}`; with
  tracker keys, the one task ending in `-12345`) and answers with one next
  step: continue the task's unfinished run, start `catchall` on it, or ask
  the operator through the agent's choice menu, which a never-seen task, a
  reference matching several tasks, and a request naming none all require.
  It is read-only; the commands it prints run only after the operator picks.
- Operator choice menus now name the question tool of Gemini CLI
  (`ask_user`), Cursor (`AskQuestion`), Antigravity (`ask_question`), and
  Grok CLI (`ask_user_question`) besides Claude Code and Codex, and say to
  fall back to a numbered list where the tool is unavailable, such as Codex
  outside Plan mode. Tool names from the askmux matrix
  (https://github.com/iShaldam/askmux, MIT, Copyright (c) 2026 iShaldam).
- Starting a workflow on a task whose run of another workflow is unfinished
  is still refused, and the error now names the `instruction` command that
  continues the run; resetting is left to the operator.
- The task storage port gains an abstract `task_ids()`, listing top-level
  task IDs. A custom `TaskStorageAdapter` must implement it.
- `init --skills` installs a second skill, `noww`, next to `ww`. `/noww`
  tells the agent not to use ww for the rest of the conversation. Running
  `init` again asks once whether to add it to the directories you chose.
- A step with `subagents: false` under the `auto` runtime no longer shows the
  manager delegation text. The dispatch page says no worker is selected and
  shows a plain `next` instead of one with `--selected-agent None`, and the
  step page tells the manager to perform the step itself.
- Model and reasoning settings a workflow does not request are no longer
  shown to agents: no `Model: auto` lines in plans and pages, and no
  `--model auto --reasoning auto` in the suggested `next`. The `auto` runtime
  guidance now tells the manager to keep a worker's default settings instead
  of weighing a cost/quality trade-off of its own.

## 2026-09-27

- A value supplied with `--variable` is now checked by the handler that will
  consume it before the completion is saved. An extension handler may declare
  `validate` beside `provide`; `ww/git` does so for `commit_message`, so a
  multi-line subject now fails the `complete` command with
  `commit_message must be a single line` and records nothing, where it used
  to be accepted, fail inside `git-commit`, and leave the task for the
  operator. The extension API change is additive.
- Retrying a failed automatic handler that takes provided values no longer
  replays the values it failed with. `next --retry`, and a plain `next` on
  the failed task, ask for them again through the usual input request, which
  now lists what the handler was given last time, so a wrong value is
  corrected and a right one repeated. Before, the only way past a rejected
  value was `next --force`.
- A command handler can declare `idempotent: true`. When ww is interrupted
  while such a handler runs — the process died, the terminal closed, the
  machine went down — the next `next` replays the interrupted and unrun
  commands under the same operation identity instead of stopping at the
  recovery boundary, because the author has said a second run cannot do
  damage. The default stays `false`: an interrupted handler without the
  declaration keeps its unknown outcome until `next --retry`,
  `recover --mark-succeeded`, or a checker settles it. `lint` validates the
  key, the saved plan carries it, and `plan` shows it under **Recovery**.
- A command that exits non-zero is now recorded durably the moment it exits,
  not only when the whole handler's failure is written. A crash in that
  window used to leave the segment `in_progress`, so the next `next` reported
  an unknown outcome and asked the operator to decide about a command that
  had visibly finished; it now reports the known failure, with the exit code
  and what the command printed, and the ordinary `next --retry` applies.
- Task state was already written with `fsync` on the temporary file before
  the atomic rename and on the directory after it; a test now pins both, so
  the durability against power loss cannot regress silently.

## 2026-09-26

- A failed automatic handler now tells the operator enough to decide. The
  error names the command that failed and shows what it printed, falling back
  to stdout when stderr is empty — test runners, linters, and type checkers
  nearly all report on stdout, so the commonest failure in ww used to read
  `automatic handler failed (1):` and nothing more. Long output is tailed to
  its last 40 lines, with the whole of it still saved as an artifact.
- The escalation page now hands over explicitly rather than listing two
  commands. It tells the agent to report what failed and quote the output, to
  say that completed work is saved and nothing after the step has run, to ask
  for a decision without picking one, and to set the expectation either way:
  say when the cause is fixed and the handler is re-run, or ask for a skip in
  words with a reason to record. Then wait.
- `init` explains what `WW_AGENT_INSTRUCTIONS.md` is before asking whether to
  reference it, the way the task-ID question already described its options:
  that it tells agents to start from `./ww discover` and follow each response,
  that linking it from `AGENTS.md`, `CLAUDE.md`, or `GEMINI.md` means they pick
  it up without being told, and what answering no leaves you with.
- The operator page is marked experimental, in a badge beside its title and
  a note above the items, so nobody mistakes a page whose layout and answer
  handling may still change for a settled one.
- `init`'s permission tip is now a boxed `ACTION NEEDED` block above the next
  steps, and says why: ww runs the commands `workflows.yaml` configures, so an
  agent asks for confirmation every time until it is allowed — and an
  interactive step's operator page cannot open its local port from inside an
  agent sandbox at all. It also names what is actually being trusted, which is
  your own `workflows.yaml`. The block wraps to the terminal so the box never
  breaks.
- `init` asks far less and fits a normal terminal. Every agent directory is
  now settled on one checklist — arrow keys move, space toggles, `a` marks all,
  enter confirms — with the directories you already have ticked and labelled
  `already present`. That replaces nine near-identical yes/no questions, so a
  fresh Git project answers four prompts and one screen rather than fifteen
  prompts. A terminal that cannot be redrawn, such as a pipe or a captured
  stdin, still gets plain questions: one per existing directory and one shared
  question for the rest. No new dependency; ww still installs `PyYAML` alone.
  The welcome
  wordmark is 101 columns wide and used to shred itself on an 80-column
  terminal, so a narrower one gets a compact mark. The worktree directory
  prompt refuses a bare `y`/`n`, which it previously accepted as a directory
  name — creating a directory called `y` and recording it in the project
  configuration. "You're almost there!" is now "Next steps", one line after
  ww reports that setup completed.
- The compatibility wording is recalibrated to match reality. `workflows.yaml`
  and the command surface have settled, and most work on `main` is internal
  refactoring, new capabilities, and fixes — so the README says that, rather
  than warning that nothing survives a pull. What remains true is stated
  plainly: no formal guarantee until releases exist, incompatible changes
  deliberate and rare when they happen, and persisted task state the one
  genuinely volatile surface.
- `SECURITY.md` states what ww can do on the machine running it: that
  `workflows.yaml` is executable configuration, that the only request ww makes
  of its own accord is the update check's `git fetch`, that extensions run
  arbitrary code, and what `.ww/` can contain. CI now audits dependencies
  against known advisories on every run — over the frozen dependency set, so
  neither the editable project nor the auditor's own dependencies enter the
  result — and its actions are pinned to commit SHAs rather than movable tags.
- `discover` now advises which runtime to use instead of pointing at the
  default. A workflow that asks for an `agent`, `model`, `reasoning`, or
  `profile` on any step — at any nesting depth, including loop bodies, per-item
  stages, and assessment branches — is listed with the steps that ask and a
  note to start it with `--runtime auto`, because only `auto` delegates and so
  only `auto` can honour the request. The `--runtime` option no longer reads
  "omit it for the default", which was steering agents to `single` whatever the
  workflow wanted, and the JSON carries the same information as
  `delegation_requests` per workflow.
- ww tells you when the checkout it runs from is behind the branch that
  checkout tracks. The notice is written above the command's own output and
  names the changelog bullets added since, so an agent relaying that output
  shows the update to the operator before continuing; the command itself then
  runs untouched. The only network call is a `git fetch` against the remote
  the user cloned from, at most once a day, and every failure in it is
  contained. Each notice is shown once, recorded per user in
  `$XDG_CONFIG_HOME/ww-agentic-workflows/updates.json` rather than per
  project; `updates` prints the last one again and `updates --check` looks
  now. Commands whose output is parsed get the notice on standard error.
  `"update_check": false` in `agentic-workflows.json` turns it off for a
  project, `WW_UPDATE_CHECK=0` everywhere.
- A workflow may declare `restartable: true`: a new `start` while its
  previous run is unfinished abandons that run, which stays in the task's
  history with the new `abandoned` status, and opens a new one. Other
  unfinished runs still refuse a start.
- In the `single` runtime, `complete` and `loop` open the next agent step
  and print its page, running the `next` the same session would have run;
  `next` on a step that is already open shows it again instead of refusing.
  The `auto` runtime keeps the manager's `next`.
- Items carry custom string fields, set with `--field NAME=VALUE` on
  `add-item` and `update-item`, several per call, and found with
  `item --by NAME=VALUE`. A step declares the fields it sets with
  `update_item` and cannot complete while one is empty; per-item stage
  prompts read `{{item.id}}`, `{{item.text}}`, and `{{field.<name>}}`. An
  items step may declare `identity`, the field a new item must carry, and
  `unique`, a pool of fields whose values may each appear once across all
  items, including the shared store. The operator page renders Markdown,
  shows the fields, and records a pick or a comment as it is given; the
  wait settles for a moment after the last answer. A pick is shown only as
  ww recorded it, or as queued while no agent waits, never from the tab's
  own memory, and what the tab remembers belongs to one run. Choice questions in the
  session are asked in a line or two, with the matter presented first.
- `items: shared: true` keeps a task's items across its runs in
  `.ww/tasks/<task-id>/items.json`, refreshed as a run adds, changes, or
  resolves them. A new run starts from the stored items with outcomes cleared
  and its collection step reconciles them against the source, with the new
  `remove-item` command and `update-item --item`, both allowed during
  collection only. `start --fresh-items` forgets the store first.
- A per-item stage declared with `ui: true` is answered on the operator page,
  an answer sheet over every item of the run. `interact --await` serves the
  page for as long as it waits, then applies the answers through the ordinary
  `interact`, `update-item`, and `complete` commands, one stage at a time in
  plan order, and prints what it applied. Answers wait in
  `.ww/operator-ui/<task-id>.json`, outside the task's state, from the moment
  they are given. The page lives in the `operator_ui` package; the core knows
  it by the `ui` flag alone. In Claude Code the page tells the agent to run
  the wait in the background with a long `WW_OPERATOR_WAIT`, so the operator
  can keep talking to the agent while the page is open; elsewhere the wait
  blocks. The instruction now carries the task's `agent`. Applying writes
  the answer onto the item as its `actual_solution`, names the documents
  the applied stages promised so the agent records the answers there, and
  the work section of a `ui` stage points at the page first.
- `interact --pause` records that the operator is done for now; the step's
  page then tells the agent to stop until they return, and only the
  operator's own words lift it. Interaction entries of a per-item stage name
  their item, and a plain interactive step's page shows the conversation
  recorded so far.

- A workflow may declare `runtime`, used by `start` when `--runtime` is
  omitted; it outranks the project default and the flag outranks it.

- `choices` on an interactive step declare the outcomes the operator picks
  from; the page resolves them to the agent's own mechanism (`AskUserQuestion`
  in Claude Code, `request_user_input` in Codex, a numbered list elsewhere),
  `interact --choice` records the pick, and ending requires one.
- `interactive: true` marks a step as a conversation with the operator, held
  by the session that can talk to them (the manager in `auto`, like
  `subagents: false`). `interact` records both sides and ends the
  conversation, all entries append to one per-task `interactions.md` that
  `interactions` prints, and completion is refused until the conversation was
  recorded and ended.

- A step with no content of its own and a root handler of the same name now
  copies that handler, as a bare hook entry always did.
- Breaking: the `save_metadata` key is now `update_metadata`; the old key is
  rejected by `lint`.
- Root `documents` declare durable, free-format files, task-scoped or
  `scope: project`. A step's `update_document` names the documents it edits in
  place, `{{documents.<name>}}` resolves to the file's absolute path, ww checks
  the file exists on completion and journals who updated it, and
  `ww documents [TASK-ID]` lists them. A declaration's `path` places the file
  elsewhere in the project, `{task_id}` included, resolving inside the task's
  working directory when the run has one. `reset` removes the task's journal
  and its documents under `.ww`, like its metadata and interactions.

- Task working directories and project-local profile files are persisted
  relative to the project root and printed absolute for the current
  filesystem, so state written on the host is correct inside a container that
  mounts the checkout elsewhere.
- A pending-input page lists the handovers of the steps completed since the
  waiting handler last ran, and `ww/git` asks for a commit message about this
  round's work that never repeats an earlier commit's.
- One manager `next` now carries through preparation hooks before a loop and
  through nested loop entries to the first worker step, instead of stopping
  at each boundary for another `next`.
- `save_metadata` entries take `append: true`: the key holds a list, each
  completion may pass the name once per value or omit it, values are appended
  with repeats dropped, and the leaf interpolates as a comma-separated list or
  empty before anything was saved. `items` accepts `save_metadata` for the
  built-in `handle-item` stage.
- `ww/git`'s `git-commit` succeeds quietly when the workspace has no changes
  instead of failing the step; project commit hooks still do not run then.
- The built-in workflow summary lists every step's handover of the run, with
  artifacts, as its only inputs, and requests `auto` / `auto` instead of
  `cheapest` / `low`; `builtins.workflow_summary` still overrides it.
- A pending-input page whose body delegates to a worker now also carries
  the "delegate the assignment" heading instead of "provide required input".
- In the `auto` runtime the manager's delegate page and requested worker
  come from the assignment's step rather than a preparation hook at the
  cursor, both roles see every item the assignment covers, a continuing
  worker is told the same assignment continues, and its end says to stop.
- Completing an ordinary step requires `--summary-for-next-step`, a short
  handover stored on the step; the next step's instruction shows it under
  "Previous step result" with the artifact's path, and the full result stays
  in the artifact. Hooks, `init`, and the built-in summary are exempt.
- Every worker instruction repeats the requirements saved by `init` under
  "Task requirements" and states that results go through the completion
  command, never into files under `.ww`.
- An assignment with no agent step, only an automatic handler waiting for
  values, is no longer delegated: the manager supplies the values itself.
- `item_assignment` defaults to `all_items`, and stages that resolve to
  different worker settings, or set `subagents: false`, now start a new
  assignment instead of failing compilation, matching loop bodies.
- Under `items`, `process_item`, `resolve_item`, and `report_item` strings
  give phase guidance to the built-in `handle-item` stage, so a short-form
  items step can say how to report without declaring stages.
- A step's `profile` is inherited by its nested steps, loop body, and per-item
  stages, like agent, model, and reasoning already were; a nested step may
  still override it.
- `loop_assignment` on a loop wrapper: `per_iteration`, now the default, keeps
  consecutive body steps of one round in one worker assignment while they
  resolve to the same worker settings; `per_step` restores one assignment per
  body step. Every body step's instruction now names the loop round it is in.
- A loop that reached its iteration limit is no longer a dead end: `next`
  repeats the escalation instead of erroring, and `next --force --force-reason`
  leaves the loop and continues with the steps after it.
- `next --force` validates the task state before its confirmation prompt and
  states what the force will do.
- `artifacts` adds an absolute `path` beside each project-relative reference,
  for workers running in a linked worktree.

## 2026-09-23

The initial feature set, written before the repository was public.

- `workflows.yaml` compiled into an explicit, saved plan with steps, nested
  steps, hooks, handlers, loops, assessments, items, children, and handoffs.
- Manager and worker roles with `single` and `auto` runtimes, per-item worker
  assignments, and resumable, recoverable execution state under `.ww/`.
- `discover` for agents, a shippable `ww` skill, and an `enabled` switch.
- Optional `projects` for one ww instance over several repositories, with task
  working directories and per-project base branches.
- Children that bind their own external task IDs, for example one Jira story
  per child.
- Bundled `ww/git` extension for branches, worktrees, and recorded commits, and
  a public extension API.
