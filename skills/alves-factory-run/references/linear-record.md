# The factory's record on Linear

The Factory ticket on Linear is the factory's only durable record (ADR `docs/factory/adr/0001` in the skills repo): every run rebuilds its state from it. All reads and writes go through [`scripts/linear.py`](../scripts/linear.py); shared by `alves-factory-run`, `alves-factory-implement` and `alves-factory-triage`.

## The Factory ticket

- **Title:** `<upstream-ref>: <upstream title>`.
- **Native tickets** are filed by the owner, so the factory leaves their title and description alone and adds no Upstream link; the rest of this record applies to them unchanged.
- **Upstream link:** one attachment whose URL is the Upstream ticket's URL and whose title is the **upstream ref** (`PROJ-123`, `github:acme/widgets#12`, or `pasted:<slug>`). The URL is the deduplication key.
- **Reading the upstream ref back.** The owner may file a Factory ticket by hand and attach the Upstream URL, and Linear then titles the attachment itself, so derive the ref from each attachment's **URL**: `https://<site>/browse/<KEY>` gives `<KEY>`, `https://github.com/<owner>/<repo>/issues/<n>` gives `github:<owner>/<repo>#<n>`, `https://factory.invalid/pasted/<stem>` gives `pasted:<stem>`. The Upstream link is the attachment whose derived ref a `projects.json` entry matches; other attachments (designs, docs) are context. On a **Discovered ticket** (label `discovered`), only the link the factory made counts: the one whose ref the `## Filed upstream` comment names, or, mid-filing, one titled with its own ref beside a `## Filing upstream` comment ([trackers.md](trackers.md#filing-a-discovered-ticket)); a same-tracker link the owner attached is context. Don't attach a same-tracker Upstream link to a Discovered ticket for context — put it in the description: find-by-url (triage, planning) would read that ticket as the linked ticket's Factory ticket.
- **Description:** the Upstream link and the project name, nothing else. The record lives in documents and comments.
- **Documents:** `Plan` (the current `PLAN.md`) and `Assumptions` (the current `ASSUMPTIONS.md`), updated in place on every revision.
- **Label:** one `gate:` label, the latest Gate decision: `gate:implement`, `gate:revise` or `gate:escalate`; `gate:closing` when a Closing Revise sent the Plan to Plan Approved with no further Council round; or `gate:unreviewed` when the run escalated a Plan whose declared escalate-tier Risk flags sent it to the owner before any Council round. `gate:review-skipped` when the project's `risk-based-review` [Workflow](workflows.md#planning) let a Plan with no Risk flags skip the Council round, with its bound Gate decision in the Workflow Gate decision document.
- **Accepted flags:** the owner accepts an escalate-tier Risk flag for this ticket by adding the label `accept:<flag>` (`accept:auth`). Every later run passes each one to the gate, which judges it as strict. Only the owner adds these; the factory never does.

### Discovered ticket

A Factory ticket that Discovery (`alves-factory-discover`) filed in Backlog, proposing work nobody asked for. The owner approves it for the factory by moving it to Ready, saves it for later in Up Next, triggers Team filing by moving it to Up Next (Team), rejects it by moving it to Canceled (an optional comment says why), or leaves it in Backlog.

- **Title:** the bare title, with no ref: it has no Upstream ticket yet. When the planning run files it upstream, it renames it `<upstream-ref>: <title>` and attaches the Upstream link; a Discovered ticket of a Native project keeps its title.
- **Labels:** `discovered`, plus `quick-win` when the band is High and the Effort is `S`.
- **Priority:** from the Value score's band: High → `2` (High), Medium → `3` (Medium), Low → `4` (Low). Never `1` (Urgent).
- **Description:** the write-up, unlike an ordinary Factory ticket. Everything above the `## Factory notes` line is the **public part**, which filing sends upstream (with `_Found by automated analysis._` added); everything from that line on stays in Linear. The owner may edit any of it before approving. `discovery.py` renders it as (shown with the default weights):

