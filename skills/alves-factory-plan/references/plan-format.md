# Factory Plan format

A factory Plan is a `writing-plans` plan with factory frontmatter, a factory header, four extra sections, an Evidence block when the change is visual, and a revision log. Where this file and `writing-plans` disagree, this file wins.

## Overrides to `writing-plans`

- **Save to** `<work-dir>/PLAN.md`, never `docs/superpowers/plans/`.
- **Skip Execution Handoff.** No one reviews the Plan in this session and no execution method is chosen: the Council judges it and `alves-factory-implement` executes it.
- **Replace the header's "For agentic workers" line** with the one below; the plan names no `superpowers:` sub-skill.
- **Spec** in the header is `ticket.md`: the Plan argues from the Upstream ticket.
- **Skip "Announce at start"** and the **Context** line about `superpowers:using-git-worktrees`: the factory chooses the checkout.
- **Tests that pin before a change.** For a deletion, a move or a characterization task, the first test step may be a guard test that passes on the current code and must still pass after the change (state "Expected: PASS before and after"); "run it to see it fail" applies to tests of new behaviour.
- **Review Focus** lists the five input classes or failure modes most likely to hurt a user, each pinned by a test in the task that owns the code; it is the reviewers' checklist, so keep every line even once its test exists.
- **Contracts, not code** ([ADR 0017](../../../docs/factory/adr/0017-plans-specify-contracts-not-code.md)). This replaces `writing-plans`' **No Placeholders** list and its "repeat the code" rule. A task specifies:
  - the files it creates or changes, with the signatures and types it adds or changes;
  - each test by its name, with the behaviour it pins written as the assertions in prose ("returns `null` for an empty list", "retries 3 times, then throws `ExportError`");
  - the commands that verify it, with the expected result.

  Write exact code only where its exact text is the requirement: a regex, a migration, configuration, a public type's shape, user-facing copy, or a snippet whose shape a sentence would lose. "Follow the pattern of Task N" and "like `src/x.ts:40`" are fine, since tasks run in order and cited code exists. Still forbidden: TBD and TODO, "add appropriate error handling", "handle edge cases", or a test step with no named test and behaviour.
- **Size.** Aim for a Plan under about 30 KB. A Plan over that has usually spelled out code: cut it back to contracts before you finish.

## What the implementer does

`alves-factory-implement` executes the Plan unattended. Write tasks that fit how it works, or the Council will rightly flag them:

- It makes **one commit per task** in the repo's commit format, with `task <N>` in the header; it recognises finished tasks by that text, so never prescribe a commit subject without it.
- A task's commit holds only that task's **Files** block plus the tests it adds.
- No task opens a PR, pushes, waits for CI, or checks for a clean tree before its own commit: the run verifies the whole branch, opens the PR and runs CI after every task is done. Put a PR or CI expectation in **Requirements** or **Evidence**, not in a task step.
- It runs the repo's full checks once at the end. A task's own verification is the targeted test command.

## Frontmatter and header

```markdown
---
ticket: PROJ-123
base_commit: 690c018
revision: 0
risk_flags: []
blockers: []
---

# [Feature Name] Implementation Plan

> **For agentic workers:** implement with `alves-factory-implement`, task by task, test first. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** [one sentence]

**Architecture:** [2-3 sentences]

**Tech Stack:** [key technologies]

**Spec:** `ticket.md` (Upstream ticket PROJ-123)
```

- `ticket`: the Upstream ticket key.
- `base_commit`: the base commit from `ticket.md`; every file and line the Plan cites is at this commit.
- `revision`: `0` for the first Plan; each Revise increments it.
- `risk_flags`: policy flag ids the work carries (`data-migration`, `auth`, `public-contract`, `infrastructure`, `large-change`, `dependency`).
- `blockers`: each `{question, why_owner, evidence}`, per [ambiguity.md](ambiguity.md). Empty in a Plan ready for the Council.

