# Factory UX integration

The [design](../../../docs/factory/specs/2026-11-29-ux-validation.md) defines the policy. Commands below use this skill's `scripts/` as `<scripts>` and a unique run directory as `<run>`. Resolve placeholders before executing.

## Start a requested audit

1. Resolve the factory project using `alves-factory-run/scripts/project.py --linear-project <name>`. Save its output as `entry.json`. Use its configured `ux_audit` destination; account and parent location are explicit. A missing destination preserves the local review and is setup to complete, not a product finding.
2. Save `scope.json` with the existing report scope (`url`, `section`, `user`, `task`). Save initial context with `project`, `environment`, `role`, `starting_conditions`, `build` (known revision or null), and `lead_agent_id` (the actual lead identity). Record capture viewport on each walkthrough step. Revalidation context additionally carries the original `audit_id` and `previous_run_id`.
3. Register the requested run **before browser work**:

   ```sh
   python <scripts>/factory_ux.py start <run> --scope scope.json --context context-input.json --entry entry.json --team <linear_team>
   ```

   This writes `<run>/context.json`, freezes the generated audit/run identities and creates or recovers the dedicated Audit ticket. Its `factory:ux-audit` label and persistent description marker identify the kind. Audit progress lives in its request/run documents; implementation statuses do not authorize work on an Audit ticket. Only separate candidate tickets carry `discovered` and consume candidate capacity.
4. Run the normal walkthrough and both independent reviewers. Persist raw reviews under `reviews/task-friction.json` and `reviews/heuristics.json`: each includes its actual `agent_id`, terminal `status`, findings and, when applicable, approved criterion verdicts. The lead reconciles findings without erasing material disagreement.
5. Seal the completed report and checkpoint its execution record:

   ```sh
   python <scripts>/audit.py seal <run>/report.json --context <run>/context.json
   python <scripts>/factory_ux.py begin <run> --entry entry.json --team <linear_team>
   ```

   Sealing preserves the original assessment and media checksums. Later captures use a new run; human corrections use feedback snapshots and assessment revisions. Render the offline HTML, then follow [publication](publication.md). `factory_ux.py sync <run>` persists publication and candidate associations in Linear. Each run has its own `Audit run <run_id>` document; `Audit manifest` points to the latest run.

## Recover and retrieve feedback on request

Read the Audit ticket's manifest (or the selected earlier run document), fetch its configured report and resolve the package's stable file reference to a fresh download URL. Download it without copying expiring URLs into durable records. Recover into an empty directory:

```sh
python <scripts>/factory_ux.py recover --ticket <audit-ticket> --package downloaded.zip --out <new-run-dir> [--run-id <earlier-run>]
```

Recovery verifies package and file checksums and restores publication, candidate and acceptance records from Linear. It needs neither the original runner nor its work directory.

For Notion, fetch the page with discussion anchors and retrieve comments with `include_resolved: true`. Follow every omitted discussion and pagination cursor. Save the raw tool responses and normalize them:

```sh
python <scripts>/notion_feedback.py <run> --page page.json --comments comments.json [--comments another-page.json]
```

For Confluence, use `python <scripts>/confluence.py feedback <run>`. Preserve prior comments when later retrieval is partial, a thread disappears or access is lost. Record unresolved coverage gaps. A missing comment is never approval, rejection or evidence that product work was completed.

Capture a justified changed assessment with `audit.py revise <run> revision.json`, where the input is `{"reason":"...","changes":[{"finding_id":"...","assessment":{"priority":"P2","why":"..."}}]}`. Append the explained change to the existing report's history using a targeted native edit; preserve its discussions. Refresh its audit package and manifest after a changed history. An assessment revision is not a new walkthrough.

## Propose implementation candidates

On an explicit request to propose factory work:

