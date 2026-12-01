# Native report publication

Keep the analysis and evidence portable. The publisher owns native layout, upload receipts and report/finding mappings; the Factory tracker owns execution and authorization. Use [factory integration](factory-integration.md) for lifecycle and recovery.

## Native reading layout

Both destinations use layout version 2: **At a glance → Recommended next steps → Findings → Walkthrough → Supporting details**. Outcome and material coverage limitations precede technical metadata. Task outcome, finding counts and review coverage remain separate, including runs with no findings or incomplete access.

`native_report.py` owns the shared content tree and both native renderers. Nonempty finding categories follow the report-format order, with priority ordering and stable source-order ties within problem groups. Each finding presents the cited observation, **Why it matters**, the change/idea/strength, confidence and any material reviewer disagreement. Relevant detail crops sit directly beneath the explanation; labeled full-context screenshots stay in the walkthrough. Use actual evidence links rather than plain step numbers.

Use distinct section/category/finding heading sizes, bold labels, italic captions, category colors matching evidence highlights and labeled outcome/coverage callouts. Findings stay expanded in one reading column; walkthrough and run information collapse. Long reports add native contents navigation after the summary. The opening lists at most three next-step links; every finding remains available below. Page titles describe the task; run IDs, hashes and capture details stay in run information. Confluence adds a readable numeric suffix when a task title already belongs to another run.

Use supported native components. Confluence uses colored native table cells for callouts, avoiding legacy panel conversions. A platform limitation may use simpler native formatting while retaining reading order, text labels and associations. Record the exception. Missing required evidence or broken associations remains incomplete publication.

## Prepare deterministic assets

Install image dependencies in the runner's Python environment with `python -m pip install -r <scripts>/requirements.txt`. The core audit, HTML renderer and factory scripts otherwise use the standard library.

```sh
python <scripts>/audit.py check <run>
python <scripts>/render_evidence.py <run>
python <scripts>/publication.py prepare <run> --entry entry.json
```

The commands produce annotated PNGs and context crops in `derived/`, `evidence.json`, a native `report.md`, Confluence `report.storage.xml`, `publication-plan.json` and the resumable `publication.json`. Original evidence stays unchanged. Existing sealed reports remain readable by the offline HTML renderer.

Configuration on the resolved factory project:

```json
{"ux_audit":{"provider":"notion","account":"personal","parent_page":"page-uuid"}}
```

```json
{"ux_audit":{"provider":"confluence","account":"gridx","site":"https://company.atlassian.net","space_key":"EN","parent_page":"12345","auth":{"email_env":"COMPANY_CONFLUENCE_EMAIL","token_env":"COMPANY_CONFLUENCE_API_TOKEN"}}}
```

Confluence also accepts `space_id`. Credential fields name values read from the environment or the factory home's `.env`; store actual credentials outside project repositories. Resolve the named account and parent before writing and retain the destination's existing access settings. Missing configuration/auth leaves a local report and a visible setup gap.

## Notion connected-tools adapter

Prefer the connected Notion tools when available. Load its skill and the tool-required `notion://docs/notion-flavored-markdown-spec` before authoring native content. Use each tool's current schema; tool prefixes may vary by runner.