## Sections

In this order: the `writing-plans` header, **Global Constraints** and **Review Focus**, then:

1. **Requirements**: a table mapping every requirement and acceptance criterion in `ticket.md` to the task(s) that deliver it, quoting the ticket's words.

   | Requirement (from ticket.md) | Task(s) |
   |---|---|
   | "Export retries up to 3 times" | 2, 3 |

2. **Approach**: the chosen approach in a paragraph, the alternatives considered and why each lost, or one line saying the change has one obvious shape.
3. The `writing-plans` **File Structure**.
4. The `writing-plans` **tasks**.
5. **Risks and rollback**: what could go wrong in production, how each risk is detected, and how the change is undone. A change that cannot be undone by a revert says what else it takes.
6. **Evidence**: only when a task changes something a user sees rendered (a page, a component, a story, a style); leave it out otherwise. It tells `alves-factory-implement` what to screenshot before and after the change, for the PR.

   **Start:** `yarn --cwd packages/ui storybook --port 6007`, ready at `http://127.0.0.1:6007`

   | Capture | Path | Viewport | Section | Setup | New |
   |---|---|---|---|---|---|
   | Plain and outline docs | `/iframe.html?id=components-button--docs&viewMode=docs` | 1280×800 | Subtle button → Disabled button | — | no |
   | Outline appearances | `/iframe.html?id=components-button--outline-appearances&viewMode=story` | 1280×800 | — | focus "Primary outline" | yes |

   - **Start**: the repo's own command that serves the app locally, and the localhost URL it is ready at. Every capture is a path on that server.
   - At most five captures: the pages a reviewer most needs to see. Viewport 1280×800, plus a 375-wide capture only when the ticket concerns mobile.
   - **Section**: on a long page, the headings that bound the part to shoot (`<from heading> → <first heading after it>`), or `—` for the full page. Pick bounds that exist both before and after, so the two shots compare.
   - **Setup**: what to do before the shot, in prose (focus a button, submit the form), or `—`.
   - **New**: `yes` when the page does not exist at `base_commit`, so it has no before.
7. **Out of scope**: work a reader might expect that this Plan deliberately leaves out, each with a reason.
8. **Known pre-existing**: behaviour the base commit already has, which this Plan neither causes nor makes worse (a race, an edge case, a missing guard near the change), one line each: what it is, where (`file:line` at `base_commit`), and why the Plan doesn't make it worse. They are for the owner to file separately, never tasks. Write "None found." when there are none.
9. **Revision log**: absent at revision 0; each Revise appends one line per Issue: `r<N> · <criterion> · fixed|declined · <reason>`. A `declined` line names its ground (`pre-existing`, `beyond the ticket` or `not a defect`) and cites the evidence (a `file:line`, a ticket quote or a Plan section), because the next round's seat judges the decline from that line alone.

## Blocked form

When Blockers remain after resolving ambiguity, `PLAN.md` holds only what the owner needs to answer them:

- the frontmatter, with `blockers` filled;
- the header's **Goal** line;
- **Context**: what you established in Discover, briefly, so the owner sees the questions in the light of the repo;
- **Approach**: the approach you would take, and how each Blocker's answer would change it.

No tasks: they wait for the answers. A Blocker found during a Revise keeps the existing tasks and adds the blockers to the frontmatter.

## UX acceptance for UX-origin work

A source ticket carrying `UX-CANDIDATE` provenance requires a UX acceptance section: Audit ticket and original run/package, selected finding identities, objective criterion ids/descriptions, intended role/start state, a reproducible changed-build recipe and evidence needed to establish each criterion. Recheck freshness before planning. Save the identical structured contract as `ux-acceptance-contract.json` for publication on the Factory ticket; see [factory UX integration](../../ux-validation/references/factory-integration.md#plan-and-revalidate-approved-ux-work). The ordinary Evidence block remains required for rendered changes and is a separate check.
