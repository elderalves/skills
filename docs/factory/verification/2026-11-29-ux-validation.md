# UX validation delivery verification

Implementation follows the owner's confirmed [Q1–Q24 design](../specs/2026-11-29-ux-validation.md). Code and workflow changes are implemented. Both publishers have live fixture proofs covering publication, native feedback, retry and fresh recovery. Factory candidate and promotion behavior was exercised with controlled service doubles, as described below.

## Implemented

- [UX validation workflow](../../../skills/ux-validation/SKILL.md): standalone HTML remains available; factory reviews add portable sealed records, raw independent reviews, original-evidence checksums, feedback/assessment history and recoverable packages.
- [Native publication](../../../skills/ux-validation/references/publication.md): deterministic highlighted PNGs and detail crops, native Notion report plans through connected tools, and a Confluence REST adapter. Read-back verifies expected report text, stable evidence references and actual downloaded bytes. Package retries produce stable checksums.
- [Factory integration](../../../skills/ux-validation/references/factory-integration.md): dedicated Audit tickets, shared Discovery scoring/capacity, bounded candidate filing, durable create-retry provenance, freshness checks, scoped acceptance and preserved owner waivers.
- Audit kind checks in direct implementation entry points, Upstream filing and Sweep's decision/apply paths. Implementation URL lookups exclude Audit tickets, so contextual upstream links cannot claim work or suppress triage. A real `linear.py get-work ALV-45` invocation rejected the Audit ticket without mutation.
- Explicit private `UX-SOURCE` records and `ux-source.json` export carry audit/run/finding identities into planning after public Upstream text removes Factory notes.
- Runtime project configuration now points Gerador de Escala to the supplied Notion parent and Empower Widgets to the supplied Confluence parent. Existing settings were preserved, with a pre-change configuration backup in the factory home. Credential references contain names, not credential values.

## Automated checks

362 tests passed across six suites: UX validation 40; factory run 136; factory review 23; Discovery 54; implementation 53; Sweep 56. Each suite ran in its own process using:

```sh
python -m unittest discover -s skills/<skill-name>/scripts -p 'test_*.py'
```

The UX suite requires Pillow from its `scripts/requirements.txt`; verification used an isolated Python environment. `git diff --check` also passed.

Behavioral checks cover original-evidence preservation, unsafe archive rejection, recovery, repeated/reverted comments, malformed feedback schemas, omitted discussions and paginated replies, candidate caps and ambiguous create recovery, project/destination matching, private planning provenance, missing original evidence, stale build acceptance, independent review requirements, partial Confluence feedback and Confluence Link-header pagination.

## Live Notion proof

Destination: the owner's [UX Audit parent](https://app.notion.com/p/427aa2a832788060adf0ed57dc16616d).

