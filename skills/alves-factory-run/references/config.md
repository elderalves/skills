# Factory config

The owner's factory config lives outside every project repo, in `~/.alves-factory/`. Client repos carry no factory config.

## Factory home

The factory home is `~/.alves-factory/`, or the directory named by the `ALVES_FACTORY_HOME` environment variable when it is set (`scripts/factory_home.py`). Every `~/.alves-factory/` path in the factory's skills means this directory. It holds the config (`projects.json`, the optional `policy.json`, `policies/` and `.env`) and the run state (`runs/`, `triage/`, `sweep/`). Nothing falls back to the old `~/.factory/`, which belongs to Factory's Droid CLI ([ADR 0005](../../../docs/factory/adr/0005-factory-home-is-alves-factory.md)): a missing config stops the script with exit `2`, naming the path it tried.

## `~/.alves-factory/projects.json`

Maps an Upstream ticket to the project the factory works in. Example: [projects.example.json](../assets/projects.example.json).

```json
{
  "linear_team": "Alves",
  "organizations": {
    "<slug>": { "name": "Display Name" }
  },
  "projects": [
    {
      "organization": "<slug>",
      "matches": ["PROJ-"],
      "repo": "~/Projects/acme/repos/proj",
      "base_branch": "main",
      "upstream": { "type": "jira", "site": "example.atlassian.net" },
      "linear_project": "Proj",
      "policy": "~/.alves-factory/policies/proj.json"
    }
  ]
}
```

- `linear_team`: the Factory tracker team whose statuses match [linear-record.md](linear-record.md).
- `council`: optional shared Council seats for every project. See **Council targets** below.
- `councils`: optional named Councils that project entries refer to by name. See **Council targets** below.
- `design_council`, `design_councils`: the same for the design Council. See **Design** below.
- `planner`: optional shared Planner seats for every project. See **Planner seats** below.
- `planners`: optional named Planner seats that project entries refer to by name. See **Planner seats** below.
- `organizations`: the Organizations table, keyed by slug, holding each Organization's display `name` and inheritable `defaults`.
- `projects`: tried in order; the first with a `matches[]` entry that is a prefix of the Upstream reference selects that Match rule. Sibling entries within one Organization may share one Match rule when one Upstream tracker feeds several repos (a Jira project covering several apps): see **One prefix, several repos** below. A Match rule never spans two Organizations.
  - `organization`: the slug of the one Organization the Project belongs to. Moving a Project between Organizations switches its inherited defaults.
  - `matches`: the Project's Match rules (`string[]`, External only): a Jira key prefix (`PROJ-`) or `github:<owner>/<repo>#` for GitHub Issues. A Native Project (`upstream.type: "linear"`) omits `matches` and never matches by prefix.
  - `repo`: path of the project checkout on the runner: absolute, or starting with `~/` for the home directory, so one `projects.json` serves Windows, Linux and macOS. Keep checkouts at `~/Projects/<organization>/repos/<name>` on every machine (on Windows a junction from `~/Projects` to another drive or folder works).
  - `base_branch`: the branch implementation branches start from and PRs target.
  - `upstream.type`: `jira`, `github` or `linear` (Native tickets), per [trackers.md](trackers.md); `upstream.site` is the Jira site, which `acli` must be signed in to.
  - `upstream.delivered_statuses`: optional; the Jira statuses that mean the work is already delivered, so planning stops (default `["Ready For Deploy", "Done"]`, compared ignoring case). A closed GitHub issue, and a ticket that links a PR merged into `base_branch`, count as delivered too.
  - `upstream.file`: an object, which may be `{}`; the owner's opt-in to filing approved Discovered tickets on this Upstream tracker ([trackers.md](trackers.md), **Filing a Discovered ticket**). A `jira` or `github` entry needs it to run Discovery (see **Discovery** below); a Native entry files nothing upstream and leaves it out. Jira reads `project_key` (default: `matches[0]` without its trailing `-`; explicitly required when the Project holds several Match rules), `issue_type` (default `Task`) and `labels` (a list, default none); GitHub needs no fields and files in the entry's repo. **The Jira project's default assignee must be Unassigned for filing:** `acli` cannot create a ticket unassigned, and a default assignee who is the owner fires the "assigned" rule before the Factory ticket is linked. A run that finds a default assignee on a new ticket reports it as `default_assignee`.
  - `linear_project`: the Linear project the factory files this entry's Factory tickets in (`linear.py create --project`), so per-project T3 triggers see them. Every Project sets it, Native included; a Native Project omits `matches` instead of naming a Match rule.
  - `policy`: optional project policy override, layered over the owner's.
  - `workflow`: optional, `standard` (the default: every Plan gets a Council round) or `risk-based-review` (a Plan with no Risk flags skips it). [Workflows](workflows.md)
  - `github_account`: optional; the gh account that can reach the repo. See **GitHub account** below.
  - `pr_ready`: optional; `draft` (the default) leaves every PR a draft until the owner promotes it, and `auto` lets the implementation run promote it when the ready check passes ([ready-check.md](../../alves-factory-implement/references/ready-check.md)). Only this switch is per project: the ready check's conditions are fixed.
  - `council`: optional; this project's Council seats, as the name of an entry in `councils` or an inline object.
  - `planner`: optional; this project's Planner seats, as the name of an entry in `planners` or an inline object.
  - `discovery`: optional; an object, which may be `{}`, that turns on the daily Discovery pass for this entry. See **Discovery** below.
  - `design`: optional; the entry's design work: its Factory Figma file, Figma server and design Council. See **Design** below.
  - `ux_audit`: optional; the requested UX review's project publishing destination. `provider` is `notion` or `confluence`; `account` names the intended account; `parent_page` is explicit. Confluence additionally needs `site`, `space_id` or `space_key`, and `auth` credential-reference names. See [native UX publication](../../ux-validation/references/publication.md). This enables requested audit publishing, not scheduled reviews or a general PR UX gate.

