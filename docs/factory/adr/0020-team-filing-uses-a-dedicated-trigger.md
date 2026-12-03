# Team filing uses a dedicated trigger and terminal status

**ADR 0009** rejected a separate upstream-filing status because every approved Discovered ticket was headed straight into planning, so the planning run could file it after its claim. That assumption no longer holds when the owner wants to file a Factory ticket (whether discovered or written by hand) on the project's **Upstream tracker** for someone else on the team to pick up, with no factory planning or implementation. So **Team filing** gets its own trigger status (**Up Next (Team)**) and terminal completed status (**Sent to Team**), run by a dedicated lightweight skill (`alves-factory-file`) via a Linear webhook in one shared `freshSession` thread in the `alves-factory` T3 project with no repo worktree. It files the Upstream ticket **unassigned** using the same idempotent public-part extraction as ADR 0009 (keeping `Found by automated analysis.` only on `discovered` tickets), renames and links the Factory ticket, posts `## Filed upstream`, and moves it to **Sent to Team** (or **Blocked** on failure). This amends ADR 0009: factory-owned work entering **Ready** still files inline before planning, while team-delegated work uses this filing-only path.

## Considered Options

- **Sweep-only filing (no webhook or task):** rejected because it adds up to 30 minutes of latency and breaks the Sweep's guardrail that it never writes to Upstream trackers.
- **Single status (stay in `Up Next (Team)` after filing):** rejected because the board cannot distinguish waiting tickets from already-filed ones at a glance, and Sweep would have to inspect comments rather than status to detect dropped webhooks.
- **Intermediate `Filing` status:** rejected because filing takes a few seconds, T3 webhooks already dedupe and coalesce per ticket, and `upstream.py` is idempotent through its `## Filing upstream` intent comment.
- **Reusing `Ready` with a label:** rejected because `Ready` always starts a planning run in a repo worktree, whereas Team filing requires neither a worktree nor a planner.

## Consequences

- A ticket in **Sent to Team** stays on the Linear record with its Upstream link, so Discovery will not re-propose it.
- If the Upstream ticket is later assigned back to the owner, **Triage** (`alves-factory-triage`) and **Sweep** (`alves-factory-sweep`) treat a Factory ticket in **Sent to Team** as eligible to reopen rather than exiting on `find-by-url`, moving that same Factory ticket to **Ready** (`work`) or **Backlog** (`unsure`) without filing a duplicate.
- Sweep monitors **Up Next (Team)** for unlinked non-Audit tickets in entries with `upstream.file`, retriggering dropped webhooks via `Backlog` after the dropped-trigger limit and blocking if the trigger still does not fire.
