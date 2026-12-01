# UX report publication and feedback

Read-only research on 2026-11-29 for the [UX validation design](../specs/2026-11-29-ux-validation.md). These are documented capabilities and implementation gaps, not a live workspace proof or additional accepted decisions.

The capability/gap descriptions below record the pre-implementation baseline. See [delivery verification](../verification/2026-11-29-ux-validation.md) for implemented behavior and actual workspace results.

## Publishing

Confluence Cloud supports native pages and screenshot attachments. Attachment upload uses its v1 multipart endpoint; replacing an attachment creates another version. Sources: [pages](https://developer.atlassian.com/cloud/confluence/rest/v2/api-group-page/), [attachments](https://developer.atlassian.com/cloud/confluence/rest/v1/api-group-content---attachments/).

Notion supports native blocks and uploaded images and files, including JSON attachments. Its upload lifecycle supports single-part uploads up to 20 MB and multipart uploads for larger files. Sources: [files guide](https://developers.notion.com/guides/data-apis/working-with-files-and-media.md), [upload lifecycle](https://developers.notion.com/reference/file-upload).

## Feedback retrieval

Confluence exposes inline comments, replies, resolution status and resolution metadata. Selected-text anchors carry an occurrence count/index; reads expose the original selection and inline marker reference. Unique finding headings are therefore a plausible anchor, subject to an edit-preservation proof. The inspected API does not establish screenshot-coordinate anchoring. Source: [comments](https://developer.atlassian.com/cloud/confluence/rest/v2/api-group-comment/).

Notion's public comment-list endpoint documents unresolved comments; its comments guide excludes resolved comments. The newer retrieve-by-ID reference does not establish whether resolved retrieval is possible. Sources: [list](https://developers.notion.com/reference/list-comments.md), [guide](https://developers.notion.com/guides/data-apis/working-with-comments.md), [retrieve](https://developers.notion.com/reference/retrieve-comment.md).

The connected Notion tools advertise stronger coverage: resolved discussions, replies with pagination, and matching discussion anchors in fetched content. Official MCP documentation also describes resolved-thread retrieval. Treat public API and connected tools as distinct adapter capabilities. Source: [MCP discussion tools](https://developers.notion.com/guides/mcp/tools-comments-reference.md).

Notion's create-comment endpoint permits page, whole-block and existing-discussion targets; selected-text anchors remain unsupported there. This differs from the general guide's broader statement about new discussions and needs a proof against the chosen adapter. Source: [create comment](https://developers.notion.com/reference/create-a-comment.md).

Deleted-comment events contain identifiers rather than deleted text; historical reconstruction requires previously retained feedback. Source: [deletion event](https://developers.notion.com/reference/webhooks/comment-deleted).

## Identity and factory reuse

Notion block and discussion identifiers can map findings to published content, but replacing blocks may change that mapping. Confluence supplies page/comment identifiers and inline markers. The settled design requires stable finding identifiers with separate destination mappings and a new linked report for each new walkthrough. Sources: [Notion blocks](https://developers.notion.com/reference/block.md), [comment object](https://developers.notion.com/reference/comment-object.md), Confluence comments above.

The existing [Discovery flow](../specs/2026-11-27-discovery.md) provides Backlog → Ready approval and rejection history. [Discovery](../../../skills/alves-factory-discover/SKILL.md) checks Factory tickets across statuses, owner comments and open Upstream tickets for duplicates. Its [candidate schema](../../../skills/alves-factory-discover/references/candidate-schema.md) has no explicit UX capture revision, capture time or stale-evidence rule. Its [filing implementation](../../../skills/alves-factory-discover/scripts/discovery.py) acknowledges a duplicate window after a successful create with failed read-back. Reuse therefore needs decisions about durable finding identity, freshness and retry recovery.

## Available delivery surface

The [factory project configuration](../../../skills/alves-factory-run/references/config.md) has no publication destination or credential-reference model yet. [Jira integration](../../../skills/alves-factory-run/references/trackers.md) uses `acli` for work items, separately from report publication. On this runner, `acli confluence page --help` advertises only viewing; the required Confluence write/attachment/comment adapter is not already available. Connected Notion tools advertise those publishing and feedback operations, subject to workspace permission proof. Credential values were not inspected.

The [validator format](../../../skills/ux-validation/references/report-format.md) has no structured capture time, app revision, environment identity, stable run/finding identifiers, remote recovery manifest or assessment history. Its [renderer](../../../skills/ux-validation/scripts/render_report.py) draws HTML markers but does not generate annotated image files or detail crops. These are implementation gaps, not capabilities supplied by choosing a publishing platform.

UX Priority measures impact on the scoped user task. Discovery's Value score also considers reach, engineering, evidence and urgency, with a separate Effort estimate and independent scorer; the two rankings are not interchangeable. Discovery's three-new/ten-open defaults count `discovered` tickets, so a separate UX label would bypass its existing room calculation. These facts informed Q11's accepted reuse of Discovery ranking and shared capacity; UX Priority remains separate.

Q10 accepted the recommended delivery order: prove the complete requested-review loop with Notion first, then implement Confluence using the same portable contract. Confluence needs a new publishing adapter; its workspace access remains unproven.

## Audit tracking and acceptance constraints

Current [webhooks](../t3-wiring.md) filter by project and implementation status, with no audit-kind exclusion. [Sweep](../../../skills/alves-factory-sweep/scripts/sweep.py) also uses those statuses and interprets tickets without an Upstream link in Native projects as implementation work. A label alone cannot isolate a requested audit. Q17 chose a dedicated audit kind excluded at all implementation entry points over a separate unconfigured tracking project. The audit record itself does not consume the `discovered` Backlog allowance; only extracted implementation candidates do.

The [report format](../../../skills/ux-validation/references/report-format.md) distinguishes a task blocked by a product issue from a task not tested because access or prerequisites were unavailable. A completed task can still fail a scoped acceptance criterion. The [reviewer contract](../../../skills/ux-validation/references/reviewer-briefs.md) permits publishing reports with disclosed independent-review gaps; that does not establish implementation acceptance. The [ready check](../../../skills/alves-factory-implement/references/ready-check.md) already treats missing independent diff review as a reason to retain a draft.

[Owner promotion](../../../skills/alves-factory-implement/SKILL.md) currently bypasses the ready check while still checking the open PR and CI state. Q20 retained this override for failed or unverifiable scoped UX acceptance, preserving the actual result and recording the owner's waiver.

## Proof still required

- Actual permissions in each intended workspace.
- Readable native layout, screenshots, numbered highlights and crops.
- Finding-to-comment mapping after human edits and publishing retries.
- Complete reply and resolved-thread retrieval through the chosen adapter.
- Distinguishing deleted feedback from lost access or partial retrieval.

No reports, comments or tickets were published during this research.
