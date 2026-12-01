# Planning token efficiency: thin runs, contract Plans and Delta rounds

Settled in a grilling session on 2026-12-01 (Q1–Q20) about the planning run (`alves-factory-run`, `alves-factory-plan`, `alves-factory-review`). Terms are in [the glossary](../GLOSSARY.md): Delta round, Planner seat and Accepted flag are new. The hard-to-reverse decisions are [ADR 0017](../adr/0017-plans-specify-contracts-not-code.md) (Plans specify contracts, not code) and [ADR 0018](../adr/0018-rounds-after-a-revise-are-delta-rounds.md) (rounds after a Revise are Delta rounds).

**What it optimises for:** first the owner's Claude subscription limits, because the run thread, the planner and the architecture seat all run on Opus 5.5. Wall-clock time per run comes second. Codex and OpenCode Go are flat-rate subscriptions.

## Baseline

These figures come from session logs of five `RTP-` runs: Claude transcripts, Codex rollouts and OpenCode's `session_v2` table.

- A run takes 15–19M input tokens, and 49616 took 41M. Most of those are cache reads, which are billed at a fraction of fresh input but still count toward rate limits.
- **The run thread uses about two-thirds of the input in 4 of 5 runs.** It plans inline and keeps everything, so every gate step and every Revise re-reads the whole history. 60% of its use comes after round 0, and its peak context is 207–274k.
- **Plan size drives reviewer cost.** The architecture seat took 0.6–1.3M input per round on Plans of 18–46 KB, and 10.4M on 49616's 143 KB Plan.
- **The planner subagent in 49616 did not help.** It was general-purpose and inherited Opus. It waited out the Council round, and 590k of its 901k cache writes were re-writes after the cache expired.
- **Every Claude thread starts at about 50–56k tokens** before doing any work.
- **Wasted work:**
  - Rounds whose result was already fixed: 49600 declared `auth` and was always going to escalate.
  - Loops of one new Issue per round: 49542 scored 93 → 94 → 95 and still hit the revision cap.
  - Complete re-plans after every Escalation, and full re-attempts after a run died: 49543, 49600, and four times on 49616.

## The run thread orchestrates, stages run fresh (Q6)

- `alves-factory-run` holds only paths, result lines and the record. It never reads `ticket.md`, the repo or `PLAN.md` into its own context. The exception is the Done-when checks, which read only the frontmatter or the result line.
- Every plan and every Revise is a fresh subagent on its Planner seat (see below). It ends when it writes its result line. Nothing waits across a Council round.
- A Revise subagent reads `PLAN.md`, `ASSUMPTIONS.md`, `ticket.md` and the round's `decision.json`, plus only the repo files the Issues cite. It does not repeat Discover.
- **No exploration subagents (Q10).** The plan subagent does its own discovery, because grounding means every claim is one the planner checked.

## Planner seats (Q9, Q16)

- There is a new `planner` setting with two seats, `plan` and `revise`. Each is a `target` (`providerInstanceId`, `model`, optional `options`) exactly like a Council seat.
- It resolves in the Council's layers:
  1. the bundled default (`alves-factory-plan/assets/default-planner.json`);
  2. a top-level `planner` in `projects.json`;
  3. a project entry's `planner`, either inline or as the name of an entry in a new top-level `planners` map.

  Each layer replaces whole seats. An unknown name stops the run Blocked.
- **Bundled default:**
  - `plan`: `claudeAgent` / `claude-opus-5-5`, effort `high`
  - `revise`: `claudeAgent` / `claude-sonnet-5-5`, effort `high`
- `council.py` resolves both, writing `planner.json` next to `council.json`, so the run's snapshot records who planned. Round 0's comment names the plan seat, and each round after a Revise names the revise seat.
- The run dispatches each seat as given, with the same validation and Blocked-on-unavailable rules as Council seats (`orchestrator_capabilities` before dispatch).

## Plans specify contracts (Q2, ADR 0017)

`plan-format.md` overrides `writing-plans`' **No Placeholders** and "repeat the code" rules:

- **A task gives** the files, the signatures it adds or changes, and each test by name with the behaviour it pins (its assertions, in prose). It also gives the commands that verify it.
- **Exact code appears** only where the exact text matters: a regex, a migration, config, a public type's shape, or a snippet whose subtle shape a sentence would lose.
- **"Similar to Task N" is allowed**, since tasks run in order.
- **Size check:** a Plan aims for about 30 KB or less. Step 6's self-check measures it. A Plan over the target cuts code or splits the ticket's work into fewer, larger-grained tasks before it is published. The gate does not enforce the size.
- **Implementer rules (Q5c).** A new section in `plan-format.md` states what `alves-factory-implement` does, so the Plan doesn't fight it:
  - one commit per task, with `task <N>` in the header in the repo's commit format;
  - no task step that opens a PR, waits for CI or needs a clean tree before its commit;
  - commits hold only the task's **Files** plus its tests.

## Rounds

