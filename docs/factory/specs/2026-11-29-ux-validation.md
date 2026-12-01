# UX validation in the factory

Design decisions settled in a grill-with-docs session on 2026-11-29 (Q1–Q24), followed by the owner's confirmation to implement. The code and workflow changes are implemented; [delivery verification](../verification/2026-11-29-ux-validation.md) records actual checks, both live publisher proofs and their verification limits.

Source: [shared conversation about replacing Figma UX reports](https://chatgpt.com/share/6b0c26bd-d1dc-83e9-a41a-584c2a6375e5), read with agent-browser. Vocabulary lives in [UX Validation](../../../skills/ux-validation/GLOSSARY.md); the record boundary is [ADR 0014](../adr/0014-publish-ux-reports-in-project-collaboration-tools.md).

Requested UX reviews become recoverable, native collaboration reports. Feedback can produce owner-selected implementation work followed by explicit revalidation. The factory keeps audit execution separate from implementation authorization and acceptance.

## Settled decisions

- **Q1 — Project collaboration destination.** Each project configures its report destination: Confluence for GridX and Notion for personal projects. Publish the UX report there and link it to the Factory ticket. Linear remains the factory's execution record. Findings and evidence use a portable format so the destination can change.
- **Q2 — Evidence and comments.** Generate numbered screenshot highlights and detail crops. People comment on the corresponding findings through the destination's native comments. New freehand annotations by reviewers are outside the first version's scope. Verify comment retrieval capabilities before specifying the complete feedback loop.
- **Q3 — First integration.** Support requested UX reviews and turn reviewed findings into factory work. The intended cycle is validate → publish → discuss → select work → implement → revalidate. A general mandatory UX gate before PR promotion is deferred.
- **Q4 — Work authorization.** UX findings enter the factory as Backlog candidates. The owner selects implementation work by moving a Factory ticket to Ready. Report comments provide context; a comment alone does not authorize implementation. This reuses the existing approval flow.
- **Q5 — Feedback retrieval.** Initially retrieve feedback on explicit request, such as reviewing an audit's feedback and proposing factory work. Scheduled synchronization is deferred until the complete loop works reliably.
- **Q6 — Evidence and assessment history.** Preserve the validation run's original findings and screenshots. Capture human comments and report edits separately for reconciliation. An assessment revision preserves the earlier assessment and explains what changed and why; see [ADR 0015](../adr/0015-preserve-validation-evidence-and-assessment-history.md).
- **Q7 — Review environment.** Requested reviews accept deployed, staging and local application URLs with authorized access and controlled test data. Record access limitations as coverage gaps. The factory's existing localhost screenshot rules remain specific to implementation evidence.
- **Q8 — Backlog volume.** Each request to propose factory work produces at most three actionable, deduplicated Backlog tickets. Group findings that require the same underlying change. Keep all findings in the report; strengths remain documented, and ideas become candidates when explicitly requested. Moving a ticket to Ready authorizes implementation.
- **Q9 — Recoverable audit package.** Retain a downloadable audit package with the published report in the project's configured destination, containing structured findings, original screenshots and assessment history. Linear records the package location and publication identifiers. A fresh runner must recover the audit after the original runner's temporary files are gone.
- **Q10 — Delivery order.** Prove the complete loop with Notion first, then add Confluence using the same report and evidence format. Confluence remains in scope; it needs a publishing adapter.
- **Q11 — Candidate ranking.** Reuse Discovery's independent Value score, Effort estimate and shared Backlog capacity for UX candidates. Retain UX Priority separately because it describes impact on the scoped user task. Keep the three-ticket per-request limit and share Discovery's existing ten-open-ticket cap.
- **Q12 — Scoped revalidation.** Each Plan originating from UX findings includes replaying the same user task against the changed build as an acceptance requirement. This closes the loop for selected UX work; a general UX gate for every factory PR remains deferred.
- **Q13 — Report scoring.** Retain the existing finding categories and P0–P3 priorities. Report task completion, specific findings and coverage gaps. Defer an overall numerical UX score until a repeatable rubric makes comparisons meaningful.
- **Q14 — Revalidation failure.** For approved UX work, a failed revalidation gets one scoped fix-and-replay attempt. Unresolved or unverifiable acceptance keeps the PR draft for the owner. Distinguish observed product failure from missing access or evidence and record the reason. A fix requiring new product scope goes back for replanning.
- **Q15 — Incomplete feedback.** Preserve previously retrieved feedback, disclose retrieval gaps and withhold candidates whose justification depends on missing context. Missing comments imply neither agreement, rejection nor resolution. Findings independently supported by available evidence may still be considered.
- **Q16 — Partial publication.** Retain completed local artifacts and record publication as incomplete when an upload fails. Resume the same audit and recover existing publication and ticket associations on retry. Publication is complete only after report read-back and verification that the audit package is retrievable.
- **Q17 — Audit tracking.** Each requested audit has a dedicated Audit ticket in the target project's Factory tracker, explicitly distinguished from implementation tickets. It holds publication and feedback history and links proposed implementation tickets. Exclude Audit tickets from implementation triggers and candidate capacity. An audit proposing zero implementation tickets is successful.
- **Q18 — Independent review.** Verified UX acceptance requires evidence for every approved criterion and completion of both existing independent reviewer lenses. Reports may be published with disclosed gaps. Missing review or unresolved disagreement affecting a criterion leaves it unverified.
- **Q19 — Freshness before planning.** Before planning selected UX work, recheck that the relevant problem still exists against the current product and record the tested build and conditions. Return uncertainty to the owner before implementation when the problem cannot be reproduced or checked.
- **Q20 — Owner override.** The owner's existing move to Team Review may waive failed or unverified UX acceptance for promotion. Preserve the actual acceptance result and record the waiver. Existing PR and CI checks still apply.
- **Q21 — Revalidation history.** Every new walkthrough, including revalidation, produces a new report linked to the original audit. Preserve the original report and discussions. The new run identifies addressed and remaining findings and any limits on comparability.
- **Q22 — Native report layout.** Both publishers use the same reading order: task and outcome → important findings → annotated walkthrough and detail crops → recommendations → assessment history. Each finding has a stable identifier and native document text explaining the observation, user impact and recommended change. The later [report-layout design](2026-11-29-ux-report-layout.md), confirmed through Q12, supersedes this initial reading order and specifies native formatting, evidence placement and discussion-preserving migration.
- **Q23 — Publication configuration.** Each project explicitly configures its destination account and parent page or space, using that location's existing access settings. Missing configuration or access preserves the local report and identifies the setup needed. Publish consistently in the configured project location.
- **Q24 — Delivery proof.** Each publisher is delivered only after publication, feedback retrieval, retry without duplicates and fresh-runner recovery have been demonstrated. Prove the full factory loop with a small test task in Notion first, including revalidation and failed-acceptance handling. Then verify the same publishing and feedback contract in Confluence.

## Current foundation

The [validator](../../../skills/ux-validation/SKILL.md) already produces structured JSON, walkthrough evidence, and offline HTML. The [factory](../../../skills/alves-factory-implement/SKILL.md) has a separate screenshot Evidence block and promotion policy. The decisions above extend those capabilities; they have not yet been implemented.

[Publication research](../research/ux-report-publication.md) records documented Confluence/Notion capabilities, feedback retrieval limits and the pre-implementation capability baseline. The delivery verification records subsequent workspace proofs.

## Design status

No product-policy branches remain open from this interview. The owner confirmed the complete design and authorized implementation. Notion and Confluence destination identifiers were subsequently supplied and configured; Confluence account access remains execution setup. Capability research does not establish access to a particular workspace.

## Delivery sequence

1. **Audit contract and factory separation.** Add the portable audit package and history model, publication mappings, configured destinations and Audit-ticket distinction. Enforce the audit/implementation boundary before any implementation entry point writes. Preserve the existing standalone validator and offline HTML capability.
2. **Evidence and Notion publication.** Generate annotated screenshot files and detail crops, publish the agreed native report with its audit package, and read back both. Persist enough remote identity to resume partial publication without duplicate pages or lost discussion anchors.
3. **Requested feedback and candidate intake.** Retrieve feedback with coverage information, retain prior snapshots, reconcile explained assessment revisions and propose grouped implementation candidates through existing Discovery scoring, deduplication, capacity and owner authorization.
4. **Scoped acceptance and Notion loop proof.** Add freshness checks and Plan-defined revalidation, preserve separate acceptance results and owner waivers, and run the agreed complete-loop proof against a small test task.
5. **Confluence adapter and proof.** Implement the Confluence publication/feedback adapter against the same portable contract and repeat its publication, retrieval, retry and recovery proof.

## Delivery acceptance checks

Implementation verification must demonstrate the following behavior in addition to the repo's required checks:

- Audit tickets never enter implementation through a status change, direct invocation, Sweep or owner promotion. An audit with zero candidates has a complete execution/publication record and consumes no candidate capacity.
- Reports show correct task outcomes, categories, priorities, screenshots, numbered highlights and crops. Native finding text and discussion mappings survive report ordering changes and publication retries.
- A fresh runner recovers original evidence, assessment history, publication mappings and candidate associations from durable records, without the original local work directory. Repeated publication and feedback requests do not duplicate reports or implementation tickets.
- Comment replies, resolved threads and omitted or inaccessible feedback are handled according to the chosen adapter's demonstrated capabilities. Missing context cannot silently authorize work or erase previous feedback.
- Candidate selection respects the per-request limit, shared open-Backlog capacity, existing rejection/history checks and independent scoring. Only the owner-authorized Ready transition starts implementation.
- Revalidation distinguishes met, unmet and unverifiable criteria against the changed build. Missing independent reviewers, material unresolved disagreement or missing criterion evidence cannot yield verified acceptance. Exercise the one-fix allowance, draft retention, scope escalation and recorded owner waiver.
- Actual workspace publication and recovery prove each adapter independently; a local mock alone does not satisfy Q24. Keep undemonstrated workspace capabilities visibly incomplete.

## Implementation consequences

These follow from the settled decisions and must be included in the implementation plan:

- Persist stable audit, run and finding identifiers and their destination mappings; positional array indices alone cannot identify a finding after reconciliation or reordering.
- Record capture time, known app build/revision, target environment, intended role, starting conditions and viewport so freshness checks and revalidation can explain comparability and its limits.
- Keep user-task outcome, publication state and scoped implementation acceptance separate. A successfully published report may document a blocked user task; successful task completion alone does not prove that an approved friction criterion was met.
- Guard every implementation entry point against Audit tickets before mutations, including direct invocations, event triggers, Sweep and owner promotion. A label without corresponding checks does not enforce the boundary; see [ADR 0016](../adr/0016-distinguish-audit-tickets-from-implementation-work.md).
- Count only proposed implementation candidates against shared Discovery capacity. Carry report/finding provenance into candidate deduplication and retry recovery.
- Distinguish product acceptance failure from unavailable proof. A known failing UX baseline is the behavior being investigated; existing red repository-baseline checks retain their current Blocked behavior.
