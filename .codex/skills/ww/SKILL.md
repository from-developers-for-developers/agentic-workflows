---
name: ww
description: Carry out a development request through ww, this project's workflow tool. Use only when the request changes something (implement, fix, refactor, merge, edit documentation) or the user explicitly asks to work via ww, to start or continue a ww task, or to run a ww workflow; where `./ww discover` says ww is used by default, use it before changing files for any request, since every change then goes through ww. Never use it for reviews, questions, explanations, investigations, status checks or other read-only work, even when they concern ww or a ww task.
---

# Work through ww

ww is for development: requests that change files. A review, question,
explanation, investigation, status check or other read-only request never
goes through ww; answer it directly, without these steps and without a task,
even where ww is used by default. When a read-only conversation turns into a
change, start from step 1 then.

1. Run `./ww discover` and read all of it. If it says ww is disabled, stop:
   do not use ww, and tell the user. If it says ww is used only on request
   and the user did not explicitly ask for ww (invoking this skill counts),
   carry out the request without ww and do not ask.
2. To continue a task with an open run, run
   `./ww instruction <task-id> --role manager` instead of starting a new one.
   A start on a task with an open run is refused; only when the operator
   asks to replace that run with another workflow, start again with
   `--abandon-open-run`. If that start is refused because the run's
   workspace has uncommitted changes, ask the operator whether to commit
   them, set them aside, discard them or keep them for the new run, do it,
   and start again (`--keep-uncommitted` to keep them).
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
      normalized, as `--requirements`. When the request names an external
      ticket, such as a Jira key, use that key as the task ID; omit the ID
      only when there is none or the workflow obtains its own.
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
   `ww-scriptize` skill builds those checks when they want it.
4. Follow every ww response exactly: run each displayed command with all
   placeholders replaced, and keep going until ww reports that the workflow
   is complete or reports an error. On `interactive: true` steps, converse
   naturally until intent to finish is clear, ask if ambiguous, and treat
   "done for today" as a pause. Record and end the interaction before
   completing it. Use the host choice tool when available; keep asynchronous
   choices pending until an answer arrives, and do not treat timeouts or
   preselection as answers. After completion, relay any optional
   `ww-deduce-feedback` suggestion; do not insert learning into the plan.
   Deduction uses ww commands and explicit existing point IDs; rule review
   and pruning are separate, and rules require operator approval.
5. Never run a ww-owned handler yourself, edit ww state, or read
   `ww.yaml` or ww's source to work out what to do next. For a handler repair
   assignment, fix the cause and complete with an artifact; ww retries the
   command. In `auto`, the manager dispatches the repair with `next`. When
   ww reports `awaiting_operator` (a failed handler or work, an interrupted
   command, a changed workflow), stop and report the task, its
   `operator_reason` and the exact error to the user (unless they gave a
   standing authorization for routine repairs such as dependency installation,
   formatting or retries: apply it to a stop of that kind without asking again,
   and ask only for a material decision or an action outside it); when they
   decide, run the recovery command ww showed, `./ww next <task-id> --retry` to run the
   handler again, `--force --reason` to skip it, or
   `--replan` / `--keep-plan` for a changed workflow. A `pass_incomplete`
   stop is cleared by recording what it names with `./ww update-item`, then
   `./ww next <task-id> --retry`; `--force` is refused there.

A regular step may attach `assess: {assess: <prompt>, ...}`. Perform its work
first, then assess in the same session and record the selected outcome through
WW. For attached `repeat_until`, reassess after exact repair results without
replaying the original action; completion hooks wait for the terminal outcome.
Goto branches declare their own permissions. The inner `question` spelling is
deprecated; use `assess` and see `ww docs deprecations` for migration guidance.