## Discovery

An entry with a `discovery` object runs a daily Discovery pass (`alves-factory-discover`, Task F in the [T3 wiring](../../../docs/factory/t3-wiring.md)) that files the best few improvements it finds as Discovered tickets in Backlog of the entry's Linear project. An entry without one never runs Discovery. Every field is optional:

| Field | Meaning |
|---|---|
| `lenses` | A non-empty list of Lens names, replacing the policy's list. The pass's Lens is `lenses[date.toordinal() % len(lenses)]`. |
| `max_new` | The most Discovered tickets one pass files; a non-negative integer, default `3`. |
| `max_open` | The most Discovered tickets left in Backlog; a non-negative integer, default `10`. A pass files at most `max(0, min(max_new, max_open - open))`, where `open` counts the Backlog tickets labelled `discovered`, and stops before looking when that is `0`. |
| `scorer` | `{"target": {...}}` and nothing else: the seat that scores every candidate, a `target` with `providerInstanceId`, `model` and optional `options`, as in **Council targets**. Default: the entry's resolved Council `testing-risk` seat. A scorer of the same model as the Discovery agent (compared as the model floor compares them) is a config error. |
| `policy` | A path, or a list of paths, of Discovery policy files, each deep-merged in order over the [bundled Discovery policy](../../alves-factory-discover/assets/default-policy.json): `weights` (exactly impact, engineering, reach, evidence and urgency), `bands` (`high` ≥ `medium` ≥ `low`), `max_candidates` and `lenses`. It is separate from the entry's gate `policy`, and `~/.alves-factory/policy.json` is not one of its layers. |

A `jira` or `github` entry also needs `upstream.file` (it may be `{}`), or the pass stops with exit `2`: an approved Discovered ticket is filed upstream before it is planned, and `upstream.file` is the owner's consent to that (`upstream.py file` refuses with exit `2` without it). For Jira, also set the project's default assignee to Unassigned (see `upstream.file` above).