- [Baseline report](https://app.notion.com/p/427aa2a832788117a55ecf7c9a58107c): the fictional profile's Save action stayed disabled after editing its name; the task was blocked.
- [Changed-build report](https://app.notion.com/p/427aa2a83278814f8997dbc04fb304f4): Save became available, the new display name appeared and a save confirmation was visible. It links the baseline and identifies the original addressed finding.
- [Audit ticket ALV-45](https://linear.app/michaelalves/issue/ALV-45/ux-audit-change-display-name-from-alex-morgan-to-alex-rivera): retains separate run documents and recovery receipts. T3's issue-linking tool returned “Issues cannot be browsed for this project yet”; the Linear record itself was created and read successfully.

The browser attempt used an isolated agent-browser session after T3 preview reported unavailable. Two fresh independent reviewer agents examined the original walkthroughs/screenshots and agreed on baseline failure and changed-build acceptance.

Both native reports were fetched back. Annotated screenshots and crops were downloaded through fresh signed URLs and matched their expected checksums. Audit packages were downloaded and restored into fresh directories using only the supplied package and Linear record. The final revalidation package includes original-source verification and addressed/remaining/not-reassessed dispositions. A repeated archive operation produced identical bytes; recovered publication preparation returned `resume`. The parent contained exactly the baseline and changed report pages.

An inline proof comment was created on the baseline finding, fetched with its discussion anchor and normalized back to the original finding id. The Notion connection reported `suggested_edits_status: upgrade_required`; the importer retained comments/page text and recorded incomplete feedback coverage. Resolved-thread inclusion was requested, but a seeded resolved thread was not exercised.

The live walkthrough used the included proof-fixture source with fictional data, not the Gerador de Escala production application. Candidate creation, owner-selection semantics and PR promotion gating were exercised locally with controlled external-service doubles; no production implementation ticket was approved and no production PR was opened.

## Independent review

### Standards

One documented-standard P2 finding: unexpected Notion XML could be treated as complete empty feedback. Fixed with schema/count checks and explicit coverage gaps, with a regression test. One judgment-call duplication finding: repeated Audit-ticket registration. Fixed by sharing registration between pre-walkthrough start and post-seal registration.

### Spec

Three P2 findings were fixed: identifier-only read-back could accept truncated reports; hash-deduplicated A → B → A feedback could retain B; and revalidation omitted original finding dispositions. Regression checks now cover full native content/references, current feedback plus observation history, and explicit addressed/remaining/not-reassessed findings.

Additional integration checks preserved the newer-run pointer during older-run synchronization, required recovered original evidence for acceptance, and preserved private UX source data through planning. The pre-fix reports had Standards: one hard finding plus one possible smell, worst P2; Spec: three findings, worst P2. Those findings have fixes and passing regression checks.

## Live Confluence proof

Destination: the owner's [Empower Widgets UX Audit parent](https://gridxissues.atlassian.net/wiki/spaces/EN/pages/11978702983/UX+Audit).

- [Published fixture report](https://gridxissues.atlassian.net/wiki/spaces/EN/pages/11980210182): one native child page in Engineering (`EN`), with two rendered evidence images and downloadable audit-package attachments.
- [Audit ticket ALV-46](https://linear.app/michaelalves/issue/ALV-46/ux-audit-change-display-name-from-alex-morgan-to-alex-rivera): preserves the run association and recovery receipt. T3's issue-linking tool again returned “Issues cannot be browsed for this project yet”; the Linear record itself was created and recovered successfully.
- Audit `audit-4098b481ae1a4d1a95d86da1825e810f`, run `run-7c04c361146f404aaff32ab2700b8c8d`. This publisher test reuses the independently reviewed fictional profile capture from the Notion proof and states its original capture timestamp. It is not an audit of the Empower Widgets application.

Authentication succeeded against the supplied parent and its configured space. The credential values are stored outside the repository in the factory home's `.env`, restricted to the owner (`0600`). Configuration and audit packages retain only `GRIDX_CONFLUENCE_EMAIL` and `GRIDX_CONFLUENCE_API_TOKEN` references. No space/page access settings were changed.

Native storage content was read back and checked against every expected section, finding and evidence reference. Both screenshot attachments were downloaded and checksum-verified. Confluence's rendered view contained both images and the run identity. The package was downloaded, checksum-checked and restored into a fresh directory using the Linear receipt.

A finding-anchored inline comment, its reply and a report-level comment were created and retrieved. The root discussion was resolved and retrieved again; both finding association and resolution status were preserved. Complete feedback coverage was recorded for these three seeded records. The original finding ID occurs three times in the native text; the proof supplied the actual occurrence count to anchor the intended selection.

Repeated publication reused the same page. A fresh-directory recovery preserved original evidence hashes, raw reviewer files, all three feedback records and resolution status. Publishing from that recovered directory retained the same page ID, native inline-marker content, package checksum and attachment ID. Exact-title lookup returned one matching run page. Earlier package versions remain as immutable history; stable retries added none.

Final package checksum: `2fce0fd55cc5c45f682c8d17dba21a600b0a35fb47203f343e772235c337a08c`.

The live proof exposed two adapter details that were fixed and regression-checked: native page links require Confluence's `/wiki` prefix, and adding an inline discussion wraps selected text with `ac:inline-comment-marker` elements. Retry comparison now permits only those native wrappers while preserving them; actual report text/structure edits still fail safely. Preparation also corrected the native anchor field to `properties.inlineOriginalSelection` and made resolution-status coverage explicit. See the [official comment API](https://developer.atlassian.com/cloud/confluence/rest/v2/api-group-comment/).

## Verification limits

The live reports use fictional fixture data. No production app was audited, implementation candidate approved or production PR opened. Candidate filing, failed acceptance and promotion gating remain covered by controlled service doubles. Notion's suggested-edits coverage limitation and unseeded resolved-thread case remain disclosed above. Confluence's seeded resolved discussion and reply were exercised live.
