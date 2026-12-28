---
name: ww
description: Carry out a development request through ww, this project's workflow tool. Use only when the request changes something (implement, fix, refactor, merge, edit documentation) or the user explicitly asks to work via ww, to start or continue a ww task, or to run a ww workflow; where `./ww discover` says ww is used by default, use it before changing files for any request, since every change then goes through ww. Never use it for reviews, questions, explanations, investigations, status checks or other read-only work, even when they concern ww or a ww task.
---

# Work through ww

ww is for development: requests that change files. A review, question,
explanation, investigation, status check or other read-only request never
goes through ww; answer it directly, without these steps and without a task,
even where ww is used by default. When a read-only conversation turns into a
change, start from step 1 then. The exception is a `readonly` workflow, such
as `ww-check-rules`, run only when the user asks ww to check code against its
rules: in that run change, stage, commit and switch nothing, and report every
failure as a finding; ww repairs nothing there. To apply named rule groups
at once, without a task, run `./ww rules run <group>...` (`--files <glob>`
for existing code): report the failed checks, judge the rules it lists for
you against the files it names, and fix nothing; the user decides.

1. Analyse the request briefly, whether it is a prompt or names a task kept
   elsewhere, such as a Jira ticket, an issue or a document: read that source
   and glance at the code it concerns, enough to say what is asked, how big
   the change is and what is unclear. If you cannot read the source, ask the
   user for its text instead of guessing. Keep it short: the full research
   belongs to the work itself. Use the result to choose in step 3 and to
   write `--requirements` and `--description`.
   Then run `./ww discover` and read all of it. If it says ww is disabled, stop:
   do not use ww, and tell the user. If it says ww is used only on request
   and the user did not explicitly ask for ww (invoking this skill counts),
   carry out the request without ww and do not ask.
2. To continue a task with an open run, run
   `./ww instruction <task-id> --role manager` instead of starting a new one;
   `./ww tasks` lists every task with its codename and description. A start
   on a task with an open run is refused; only when the operator asks to
   replace that run with another workflow, start again with
   `--abandon-open-run`. If that start is refused because the run's
   workspace has uncommitted changes, ask the operator whether to commit
   them, set them aside, discard them or keep them for the new run, do it,
   and start again (`--keep-uncommitted` to keep them). The operator may
   name a task by its codename, such as `Atlas`: every command
   that addresses a task takes it in place of the ID, and `lookup` matches
   it. Pass `--codename` on `start` only when the operator gives one.
   For a fully automated workflow requested from the terminal, use
   `./ww run <workflow>`. It checks the resolved steps and hooks before
   executing them, supplies the task records, and reports recovery commands
   if the run stops.
3. Otherwise decide how the request is carried out by the first rule that
   fits; only the rule for new work that matches a workflow asks the
   operator:
   a. The operator named a workflow, or said to just do it: do that.
   b. A request on a task with an open run: continue that run (step 2).
   c. Once this session has done direct work, every later change in it is
      direct work too.
   d. A follow-up on a task whose workflow run has finished (a fix,
      adjustment or addition to what it produced, asked for in the same
      conversation or naming that task): direct work on that task; name the
      task's ID in the commit messages.
   e. A small change: direct work, even when it names a ticket or matches
      a workflow.
   f. A new request that names a ticket or clearly matches a configured
      workflow's description: ask once, in one short question, whether to
      run that workflow or just do it. For the workflow, keep its default modes
      unless the user's wording matches another mode, and start the task
      with the start command `discover` shows. Pass the user's requirements,
      normalized, as `--requirements`, and the task in one short line (at
      most 120 characters) as `--description`. When the request names an
      external ticket, such as a Jira key, use that key as the task ID; omit
      the ID only when there is none or the workflow obtains its own.
   g. Anything else: direct work.
   Direct work: before the first change, run `./ww lookup [<task>] --agent
   <agent>`. Where ww/git keeps task branches it says where to work: here
   when the checkout is already on the task's branch, in the task's
   worktree when it has one, and otherwise ask the operator, in one short
   question, whether to open a branch and worktree as a workflow would; on
   yes, run the command it shows and work where that says. Stay there for
   the rest of the task. Do the work as you would in a plain conversation
   and commit as usual, in the commit format `lookup` shows. When the session began with ww saying it registers the session's
   commits, ww does: a commit whose message names a task's ID goes to that
   task, and the rest to the session's task, so
   `./ww record <task> --summary "..."` is only for a better summary;
   otherwise run it when done.
   `lookup` also names the task and the `record` command; pass it the task
   the conversation works on or the request names, as written. Read-only work needs no task.
   Never turn direct work into a workflow because small requests add up.
   Ask only when the request is genuinely ambiguous between these
   rules. If `record` fails or is forgotten, ww records the commits it had
   not seen on the next run; say so, and do not retry it endlessly.
   When direct work looks finished (the operator says so, moves on to
   commit or push, or changes topic), offer what could usefully follow it:
   a workflow `discover` lists, a handler `./ww discover --handlers` lists,
   or one of your own skills that fits; check your skills too. Run that
   command at most once per session. Offer in one question,
   checks before publishing, nothing when nothing fits, and not again until
   there is new direct work. Carry a chosen handler out as direct work on
   the same task: `./ww discover --handlers <name>` shows it in full.
   When the first page of `start` says rules have no check
   yet, tell the user once and carry on: it never blocks the task, and the
   `ww-scriptize` skill builds those checks when they want it. When it says
   ww collects debug info or workflow feedback, tell the user once that it
   is asked for at the end of the run and stays on this machine, then never
   mention it again: ww asks for it at the end of the run. A debug report is
   written only when the user says yes to it, and names the project only by
   placeholders; ww sends nothing.