When several entries file into one Linear project (such as several Jira prefixes of one repo), exactly one of them may carry `discovery`. That entry is the one Discovery runs for and the one that project's Discovered tickets resolve to (`project.py --linear-project`), so they are filed on its Upstream tracker and planned in its repo. With none or more than one carrying it, `project.py --linear-project` alone stops with exit `2`.

```json
{
  "matches": ["PROJ-"],
  "upstream": { "type": "jira", "site": "example.atlassian.net", "file": { "project_key": "PROJ", "labels": ["improvement"] } },
  "linear_project": "Proj",
  "discovery": { "max_new": 2, "scorer": { "target": { "providerInstanceId": "codex", "model": "gpt-6.2-sol" } } }
}
```

The example omits unrelated project fields.

## Council targets

Each Council has three lenses: `requirements`, `architecture` and `testing-risk`. Each lens has a **seat**: the T3 connection and the exact model that review it. Seats resolve in this order, each layer replacing whole lenses and leaving the others as they were:

1. The [bundled default Council](../../alves-factory-review/assets/default-council.json): `gpt-6.1-terra` via `codex` with `reasoningEffort: medium` for requirements, `claude-opus-5-5` via `claudeAgent` for architecture, `opencode-go/muse-spark-1.3-contributor` via `opencode` for testing/risk.
2. The top-level `council` in `~/.alves-factory/projects.json`, for every project.
3. The matched project entry's `council`: either the name of an entry in the top-level `councils`, or an inline object.

A named Council lets several entries share one set of seats, such as the three Jira prefixes of one repo. It may set only some lenses; the rest come from the layers below. A name missing from `councils` stops the run Blocked; it never falls back to the default. A seat's options are replaced with it, so a new connection never inherits the previous one's options.

```json
{
  "councils": {
    "metronome": {
      "requirements": { "target": { "providerInstanceId": "claudeAgent", "model": "claude-opus-5-5" } },
      "architecture": { "target": { "providerInstanceId": "claudeAgent", "model": "claude-sonnet-5-5" } },
      "testing-risk": { "target": { "providerInstanceId": "acpRegistry_github_copilot", "model": "claude-opus-5.5" } }
    },
    "agilekit": {
      "testing-risk": {
        "target": { "providerInstanceId": "codex", "model": "gpt-6.1-sol", "options": { "reasoningEffort": "high" } }
      }
    }
  },
  "projects": [
    { "linear_project": "Metronome", "council": "metronome" },
    { "linear_project": "Empower Widgets", "council": "metronome" },
    { "linear_project": "AgileKit", "council": "agilekit" }
  ]
}
```

The example omits unrelated project fields. Metronome seats Opus twice (through Claude and through Copilot) and Sonnet once; AgileKit changes only testing/risk and keeps the default requirements and architecture seats.

| Field | Meaning |
|---|---|
| `target.providerInstanceId` | The T3 connection, such as `codex`, `claudeAgent`, `opencode` or `acpRegistry_github_copilot`. |
| `target.model` | Required. The exact model ID in that connection's catalog. IDs differ between connections: Claude's `claude-opus-5-5` is Copilot's `claude-opus-5.5`. |
| `target.options` | Optional model settings, using that model's T3 option IDs and string or boolean values. When omitted, the reviewer chooses high reasoning with the model's own option ID. `{}` uses provider defaults. |
| `delta_options` | Optional, Council seats only: the options sent in a **Delta round** instead of `target.options`. When omitted, a Delta round sends `target.options` with the model's reasoning option set to `medium`. |

A seat names nothing else: the old `provider` label is gone, and a config that still has it stops the run Blocked with a message saying so. List a connection's models and option IDs with T3's `orchestrator_capabilities`.

**OpenCode Go:** the bundled Muse seat uses the Go subscription. Keep `providerInstanceId: "opencode"` and the full `model: "opencode-go/muse-spark-1.3-contributor"`; the `opencode-go/` prefix selects Go billing. A model under `opencode/` uses separate credit-based billing. It is allowed, but the resolver prints a `warning:` line on stderr naming the layer and lens that select it.

