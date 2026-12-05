# Run usage record (contract v1)

The factory writes this record. Control Center reads it. Spec: https://github.com/elderalves/alves-factory-config/issues/21

The factory's writers are `workflow_gate.py start`, `finish` and `usage`, `usage.py --claude-receipt`, and `coverage.py`, used as [Usage and outcomes](workflows.md#usage-and-outcomes) describes.

All times are UTC ISO-8601 with an offset (`...Z` or `+00:00`). All token counts are non-negative integers.

## Where it lives

Each Factory ticket in Linear carries two JSON documents. Both already exist; this contract extends them.

- **Workflow record** (`{"workflow": ..., "events": {...}}`). Run lifecycle events live in `events`.
- **Workflow usage** (`{"attempts": {...}}`). Measurement receipts live in `attempts[<attempt id>]`.

Each Factory Linear project carries one project document titled **Token coverage**, holding the qualification of each Workflow in that project.

A Run is identified by `(Factory ticket id, attempt id)`. The attempt id is an opaque string, unique per Run. Retrying the work generates a new attempt id. Retrying a write reuses the id.

## Run start: `events["attempt:<id>"]`

Written before the first dispatch.

```json
{
  "kind": "attempt",
  "at": "2026-12-04T15:00:03+00:00",
  "started_at": "2026-12-04T15:00:00+00:00",
  "run": "planning",
  "project": "Factory: Solo Dev",
  "workflow": "standard",
  "thread": "https://... (optional T3 thread URL)"
}
```

- `run` is `planning` or `implementation`.
- `project` is the Linear project name of the Factory ticket at start. `workflow` is the project's Workflow at start (`standard` or `risk-based-review`). Neither changes when the ticket later moves or the project switches Workflow.
- `started_at` is the actual Run start. `at` is when the event was written.
- Replaying the same event keeps the stored one. A replay whose fields other than `at` differ is an error.
- Older attempt events without `run`, `started_at`, `project` or `workflow` are legacy. The reader ignores them for Run counts.

## Run finish: `events["finish:<id>"]`

Written once on every exit, after the receipt.

```json
{
  "kind": "finish",
  "attempt": "<id>",
  "at": "2026-12-04T15:42:10+00:00",
  "finished_at": "2026-12-04T15:42:00+00:00",
  "outcome": "succeeded",
  "links": [{"title": "Pull request", "url": "https://github.com/..."}]
}
```

- `outcome` is one of `succeeded`, `needs-human`, `blocked`, `handoff`, `replanned`, `failed`. Outcome is independent of measurement coverage.
- `links` is optional. Each link is already visible to the ticket's audience.
- A finish requires its attempt start. Replay keeps the stored finish.

## Receipt: `attempts[<id>]` in Workflow usage

```json
{
  "workflow": "standard",
  "provider": "claude",
  "expected": ["run", "plan 1", "plan review 1 claude"],
  "sessions": [
    {
      "id": "<sha256 of the session id>",
      "stage": "plan 1",
      "started_at": "...",
      "turns": [
        {"id": "msg_...", "at": "...", "fresh": 30, "cache_read": 60, "cache_write": 10, "output": 20}
      ]
    }
  ],
  "missing": ["Claude plan review 1 claude transcript is missing"],
  "gaps": [{"stage": "plan review 1 claude", "reason": "transcript missing"}]
}
```

- `expected` lists every token-producing stage the Run dispatched, as far as the Runner knows. A stage in `expected` was reached. The field is required on new receipts. A receipt without it is legacy, and its stage reach is unknown.
- `sessions[].turns[]` are the exact measurements. A turn's `id` is its opaque measurement identity (the Claude message id). The reader counts each turn id once per Run.
- `gaps` names known measurement gaps in structured form: `stage` is the affected stage label, or `null` for the whole Run (for example `Claude transcripts unavailable` or `Claude collection failed`). `missing` keeps the existing human-readable strings.
- A receipt with `expected: []`, no sessions and no gaps is a verified zero.
- Republishing a receipt for the same attempt replaces it. It never touches other attempts.
- `provider` is `claude` at launch.

## Stage labels and families

Stage labels are lower-case and scoped to an attempt. The reader groups them into families for the Workflow stage breakdown:

| Label pattern | Family |
| --- | --- |
| `run` | Run thread |
| `plan`, `plan <n>` | Plan |
| `revise`, `revise <n>` | Revise |
| `plan review <n> <seat>`, `round <n> <seat>` | Plan review |
| `implementation` | Implementation |
| `diff review <n> <seat>` | Diff review |
| `repair...` | Repair |
| `adjudication...` | Adjudication |
| `promotion` | Promotion |
| anything else | Other |

## Coverage qualification: project document `Token coverage`

```json
{
  "workflows": {
    "standard": {
      "cutoff": "2026-12-05T00:00:00Z",
      "evidence": ["https://linear.app/...planning Run", "https://linear.app/...implementation Run"],
      "suspended": [
        {"from": "2026-12-09T00:00:00Z", "to": null, "reason": "dispatch without a durable start on FACT-150"}
      ]
    }
  }
}
```

- A Workflow is qualified in a project when it has a `cutoff` and at least one `evidence` link. Coverage applies to Runs whose start is at or after the cutoff and outside every suspension. `to: null` means the suspension is still open.
- A project with no document, or a Workflow absent from it, is unqualified.

## Reader rules

- **Selection.** A Run belongs to a period when its `started_at` falls inside it. Project and Workflow come from the start event. A Run's measurements all count toward its start period, including turns after the period ends.
- **Input.** Input is `fresh + cache_read + cache_write`. Totals sum exact turns from every selected Run, whatever its coverage.
- **Duplicates.** A turn id seen twice in one Run counts once. A turn id claimed by two different Runs is conflicting attribution. The reader excludes it from both Runs and records a gap on each until it is resolved.
- **Run coverage.**
  - `complete`: finished, the receipt has `expected`, no gaps, and every expected stage has at least one measured turn. A verified zero is complete.
  - `partial`: finished, with some exact measurement and at least one gap (or a legacy receipt with turns).
  - `missing`: finished, with no exact measurement.
  - `in-progress`: no finish, the ticket's current Linear state is one of the Run kind's active states (Planning or Plan Review for planning, In Progress for implementation), the Run is the ticket's latest start, and it started less than 6 hours ago.
  - `finish-unconfirmed`: no finish and no evidence it is still active. Its exact measurements still count.
- **Stage reach in Run detail.** A stage with turns shows its counts. A stage in `expected` or in `gaps` without turns shows its gap. When a receipt is legacy or absent, the reader cannot establish which stages ran and shows them as **Unknown**.
- **Coverage claim.** Count coverage only over Runs inside a qualified Workflow's covered window. The response names the projects, Workflows and dates the counts represent, and lists what was left out and why (`unqualified`, `before-cutoff`, `suspended`). A receipt whose attempt has no start event suspends coverage for that ticket's project and Workflow on that day.
- **Approximate history.** Rounded `Usage:` lines on Factory comments are approximate evidence. The reader shows them with their source comment link and keeps them out of measured totals and Run counts.
