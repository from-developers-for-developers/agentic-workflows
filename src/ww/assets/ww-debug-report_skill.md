---
name: ww-debug-report
description: List, show and review with the operator the local debug reports ww keeps about its own behaviour, so the operator can hand one to ww's developers themselves. Use only when the operator asks about ww's debug reports; never run it on your own.
---

# Review ww's debug reports

With `debug.collect` on in `ww.json`, the end of each run asks the operator
whether anything about ww itself is worth a report; only a yes writes one.
Each report is one Markdown file under `.ww/debug/`, kept on this machine.
ww sends nothing anywhere: the operator hands a report to ww's developers
themselves, by any channel they like (a GitHub issue, a chat, anything).
Once enough reports have piled up since the last review, ww's
workflow-complete page may suggest this review; the agent only relays that
suggestion to the operator.

**A report must never reveal the project.** It is meant for people outside
the project, so it may not contain any real workflow, step, handler, rule,
mode or task name, any description, requirement, prompt, path, code, commit
message, ticket key or person. The project's names appear only as neutral
placeholders (`workflow-a`, `step-1`, `handler-1`, `rule-1`, `mode-1`), the
same one for the same name throughout, and the bug is described in those
terms alone; ww's own names (`./ww` commands, `ww-…` workflows, `init`,
`assess-ww`, `update-workflow-summary`) may stay. ww's redaction of paths,
quoted values, emails and ticket keys is only a safety net. Hold every
report, and every word you add, to this rule.

When the operator tells you something ww did wrong, keep it with
`./ww debug note <report-id|task-id|request-id> --summary "…" [--detail "…"]`:
on a report it is appended to that report, otherwise it waits for the run's
end, where the question about a report lists it. Write it in placeholders
too.

1. Run `./ww debug list`. It names each report with its ID, date, one-line
   title and its sensitivity check: pending, passed, not run (the `single`
   runtime has none) or a `WARNING` stating what may not be shared. If there
   is no report, say so and stop.
2. For each report the operator wants to look at, run
   `./ww debug show <report-id>`: it prints the report as plain Markdown,
   with any warning at the top, ready to copy; `--path` prints the file's
   path instead. Show it to the operator and point out anything that still
   looks like it comes from the project, whatever the check said.
3. When something in a report breaks the rule above, tell the operator what
   and where, and suggest they edit the file (`--path` names it) or not
   share it. Change a report only when they ask you to, by editing that file
   so it uses placeholders; never send it yourself.
4. Run `./ww review done debug` once the reports have been reviewed: it
   marks them reviewed, so ww suggests the next review only once new ones
   have piled up.

Never publish a report's content through any channel yourself, never edit
`.ww/debug/pending/`, and never write a report the operator did not ask for.