The resolver snapshots the merged seats for one run and checks them against the policy:

```sh
python <run-skill-dir>/scripts/council.py --linear-project <name> [--policy <file> ...] --out <work-dir>/council.json --planner-out <work-dir>/planner.json
```

`--linear-project` names the resolved Project's `linear_project`. `--policy` takes the same layers the run passes to the review (see **Policy files**). `--config <file>` overrides the default `~/.alves-factory/projects.json`. Exit `2` identifies an unreadable file, an invalid seat, an unknown Council or Planner name, a missing project, or a Council that cannot reach the policy's `min_models`. The resolver validates structure; the review checks each connection, model and option against T3's catalog before dispatch, and an unavailable seat stops the run Blocked.

The run passes `--council <work-dir>/council.json` to every review round. Each round writes the seats with the options actually sent to `round-<N>/council.json`, and the gate checks every review against it. Config edits affect new runs; an active run keeps its snapshot.

These settings choose Council reviewers only. The triage, planning and implementation threads run on the default model of the T3 project that starts them (a scheduled task has no model of its own); the Plan itself is written and revised on the **Planner seats**.

## Planner seats

A planning run writes each Plan, and each Revise of it, in a fresh subagent on a **Planner seat**: `plan` for a Plan from scratch, `revise` for a Revise. Each seat is a `target` exactly as in **Council targets** (no `delta_options`). Seats resolve in the same layers, each replacing whole seats:

1. The [bundled default](../../alves-factory-plan/assets/default-planner.json): `claude-opus-5-5` via `claudeAgent` with `effort: high` to plan, `claude-sonnet-5-5` via `claudeAgent` with `effort: high` to revise.
2. The top-level `planner` in `~/.alves-factory/projects.json`, for every project.
3. The matched project entry's `planner`: the name of an entry in the top-level `planners`, or an inline object. A name missing from `planners` stops the run Blocked.

```json
{
  "planners": {
    "codex": { "plan": { "target": { "providerInstanceId": "codex", "model": "gpt-6.2-sol", "options": { "reasoningEffort": "high" } } } }
  },
  "projects": [
    { "linear_project": "AgileKit", "planner": "codex" },
    { "linear_project": "Explore Frontend", "planner": { "revise": { "target": { "providerInstanceId": "claudeAgent", "model": "claude-opus-5-5" } } } }
  ]
}
```

`council.py --planner-out <work-dir>/planner.json` writes the run's snapshot alongside `council.json`; the run dispatches each seat exactly as given and stops Blocked when one is unavailable, as for Council seats. A planner on the same model as a Council seat is allowed.

## Design

A project does design work (`alves-factory-design-explore`, spec `docs/factory/specs/2026-11-27-design.md` in the skills repo) only when its entry has a `design` object:

| Field | Meaning |
|---|---|
| `figma_file` | Required. The **Factory Figma file**'s key: the file the factory designs in (ADR 0011), owned by a plan where the account has a Full seat. |
| `figma_server` | Required. The name of the repo's local-scope Figma MCP server (`figma-<account>`), the only Figma connection a design run uses. |
| `council` | Optional. This project's design Council seats: the name of an entry in the top-level `design_councils`, or an inline object. |
| `policy` | Optional. A design policy file layered over `~/.alves-factory/design-policy.json` (when present) and the [bundled design policy](../../alves-factory-design-review/assets/default-policy.json). |
| `variation_target` | Optional. The `target` (as in **Council targets**) every Variation agent runs on; all of them share it. Default `claudeAgent` / `claude-opus-5-5`, high effort. |
| `figma_limits` | Optional. `{"per_day": n, "per_minute": n}`, the Figma plan's MCP limits quoted in a Figma limit comment. Default 200 and 15 (Full seat, Organization plan). |
| `storybook` | Needed for the `arm:browser-first` Calibration arm: `{"dir", "install", "port", "stories_dir"}`, the package folder, its install command, the first port (each parallel Variation adds its index) and the folder a temporary story goes in. |