**Round 0 is a full round** at the seats' configured effort, which is high by default. So is the first round of any run (see Reuse).

**Delta rounds (Q5, Q12, ADR 0018).** Every later round in the same run is a Delta round:

- **Snapshot and diff.** Before each round, the run copies the Plan under review to `round-<N>/PLAN.md`. A Delta round gets the diff from `round-<N-1>/PLAN.md`, together with the previous `decision.json`.
- **What reviewers check.** Every seat checks each previous Issue (`previous_issues`) and judges the changed text. Its own config gives the model, at medium effort: `reasoningEffort`, `effort` or `variant` as the model names it, unless the seat's `options` set effort explicitly. A `delta_options` key on a seat overrides that.
- **New Issues carry a scope.** Each new Issue has `"scope": "delta" | "untouched"`. `gate.py --check` validates the field in Delta rounds. A reviewer's verdict ignores `untouched` Issues, and the gate counts only `delta` Issues and Blockers. `untouched` Issues go in the summary under "noted, not blocking".
- **Blockers are never scoped.** A Blocker anywhere still escalates.

**The revision cap counts this run's rounds.** The gate's `--revision` is this run's round index. The Plan's frontmatter `revision` keeps counting across runs.

## Escalate-tier flags and Accepted flags (Q3, Q18)

- **No round for a declared escalate flag.** When `PLAN.md` declares a Risk flag whose effective tier is `escalate`, the run skips the Council. It posts the Escalation comment listing each such flag and how to accept it, sets `gate:unreviewed`, and sets **Needs Human**.
- **How the owner accepts.** The owner adds the label `accept:<flag>` (for example `accept:auth`) to the Factory ticket and moves it to Ready.
- **The next run.** It reads the labels with `linear.py get-work` and passes every accepted flag to the gate as `strict`, using a new `--accept-flag <id>` that the gate records in `decision.json`. The Plan then gets a full Council round at the strict bar.
- **Flags that still escalate:** a flag nobody accepted, and a flag a reviewer or a later Revise adds.
- **Approving an unreviewed Plan as it stands is refused.** `alves-factory-implement`'s Claim stops **Blocked** when the label is `gate:unreviewed`, explaining that the Plan never had a Council round and how to accept its flags. This keeps the existing path, where the owner moves an escalated ticket straight to Plan Approved, from implementing a Plan nobody reviewed.

## Reuse the Plan on the record (Q4, Q13, Q19)

ADR 0006 still holds: everything reused comes from Linear, never from a work dir.

- **After an Escalation.** When the run starts on a Factory ticket that has a published `Plan` document and owner answers or accepted flags newer than its last round comment, it does the following:
  1. Fetch `Plan` and `Assumptions` with `linear.py get-doc`.
  2. Check them for staleness.
  3. Invoke a Revise against the owner answers, which act as Issues. A Plan in blocked form has no tasks, so it is planned from scratch with the answers in `ticket.md`.
  4. Run a full round 0.
- **After a dead run.** A restarted run whose ticket has a published `Plan` and no newer owner input takes the Plan as it is. It skips planning and starts a full round 0.
- **The staleness check.** If `git diff --name-only <the Plan's base_commit> HEAD` touches any file in the Plan's **File Structure**, plan from scratch. Otherwise the reused Plan's `base_commit` becomes the new HEAD.

## Slim harness (Q7)

Factory threads (plan, review seats on Claude) would start without the MCP servers and general skills they don't use.

**Measured on 2026-12-01, and deferred.** I measured `claude -p` with Claude Code 2.1.332 on Sonnet 5.5. Each figure is the cache write plus cache read of the first turn:

| Session | Starting context |
|---|---|
| Default | 58.1k |
| `--strict-mcp-config` | 43.2k |
| `ENABLE_CLAUDEAI_MCP_SERVERS=false` | 43.4k |
| `--strict-mcp-config --disable-slash-commands` | 42.0k |

So the claude.ai connectors cost about 15k per Claude thread and the skills listing about 1k. The other ~42k is the harness's own system prompt and tool schemas, which no setting removes. The estimate of 40k was wrong.

There is no per-thread switch:

- T3 starts every Claude thread itself, so the factory can't pass CLI flags.
- Client repos can't carry settings, because the factory works in repos it doesn't own.
- A global `ENABLE_CLAUDEAI_MCP_SERVERS=false` would also remove the claude.ai Figma connector that the design factory needs.

This stays open until T3 supports a per-provider-instance environment, which would make a second Claude instance for factory seats possible. At about 15k per Claude thread, roughly 60k per run, it's small next to the other changes.

## Models unchanged (Q15, Q17)

- **T3 project defaults stay as they are.** Scheduled tasks have no model setting, so a run thread uses its T3 project's default. empower-widgets uses Opus 5.5 high, and explore-frontend uses Opus 5.5 with no effort set, so its default of medium. Changing a default would also change implement, discover, PR-feedback and manual threads. After Q6 the run thread is thin, so its model matters little.
- **`RTP-` keeps the bundled Council.** The architecture seat stays `claudeAgent` / `claude-opus-5-5`; the owner doesn't want Copilot for `RTP-`. Revisit it once the Usage lines show its share after this change. If it is still the largest line, move it to Claude Sonnet 5.5 high.