4. Follow every ww response exactly: run each displayed command with all
   placeholders replaced, and keep going until ww reports that the workflow
   is complete or reports an error. On `interactive: true` steps, converse
   naturally until intent to finish is clear, ask if ambiguous, and treat
   "done for today" as a pause. Record and end the interaction before
   completing it. Use the host choice tool when available; keep asynchronous
   choices pending until an answer arrives, and do not treat timeouts or
   preselection as answers. On a `parallel` step, launch one subagent per
   branch at once with the branch's settings, in `single` too, each told to
   follow only its `--branch` page; complete the step once every branch has
   recorded its artifact. When the workflow-complete page asks for the
   sensitivity check of the run's debug report, start it as shown and tell
   the user its verdict. After completion, relay any optional
   `ww-deduce-feedback` suggestion; do not insert learning into the plan.
   Relay any optional review suggestion (`ww-debug-report`,
   `ww-workflow-feedback`, `ww-feedback-rules`) to the operator without
   running it; if they decline one, run the page's `ww review decline`
   command for it.
   Deduction uses ww commands and explicit existing point IDs; rule review
   and pruning are separate, and rules require operator approval.
5. Never run a ww-owned handler yourself, edit ww state, or read
   `ww.yaml` or ww's source to work out what to do next. Read ww's
   configuration (`ww.yaml`, `ww.json`, rule files, checks) only at the paths
   a page gives or through `$WW_ROOT`, never in a task's worktree, whose
   branch may hold another copy or none, and never browse `.ww/config/`.
   Run `./ww` without `--root` from the checkout or any of its worktrees: ww
   finds the shared store itself, and `start` refuses a `--root` naming a
   worktree. For a handler repair
   assignment, fix the cause and complete with an artifact; ww retries the
   command. In `auto`, the manager dispatches the repair with `next`. When
   ww reports `awaiting_operator` (a failed handler or work, an interrupted
   command, a changed workflow), stop and report the task, its
   `operator_reason` and the exact error to the user (unless they gave a
   standing authorization for routine repairs such as dependency installation,
   formatting or retries: apply it to a stop of that kind without asking again,
   and ask only for a material decision or an action outside it); when they
   decide, run the recovery command ww showed, `./ww next <task-id> --retry` to run the
   handler again, `--force --reason` to skip it, or `--replan` / `--keep-plan`
   for a changed workflow. `--skip --reason "<why>" [--artifact "<result>"]`
   skips the current step in any state, with its hooks and assessment, and
   records the artifact given for it, such as the same step's artifact from
   an abandoned run; use it only when the operator asked for that skip. Missing item bookkeeping is not such a stop: an
   items step's page lists the unresolved, unreported, or missing-field items
   with their commands; record them and run its completion command again. A
   failed identity request (`REQUEST-…`) is only retried with `--retry` or dropped
   with `./ww reset <request-id> --yes`, both shown on its page; `--force`
   is refused there too.

6. For `repeat_until`, retain or resume the same assessment agent under the
   session key the page gives. In auto, outcome agent work uses a separate
   worker assignment. If the assessor cannot spawn it, the manager launches
   it, forwards the findings unchanged and returns the worker's exact result
   to the same waiting assessor. Already launched outcome workers perform
   their own assignments without delegating them again. Follow WW's normal
   commands, checks, round limit and recovery; never run its handlers yourself.
   Judged-rule verification uses the same retained-session and exact-message
   protocol: retain the verifier while a separate repair worker fixes only
   its reported violations. If nested delegation is unavailable or prohibited,
   the manager relays the unchanged findings and exact result to that same
   waiting verifier. Follow `repeat_communication` and submit structured
   `--rule-result` verdicts rather than `--outcome`. Repairs use their own
   settings and lifecycle without repeating the source action or its hooks;
   already launched repair workers do their own assignment. The source
   completion stays held until every selected rule passes, under the existing
   fix limits. A repair worker may dispute a reported source rule with evidence.

A regular step may attach `assess: {assess: <prompt>, ...}`. Perform its work
first, then assess in the same session and record the selected outcome through
WW. For attached `repeat_until`, reassess after exact repair results without
replaying the original action; completion hooks wait for the terminal outcome.
Goto branches declare their own permissions. The inner `question` spelling is
deprecated; use `assess` (`ww migrate` rewrites it; see `ww docs upgrade`).