```json
{
  "linear_project": "AgileKit",
  "design": {
    "figma_file": "DxN7crZvRDKoixHuDOPwnE",
    "figma_server": "figma-fullsteam",
    "storybook": { "dir": "packages/ui", "install": "npm ci", "port": 6006, "stories_dir": "packages/ui/docs" }
  }
}
```

**Design Council.** Its seats are `product-designer`, `art-director` and `design-system`, resolved like the plan Council: the [bundled design Council](../../alves-factory-design-review/assets/default-council.json) (`claude-opus-5-5`, `gpt-6.2-sol`, `claude-sonnet-5-5`), then the top-level `design_council`, then the entry's `design.council`, each layer replacing whole seats. The design gate's own rules apply on top: every seat must read images, no seat may use an excluded connection (Copilot, whose OAuth Figma rejects), and the Council needs at least the design policy's `min_models` distinct models (2).

```sh
python <run-skill-dir>/scripts/council.py --design --linear-project <name> [--policy <design policy file> ...] --out <design-dir>/design-council.json
```

Exit `2` names an invalid seat, an unknown name, a plan lens in a design Council, an excluded connection or a Council below the floor.

## GitHub account

A machine may hold several gh accounts, and only some can reach a given repo. Resolve the run's account once, at the start of each run:

```sh
python <run-skill-dir>/scripts/github_account.py <repo> [--account <github_account>]
```

It prints `{"account", "source", "host"}`: `pinned` when `github_account` is set and works, `detected` when found by trying every logged-in account with a read-only `git ls-remote`. Exit 1 (no account reaches the repo, or the pinned one cannot) stops the run **Blocked**, naming the accounts tried. When the account was `detected`, say so in the run's final reply so the owner can pin it.

Use the account **per command**, on every network git or gh command of the run (fetch, push, `gh pr …`):

```sh
GH_TOKEN=$(gh auth token --hostname <host> --user <account>) git push …
```

In PowerShell, which has no inline variable prefix:

```powershell
$env:GH_TOKEN = (gh auth token --hostname <host> --user <account>); git push …
```

The factory's scripts that reach the network take `--account` and fetch the token themselves.

Never `gh auth switch`: it changes the machine's active account under concurrent runs and the owner's own terminal.

### Account pin

T3 prepares a worktree with a plain `git fetch` before any skill runs, and gh's global credential helper only gives out the **active** account's token. So each repo **pins** its account in its own git config ([ADR 0008](../../../docs/factory/adr/0008-repo-pins-its-github-account.md)):

```sh
python <run-skill-dir>/scripts/github_account.py <repo> --account <github_account> --pin
```