## Usage line (Q14)

A new `alves-factory-run/scripts/usage.py` totals the run's token usage per stage from:

- Claude transcripts (`~/.claude/projects/*/…jsonl`);
- Codex rollouts (`~/.codex/sessions/…`);
- OpenCode (`~/.local/share/opencode/opencode.db`, `session_v2`).

It matches sessions by the run's work dir path within the run's time window. The stages are: run thread, plan, each revise, and each round's seats. For each it reports input, cache write, cache read and output. A source that is missing is reported as missing, never as zero.

The final comment gets one **Usage** line with per-stage totals and the run total. The full table goes to `<work-dir>/usage.json`. The measuring scripts from the grilling session are the starting point.

## Changes by file

| File | Change |
|---|---|
| `alves-factory-run/SKILL.md` | Thin orchestration, fresh plan and Revise subagents on Planner seats, reuse and resume, escalate-flag skip, `accept:` labels, Plan snapshots per round, Usage line |
| `alves-factory-run/scripts/council.py` | Resolve `planner` / `planners` into `planner.json` |
| `alves-factory-run/scripts/usage.py` (new) | Usage per stage |
| `alves-factory-run/scripts/plan_reuse.py` (new) | The staleness check, and moving `base_commit` to HEAD on reuse |
| `alves-factory-run/references/config.md` | Document `planner`, `planners` and `delta_options` |
| `alves-factory-run/references/linear-record.md` | `gate:unreviewed`, `accept:<flag>`, Escalation comment for declared flags, Usage line |
| `alves-factory-plan/SKILL.md` | Revise reads only what Issues cite; size check in step 6; owner answers as Issues |
| `alves-factory-plan/references/plan-format.md` | Contract-level tasks, exact-text exceptions, implementer rules |
| `alves-factory-plan/assets/default-planner.json` (new) | Bundled Planner seats |
| `alves-factory-review/SKILL.md` | Delta rounds: diff input, medium effort, `delta_options`; the summary comes from a script |
| `alves-factory-review/scripts/summary.py` (new) | Writes `summary.md` from `decision.json`, so no agent reads the reviews to summarise them |
| `alves-factory-review/references/reviewer-brief.md`, `review-schema.md` | Delta round rules and Issue `scope` |
| `alves-factory-review/scripts/gate.py` | `scope` validation and counting, `--accept-flag`, revision cap per run |
| `alves-factory-implement/SKILL.md` | Claim refuses `gate:unreviewed` |

Each script change ships test-first with its `test_*.py` (ADR 0004).

## Order

1. Q7 mechanism check. It's independent, and a negative result only drops that part.
2. Q6 thin orchestration and Planner seats. This is the largest saving.
3. Q2 contract Plans and implementer rules.
4. Q5/Q12 Delta rounds, with `gate.py` and its tests.
5. Q3/Q18 declared-flag skip, accepted flags and the implementer guard.
6. Q4/Q13/Q19 reuse from the record.
7. Q14 Usage line.

Then do a dry run (`--dry-run`) on one `RTP-` ticket, and compare its Usage line with the baseline.

## After the first dry run (2026-12-01)

A dry run of RTP-49542 on this branch took 13.0M input tokens against the live run's 15.4M. The run thread used 6.2M over 51 turns at about 120k context, and every round chased a stale base: the fix had already merged, and the Jira ticket was in Ready For Deploy. These changes followed:

- **A thinner run thread.**
  - It reads references only at the linked section and batches each step's record writes.
  - Reviewers read their brief and mandate from paths, instead of the run pasting them.
  - `ticket.py` reads the Upstream ticket in one call. The run used to assemble it by hand over several turns.
- **The base commit is `origin/<base_branch>`.** When the checkout's HEAD differs, the run plans in a detached planning checkout at `<work-dir>/checkout`.
- **Already delivered.** The run stops at **Needs Human** without planning when the Upstream ticket is already delivered: a delivered status (`upstream.delivered_statuses`, default "Ready For Deploy" and "Done"), a closed GitHub issue, or a linked PR merged into `base_branch`. An owner answer after that comment lets the next run plan whatever is left.
- **Dry runs get their own work dir**, `<ref>.dryrun`.
- **Planner seats get the run's GitHub account** for read-only `gh` commands.
- **Jira comments are read with their dates** in one JSON object (`view --fields comment`), instead of `comment list --paginate`.
- **Delegated stages are told not to rename the thread.**

## Done when

- A `--dry-run` planning run on an `RTP-` ticket completes with every new path exercised by tests.
- Its Usage line shows the run thread below 2M input tokens.
- Its Plan is under 30 KB.
- The next three live runs report Usage lines the owner can compare with the baseline above.
