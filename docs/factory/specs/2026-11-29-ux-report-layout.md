# UX report layout

Design confirmed by the owner through Q12. This extends the native report layout in [UX validation Q22](2026-11-29-ux-validation.md). The publisher and both example reports are updated. The owner visually accepted both reports: “Both look good.” [Delivery verification](../verification/2026-11-29-ux-report-layout.md) records passed checks, native evidence and remaining viewport limitations.

## Settled decisions

- **Q1 — Fast decisions first.** A product or engineering reader should understand the task outcome, most important findings and recommended next steps within 30 seconds. Detailed evidence follows.
- **Q2 — Shared structure, native formatting.** Notion and Confluence share report structure, hierarchy and visual meaning. Each destination uses its own native formatting components.
- **Q3 — Future reports and both examples.** Improve the reusable publishing layout and apply the finished design to both linked test reports. They serve as acceptance examples.
- **Q4 — Reading order.** At a glance (task outcome, key finding counts, material coverage limitations) → Recommended next steps (short prioritized links to findings) → Findings → Walkthrough → Supporting details (run information, assessment history, downloadable audit package). Findings use nonempty groups in the existing report-format order: Needs to be Fixed, Needs Improvement, Ideas, Good! Problems are priority-ordered within their group.
- **Q5 — Finding layout.** Each finding presents what happened → why it matters → what to change, followed immediately by labeled supporting evidence. Place the relevant detail crop beside the explanation and link to the full screenshot in the walkthrough. Other sections link to the finding rather than repeating its full recommendation.
- **Q6 — Visual language.** Heading sizes distinguish sections, finding groups and individual findings. Bold emphasizes key labels and conclusions; italics serve short captions or secondary notes. Use red for fixes, amber for improvements, purple for ideas and green for strengths, consistent with evidence markers. Use callouts for outcome and significant coverage gaps. Body text stays neutral, with written labels accompanying color.
- **Q7 — Readable titles and compact metadata.** Page titles describe the task. UUIDs, build hashes, timestamps and reviewer details belong in a compact run-information section, preserving traceability without dominating the opening.
- **Q8 — Reading density and navigation.** Findings stay expanded in one reading column, with relevant crops directly beneath their explanations. Collapse the full walkthrough and technical details. Longer reports provide section navigation. The opening summary contains at most three next steps and links to the complete findings.
- **Q9 — Empty and incomplete reports.** Present task outcome, findings and review coverage distinctly. Completed does not imply friction-free. Zero findings with incomplete coverage must not read as an all-clear result. Material coverage limitations remain visible in the opening.
- **Q10 — Preserve existing discussions.** Update both examples in place while preserving comments and their finding associations. Where changing an existing block would detach discussion, retain that block as a documented layout exception.
- **Q11 — Acceptance.** Inspect both actual native pages at desktop and narrow widths. Check long, empty and incomplete report examples. Verify hierarchy, readable evidence, working navigation, visible audit-package links and preserved comments; successful publication alone is insufficient.

## Native fallback

**Q12 — Native fallback.** When a component cannot be rendered reliably through the destination's supported publishing interface, use a simpler native component that preserves reading order, labels, evidence and discussion associations. For example, an expanded section may replace an unsupported collapsible section. Record the layout exception; retain publication's existing incomplete state for missing required content, inaccessible evidence or broken associations. The owner confirmed this decision and the complete design.

## Concrete report outline

For the existing example, use a readable title such as **UX audit — Change display name**. The report opens with a labeled **Blocked** outcome explaining that Save profile remains disabled after entering a valid name. Category and priority remain **Needs to be Fixed · P0**, as assessed in the original run.

The reading sequence is:

1. **At a glance:** outcome and short explanation; finding counts; significant coverage limitations when present. Fixture/reused-evidence limitations remain explicit.
2. **Recommended next steps:** up to three concise action links. Link to full findings when additional actions exist. With no supported action, explain the result briefly rather than inventing a recommendation.
3. **Findings:** category groups, each with individual finding headings. The example finding explains the observed disabled save action, its impact and the existing recommended change. Include confidence and any material reviewer disagreement. Follow with a crop captioned **Detail**, plus a link to its **Full context** screenshot in the walkthrough. Existing IDs remain available for traceability and discussion mappings.
4. **Walkthrough:** actions and observed states in capture order, with labeled full-context screenshots and clips when captured. Keep the existing evidence associations.
5. **Supporting details:** compact run information, meaningful assessment history, and a clearly labeled downloadable audit package. Formatting-only changes preserve the original assessment and evidence.

Section navigation supplements this sequence for long reports. Section, category and finding headings use distinct levels. Evidence captions identify image roles; native components supply spacing and typography. Actual components and links must be verified in each destination.

## Native capability findings

The current connected Notion Markdown specification documents headings, callouts, colors, tables, columns, toggles, captions and table of contents. Its image syntax does not expose independent alt-text or pixel-size attributes. Use returned native block URLs for links and preserve discussion markers through targeted edits.

Confluence Cloud documents native [elements](https://support.atlassian.com/confluence-cloud/docs/insert-elements-into-a-page/), [layouts](https://support.atlassian.com/confluence-cloud/docs/create-and-manage-layouts/), [image controls](https://support.atlassian.com/confluence-cloud/docs/display-files-and-images/), [table of contents](https://support.atlassian.com/confluence-cloud/docs/insert-the-table-of-contents-macro/) and [anchors](https://support.atlassian.com/confluence-cloud/docs/insert-the-anchor-macro/). Storage-format recipes require actual Cloud rendering proof, particularly for panels and expand sections; [legacy macros have restrictions](https://support.atlassian.com/confluence-cloud/docs/learn-which-macros-are-being-removed/).

Existing publication/recovery proofs do not establish comment preservation across a layout migration. Navigation targets and discussion anchors need separate verification. The current Confluence adapter guards against substantive body changes; migration requires an explicit update path rather than bypassing that guard.

## Acceptance examples

- [Notion report](https://app.notion.com/p/michaelalves/UX-Audit-Change-display-name-from-Alex-Morgan-to-Alex-Rivera-run-744c93a8c4d34b8695f4140a7c999800-427aa2a832788117a55ecf7c9a58107c)
- [Confluence report](https://gridxissues.atlassian.net/wiki/spaces/EN/pages/11980210182/UX+Audit+Change+display+name+from+Alex+Morgan+to+Alex+Rivera+run-7c04c361146f404aaff32ab2700b8c8d)

Read-only inspection of both live pages found a long title containing the run ID, ten opening metadata paragraphs, flat H2 headings, one P0 finding, separated screenshots with unlabeled image roles, and a repeated recommendation. Notion includes the audit package in the page body; Confluence's body has no visible package link. Content and Confluence rendered HTML were inspected; native viewport appearance remains unverified.

## Design status

Q1–Q12 are settled and the interview is complete. Component selection and exact native markup are implementation choices to prove against the acceptance checks above.

Preservation of original evidence, assessment history and native discussions remains governed by [ADR 0015](../adr/0015-preserve-validation-evidence-and-assessment-history.md).