It writes an empty `credential.https://<host>.helper` (resetting the global helpers), a helper that prints `gh auth token --hostname <host> --user <account>`, and the mark `alves-factory.githubaccount`, then proves a plain `git ls-remote origin` works with no token set. The JSON gains `"pin": {"state", "written"}`. It writes nothing, and exits 1, for an SSH `origin` (git uses SSH keys) or a local helper without the mark (the owner's own). Run it once when onboarding a repo; after that the sweep keeps every entry's pin, rewriting one that is missing or names another account.

## One prefix, several repos

When one Upstream tracker holds work for several repos and no ticket field says which (the tracker's components or labels go unused), give each repo its own entry in one Organization sharing one Match rule in `matches[]` and a distinct `linear_project` ([ADR 0007](../../../docs/factory/adr/0007-triage-chooses-the-repo.md)):

```json
{ "organization": "gridx", "matches": ["RTP-"], "repo": "~/Projects/gx/repos/empower-widgets", "base_branch": "master", "upstream": { "type": "jira", "site": "gridxissues.atlassian.net" }, "linear_project": "Empower Widgets" },
{ "organization": "gridx", "matches": ["RTP-"], "repo": "~/Projects/gx/repos/explore-frontend", "base_branch": "master", "upstream": { "type": "jira", "site": "gridxissues.atlassian.net" }, "linear_project": "Explore Frontend" }
```

- **Triage** chooses the repo from evidence in each candidate and files the Factory ticket in that entry's Linear project.
- **Every later stage** resolves the entry from the upstream ref **and** the Factory ticket's Linear project, so a Linear project names one repo. Moving a Factory ticket to another Linear project moves its work to that repo.
- **Per repo:** each entry has its own planning and implementation tasks (A, B, D in the [T3 wiring](../../../docs/factory/t3-wiring.md)) filtered by its Linear project. The prefix keeps one triage task and one sweep.
- A Match rule with one entry behaves as before; its `linear_project` must still match the Factory ticket's project. A Match rule never spans two Organizations.

## Resolving the project

Find the run's entry with the resolver, never by reading `projects.json` by hand:

```sh
python <alves-factory-run>/scripts/project.py --ref <upstream-ref> --linear-project <the Factory ticket's Linear project>
python <alves-factory-run>/scripts/project.py --ref <upstream-ref> --candidates   # triage: every entry of the prefix
python <alves-factory-run>/scripts/project.py --linear-project <name>             # the entry a Linear project names
```

`--linear-project` alone resolves the entry a Linear project names: a Native Project (which omits `matches`), or a non-Native entry with that `linear_project` (a Discovered ticket awaiting filing, and Discovery itself). When several non-Native entries share that Linear project, it picks the single one carrying `discovery` (see **Discovery**). Callers tell the two apart by the printed `matches`: omitted for a Native Project, non-empty otherwise.

It applies the Match rules above and prints the entry as JSON with `repo` absolute for this machine (`--candidates`: a list, skipping with a `warning:` any entry whose repo is missing here). Use that `repo`, never the raw value. `--ref` without `--linear-project` works only for a prefix with one entry. Exit `2` (no matching entry, an ambiguous ref, a shared Match rule without distinct `linear_project`s, an unreadable config, or a `repo` that is not a directory here) and an unknown `upstream.type` stop the run as **Blocked**, with the resolver's message.

## Policy files

The gate's policy layers, each deep-merged over the one before ([gate defaults](../../alves-factory-review/assets/default-policy.json)):

1. the bundled default policy;
2. `~/.alves-factory/policy.json`, when present;
3. the matched project's `policy`, when set.

Pass layers 2 and 3 to `alves-factory-review` as `--policy` files, in that order.

### Council fidelity and model floor

The gate checks two things about who reviewed, and neither one selects models:

- **Fidelity**, always on: every review must come from its lens's seat, the same `provider_instance` and `model`. A review from anything else escalates with `council-mismatch`. A seat that cannot run stops the run Blocked; only the owner changes a seat.
- **Model floor**, `min_models`: the minimum number of distinct models among the completed reviews. It defaults to `1`, so the Council you configure decides diversity: Opus/Sonnet/Haiku, Opus/Sonnet/Opus and Opus three times all pass. One model reached through two connections counts once: IDs are compared without their routing prefix (`opencode-go/`), lowercased, with `.` read as `-`. A round below the floor escalates with `too-few-models`, and the resolver stops a run whose seats cannot reach it before any review runs.

`min_reviews` (default `3`) still requires all three reviews. Older decision records may show `too-few-providers` or `single-provider`, from the provider count `min_models` replaced; a policy file that still sets `min_providers` stops the run Blocked.

To keep one model from reviewing every lens of one project, put the floor in a project policy file, such as `~/.alves-factory/policies/metronome.json`, and set that project's `policy` field to its path:

```json
{
  "min_models": 2
}
```

Set it in `~/.alves-factory/policy.json` to apply it to every project; a project file wins over the owner's. Preserve other fields when editing either file. Each `decision.json` includes the effective merged `policy` and the distinct `models`, which explain the applied floor.