1. Recover the audit, retrieve feedback and inspect **all** existing project Factory tickets and owner comments plus open Upstream tickets using Discovery's existing deduplication procedure. Respect canceled work and require new regression evidence for completed work. Group findings requiring the same underlying change. Strengths stay in the report; ideas require explicit selection.
2. Prepare an intake request in a separate work directory:

   ```sh
   python <scripts>/factory_ux.py prepare-candidates <run> --config <factory-home>/projects.json --project <name> --model <lead-model> --out <request-dir>
   ```

   This reuses Discovery's configured scorer, policy and capacity without enabling its schedule. Jira/GitHub projects retain their existing `upstream.file` opt-in. The scorer must be independent according to Discovery's model policy; missing access/model remains a setup gap, not an invented score.
3. Write Discovery-format `candidates.json` and obtain separate independent `scores/<id>.json` using Discovery's scorer brief. Each candidate additionally carries `finding_ids` and `requires_feedback` (true by default). Set the latter false only when available walkthrough evidence independently supports the candidate; explain that basis in its evidence. A hypothesis-based proposal requires explicit owner selection recorded as `hypothesis_selected: true`. Each idea requires `--include-ideas` from the owner's request.
4. File with `factory_ux.py file-candidates <run> <request-dir> [--include-ideas]`. It validates scores and source finding identities, rechecks the shared capacity, and files at most three new tickets per request and ten open `discovered` Backlog tickets across both sources. Stable audit/finding/request provenance recovers creates whose read-back failed. Keep nonselected findings in the report. Never move candidates to Ready on the basis of report comments.

The owner's Backlog → Ready transition starts the ordinary planning flow. Candidate provenance stays under Factory notes; internal factory links and scoring stay out of Upstream descriptions.

## Plan and revalidate approved UX work

For a candidate carrying `UX-CANDIDATE` provenance, the planning orchestrator exports `ux-source.json` with `factory_ux.py source --ticket <candidate> --out <work-dir>/ux-source.json`. The planner reads it alongside public `ticket.md`; the public ticket body intentionally omits Factory notes.

Then:

1. Recover the original audit and recheck the selected findings against the current product before planning. Each new walkthrough gets its own run and linked report. Capture `freshness.json` using `audit.py freshness <source-run> <current-run> --checks checks.json`; checks list original `finding_id`, `status` (`present`, `absent`, `unverified`), current step ids and observation. Unknown build or absent/unverified findings return `needs-owner`; do not implement stale assumptions.
2. The Plan includes a **UX acceptance** section naming the source Audit ticket/run/package, selected finding ids, reproducible starting conditions, changed-build startup/access recipe and objective criterion ids. Save its exact contract as `ux-acceptance-contract.json` and a Factory-ticket document titled `UX acceptance`. Shape: `{"audit_id":"...","source_run_id":"...","criteria":[{"id":"...","finding_ids":["..."],"description":"..."}]}`. Requirements and task Files include the tests/code needed to satisfy it; the general Evidence block stays separate.
3. The implementer restores that approved contract and replays the task against the changed branch, recording its actual `git rev-parse HEAD` as context `build`. Both independent UX reviewers evaluate every approved criterion against the new evidence. The lead writes `observations.json`: `run_id`, `comparable` (with limits in the report), `fix_attempts` (0 or 1), and `criteria: {id: {status: "met" | "unmet" | "unverified", steps: ["step-001"], observation: "..."}}`.
4. Run `audit.py accept <run> --contract ux-acceptance-contract.json --observations observations.json --source-run <recovered-original-run> --out acceptance.json`. It verifies the recovered original evidence, criterion evidence, build availability and independent review agreement, and records addressed, remaining and not-reassessed source findings. Copy its result into implementation `verification.json` as `ux_acceptance`. A failed result gets one in-scope fix and a new replay; unresolved or unverified acceptance retains a draft. A change to the product scope returns for replanning. Existing failing repository-baseline checks retain their Blocked behavior.
5. Pass `--ux-contract <approved-contract> --head <current-head>` to the ready check for UX-origin work. Revalidate again after a later commit changes HEAD; a previously passing result for another build cannot promote it. Other tickets retain the existing ready policy.
6. Run `publication.py link-source <run> --receipt <original-publication.json>` before preparing the new report. Publish the new revalidation report linked to the original audit, preserving both reports and discussions. Record an owner's Team Review promotion as a waiver when acceptance is not verified; preserve the real result rather than changing it to pass. Existing PR/CI checks still apply.
