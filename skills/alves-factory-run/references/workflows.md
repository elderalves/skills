# Workflows

Each project runs one **Workflow**, set by its entry's `workflow` key ([config.md](config.md)) and decided in the [Workflow per project spec](../../../docs/factory/specs/2026-12-03-project-workflows.md):

- `standard` (the default): every Plan gets a Council round.
- `risk-based-review`: a Plan skips the Council round when it declares no Risk flags and no Blockers, comes from no approved UX acceptance contract or Design handoff, and changes at most 15 files. Every other Plan gets the round as in `standard`.

The implementation path is the same for every Workflow ([implementation](#implementation)). A Factory ticket finishes on the Workflow it was planned under; moving it back to Ready re-plans it under the project's current Workflow. The owner switches a project's Workflow by editing its entry.

All commands use `python <run-skill-dir>/scripts/workflow_gate.py <action> --ref <upstream-ref> --project <matched Linear project> --ticket <Factory identifier>`, leaving out `--ref` for a ticket that has no upstream ref yet. Exit 2 stops the action with its error. The Factory ticket holds the **Workflow record** (the Workflow and its events), the **Workflow Gate decision** and the **Workflow usage** receipts as Linear documents.

## Dry runs

A dry run passes `--dry-tracker <work-dir>/workflow-tracker` to every command, and the implementation dry run reuses that tracker and the planning artifacts. Nothing is written to Linear or upstream. `--workflow standard|risk-based-review` tries a Workflow other than the project's, in dry runs only.

## Read-only definitions

Control Center reads `scripts/workflow-definitions.json` from the installed `alves-factory-run` skill. The version 1 document describes each Workflow's stages and transitions. It grants no execution or editing permissions.

Regenerate the artifact after changing the gate rules:

```sh
python skills/alves-factory-run/scripts/workflow_definitions.py --out skills/alves-factory-run/scripts/workflow-definitions.json
```

Before publishing the skill, run these checks from the repository root:

```sh
python skills/alves-factory-run/scripts/workflow_definitions.py --check
python -m unittest discover -s skills/alves-factory-run/scripts -p test_workflow_gate.py
```

The generator imports the supported Workflow IDs and the gate's file limit. The dry-run tests compare the published review paths with actual decisions, including failed skip prerequisites, the 15/16-file boundary, and a skipped Plan's return through Ready to full Council review.

The JSON contract has `schemaVersion: 1` and a `workflows` object keyed by stable Workflow ID. Each Workflow has `id`, `label`, `summary`, `initialStageId`, `stages`, and `transitions`. Each stage has `id`, `title`, `hint`, `tone`, `description`, and a `rules` string array. Tone is `default`, `positive`, or `warning`. Each transition has a stable `id`, `from` and `to` stage IDs, `conditional`, `shortCondition`, and `explanation`. Consumers ignore additive fields, reject unsupported versions and invalid graphs, and preserve explicit unknown Workflow IDs as diagnostics.

## Planning

1. **Before reusing a Plan** (step 3b), run `status`. A `replan` event without `replan-claimed` means a Diff review sent the Plan back: record `event --kind replan-claimed --event-id replan-claimed`, have the Planner start fresh with the findings in the event, and expect a Council round.
2. **After the Plan is published and its declared flags checked** (step 4b), run `decide --attempt <attempt ID> --work-dir <work-dir> --base <base commit> [--policy <file> ...] [--protected] --out <work-dir>/workflow-decision.json`. Pass the Gate's effective policy layers, and `--protected` for approved UX or Design work. Republish a reused Plan whose base changed before deciding. `decide` records the Workflow on the ticket for every Workflow.
3. **On `review-skipped`**, the decision is already on the Factory ticket: set `gate:review-skipped`, post the skipped-review comment, and set Plan Approved. **On `full-review`**, continue to the Council round.

## Implementation

1. **Claim.** On `gate:review-skipped` (or the dry run's matching decision), rebuild the published Plan and a fresh `ticket.md` with the command planning uses, resolve the latest remote base, and run `claim --attempt <attempt ID> --skipped --work-dir <dir> --base <base> [--policy <file> ...] --out <dir>/implementation/decision.json` before setting In Progress. A `replan` result means the Plan, requirements, base or policy changed, or the Plan was already sent back: run `replan --skipped --reason <reason>`, which restores full review and returns the ticket to Ready. Any other ticket runs `claim --attempt <attempt ID>` without `--skipped` and keeps its Council decision.
2. **Scope of a skipped Plan.** After implementation and before each push, `publish` also checks that the branch changes only files the skipped Plan named. Unexpected paths route to replan.
3. **Diff review** follows [the Diff review procedure](../../alves-factory-implement/references/diff-review.md) on every ticket: commit-bound, with the routes `repair`, `replan`, `owner` and `hold`.
4. **Replan.** For a `replan` route run `replan --file <diff-review.json>`. Keep the attempt's commits on their branch. The full replan's implementation uses an attempt-specific factory branch from the approved base, with a suffix tied to its Plan revision, and reuses tasks only from that exact Plan and base. Record the authoritative PR URL and branch on the Factory ticket. A second replan returns `stop`: stop Blocked with every finding recorded. If the receipt was written but setting Ready failed, replay with `--resume-transition`, permitted only until planning claims the replan.
5. **Publication guard.** Write `head` into `verification.json`. Before each branch or evidence push, including CI repair pushes, run `publish --repo <worktree> --head <git HEAD> --review <diff-review.json> --verification <verification.json>`, and push only on `allowed: true`. When the Diff gate returns `hold`, still run `publish` to record the hold.
6. **Completion.** Read CI for the exact remote head as JSON with `head`, `checks` (the `gh pr checks --json name,bucket` array) and `configured: false` only when the project has no PR checks. Then run `complete --head <remote head> --review <diff-review.json> --verification <verification.json> --ci <ci.json>`. It records completion only for a clean Diff review and passing checks on that commit.
7. **Promotion.** Before marking a PR ready, by the ready check or the owner's Team Review, run `promote --head <remote head> --ci <ci.json>` for the authoritative PR's current head. On refusal, restore In Review with the reasons. A skipped Plan's PR stays a draft until the owner promotes it.
8. **Exposure holds.** On a disputed hold, reserve the recheck with `adjudicate --head <commit>` (see the Diff review procedure). To clear a hold after remediation, run `resolve-hold --repo <worktree> --head <new commit> --review <clean Diff review> --verification <checks> --file <decision.json>` with `held_head` and `owner_decision`. The hold stays in force for the old commit.

## Usage and outcomes

Every Planning and Implementation Run in every project publishes its start, its usage receipt and its finish to its Factory ticket, in the shape of the [Run usage record](usage-record.md). Control Center reads them from there on any machine, so a Runner keeps nothing it needs.

1. **Attempt.** At the run's start note a unique attempt ID (`python -c "import uuid; print(uuid.uuid4())"`) and the UTC start time (`date -u +%Y-%m-%dT%H:%M:%SZ`). Include both and the absolute work dir in delegated prompts. Put `Factory usage stage: <stage>` in each Claude dispatch's prompt, with a distinct lower-case stage name per dispatch, including repairs, reviews and adjudication. Retrying the work is a new attempt; retrying a write reuses the attempt's ID and times.
2. **Start.** Once the run owns the Factory ticket and before its first dispatch, run `start --attempt <id> --run planning|implementation --started-at <start time> [--thread <the run's thread URL>]`. It records the ticket's Linear project and the Workflow at that moment: the project's Workflow for planning, the one the ticket was planned under for implementation. Neither changes later. `decide` and `claim` refuse an attempt without an unfinished start of their Run kind. Replaying the same start keeps it; a changed one is an error.
3. **Receipt.** On every exit after the start, including a handoff or block, run `usage.py <work-dir> --since <start> --claude-receipt <file> --run-marker <id> [--expected-stage <stage> ...] [--unmeasured-stage <stage> ...]`, naming every stage the Run dispatched: the run thread (`run` for planning, `implementation` for implementation) and each Claude dispatch with `--expected-stage`, and each dispatch to another provider (a Codex or OpenCode seat) with `--unmeasured-stage`. Publish it with `usage --attempt <id> --file <file>`; the stored receipt carries the Workflow from the Run start. If collection fails, run `usage --attempt <id> --collection-failed [--expected-stage <stage> ...]` instead, which publishes a receipt whose whole Run is a gap. A repeated receipt for the same attempt replaces it and never touches another attempt's.
4. **Finish.** Then, as the run's last tracker write, run `finish --attempt <id> --finished-at <UTC time> --outcome <outcome> [--link "<title>=<url>" ...]`, linking records the ticket's audience already sees, such as the PR. A failed finish changes no status: name it in the final reply. Replaying the same finish keeps it; a changed one is an error.

| The run ends | Outcome |
| --- | --- |
| Plan Approved, or with a PR in Team Review or In Review | `succeeded` |
| Needs Human, or stopped for the owner's decision without a PR (the Diff review `owner` route, an unresolved exposure hold) | `needs-human` |
| Back in Ready through `replan` | `replanned` |
| Blocked | `blocked` |
| Its remaining work handed to another thread or Runner, which records its own attempt | `handoff` |
| On an error before it could set its final status | `failed` |

**Coverage qualification** is the owner's, per project and Workflow, in the project's `Token coverage` document. Once every eligible dispatch path of the pair records a durable start, one real Planning Run and one real Implementation Run publish to their Factory tickets, and a second configured machine shows the same exact stage counts and Factory ticket links in Control Center, record it with `python <run-skill-dir>/scripts/coverage.py qualify --project <Linear project> --workflow <Workflow> --cutoff <UTC time> --evidence <Run link> --evidence <Run link>`. When an eligible dispatch turns up without a durable start, `coverage.py suspend --project <p> --workflow <w> --from <UTC time> --reason <what was found>` suspends the claim until its Run count is established, and `coverage.py resume --project <p> --workflow <w> --to <UTC time>` ends the suspension. `coverage.py show --project <p>` prints the document, and `--dry-tracker <dir>` tries any command without writing to Linear.

Record observed outcomes with `event --kind repair|intervention|defect|promotion --event-id <stable unique key> --file <details.json>`. A defect carries `material`, `evidence` (a link or reproduction) and whether a Plan review could reasonably have caught it. An ordinary owner promotion is a promotion event, never an intervention. There is no automatic pause: a defect is evidence for the owner, who switches the project back to `standard` if needed.

`python <run-skill-dir>/scripts/workflow_report.py [--linear-project <name> ...] [--since <time>]` reports Claude usage per completed ticket, rework, owner interventions and defects, grouped by the Workflow each ticket actually ran and its project. It writes nothing and reaches no verdict.