```markdown
## Problem

<problem>

## Why it matters

<why>

## Acceptance criteria

- <criterion>

## Factory notes

**Lens:** <lens>

**Evidence:**

- <path:lines, command output>

**Value score:** <n>/100 (<band>)

| Criterion | Weight | Score | Rationale |
|---|---|---|---|
| impact | 30 | <0-10> | <rationale> |
| engineering | 25 | <0-10> | <rationale> |
| reach | 15 | <0-10> | <rationale> |
| evidence | 15 | <0-10> | <rationale> |
| urgency | 15 | <0-10> | <rationale> |

**Effort:** <S|M|L>

**Closest ticket:** <identifier, or none>: <why this differs>
```

A candidate that regresses a Done ticket adds `**Regression of:** <identifier>` at the end.

## Statuses

The team's statuses, by exact name, and who sets each:

| Status | Set by | Meaning |
|---|---|---|
| Backlog | owner, or triage | not ready for the factory; triage parks an **unsure** ticket here; Discovery's `max_open` counts `discovered` tickets here |
| Up Next | owner | saved from Backlog for later without starting factory work yet (excluded from Discovery's `max_open` Backlog cap and the sweep) |
| **Up Next (Team)** | owner | trigger: file the ticket unassigned on the project's Upstream tracker for the team (`alves-factory-file`, ADR 0020) |
| **Ready** | owner | trigger: start (or restart) a planning run |
| Planning | planning run | the planner owns the ticket |
| Plan Review | planning run | a Council round is running |
| Needs Human | planning run | Escalation: the owner's answer is needed |
| **Plan Approved** | planning run, or owner | trigger: start an implementation run |
| In Progress | implementation run | the implementer owns the ticket |
| In Review | implementation run, or promotion run | the draft PR is open, waiting on the owner; the last factory comment says why it stayed a draft |
| **Team Review** | implementation run, or owner | the PR is ready for the project team; entered from In Review (the owner's move), it triggers a promotion run |
| Blocked | either run, or the sweep | the run failed; the last factory comment says where and why |
| Done | the sweep, or owner | the factory PR merged |
| Canceled | owner | dropped; on a Discovered ticket, rejected, and Discovery reads the owner's comment there as the reason |
| Duplicate | either run | a second Factory ticket for the same Upstream ticket |
| **Ready for Design** | owner | trigger: start (or restart) an Exploration run (`alves-factory-design-explore`) |
| Exploring | Exploration run | the Exploration run owns the ticket; stale limit 4 h (the sweep honours it from build step 6) |
| Awaiting Selection | Exploration run | the Selection comment is posted; waiting on the owner's Selection |
| **Refining** | owner | trigger: refine the selected design (`alves-factory-design-refine`, build step 4) |
| Awaiting Design Approval | Refinement run | waiting on the owner's Design approval: **Ready** plans from the Design handoff, **Design Done** stops at the design |
| Design Done | owner | design approved and handed off; planning can start from the handoff later |
| Sent to Team | `alves-factory-file` | filed unassigned on the project's Upstream tracker for the team; reopened by triage if later assigned back to the owner |

**Ownership:** a run that finds its ticket in Planning, Plan Review or In Progress exits without acting: another run owns it. A run that crashed leaves its status behind. The **sweep** (`alves-factory-sweep`) finds it once no factory comment has come for the stale limit, and moves it back to Ready (or Plan Approved) to start a new run; a ticket that stalls again right after that restart goes to Blocked, and the owner moves it back by hand. The sweep's comments are factory comments whose heading starts `## Sweep:`.

## Comments

Every factory comment starts with the `[alves-factory]` marker, which `linear.py comment` adds. Every other comment is the owner's. The sweep's comments (headed `## Sweep:`) and the filing comments (headed `## Filing upstream` and `## Filed upstream`) are factory comments too.

**Round comment**, one per Council round:

````markdown
[alves-factory]

## Council round <N>: <decision>

<the round's summary.md>

**Raw decision**

```json
<the round's decision.json>
```
````

Linear renders no HTML, so the raw decision is a plain fenced block, never a `<details>` wrapper.

**Escalation comment**: what the owner must decide, then how to resume:

```markdown
[alves-factory]

## Needs your decision

❓ **Q1**: <the Blocker's `question`, verbatim: it already carries the options and a recommendation>
   _Why only you:_ <why_owner> · _Evidence:_ <evidence>

<for an Escalation without Blockers: the rule that fired and its reasons, e.g. each Risk flag>

<the last round's open Issues, as a list of what a re-plan would fix; never as questions>

**To continue:** reply here, then move the ticket to **Ready** to re-plan with your answers,
or move it to **Plan Approved** to implement the current Plan as it stands.
```

**Closing comment**: after a Closing Revise, the last comment of a run that ends in Plan Approved with no further Council round:

```markdown
[alves-factory]

## Plan approved after a Closing Revise

Revision <N> reached the cap of <max_revisions> with no Blocker open, so the planner fixed or declined each open Issue and no Council round followed (ADR 0019). The implementation's diff review and tests are the remaining checks, and its PR stays a draft.

| Issue | Seat | Resolution |
|---|---|---|
| <the Issue's problem, in a few words> | <lens> | **Fixed:** <what changed> / **Declined (<ground>):** <reason and evidence> |

**Known pre-existing** (for you to file, if you want them): <the Plan's Known pre-existing list, or "none">
```

The table has one row per Issue in the closing round's `decision.json` other than the `untouched` ones, taken from the Plan's Revision log lines for this revision.

**Skipped-review comment**: the last comment of a run whose Plan skipped the Council round under the `risk-based-review` Workflow:

```markdown
[alves-factory]

## Plan approved without a Council round

The project runs the risk-based-review Workflow, and revision <N> declares no Risk flags or Blockers and changes <count> files, so no Council round reviewed it. The Gate decision is bound to this Plan, the ticket requirements, base commit `<short sha>` and the effective policy; any change sends the Plan to a Council round. The implementation's Diff review and tests are the remaining checks, and its PR stays a draft until you promote it.

**Known pre-existing** (for you to file, if you want them): <the Plan's Known pre-existing list, or "none">
```

**Already-delivered comment**: the Upstream ticket's work already exists, so the run planned nothing:

```markdown
[alves-factory]

## Already delivered

The Upstream ticket is delivered: <each reason, e.g. "status Ready For Deploy", "merged PR <url>">.

## Needs your decision

❓ **Q1**: Is anything left to build? Reply with what remains and move the ticket to **Ready** to plan only that, or move it to **Canceled**.
```

**Declared-flag escalation**: the Plan declares escalate-tier Risk flags, so no Council round ran and the Plan is unreviewed:

```markdown
[alves-factory]

## Needs your decision

The Plan declares <each flag, with its policy description>. No Council round has reviewed it.

**To continue:** add the label `accept:<flag>` for each flag you accept, then move the ticket to **Ready**:
the next run reviews the Plan with one Council round, judged at the strict bar.
Moving it to **Plan Approved** is refused while it carries `gate:unreviewed`.
```

**Blocked comment**: the step that failed, the exact error, and what would unblock it.

**Usage line**: the run's last comment ends with the line `usage.py` prints, such as `**Usage:** run 1.2M in / 20k out · plan 3.1M in / 60k out · round 0 architecture … · total 9.8M in (8.9M cache read) / 140k out`. It is the run's token use per stage, read from the harnesses' local session logs, so the owner can compare runs.

**Filing comment**, on a Discovered ticket, posted by `upstream.py file` before it searches the Upstream tracker or creates a ticket there. It is the filing intent: a restarted run looks for a ticket with exactly this title, created since this time, before it creates one, so a later retitle of the Factory ticket changes nothing. The title is a JSON string in a code span; [trackers.md](trackers.md#filing-a-discovered-ticket) has the details.

```markdown
[alves-factory]

## Filing upstream

- **Title:** `"<title as a JSON string>"`
- **Since:** <ISO time>
```

**Filed comment**, posted by `upstream.py file` as its last write, once the Factory ticket is renamed and linked and the Upstream ticket assigned (or left unassigned for Team filing, or left with whoever holds it). It records that the filing is finished: a later run of the ticket makes no Upstream call at all.

```markdown
[alves-factory]

## Filed upstream

- **Ref:** `<upstream ref>`
- **Assignee:** unassigned (sent to team)   # only with --unassigned when Jira gave no default assignee
- **Default assignee:** <name, only when Jira gave the new ticket one>
```

**Triage comment**, on a ticket triage filed. For **work**, posted before triage moves the ticket to Ready:

```markdown
[alves-factory]

## Triage: work

<the reason, citing the ticket text and the repo evidence; with several candidate repos, what each one showed>
```

For **unsure**, on a ticket triage parked in Backlog:

```markdown
[alves-factory]

## Triage: unsure

<the reason, citing the ticket text and the repo evidence on each side, and every repo the work touches>

**To continue:** move the ticket to **Ready** to plan it in this project's repo, first moving it to another repo's Linear project if it belongs there, or to **Canceled** if it holds no work for any repo.
```

A Factory ticket's Linear project names its repo: the later stages resolve the project with the upstream ref **and** that Linear project, so moving the ticket to another Linear project moves the work to that project's repo.

## Design work

Design work uses the same Factory ticket, record and ownership rules; the spec is `docs/factory/specs/2026-11-27-design.md` in the skills repo. A ticket enters design when the owner moves it to **Ready for Design**; nothing else starts design work.

**Labels the owner sets:**

- `variations:<n>`: how many Variations an Exploration builds, 2 to 5 (default 3).
- `calibration`: a Calibration brief. It must also carry exactly one arm label.
- `arm:direct` or `arm:browser-first`: how Variations are built (default `direct`); see the spec's **Calibration**.

**Document:** `Design brief`, the current Design brief, updated in place by every Exploration.

**Progress comment**, posted once the Variations are built, so the sweep sees the run is alive:

```markdown
[alves-factory]

## Exploring: Exploration <n>

Built <A, B, C> on the ticket's Figma page; the design Council is reviewing them.<missing Variations and why, if any>
```

**Selection comment**, one per Exploration, built by `selection_comment.py` from the design Council's decision: a score table, then per Variation its screenshot (uploaded to Linear), Design hypothesis, critical defects, top findings, strengths and trade-offs, then the Council's recommendation, the Figma page link, how to continue, the run cost, and the **design record**: a JSON block with each Variation's file key, frame node id, score and veto, which the Refinement run reads. Its heading is `## Selection: Exploration <n>`; the next Exploration's number is one more than the highest so far.

**Owner direction.** The owner answers a Selection comment with an ordinary comment ("B, with C's side panel"), then sets **Refining**, **Ready for Design** (explore again: the comment says what to change) or **Canceled**. An Exploration reads every owner comment after the latest Selection comment (on the first Exploration, every owner comment) as its direction.

**Figma limit comment**, when the Figma plan's MCP limit stops a run, which then ends **Blocked**. The sweep never retries a ticket whose latest factory comment is a Figma limit; the owner moves it back to Ready for Design after the reset:

```markdown
[alves-factory]

## Figma limit

The Figma MCP limit stopped this run at **<step>**: `<error>`
...
**To continue:** after the limit resets, move the ticket back to **Ready for Design**. The sweep does not retry a Figma limit.
```

**Run cost.** Every design run's final comment (Selection, Figma limit or Blocked) ends with its cost line: `**Run cost:** <minutes> min · <tokens> tokens · <n> Figma calls`, naming any step whose tool reported no tokens.

## Owner answers

Every comment without the marker is an **owner answer**. A planning run copies all of them, oldest first, into `ticket.md`'s **Owner answers** section ([trackers.md](trackers.md)); they settle the questions they answer.

An answer that follows an escalation comment usually points into it ("Q1: follow your recommendation"), so copy each one under the escalation comment it answers (the latest one posted before it), quoting that comment's **Needs your decision** questions verbatim. The planner then sees the question, the options, the recommendation and the answer together, and settles the question with the option the owner chose.