1. **Recover before creating.** Read `publication-plan.json` and `publication.json`. A complete receipt resumes its existing page. Otherwise search the readable plan title, fetch candidate pages in the configured parent and verify a unique exact `run_id` in their native content. The run ID lives in run information, not the title. Record a recovered page with `publication.py page <run> --id <id> --url <url>`. If creation previously returned an ambiguous error and no unique page is recoverable, retain `incomplete` and report the ambiguity; never blindly issue another create.
2. **Upload evidence.** For every planned asset not already attached, use `notion-create-file-upload` and send the file once to its returned URL with the exact returned headers and `file` multipart field. The scoped upload URL/headers are temporary; do not log or archive them. Store the returned `suggested_markdown` via `publication.py upload <run> --file <asset> --source <native-markdown>`. Supported single-part uploads are limited to 20 MiB; an oversized file is an explicit publication gap.
3. **Create once.** Before the create, run `publication.py intent <run>`; factory runs persist this checkpoint on Linear. Regenerate the native report with `prepare` so it contains the upload references. Use `notion-create-pages` with the configured `parent.page_id`, the plan's exact title in properties, and `report.md` as content. Record the returned page immediately. Open the created result with `notion-page-panel` when available.
4. **Read back, resolve navigation and verify files.** Fetch the saved page with discussion anchors. Keep the stable `notion-file-block://` references returned for its evidence, not expiring download URLs. Resolve them through `notion-get-file-download-urls`, download the bytes, and call `publication.py upload ... --source <stable-native-markdown> --download <downloaded-file>`. This checks each checksum. Record every finding's native heading selection and known block/discussion identity in `mappings.json`, then `publication.py anchors <run> --file mappings.json`. Include the actual native block `url` for each finding. Obtain links through the native page UI or observed native block identities; the connector's Markdown fetch does not provide a general block-ID lookup. Record walkthrough targets with `publication.py navigation <run> --file navigation.json`, using `{section_key: {"url": "https://...#actual-block-id", "block_id": "actual-block-id"}}`. Regenerate with `prepare`, then insert the now-resolved next-step and evidence links through targeted edits. Initial content can be created before navigation is known; layout-v2 verification cannot complete until all required links are present. Test that evidence links open their collapsed walkthrough targets.
5. **Attach the package.** Use `audit.py archive <run> <package.zip>` and retain its returned checksum. Upload the package, then insert its exact returned `<file>` Markdown in a targeted **Recoverable audit package** section. On retries, inspect the page for an already-attached package before adding it. Changed assessment/feedback history creates another immutable package version; preserve earlier evidence and discussions.
6. **Verify recovery.** Fetch the file block, resolve its stable reference to a fresh download URL and download the archive. Save `package-receipt.json` with `provider`, `page_id`, stable `reference` and `sha256`; retain no signed download URL. Save the fetched page text and mappings, then run:

   ```sh
   python <scripts>/publication.py verify <run> --content fetched-page.txt --download downloaded.zip --receipt package-receipt.json --mappings mappings.json
   ```

   Completion requires the actual downloaded package and verified evidence; an upload success response alone is insufficient. The factory checkpoint stores the recoverable receipt and all run associations in Linear. Test `factory_ux.py recover` in a fresh directory.

For feedback, capture native page text with discussions and all comment pages, including resolved threads. `notion_feedback.py` preserves prior observations and surfaces omitted threads, truncated replies and unavailable suggested edits. Add feedback-only assessment revisions through targeted native inserts; preserve the original text and discussion anchors. A new walkthrough publishes a new linked page.

## Confluence REST adapter

With the configured credential-reference environment available:

```sh
python <scripts>/confluence.py publish <run> --entry entry.json
python <scripts>/confluence.py feedback <run>
python <scripts>/confluence.py restyle <run> --entry entry.json
```

The adapter validates the parent's space, searches the exact run title before creation, checkpoints intent, uploads checksum-verified attachments, reads back native storage content and downloads/verifies the package. A changed report body is captured as feedback and requires reconciliation before an update; it is never silently replaced. Content-addressed package names retain history. Pagination and attachment URLs stay on the configured origin, and authorization is removed before following a cross-origin download redirect.

The supporting-details section has a visible download link to the verified package. Native attachment-version attributes are tolerated when updating that link. The archive retains a canonical body digest that omits package links and native comment wrappers; the raw body digest stays in the live receipt, preventing the package's own filename from changing its checksum on every retry.

## Restyle existing reports

Restyling preserves the original run, assessment, evidence, page identity and discussions. Capture the current page and full available comment state before edits. For Notion, make targeted replacements around comment-bearing blocks; retain the exact heading and discussion spans when changing them would detach discussion. For Confluence, use the explicit `restyle` command after recovering the current receipt. It retains exact comment-bearing finding headings, snapshots the prior body, checks concurrent edits and checkpoints the intended update before writing. Unmapped discussion blocks require a targeted native migration. Ordinary `publish` retries do not migrate legacy layouts or overwrite human edits.

Legacy headings retained for discussion preservation are allowed layout exceptions. New reports use the complete hierarchy. After a move, resolve actual destination block identities again: a recreated walkthrough block needs a new link even when its text is unchanged. Preserve earlier audit packages and attach a new immutable recovery package when mappings change. Read back comments, replies, resolution state and finding associations independently of navigation.

Inspect actual native pages at desktop and narrow widths, and exercise long, empty and incomplete examples. Record inaccessible native views and host limitations explicitly; API read-back or rendered HTML alone does not prove viewport readability. Notion's desktop public view may retain large native gutters at narrow CSS widths; page-width settings do not necessarily remove them.

Read feedback and append explained revisions with the original finding identifiers. Selected native text anchors comments to findings; screen highlights are evidence images rather than interactive drawing tools. Publication, comment/reply retrieval and recovery must be proved against the actual configured workspace before declaring this adapter delivered.

When creating an inline discussion, compute the selected text's actual occurrence count and use the intended occurrence index. Finding IDs can also appear in walkthrough captions and recommendations; selecting a unique full finding heading avoids that ambiguity. Retrieval maps `properties.inlineOriginalSelection` back to the finding and includes open, resolved, dangling and reopened threads. Native inline-marker wrappers survive retries; actual text or structure changes still require reconciliation.
