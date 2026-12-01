# UX report layout delivery

The [confirmed layout design](../specs/2026-11-29-ux-report-layout.md) is implemented in the reusable native publisher and applied in place to both supplied reports. The owner reviewed both reports and accepted their presentation: “Both look good.” Independent native viewport verification remains partial: Notion was inspected at desktop and narrow widths; Confluence's preview browser requires sign-in.

## Implementation and automated checks

`native_report.py` produces a shared content tree and destination-specific markup. It moves outcome and coverage ahead of metadata, groups findings, pairs detail crops with findings, labels full-context evidence, uses distinct headings and category colors, adds native disclosure/navigation, and exposes the audit package. The receipt verifier requires resolved Notion block links and Confluence navigation/package links before completing layout-v2 publication.

Confluence has an explicit `restyle` path that preserves exact comment-bearing finding headings and the human-edit guard. Page titles use readable text and numeric collision suffixes. Canonical receipt hashes omit the package's own link; Cloud attachment-version attributes are tolerated. Earlier packages remain immutable attachments.

The command below passed **51 tests**:

```sh
/tmp/alves-ux-validation-venv/bin/python -m unittest discover -s skills/ux-validation/scripts -p 'test_*.py'
```

The tests cover mixed category order, stable priority ties, the three-action summary limit, long-report navigation, zero findings, incomplete review/access, missing detail crops, native escaping, required block links, discussion-preserving restyling, human-edit protection, native attachment serialization, package retry stability and fresh recovery. Long, empty and incomplete examples were checked as local structured/native-markup fixtures; their viewport appearance was not separately proved in hosted sample pages. `git diff --check` passed.

## Notion report

[Updated report](https://app.notion.com/p/427aa2a832788117a55ecf7c9a58107c) retains page `427aa2a8-3278-8117-a55e-cf7c9a58107c`. Targeted edits left the original finding heading, block `427aa2a8-3278-8178-b8bf-e44156507b66`, and discussion untouched. Full available comment read-back matched the before-state exactly. Suggested-edit discovery remains unavailable under the connected plan; no new resolved-thread proof is claimed.

The next-step link was clicked and brought the existing finding into view. Moving the walkthrough recreated its step block; the full-context link was corrected to the observed new block `428aa2a8-3278-816c-85b6-eb86981b5971`. Following it opened the collapsed walkthrough and showed the intended step. Both published images were downloaded and checksum-verified. The new recovery package was downloaded, verified and restored into a fresh directory, where its publication mappings passed read-back verification. The original package remains linked and its downloaded bytes match the earlier receipt.

Current package checksum: `a489c9455506bfb70b2d4767148053a4f03f158408c149ffc75d874ac27b3261`.

The page was inspected in the actual public native view at 1280×800 and 390×844 CSS pixels. [Desktop opening](assets/ux-report-layout-notion-desktop.png) and [finding/evidence](assets/ux-report-layout-notion-finding.png) show the new hierarchy, native colors, labels, priority badge and adjacent crop. The old H2 finding heading remains as the approved discussion-preservation exception; new reports use the full section/category/finding hierarchy.

The [narrow view](assets/ux-report-layout-notion-narrow.png) exposed fixed native side gutters: the viewport was 390px wide with no document-level horizontal overflow, but the content column was about 183px and the callout's inner text narrower still. Changing the page-width setting did not remove these host gutters, so it was reverted. This is a known readability limitation of the tested public desktop-browser view. CSS resizing does not emulate the Notion mobile app or a mobile user agent.

## Confluence report

[Updated report](https://gridxissues.atlassian.net/wiki/spaces/EN/pages/11980210182) retains page `11980210182`. The final verified page version was **9**. The inline marker and original finding heading remain intact. All three seeded feedback records retained their IDs, bodies, resolution states and finding associations, including the resolved root discussion, its reply and the page comment.

Authenticated read-back of Confluence's native Cloud `body.view` showed both evidence images, category styling, colored callout cells and expandable sections, with no unknown-macro/render errors. Both generated navigation targets existed in the rendered HTML. The body contains exactly one current package download link. Images and package bytes passed checksums. Repeated publication and fresh-directory recovery reused the same page and package checksum.

Current package checksum: `b797846cf83d0c48a725744786b42cb94f352ba72f36ae7e5de8a55dd3284d86`.

The preview browser redirected to Atlassian sign-in. Authenticated REST access was available, but desktop/narrow native viewport rendering, interactive expand behavior and actual image scaling in that browser remain unverified. Native HTML read-back establishes component output and anchor targets, not those viewport properties.

## Acceptance and verification limits

The owner's visual approval completes layout acceptance for both reports as reviewed. The owner did not specify review viewport dimensions. Independent desktop/narrow browser inspection of Confluence remains unverified, alongside Notion's narrow public-view gutters and the local-only scope of variant coverage. Human approval does not establish those additional checks.
