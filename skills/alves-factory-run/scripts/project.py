"""Find the projects.json entry a factory run works on, with org defaults merged.

    python project.py --ref <upstream-ref> [--linear-project <name>] [--config FILE]
    python project.py --ref <upstream-ref> --candidates [--config FILE]
    python project.py --linear-project <name> [--config FILE]
    python project.py --check [--config FILE]

--ref applies the match rules: projects are tried in order, and the first
``matches[]`` entry that is a prefix of the ref selects that prefix. Several
projects may share one prefix when one Upstream tracker feeds several repos;
each then names a distinct ``linear_project``, and --linear-project picks among
them. --ref alone refuses to guess between shared entries. --candidates prints
every entry of the prefix, for triage to choose from. --linear-project alone
finds the one project with that Linear project name (case-insensitive); two
such entries are an error. Native projects (upstream.type "linear") omit
``matches`` and never match by prefix.

Prints the entry (a list of entries for --candidates) as JSON with ``repo``
absolute, org defaults merged, ``organization_name`` added, whole-array
replaces, discriminator-aware ``upstream``/``ux_audit`` merges, opt-in
``design``/``discovery``/``ux_audit`` handling, and ordered ``~``-expanded
policy arrays. ``workflow`` defaults to ``standard`` and ``pr_ready`` to
``draft``. Exit 2, with the reason on stderr, when the config cannot be read,
no entry matches, the choice is ambiguous, or the repo is not a directory
here. --candidates skips an entry whose repo is missing here with a
``warning:`` line on stderr, and fails only when none is left.

``--check`` validates a config file offline and prints
``{"diagnostics": [{severity, kind, path, message}]}`` on stdout, exiting 0
when there are zero ``error`` diagnostics and 1 otherwise.
"""

import argparse
import copy
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from factory_home import factory_home  # noqa: E402

WORKFLOWS = ("standard", "risk-based-review")
PR_READY_VALUES = ("draft", "auto")
UPSTREAM_TYPES = ("jira", "github", "linear")
UX_PROVIDERS = ("notion", "confluence")

ORG_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
JIRA_MATCH_RE = re.compile(r"^[A-Z][A-Z0-9_]*-$")
GITHUB_MATCH_RE = re.compile(r"^github:[^/\s]+/[^/\s]+#$")
GO_PREFIX = "opencode-go/"

TOP_LEVEL_ALLOWED = frozenset({
    "linear_team", "sweep", "council", "planner", "design_council",
    "councils", "planners", "design_councils", "organizations", "projects",
})
ORG_ALLOWED = frozenset({"name", "defaults"})
DEFAULTS_ALLOWED = frozenset({
    "base_branch", "github_account", "workflow", "pr_ready", "policy",
    "council", "planner", "upstream", "design", "discovery", "ux_audit",
})
PROJECT_ALLOWED = frozenset({
    "organization", "linear_project", "repo", "matches",
    "base_branch", "github_account", "workflow", "pr_ready", "policy",
    "council", "planner", "upstream", "design", "discovery", "ux_audit",
})
UPSTREAM_ALLOWED = frozenset({"type", "site", "delivered_statuses", "file"})
UPSTREAM_DEFAULTS_ALLOWED = frozenset({"type", "site", "delivered_statuses"})
UPSTREAM_FILE_ALLOWED = frozenset({"project_key", "issue_type", "labels"})
DESIGN_PROJECT_ALLOWED = frozenset({
    "figma_file", "figma_server", "council", "policy",
    "variation_target", "figma_limits", "storybook",
})
DESIGN_DEFAULTS_ALLOWED = frozenset({
    "figma_server", "council", "policy", "variation_target", "figma_limits",
})
DISCOVERY_ALLOWED = frozenset({"max_new", "max_open", "lenses", "policy", "scorer"})
UX_PROJECT_ALLOWED = frozenset({
    "provider", "account", "site", "space_key", "space_id", "auth", "parent_page",
})
UX_DEFAULTS_ALLOWED = frozenset({"provider", "account", "site", "space_key", "space_id", "auth"})
AUTH_ALLOWED = frozenset({"email_env", "token_env"})
STORYBOOK_ALLOWED = frozenset({"dir", "install", "port", "stories_dir"})
FIGMA_LIMITS_ALLOWED = frozenset({"per_day", "per_minute"})
SCORER_ALLOWED = frozenset({"target"})
TARGET_ALLOWED = frozenset({"providerInstanceId", "model", "options"})
SEAT_ALLOWED = frozenset({"target", "delta_options"})
SEAT_ALLOWED_NO_DELTA = frozenset({"target"})
COUNCIL_LENSES = frozenset({"requirements", "architecture", "testing-risk"})
PLANNER_ROLES = frozenset({"plan", "revise"})
DESIGN_SEATS = frozenset({"product-designer", "art-director", "design-system"})
# Strictly project-only keys, forbidden in organizations.<id>.defaults.
PROJECT_ONLY_TOP = frozenset({"organization", "linear_project", "matches", "repo"})


class ProjectError(Exception):
    pass


def same_name(a: Any, b: Any) -> bool:
    return isinstance(a, str) and isinstance(b, str) and a.casefold() == b.casefold()


def factory_home_path() -> Path:
    return factory_home()


def read_config(path: Any) -> dict[str, Any]:
    try:
        data = Path(str(path)).expanduser().read_bytes()
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
        config = json.loads(text)
    except (OSError, ValueError) as error:
        raise ProjectError(f"cannot read {path}: {error}") from error
    if not isinstance(config, dict) or not isinstance(config.get("projects"), list):
        raise ProjectError(f"{path} needs a projects list")
    return config


def expand_repo(value: Any) -> Path:
    """The repo path with a leading ~ expanded; it must then be absolute."""
    if not isinstance(value, str) or not value.strip():
        raise ProjectError("the entry has no repo")
    path = Path(os.path.expanduser(value.strip()))
    if not path.is_absolute():
        raise ProjectError(f"repo {value!r} must be absolute or start with ~/")
    return path


def expand_str(value: Any) -> str:
    return os.path.normpath(os.path.expanduser(str(value).strip()))


def resolve_policy_ref(raw: str, config_dir: Any) -> Path:
    """A policy ref as a path: absolute or ~ as-is, relative against the checked config file's directory."""
    candidate = Path(os.path.expanduser(raw.strip()))
    if not candidate.is_absolute() and config_dir is not None:
        try:
            candidate = Path(str(config_dir)) / raw.strip()
        except (OSError, ValueError):
            pass
    return candidate


def check_workflow(value: Any, where: str) -> str:
    if value is None:
        raise ProjectError(f"{where}: workflow is null; omit the key to inherit")
    if not isinstance(value, str) or value not in WORKFLOWS:
        raise ProjectError(f"{where}: workflow {value!r} is not one of {', '.join(WORKFLOWS)}")
    return value


def check_pr_ready(value: Any, where: str) -> str:
    if value is None:
        raise ProjectError(f"{where}: pr_ready is null; omit the key to inherit")
    if not isinstance(value, str) or value not in PR_READY_VALUES:
        raise ProjectError(f"{where}: pr_ready {value!r} is not one of {', '.join(PR_READY_VALUES)}")
    return value


def normalize_policy_refs(value: Any, where: str) -> list[str]:
    """A policy field (string or string[]) as a list of raw paths."""
    if value is None:
        raise ProjectError(f"{where}: null is not allowed; omit the key to inherit")
    items = value if isinstance(value, list) else [value]
    if not isinstance(value, (str, list)) or any(not isinstance(v, str) or not v.strip() for v in items):
        raise ProjectError(f"{where}: policy must be a path or a list of paths")
    return [str(v) for v in items]


def org_of(config: dict[str, Any], entry: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    org_id = entry.get("organization")
    if not isinstance(org_id, str) or not org_id.strip():
        raise ProjectError("the entry has no organization")
    orgs = config.get("organizations")
    if not isinstance(orgs, dict):
        raise ProjectError("projects.json needs an organizations table (legacy flat config: migrate per spec section 2)")
    org = orgs.get(org_id)
    if not isinstance(org, dict):
        raise ProjectError(f"unknown organization {org_id!r}")
    defaults = org.get("defaults", {})
    if defaults is None:
        raise ProjectError(f"organizations.{org_id}.defaults: null is not allowed")
    if not isinstance(defaults, dict):
        raise ProjectError(f"organizations.{org_id}.defaults must be an object")
    return org_id, org, defaults


def merge_upstream(org_up: Any, proj_up: Any, where: str) -> dict[str, Any]:
    org = org_up if isinstance(org_up, dict) else {}
    if proj_up is None and "upstream" in {}:
        raise ProjectError(f"{where}: null is not allowed")
    if proj_up is None:
        # Key absent on the project: inherit whole org block.
        return copy.deepcopy(org)
    if not isinstance(proj_up, dict):
        raise ProjectError(f"{where}: upstream must be an object")
    if any(v is None for v in proj_up.values()):
        raise ProjectError(f"{where}: null is not allowed; omit the key to inherit")
    org_type = org.get("type")
    proj_type = proj_up.get("type")
    if proj_type is None or (isinstance(proj_type, str) and isinstance(org_type, str) and proj_type == org_type):
        merged = {**copy.deepcopy(org), **copy.deepcopy(proj_up)}
        return merged
    return copy.deepcopy(proj_up)


def merge_opt_in_block(org_block: Any, proj_block: Any, where: str) -> dict[str, Any]:
    org = org_block if isinstance(org_block, dict) else {}
    if not isinstance(proj_block, dict):
        raise ProjectError(f"{where} must be an object")
    if any(v is None for v in proj_block.values()):
        raise ProjectError(f"{where}: null is not allowed; omit the key to inherit")
    merged = {**copy.deepcopy(org), **copy.deepcopy(proj_block)}
    # design.figma_limits merges field-by-field.
    if isinstance(org.get("figma_limits"), dict) and isinstance(proj_block.get("figma_limits"), dict):
        merged["figma_limits"] = {**org["figma_limits"], **proj_block["figma_limits"]}
    return merged


def merge_ux_audit(org_block: Any, proj_block: Any, where: str) -> dict[str, Any]:
    org = org_block if isinstance(org_block, dict) else {}
    if not isinstance(proj_block, dict):
        raise ProjectError(f"{where} must be an object")
    if any(v is None for v in proj_block.values()):
        raise ProjectError(f"{where}: null is not allowed; omit the key to inherit")
    org_provider = org.get("provider")
    proj_provider = proj_block.get("provider")
    if proj_provider is None or proj_provider == org_provider:
        merged = {**copy.deepcopy(org), **copy.deepcopy(proj_block)}
        org_auth = org.get("auth")
        proj_auth = proj_block.get("auth")
        if isinstance(org_auth, dict) and isinstance(proj_auth, dict):
            merged["auth"] = {**org_auth, **proj_auth}
        elif "auth" in proj_block and proj_block["auth"] is None:
            raise ProjectError(f"{where}.auth: null is not allowed")
        return merged
    return copy.deepcopy(proj_block)


def policy_list(factory_file: str, org_value: Any, proj_value: Any) -> list[str]:
    out: list[str] = []
    home = factory_home_path()
    candidate = home / factory_file
    try:
        if candidate.is_file():
            out.append(str(candidate))
    except OSError:
        pass
    for value in (org_value, proj_value):
        if value is None:
            continue
        for raw in normalize_policy_refs(value, "policy"):
            out.append(expand_str(raw))
    return out


def discovery_policy_list(org_value: Any, proj_value: Any) -> list[str]:
    out: list[str] = []
    for value in (org_value, proj_value):
        if value is None:
            continue
        for raw in normalize_policy_refs(value, "discovery.policy"):
            out.append(expand_str(raw))
    return out


def resolve_entry(config: dict[str, Any], entry: dict[str, Any], force_discovery: bool = False) -> dict[str, Any]:
    """A copy of the project with org defaults merged, repo absolute, built-ins applied."""
    if not isinstance(entry, dict):
        raise ProjectError("the entry must be an object")
    for key in ("organization", "linear_project", "repo"):
        if entry.get(key) is None and key in entry:
            raise ProjectError(f"projects entry: {key} is null; omit the key to inherit" if key != "organization" else
                               "the entry has no organization")
    org_id, org, defaults = org_of(config, entry)
    for key in ("base_branch", "github_account", "workflow", "pr_ready", "policy",
                "council", "planner", "upstream", "design", "discovery", "ux_audit"):
        if key in defaults and defaults[key] is None:
            raise ProjectError(f"organizations.{org_id}.defaults.{key}: null is not allowed")
    linear_project = entry.get("linear_project")
    if not isinstance(linear_project, str) or not linear_project.strip():
        raise ProjectError("the entry has no linear_project")
    repo_path = expand_repo(entry.get("repo"))

    # Scalars: project > org > built-in. Null is an error (checked above).
    merged: dict[str, Any] = {}
    for key in ("base_branch", "github_account"):
        if key in entry and entry[key] is not None:
            merged[key] = entry[key]
        elif key in defaults:
            merged[key] = copy.deepcopy(defaults[key])
    if "workflow" in entry:
        merged["workflow"] = check_workflow(entry["workflow"], linear_project)
    elif "workflow" in defaults:
        merged["workflow"] = check_workflow(defaults["workflow"], f"organizations.{org_id}.defaults")
    else:
        merged["workflow"] = "standard"
    if "pr_ready" in entry:
        merged["pr_ready"] = check_pr_ready(entry["pr_ready"], linear_project)
    elif "pr_ready" in defaults:
        merged["pr_ready"] = check_pr_ready(defaults["pr_ready"], f"organizations.{org_id}.defaults")
    else:
        merged["pr_ready"] = "draft"

    # Upstream: discriminator-aware.
    if "upstream" in entry and entry["upstream"] is None:
        raise ProjectError(f"{linear_project}: upstream is null")
    org_up = defaults.get("upstream", {})
    proj_up = entry.get("upstream")
    has_upstream_key = "upstream" in entry
    effective_upstream = merge_upstream(org_up if has_upstream_key or "upstream" in defaults else {},
                                       proj_up if has_upstream_key else None,
                                       linear_project)
    up_type = effective_upstream.get("type")
    if not isinstance(up_type, str) or up_type not in UPSTREAM_TYPES:
        # Type may come only from org defaults; a missing type is a config error.
        raise ProjectError(f"{linear_project}: upstream.type {up_type!r} must be one of {', '.join(UPSTREAM_TYPES)}")

    # Matches: external only, never inherited.
    if "matches" in entry and entry["matches"] is None:
        raise ProjectError(f"{linear_project}: matches is null")
    matches = entry.get("matches")
    if up_type == "linear":
        if matches is not None:
            raise ProjectError(f"{linear_project}: a Native project omits matches")
    else:
        if not isinstance(matches, list) or not matches or any(not isinstance(m, str) for m in matches):
            raise ProjectError(f"{linear_project}: an External project needs a non-empty matches string[]")
        if len(set(matches)) != len(matches):
            raise ProjectError(f"{linear_project}: matches has duplicates {matches}")

    # Opt-in blocks: only when the project declares the block (or forced discovery).
    for block in ("design", "discovery", "ux_audit"):
        if block in entry and entry[block] is None:
            raise ProjectError(f"{linear_project}: {block} is null; omit the block to keep it off")
        declared = block in entry
        if block == "discovery" and force_discovery:
            declared = True
        if not declared:
            continue
        proj_block = entry.get(block, {})
        org_block = defaults.get(block, {})
        if not isinstance(proj_block, dict):
            raise ProjectError(f"{linear_project}: {block} must be an object")
        if org_block is not None and not isinstance(org_block, dict):
            raise ProjectError(f"organizations.{org_id}.defaults.{block} must be an object")
        if block == "ux_audit":
            merged[block] = merge_ux_audit(org_block or {}, proj_block, linear_project)
        else:
            merged[block] = merge_opt_in_block(org_block or {}, proj_block, linear_project)

    if "upstream" in entry or "upstream" in defaults:
        merged["upstream"] = effective_upstream

    # Multi-prefix Jira filing default / requirement.
    if up_type == "jira" and isinstance(merged.get("upstream"), dict):
        filing = merged["upstream"].get("file")
        if isinstance(filing, dict):
            if "project_key" not in filing:
                if isinstance(matches, list) and len(matches) == 1:
                    filing["project_key"] = matches[0].rstrip("-") if matches[0].endswith("-") else matches[0]
                elif isinstance(matches, list) and len(matches) >= 2:
                    raise ProjectError(f"{linear_project}: upstream.file.project_key is required "
                                       f"with {len(matches)} matches {matches}")

    # Ordered policy arrays.
    gate_policy = policy_list("policy.json", defaults.get("policy"), entry.get("policy"))
    if gate_policy:
        merged["policy"] = gate_policy
    if "design" in merged:
        design_policy = policy_list("design-policy.json",
                                    (defaults.get("design") or {}).get("policy") if isinstance(defaults.get("design"), dict) else None,
                                    merged["design"].get("policy"))
        if design_policy:
            merged["design"] = {**merged["design"], "policy": design_policy}
    if "discovery" in merged:
        disc = discovery_policy_list((defaults.get("discovery") or {}).get("policy") if isinstance(defaults.get("discovery"), dict) else None,
                                     merged["discovery"].get("policy"))
        if disc:
            merged["discovery"] = {**merged["discovery"], "policy": disc}

    resolved = {**copy.deepcopy(entry), **merged}
    resolved["organization"] = org_id
    resolved["organization_name"] = org.get("name", org_id)
    resolved["repo"] = str(repo_path)
    resolved.pop("match", None)
    if up_type == "linear":
        resolved.pop("matches", None)
    else:
        resolved["matches"] = list(matches or [])
    return resolved


def entries(config: dict[str, Any]) -> list[dict[str, Any]]:
    projects = config.get("projects", [])
    return [e for e in projects if isinstance(e, dict)]


def match_list(entry: dict[str, Any]) -> list[str]:
    matches = entry.get("matches")
    return [m for m in matches] if isinstance(matches, list) and all(isinstance(m, str) for m in matches) else []


def prefix_entries(config: dict[str, Any], ref: str) -> list[dict[str, Any]]:
    """Every project sharing the first prefix that matches ref, in config order."""
    if not isinstance(ref, str) or not ref:
        raise ProjectError(f"no projects.json entry matches upstream ref {ref!r}")
    first: str | None = None
    for entry in entries(config):
        for match in match_list(entry):
            if ref.startswith(match):
                first = match
                break
        if first is not None:
            break
    if first is None:
        raise ProjectError(f"no projects.json entry matches upstream ref {ref!r}")
    group = [e for e in entries(config) if first in match_list(e)]
    names = [e.get("linear_project") for e in group]
    for i, name in enumerate(names):
        if not isinstance(name, str) or not name.strip() or any(same_name(name, n) for n in names[:i]):
            raise ProjectError(f"entries sharing match {first!r} each need a distinct "
                               f"linear_project; found {names}")
    return group


def check_repo_dir(resolved: dict[str, Any]) -> None:
    path = Path(str(resolved.get("repo", "")))
    if not path.is_dir():
        raise ProjectError(f"{resolved.get('linear_project') or resolved.get('matches')!r}: repo "
                           f"{resolved.get('repo')!r} is not a directory on this machine ({path})")


def candidates(config: dict[str, Any], ref: str, skipped: Any = None) -> list[dict[str, Any]]:
    """The entries triage chooses among for ref, with repos absolute; a repo missing here is skipped."""
    found: list[dict[str, Any]] = []
    errors: list[str] = []
    for entry in prefix_entries(config, ref):
        try:
            resolved = resolve_entry(config, entry)
            check_repo_dir(resolved)
            found.append(resolved)
        except ProjectError as error:
            errors.append(f"{entry.get('linear_project') or match_list(entry)}: {error}")
    if not found:
        raise ProjectError("; ".join(errors))
    if skipped is not None:
        skipped.extend(errors)
    return found


def validate_runtime_envelope(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ProjectError("projects.json root must be an object")
    if not isinstance(config.get("projects"), list):
        raise ProjectError("projects.json needs a projects list")
    orgs = config.get("organizations")
    if not isinstance(orgs, dict):
        raise ProjectError("projects.json needs an organizations table (legacy flat config: "
                           "add organizations, projects[].organization, and matches[])")
    return orgs


def find(config: dict[str, Any], ref: Any = None, linear_project: Any = None) -> dict[str, Any]:
    validate_runtime_envelope(config)
    if ref is not None:
        group = prefix_entries(config, ref)
        # Legacy-schema rejection on the selected group only.
        for entry in group:
            if "match" in entry:
                raise ProjectError("projects.json uses legacy singular match: migrate to matches[] "
                                   "(spec section 2)")
            if "organization" not in entry:
                raise ProjectError("projects.json entry is missing organization (legacy flat config)")
        if linear_project is not None:
            found = [e for e in group if same_name(e.get("linear_project"), linear_project)]
            if not found:
                raise ProjectError(f"no entry for {ref!r} files tickets in Linear project {linear_project!r}; "
                                   f"its entries use {[e.get('linear_project') for e in group]}")
            if len(found) > 1:
                raise ProjectError(f"{len(found)} entries file tickets in Linear project {linear_project!r}")
        elif len(group) > 1:
            raise ProjectError(f"{ref!r} matches {len(group)} entries "
                               f"({', '.join(str(e.get('linear_project')) for e in group)}); "
                               "pass --linear-project, the Factory ticket's Linear project")
        else:
            found = group
        resolved = resolve_entry(config, found[0])
        check_repo_dir(resolved)
        return resolved
    if linear_project is None:
        raise ProjectError("pass --ref or --linear-project")
    matched = [e for e in entries(config) if same_name(e.get("linear_project"), linear_project)]
    if not matched:
        raise ProjectError(f"no projects.json entry matches Linear project {linear_project!r}")
    if len(matched) > 1:
        raise ProjectError(f"{len(matched)} entries file tickets in Linear project {linear_project!r}; "
                           "linear_project must be globally unique")
    for entry in matched:
        if "match" in entry:
            raise ProjectError("projects.json uses legacy singular match: migrate to matches[] (spec section 2)")
        if "organization" not in entry:
            raise ProjectError("projects.json entry is missing organization (legacy flat config)")
    resolved = resolve_entry(config, matched[0])
    check_repo_dir(resolved)
    return resolved


# ---------------------------------------------------------------------------
# Shared config checker (project.py --check)
# ---------------------------------------------------------------------------

def model_identity(model: Any) -> str:
    return str(model).strip().rsplit("/", 1)[-1].lower().replace(".", "-")


def deep_merge(base: Any, override: Any) -> Any:
    if isinstance(base, dict) and isinstance(override, dict):
        merged = dict(base)
        for key, value in override.items():
            merged[key] = deep_merge(merged.get(key), value) if key in merged else copy.deepcopy(value)
        return merged
    return copy.deepcopy(override)


def read_json_file(path: Path) -> Any:
    data = path.expanduser().read_bytes()
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    return json.loads(text)


def diag(severity: str, kind: str, path: list[Any], message: str) -> dict[str, Any]:
    return {"severity": severity, "kind": kind, "path": list(path), "message": str(message)}


def is_non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_target(value: Any, path: list[Any], out: list[dict[str, Any]]) -> None:
    if not isinstance(value, dict):
        out.append(diag("error", "config", path, f"{'.'.join(map(str, path)) or 'target'} must be an object"))
        return
    for key in sorted(value.keys()):
        if key not in TARGET_ALLOWED:
            out.append(diag("error", "config", [*path, key], f"unknown key {key!r}"))
    for field in ("providerInstanceId", "model"):
        if not is_non_empty_str(value.get(field)):
            out.append(diag("error", "config", [*path, field], f"{field} must be a non-empty string"))
    if "options" in value:
        options = value["options"]
        if (not isinstance(options, dict) or
                any(not is_non_empty_str(k) or not isinstance(v, (str, bool)) for k, v in options.items())):
            out.append(diag("error", "config", [*path, "options"], "options must map option IDs to strings or booleans"))


def validate_seat(value: Any, path: list[Any], out: list[dict[str, Any]], allow_delta: bool) -> None:
    if not isinstance(value, dict):
        out.append(diag("error", "config", path, "seat must be an object with a target"))
        return
    allowed = SEAT_ALLOWED if allow_delta else SEAT_ALLOWED_NO_DELTA
    for key in sorted(value.keys()):
        if key not in allowed:
            out.append(diag("error", "config", [*path, key], f"unknown key {key!r}"))
    if "target" not in value:
        out.append(diag("error", "config", path, "seat needs exactly a target"))
    else:
        validate_target(value["target"], [*path, "target"], out)
    if "delta_options" in value:
        options = value["delta_options"]
        if (not isinstance(options, dict) or
                any(not is_non_empty_str(k) or not isinstance(v, (str, bool)) for k, v in options.items())):
            out.append(diag("error", "config", [*path, "delta_options"],
                            "delta_options must map option IDs to strings or booleans"))


def validate_seat_table(value: Any, path: list[Any], roles: frozenset[str],
                        out: list[dict[str, Any]], allow_delta: bool, preset_kind: str = "") -> None:
    _ = preset_kind
    if not isinstance(value, dict):
        out.append(diag("error", "config", path, "must be an object keyed by seat"))
        return
    for key in sorted(value.keys()):
        if key not in roles:
            out.append(diag("error", "config", [*path, key], f"unknown seat {key!r}"))
    for role in sorted(value.keys()):
        if role in roles:
            validate_seat(value[role], [*path, role], out, allow_delta)


def seat_ref_target(config: dict[str, Any], named_key: str, ref: str) -> Any:
    table = config.get(named_key, {})
    if not isinstance(table, dict):
        return None
    return table.get(ref)


def resolve_seat_layer(config: dict[str, Any], org_defaults: dict[str, Any], entry: dict[str, Any] | None,
                       index: int | None, org_id: str | None, kind: str,
                       out: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, list[Any]]]:
    """Resolve one seat table across bundled, global, org, project layers.

    Returns (seats, provenance) where provenance maps lens -> human layer label,
    and appends missing-preset errors. ``kind`` is council, planner, or design.
    """
    from pathlib import Path as _Path

    if kind == "council":
        bundled_path = _Path(__file__).resolve().parents[2] / "alves-factory-review" / "assets" / "default-council.json"
        roles, allow_delta = COUNCIL_LENSES, True
        global_key, named_key = "council", "councils"
        org_raw = org_defaults.get("council") if isinstance(org_defaults, dict) else None
        proj_raw = entry.get("council") if isinstance(entry, dict) else None
        proj_path: list[Any] = ["projects", index, "council"] if index is not None else []
        org_path: list[Any] = ["organizations", org_id, "defaults", "council"] if org_id else []
    elif kind == "planner":
        bundled_path = _Path(__file__).resolve().parents[2] / "alves-factory-plan" / "assets" / "default-planner.json"
        roles, allow_delta = PLANNER_ROLES, False
        global_key, named_key = "planner", "planners"
        org_raw = org_defaults.get("planner") if isinstance(org_defaults, dict) else None
        proj_raw = entry.get("planner") if isinstance(entry, dict) else None
        proj_path = ["projects", index, "planner"] if index is not None else []
        org_path = ["organizations", org_id, "defaults", "planner"] if org_id else []
    else:
        bundled_path = _Path(__file__).resolve().parents[2] / "alves-factory-design-review" / "assets" / "default-council.json"
        roles, allow_delta = DESIGN_SEATS, False
        global_key, named_key = "design_council", "design_councils"
        org_design = org_defaults.get("design") if isinstance(org_defaults, dict) else None
        org_raw = org_design.get("council") if isinstance(org_design, dict) else None
        proj_design = entry.get("design") if isinstance(entry, dict) else None
        proj_raw = proj_design.get("council") if isinstance(proj_design, dict) else None
        proj_path = ["projects", index, "design", "council"] if index is not None else []
        org_path = ["organizations", org_id, "defaults", "design", "council"] if org_id else []

    try:
        seats = read_json_file(bundled_path)
    except (OSError, ValueError):
        seats = {}
    provenance: dict[str, str] = {lens: "bundled" for lens in seats if isinstance(seats, dict)}
    defining: dict[str, list[Any]] = {}
    if isinstance(seats, dict):
        for lens in seats:
            defining[lens] = ["bundled"]

    layers: list[tuple[list[Any], Any, str]] = [
        ([global_key], config.get(global_key), "global"),
        (org_path, org_raw, "organization"),
        (proj_path, proj_raw, "project"),
    ]
    for layer_path, raw, label in layers:
        if raw is None:
            continue
        if isinstance(raw, str):
            table = config.get(named_key, {})
            if not isinstance(table, dict) or raw not in table or not isinstance(table[raw], dict):
                if index is not None or label == "global":
                    where = layer_path if layer_path else [global_key]
                    out.append(diag("error", "config", where,
                                    f"{'.'.join(map(str, where))} names {raw!r}, which is not in "
                                    f"{named_key} ({sorted(table) if isinstance(table, dict) else 'none'})"))
                continue
            layer = table[raw]
            for lens in layer:
                defining[lens] = [named_key, raw, lens]
        elif isinstance(raw, dict):
            layer = raw
            for lens in layer:
                defining[lens] = list(layer_path) + [lens] if layer_path else [lens]
        else:
            if layer_path:
                out.append(diag("error", "config", layer_path, "must be an object or a preset name"))
            continue
        if not isinstance(layer, dict):
            continue
        for lens in layer:
            provenance[lens] = label
        seats = {**(seats if isinstance(seats, dict) else {}), **copy.deepcopy(layer)}
    seats_out: dict[str, Any] = seats if isinstance(seats, dict) else {}
    return seats_out, defining


def check_config(config: dict[str, Any], config_path: Any, home: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        config_dir: Any = Path(str(config_path)).expanduser().parent
    except (OSError, ValueError):
        config_dir = None

    for key in sorted(config.keys()):
        if key not in TOP_LEVEL_ALLOWED:
            out.append(diag("error", "config", [key], f"unknown key {key!r}"))

    orgs = config.get("organizations")
    if not isinstance(orgs, dict):
        out.append(diag("error", "config", ["organizations"],
                        "missing organizations table (legacy flat config: add organizations, "
                        "projects[].organization, and matches[])"))
        orgs = {}
    else:
        for slug in sorted(orgs.keys()):
            if not isinstance(slug, str) or not ORG_SLUG_RE.match(slug):
                out.append(diag("error", "config", ["organizations", slug],
                                f"organization id {slug!r} must match ^[a-z0-9]+(?:-[a-z0-9]+)*$"))
            org = orgs[slug]
            if not isinstance(org, dict):
                out.append(diag("error", "config", ["organizations", slug], "organization must be an object"))
                continue
            for key in sorted(org.keys()):
                if key not in ORG_ALLOWED:
                    out.append(diag("error", "config", ["organizations", slug, key], f"unknown key {key!r}"))
            name = org.get("name")
            if not is_non_empty_str(name):
                out.append(diag("error", "config", ["organizations", slug, "name"],
                                "organization name must be a non-empty string"))
            org_defaults: dict[str, Any] = org.get("defaults", {})
            if "defaults" in org and org_defaults is None:
                out.append(diag("error", "config", ["organizations", slug, "defaults"],
                                "null is not allowed; omit the key"))
                org_defaults = {}
            if "defaults" in org and not isinstance(org_defaults, dict):
                out.append(diag("error", "config", ["organizations", slug, "defaults"],
                                "defaults must be an object"))
                continue
            if isinstance(org_defaults, dict):
                for key in sorted(org_defaults.keys()):
                    if key not in DEFAULTS_ALLOWED:
                        out.append(diag("error", "config", ["organizations", slug, "defaults", key],
                                        f"unknown key {key!r}"))
                    if key in PROJECT_ONLY_TOP:
                        out.append(diag("error", "config", ["organizations", slug, "defaults", key],
                                        f"{key} is strictly project-only and forbidden in organization defaults"))
                if "upstream" in org_defaults:
                    validate_upstream(org_defaults["upstream"], ["organizations", slug, "defaults", "upstream"],
                                      out, in_defaults=True)
                if "design" in org_defaults:
                    validate_design(org_defaults["design"], ["organizations", slug, "defaults", "design"],
                                    out, in_defaults=True)
                if "discovery" in org_defaults:
                    validate_discovery(org_defaults["discovery"],
                                       ["organizations", slug, "defaults", "discovery"], out)
                if "ux_audit" in org_defaults:
                    validate_ux_audit(org_defaults["ux_audit"], ["organizations", slug, "defaults", "ux_audit"],
                                      out, in_defaults=True)
                for scalar in ("base_branch", "github_account", "workflow", "pr_ready"):
                    if scalar in org_defaults and org_defaults[scalar] is None:
                        out.append(diag("error", "config", ["organizations", slug, "defaults", scalar],
                                        "null is not allowed; omit the key to inherit"))
                if "workflow" in org_defaults and isinstance(org_defaults.get("workflow"), str) \
                        and org_defaults["workflow"] not in WORKFLOWS:
                    out.append(diag("error", "config", ["organizations", slug, "defaults", "workflow"],
                                    f"workflow {org_defaults['workflow']!r} is not one of {', '.join(WORKFLOWS)}"))
                if "pr_ready" in org_defaults and isinstance(org_defaults.get("pr_ready"), str) \
                        and org_defaults["pr_ready"] not in PR_READY_VALUES:
                    out.append(diag("error", "config", ["organizations", slug, "defaults", "pr_ready"],
                                    f"pr_ready {org_defaults['pr_ready']!r} is not one of {', '.join(PR_READY_VALUES)}"))
                if "policy" in org_defaults:
                    validate_policy_refs(org_defaults["policy"], ["organizations", slug, "defaults", "policy"], out)
                for seat_key, roles, delta in (("council", COUNCIL_LENSES, True), ("planner", PLANNER_ROLES, False)):
                    if seat_key in org_defaults and org_defaults[seat_key] is not None \
                            and not isinstance(org_defaults[seat_key], (str, dict)):
                        out.append(diag("error", "config", ["organizations", slug, "defaults", seat_key],
                                        "must be an object or a preset name"))
                # Strictly project-only nested keys forbidden in defaults.
                if isinstance(org_defaults.get("upstream"), dict) and "file" in org_defaults["upstream"]:
                    out.append(diag("error", "config", ["organizations", slug, "defaults", "upstream", "file"],
                                    "upstream.file is strictly project-only and forbidden in organization defaults"))
                if isinstance(org_defaults.get("design"), dict):
                    for forbidden in ("figma_file", "storybook"):
                        if forbidden in org_defaults["design"]:
                            out.append(diag("error", "config",
                                            ["organizations", slug, "defaults", "design", forbidden],
                                            f"design.{forbidden} is strictly project-only and forbidden "
                                            "in organization defaults"))
                if isinstance(org_defaults.get("ux_audit"), dict) and "parent_page" in org_defaults["ux_audit"]:
                    out.append(diag("error", "config", ["organizations", slug, "defaults", "ux_audit", "parent_page"],
                                    "ux_audit.parent_page is strictly project-only and forbidden "
                                    "in organization defaults"))

    # Duplicate organization names (case-insensitive).
    seen_names: dict[str, str] = {}
    for slug in sorted(orgs.keys() if isinstance(orgs, dict) else []):
        org = orgs[slug]
        name = org.get("name") if isinstance(org, dict) else None
        if not isinstance(name, str) or not name.strip():
            continue
        folded = name.strip().casefold()
        if folded in seen_names:
            for other in (seen_names[folded], slug):
                out.append(diag("error", "config", ["organizations", other, "name"],
                                f"duplicate organization name {name.strip()!r}"))
        else:
            seen_names[folded] = slug

    # Global seats and named presets.
    for key, roles, delta, named in (("council", COUNCIL_LENSES, True, "councils"),
                                     ("planner", PLANNER_ROLES, False, "planners"),
                                     ("design_council", DESIGN_SEATS, False, "design_councils")):
        if key in config and config[key] is not None and not isinstance(config[key], (str, dict)):
            out.append(diag("error", "config", [key], "must be an object or a preset name"))
        elif isinstance(config.get(key), dict):
            validate_seat_table(config[key], [key], roles, out, delta)
        elif isinstance(config.get(key), str):
            table = config.get(named, {})
            if not isinstance(table, dict) or config[key] not in table:
                out.append(diag("error", "config", [key],
                                f"{key} names {config[key]!r}, which is not in {named}"))
    for named, roles, delta in (("councils", COUNCIL_LENSES, True), ("planners", PLANNER_ROLES, False),
                                ("design_councils", DESIGN_SEATS, False)):
        table = config.get(named, {})
        if named in config and not isinstance(table, dict):
            out.append(diag("error", "config", [named], f"{named} must be an object of named seats"))
            continue
        if isinstance(table, dict):
            for preset in sorted(table.keys()):
                if not isinstance(table[preset], dict):
                    out.append(diag("error", "config", [named, preset], "preset must be an object"))
                else:
                    validate_seat_table(table[preset], [named, preset], roles, out, delta)

    projects = config.get("projects")
    if not isinstance(projects, list):
        out.append(diag("error", "config", ["projects"], "projects must be a list"))
        return out

    for i, entry in enumerate(projects):
        if not isinstance(entry, dict):
            out.append(diag("error", "config", ["projects", i], "project must be an object"))
            continue
        for key in sorted(entry.keys()):
            if key not in PROJECT_ALLOWED:
                out.append(diag("error", "config", ["projects", i, key], f"unknown key {key!r}"))
        if "match" in entry:
            out.append(diag("error", "config", ["projects", i, "match"],
                            "legacy singular match: migrate to matches[] (spec section 2)"))
        if "organization" not in entry:
            out.append(diag("error", "config", ["projects", i, "organization"],
                            "missing organization (legacy flat config: set projects[].organization)"))
        else:
            org_id = entry["organization"]
            if not is_non_empty_str(org_id):
                out.append(diag("error", "config", ["projects", i, "organization"],
                                "organization must be a non-empty slug"))
            elif isinstance(orgs, dict) and org_id not in orgs:
                out.append(diag("error", "config", ["projects", i, "organization"],
                                f"unknown organization {org_id!r}"))
        for key in ("linear_project", "repo"):
            if key in entry and entry[key] is None:
                out.append(diag("error", "config", ["projects", i, key], "null is not allowed"))
        if "linear_project" in entry and not is_non_empty_str(entry.get("linear_project")):
            out.append(diag("error", "config", ["projects", i, "linear_project"],
                            "linear_project must be a non-empty string"))
        if "repo" in entry and not is_non_empty_str(entry.get("repo")):
            out.append(diag("error", "config", ["projects", i, "repo"], "repo must be a non-empty string"))
        if "workflow" in entry and isinstance(entry.get("workflow"), str) and entry["workflow"] not in WORKFLOWS:
            out.append(diag("error", "config", ["projects", i, "workflow"],
                            f"workflow {entry['workflow']!r} is not one of {', '.join(WORKFLOWS)}"))
        if "pr_ready" in entry and isinstance(entry.get("pr_ready"), str) and entry["pr_ready"] not in PR_READY_VALUES:
            out.append(diag("error", "config", ["projects", i, "pr_ready"],
                            f"pr_ready {entry['pr_ready']!r} is not one of {', '.join(PR_READY_VALUES)}"))
        if "policy" in entry:
            validate_policy_refs(entry["policy"], ["projects", i, "policy"], out)
        for seat_key, roles, delta in (("council", COUNCIL_LENSES, True), ("planner", PLANNER_ROLES, False)):
            if seat_key in entry and entry[seat_key] is not None and not isinstance(entry[seat_key], (str, dict)):
                out.append(diag("error", "config", ["projects", i, seat_key],
                                "must be an object or a preset name"))
            elif isinstance(entry.get(seat_key), dict):
                validate_seat_table(entry[seat_key], ["projects", i, seat_key], roles, out, delta)
            elif isinstance(entry.get(seat_key), str):
                table_key = "councils" if seat_key == "council" else "planners"
                table = config.get(table_key, {})
                if not isinstance(table, dict) or entry[seat_key] not in table:
                    out.append(diag("error", "config", ["projects", i, seat_key],
                                    f"names {entry[seat_key]!r}, which is not in {table_key}"))
        if "upstream" in entry:
            validate_upstream(entry["upstream"], ["projects", i, "upstream"], out, in_defaults=False)
        if "design" in entry:
            validate_design(entry["design"], ["projects", i, "design"], out, in_defaults=False)
        if "discovery" in entry:
            validate_discovery(entry["discovery"], ["projects", i, "discovery"], out)
        if "ux_audit" in entry:
            validate_ux_audit(entry["ux_audit"], ["projects", i, "ux_audit"], out, in_defaults=False)
        # Effective upstream type for match cardinality (project > org).
        eff_type = effective_type(entry, orgs)
        matches = entry.get("matches")
        if eff_type == "linear":
            if isinstance(matches, list) and matches:
                out.append(diag("error", "config", ["projects", i, "matches"],
                                "a Native project omits matches"))
        elif eff_type in ("jira", "github"):
            if not isinstance(matches, list) or not matches:
                out.append(diag("error", "config", ["projects", i, "matches"],
                                f"an External ({eff_type}) project needs a non-empty matches string[]"))
            else:
                if any(not isinstance(m, str) for m in matches):
                    out.append(diag("error", "config", ["projects", i, "matches"],
                                    "matches must be strings"))
                else:
                    if len(set(matches)) != len(matches):
                        out.append(diag("error", "config", ["projects", i, "matches"],
                                        f"matches has duplicates {matches}"))
                    for j, match in enumerate(matches):
                        ok = bool(JIRA_MATCH_RE.match(match)) if eff_type == "jira" \
                            else bool(GITHUB_MATCH_RE.match(match))
                        if eff_type == "jira" and not JIRA_MATCH_RE.match(match):
                            out.append(diag("error", "config", ["projects", i, "matches", j],
                                            f"Jira match {match!r} must look like KEY-"))
                        if eff_type == "github" and not GITHUB_MATCH_RE.match(match):
                            out.append(diag("error", "config", ["projects", i, "matches", j],
                                            f"GitHub match {match!r} must look like github:<owner>/<repo>#"))
                    if eff_type == "github" and len(matches) != 1:
                        out.append(diag("error", "config", ["projects", i, "matches"],
                                        "a GitHub project needs exactly 1 match rule"))
                    _ = ok
        elif eff_type is None:
            # Type unknown: still require matches to be a list when present.
            if "matches" in entry and not isinstance(matches, list):
                out.append(diag("error", "config", ["projects", i, "matches"],
                                "matches must be a string[]"))
        # Nulls anywhere on the project entry.
        for key, value in entry.items():
            if value is None:
                out.append(diag("error", "config", ["projects", i, key],
                                "null is not allowed; omit the key to inherit"))

    # Cross-entity collisions.
    seen_lp: dict[str, int] = {}
    for i, entry in enumerate(projects):
        if not isinstance(entry, dict):
            continue
        name = entry.get("linear_project")
        if not isinstance(name, str) or not name.strip():
            continue
        folded = name.strip().casefold()
        if folded in seen_lp:
            for other in (seen_lp[folded], i):
                other_name = projects[other].get("linear_project") if isinstance(projects[other], dict) else name
                out.append(diag("error", "config", ["projects", other, "linear_project"],
                                f"duplicate linear_project {other_name!r}"))
        else:
            seen_lp[folded] = i
    seen_repo: dict[str, int] = {}
    for i, entry in enumerate(projects):
        if not isinstance(entry, dict):
            continue
        repo = entry.get("repo")
        if not isinstance(repo, str) or not repo.strip():
            continue
        try:
            norm = os.path.normpath(os.path.expanduser(repo.strip()))
        except (OSError, ValueError):
            continue
        key = norm.casefold()
        if key in seen_repo:
            for other in (seen_repo[key], i):
                other_repo = projects[other].get("repo") if isinstance(projects[other], dict) else repo
                out.append(diag("error", "config", ["projects", other, "repo"],
                                f"duplicate repo {other_repo!r}"))
        else:
            seen_repo[key] = i
    match_owners: dict[str, list[tuple[int, str, int]]] = {}
    for i, entry in enumerate(projects):
        if not isinstance(entry, dict):
            continue
        org_id = entry.get("organization")
        matches = entry.get("matches")
        if not isinstance(matches, list) or not isinstance(org_id, str):
            continue
        for j, match in enumerate(matches):
            if isinstance(match, str):
                match_owners.setdefault(match, []).append((i, org_id, j))
    for match, owners in match_owners.items():
        org_ids = {org for _, org, _ in owners}
        if len(org_ids) > 1:
            for i, org_id, j in owners:
                out.append(diag("error", "config", ["projects", i, "matches", j],
                                f"match {match!r} spans organizations "
                                f"({', '.join(sorted(org_ids))}); a match rule never spans organizations"))

    # Effective-config errors, billing warnings, machine warnings, policy file errors.
    for i, entry in enumerate(projects):
        if not isinstance(entry, dict):
            continue
        org_id = entry.get("organization")
        org = orgs.get(org_id) if isinstance(orgs, dict) and isinstance(org_id, str) else None
        defaults: dict[str, Any] = org.get("defaults", {}) if isinstance(org, dict) else {}
        if not isinstance(defaults, dict):
            defaults = {}
        eff_up = effective_upstream(entry, defaults)
        eff_type = eff_up.get("type") if isinstance(eff_up, dict) else effective_type(entry, orgs)
        if eff_type == "jira" and isinstance(eff_up, dict) and not is_non_empty_str(eff_up.get("site")):
            out.append(diag("error", "config", ["projects", i, "upstream", "site"],
                            "missing effective upstream.site for Jira (set it on the project or "
                            "in organization defaults)"))
        # Opted-in discovery on an External project needs upstream.file.
        if isinstance(entry.get("discovery"), dict) and eff_type in ("jira", "github"):
            eff_file = eff_up.get("file") if isinstance(eff_up, dict) else None
            if not isinstance(eff_file, dict):
                out.append(diag("error", "config", ["projects", i, "discovery"],
                                "opted-in discovery on an External project needs upstream.file "
                                "(the owner's opt-in to filing upstream)"))
        # Multi-prefix Jira needs explicit project_key.
        matches = entry.get("matches")
        if eff_type == "jira" and isinstance(matches, list) and len(matches) >= 2 \
                and isinstance(eff_up, dict) and isinstance(eff_up.get("file"), dict):
            if not is_non_empty_str(eff_up["file"].get("project_key")):
                out.append(diag("error", "config", ["projects", i, "upstream", "file"],
                                "multi-prefix Jira project needs an explicit upstream.file.project_key"))
        # Council min_models against effective policy.
        if isinstance(org, dict):
            check_effective_council(config, entry, i, str(org_id), defaults, home, config_dir, out)
        # Missing repo directory on this machine.
        repo_value = entry.get("repo")
        if is_non_empty_str(repo_value):
            try:
                repo_text = str(repo_value).strip()
                if not Path(os.path.expanduser(repo_text)).is_dir():
                    out.append(diag("warning", "machine", ["projects", i, "repo"],
                                    f"repo {repo_value!r} is not a directory on this machine"))
            except (OSError, ValueError):
                pass
        # Policy file existence / shape.
        check_policy_files(entry, defaults, home, config_dir, i, out)

    # Malformed factory-home policy files surface at [].
    for filename in ("policy.json", "design-policy.json"):
        candidate = home / filename
        try:
            if candidate.is_file():
                try:
                    value = read_json_file(candidate)
                except ValueError as error:
                    out.append(diag("error", "config", [], f"malformed {home / filename}: {error}"))
                    continue
                if not isinstance(value, dict):
                    out.append(diag("error", "config", [], f"{home / filename} must be a JSON object"))
        except OSError:
            pass

    # OpenCode billing warnings at defining paths.
    check_billing_warnings(config, projects, orgs, out)

    # Deduplicate identical diagnostics while keeping order.
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in out:
        key = json.dumps(item, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def effective_type(entry: dict[str, Any], orgs: Any) -> Any:
    proj_up = entry.get("upstream")
    proj_type = proj_up.get("type") if isinstance(proj_up, dict) else None
    if isinstance(proj_type, str):
        return proj_type
    org_id = entry.get("organization")
    if isinstance(orgs, dict) and isinstance(org_id, str):
        org = orgs.get(org_id)
        defaults = org.get("defaults") if isinstance(org, dict) else None
        org_up = defaults.get("upstream") if isinstance(defaults, dict) else None
        org_type = org_up.get("type") if isinstance(org_up, dict) else None
        if isinstance(org_type, str):
            return org_type
    return None


def effective_upstream(entry: dict[str, Any], defaults: dict[str, Any]) -> Any:
    org_up = defaults.get("upstream")
    if "upstream" not in entry and "upstream" not in defaults:
        return {}
    proj_up = entry.get("upstream")
    try:
        return merge_upstream(org_up if isinstance(org_up, dict) else {},
                              proj_up if "upstream" in entry else None, "")
    except ProjectError:
        if isinstance(proj_up, dict):
            return dict(proj_up)
        return dict(org_up) if isinstance(org_up, dict) else {}


def validate_policy_refs(value: Any, path: list[Any], out: list[dict[str, Any]]) -> None:
    if value is None:
        out.append(diag("error", "config", path, "null is not allowed; omit the key"))
        return
    items = value if isinstance(value, list) else [value]
    if not isinstance(value, (str, list)) or any(not is_non_empty_str(v) for v in items):
        out.append(diag("error", "config", path, "policy must be a path or a list of paths"))


def validate_upstream(value: Any, path: list[Any], out: list[dict[str, Any]], in_defaults: bool) -> None:
    if value is None or not isinstance(value, dict):
        out.append(diag("error", "config", path, "upstream must be an object"))
        return
    allowed = UPSTREAM_DEFAULTS_ALLOWED if in_defaults else UPSTREAM_ALLOWED
    for key in sorted(value.keys()):
        if key not in UPSTREAM_ALLOWED:
            out.append(diag("error", "config", [*path, key], f"unknown key {key!r}"))
        elif in_defaults and key not in UPSTREAM_DEFAULTS_ALLOWED:
            pass  # flagged separately as project-only
    if value.get("type") is None and "type" in value:
        out.append(diag("error", "config", [*path, "type"], "null is not allowed"))
    elif "type" in value and value["type"] not in UPSTREAM_TYPES:
        out.append(diag("error", "config", [*path, "type"],
                        f"upstream.type {value['type']!r} must be one of {', '.join(UPSTREAM_TYPES)}"))
    if "site" in value and (value["site"] is None or not is_non_empty_str(value["site"])):
        out.append(diag("error", "config", [*path, "site"], "upstream.site must be a non-empty string"))
    if "delivered_statuses" in value:
        statuses = value["delivered_statuses"]
        if not isinstance(statuses, list) or not statuses or any(not is_non_empty_str(s) for s in statuses):
            out.append(diag("error", "config", [*path, "delivered_statuses"],
                            "upstream.delivered_statuses must be a non-empty string[]"))
    if "file" in value:
        if value["file"] is None or not isinstance(value["file"], dict):
            out.append(diag("error", "config", [*path, "file"], "upstream.file must be an object"))
        else:
            for key in sorted(value["file"].keys()):
                if key not in UPSTREAM_FILE_ALLOWED:
                    out.append(diag("error", "config", [*path, "file", key], f"unknown key {key!r}"))
            if "project_key" in value["file"] and not is_non_empty_str(value["file"]["project_key"]):
                out.append(diag("error", "config", [*path, "file", "project_key"],
                                "upstream.file.project_key must be a non-empty string"))
            if "issue_type" in value["file"] and not is_non_empty_str(value["file"]["issue_type"]):
                out.append(diag("error", "config", [*path, "file", "issue_type"],
                                "upstream.file.issue_type must be a non-empty string"))
            if "labels" in value["file"]:
                labels = value["file"]["labels"]
                if not isinstance(labels, list) or any(not is_non_empty_str(label) for label in labels):
                    out.append(diag("error", "config", [*path, "file", "labels"],
                                    "upstream.file.labels must be a string[]"))


def validate_design(value: Any, path: list[Any], out: list[dict[str, Any]], in_defaults: bool) -> None:
    if value is None or not isinstance(value, dict):
        out.append(diag("error", "config", path, "design must be an object"))
        return
    allowed = DESIGN_DEFAULTS_ALLOWED if in_defaults else DESIGN_PROJECT_ALLOWED
    for key in sorted(value.keys()):
        if key not in DESIGN_PROJECT_ALLOWED:
            out.append(diag("error", "config", [*path, key], f"unknown key {key!r}"))
        elif in_defaults and key not in allowed:
            pass  # flagged separately as project-only
        if value[key] is None:
            out.append(diag("error", "config", [*path, key], "null is not allowed"))
    for field in ("figma_file", "figma_server"):
        if field in value and not is_non_empty_str(value[field]):
            out.append(diag("error", "config", [*path, field], f"design.{field} must be a non-empty string"))
    if "council" in value and not isinstance(value["council"], (str, dict)):
        out.append(diag("error", "config", [*path, "council"], "design.council must be an object or a preset name"))
    elif isinstance(value.get("council"), dict):
        validate_seat_table(value["council"], [*path, "council"], DESIGN_SEATS, out, False)
    if "policy" in value:
        validate_policy_refs(value["policy"], [*path, "policy"], out)
    if "variation_target" in value:
        target = value["variation_target"]
        if not isinstance(target, dict):
            out.append(diag("error", "config", [*path, "variation_target"], "must be an object with a target"))
        else:
            for key in sorted(target.keys()):
                if key not in TARGET_ALLOWED:
                    out.append(diag("error", "config", [*path, "variation_target", key], f"unknown key {key!r}"))
            for field in ("providerInstanceId", "model"):
                if field in target and not is_non_empty_str(target[field]):
                    out.append(diag("error", "config", [*path, "variation_target", field],
                                    f"{field} must be a non-empty string"))
    if "figma_limits" in value:
        limits = value["figma_limits"]
        if not isinstance(limits, dict):
            out.append(diag("error", "config", [*path, "figma_limits"], "design.figma_limits must be an object"))
        else:
            for key in sorted(limits.keys()):
                if key not in FIGMA_LIMITS_ALLOWED:
                    out.append(diag("error", "config", [*path, "figma_limits", key], f"unknown key {key!r}"))
            for field in ("per_day", "per_minute"):
                if field in limits and (not isinstance(limits[field], int) or isinstance(limits[field], bool)
                                        or limits[field] < 0):
                    out.append(diag("error", "config", [*path, "figma_limits", field],
                                    f"design.figma_limits.{field} must be a non-negative integer"))
    if "storybook" in value:
        storybook = value["storybook"]
        if not isinstance(storybook, dict):
            out.append(diag("error", "config", [*path, "storybook"], "design.storybook must be an object"))
        else:
            for key in sorted(storybook.keys()):
                if key not in STORYBOOK_ALLOWED:
                    out.append(diag("error", "config", [*path, "storybook", key], f"unknown key {key!r}"))
            for field in ("dir", "install", "stories_dir"):
                if field in storybook and not is_non_empty_str(storybook[field]):
                    out.append(diag("error", "config", [*path, "storybook", field],
                                    f"design.storybook.{field} must be a non-empty string"))
            if "port" in storybook and (not isinstance(storybook["port"], int)
                                        or isinstance(storybook["port"], bool)):
                out.append(diag("error", "config", [*path, "storybook", "port"],
                                "design.storybook.port must be an integer"))


def validate_discovery(value: Any, path: list[Any], out: list[dict[str, Any]]) -> None:
    if value is None or not isinstance(value, dict):
        out.append(diag("error", "config", path, "discovery must be an object"))
        return
    for key in sorted(value.keys()):
        if key not in DISCOVERY_ALLOWED:
            out.append(diag("error", "config", [*path, key], f"unknown key {key!r}"))
        if value[key] is None:
            out.append(diag("error", "config", [*path, key], "null is not allowed"))
    for field in ("max_new", "max_open"):
        if field in value and (not isinstance(value[field], int) or isinstance(value[field], bool)
                               or value[field] < 0):
            out.append(diag("error", "config", [*path, field],
                            f"discovery.{field} must be a non-negative integer"))
    if "lenses" in value:
        lenses = value["lenses"]
        if not isinstance(lenses, list) or not lenses or any(not is_non_empty_str(lens) for lens in lenses):
            out.append(diag("error", "config", [*path, "lenses"],
                            "discovery.lenses must be a non-empty string[]"))
    if "policy" in value:
        validate_policy_refs(value["policy"], [*path, "policy"], out)
    if "scorer" in value:
        scorer = value["scorer"]
        if not isinstance(scorer, dict):
            out.append(diag("error", "config", [*path, "scorer"], "discovery.scorer must be an object"))
        else:
            for key in sorted(scorer.keys()):
                if key not in SCORER_ALLOWED:
                    out.append(diag("error", "config", [*path, "scorer", key], f"unknown key {key!r}"))
            if "target" in scorer:
                validate_target(scorer["target"], [*path, "scorer", "target"], out)
            elif "target" not in scorer:
                out.append(diag("error", "config", [*path, "scorer"], "discovery.scorer needs exactly a target"))


def validate_ux_audit(value: Any, path: list[Any], out: list[dict[str, Any]], in_defaults: bool) -> None:
    if value is None or not isinstance(value, dict):
        out.append(diag("error", "config", path, "ux_audit must be an object"))
        return
    allowed = UX_DEFAULTS_ALLOWED if in_defaults else UX_PROJECT_ALLOWED
    for key in sorted(value.keys()):
        if key not in UX_PROJECT_ALLOWED:
            out.append(diag("error", "config", [*path, key], f"unknown key {key!r}"))
        elif in_defaults and key not in allowed:
            pass  # flagged separately as project-only
        if value[key] is None:
            out.append(diag("error", "config", [*path, key], "null is not allowed"))
    if "provider" in value and value["provider"] not in UX_PROVIDERS:
        out.append(diag("error", "config", [*path, "provider"],
                        f"ux_audit.provider {value['provider']!r} must be one of {', '.join(UX_PROVIDERS)}"))
    for field in ("account", "site", "space_key", "space_id", "parent_page"):
        if field in value and not is_non_empty_str(value[field]):
            out.append(diag("error", "config", [*path, field], f"ux_audit.{field} must be a non-empty string"))
    if "auth" in value:
        auth = value["auth"]
        if not isinstance(auth, dict):
            out.append(diag("error", "config", [*path, "auth"], "ux_audit.auth must be an object"))
        else:
            for key in sorted(auth.keys()):
                if key not in AUTH_ALLOWED:
                    out.append(diag("error", "config", [*path, "auth", key], f"unknown key {key!r}"))
            for field in ("email_env", "token_env"):
                if field in auth and not is_non_empty_str(auth[field]):
                    out.append(diag("error", "config", [*path, "auth", field],
                                    f"ux_audit.auth.{field} must be a non-empty string"))


def load_effective_policy(home: Path, org_value: Any, proj_value: Any,
                          field_path: list[Any], out: list[dict[str, Any]],
                          config_dir: Any = None) -> dict[str, Any]:
    from pathlib import Path as _Path

    bundled = _Path(__file__).resolve().parents[2] / "alves-factory-review" / "assets" / "default-policy.json"
    try:
        policy = read_json_file(bundled)
    except (OSError, ValueError):
        policy = {"min_models": 1}
    layers: list[tuple[Any, list[Any]]] = [(org_value, field_path[:-1] if field_path else [])]
    _ = layers
    home_policy = home / "policy.json"
    try:
        if home_policy.is_file():
            try:
                policy = deep_merge(policy, read_json_file(home_policy))
            except ValueError as error:
                out.append(diag("error", "config", [], f"malformed {home_policy}: {error}"))
    except OSError:
        pass
    for value, where in ((org_value, ["organization-defaults"]), (proj_value, [field_path])):
        _ = where
        if value is None:
            continue
        try:
            items = value if isinstance(value, list) else [value]
        except TypeError:
            continue
        if not isinstance(value, (str, list)):
            continue
        for raw in items:
            if not isinstance(raw, str):
                continue
            candidate = resolve_policy_ref(raw, config_dir)
            try:
                if not candidate.is_file():
                    out.append(diag("error", "config", field_path, f"policy file {raw!r} is missing"))
                    continue
                layer = read_json_file(candidate)
            except (OSError, ValueError) as error:
                out.append(diag("error", "config", field_path, f"policy file {raw!r} is malformed: {error}"))
                continue
            if not isinstance(layer, dict):
                out.append(diag("error", "config", field_path, f"policy file {raw!r} must be a JSON object"))
                continue
            policy = deep_merge(policy, layer)
    return policy if isinstance(policy, dict) else {"min_models": 1}


def check_effective_council(config: dict[str, Any], entry: dict[str, Any], index: int, org_id: str,
                            defaults: dict[str, Any], home: Path, config_dir: Any,
                            out: list[dict[str, Any]]) -> None:
    seats, _defining = resolve_seat_layer(config, defaults, entry, index, org_id, "council", out)
    if not isinstance(seats, dict) or not seats:
        return
    policy = load_effective_policy(home, defaults.get("policy"), entry.get("policy"),
                                   ["projects", index, "policy"], out, config_dir)
    floor = policy.get("min_models", 1)
    try:
        floor_num = int(floor) if isinstance(floor, (int, float)) and not isinstance(floor, bool) else 1
    except (TypeError, ValueError):
        return
    models: set[str] = set()
    for seat in seats.values():
        if isinstance(seat, dict) and isinstance(seat.get("target"), dict):
            model = seat["target"].get("model")
            if isinstance(model, str) and model.strip():
                models.add(model_identity(model))
    if len(models) < floor_num:
        out.append(diag("error", "config", ["projects", index, "council"],
                        f"policy min_models is {floor_num}, but the Council seats {len(models)} "
                        f"distinct model(s) (organization defaults included)"))


def check_policy_files(entry: dict[str, Any], defaults: dict[str, Any], home: Path,
                       config_dir: Any, index: int, out: list[dict[str, Any]]) -> None:
    for value, field_path in ((defaults.get("policy"), ["organizations-policy"]),
                              (entry.get("policy"), ["projects", index, "policy"])):
        if value is None:
            continue
        items = value if isinstance(value, list) else [value]
        if not isinstance(value, (str, list)):
            continue
        for raw in items:
            if not isinstance(raw, str) or not raw.strip():
                continue
            candidate = resolve_policy_ref(raw, config_dir)
            try:
                if not candidate.is_file():
                    if field_path == ["organizations-policy"]:
                        continue  # org-level missing file reported via effective policy load
                    out.append(diag("error", "config", field_path, f"policy file {raw!r} is missing"))
                    continue
                layer = read_json_file(candidate)
                if not isinstance(layer, dict):
                    out.append(diag("error", "config", field_path,
                                    f"policy file {raw!r} must be a JSON object"))
            except (OSError, ValueError) as error:
                if field_path != ["organizations-policy"]:
                    out.append(diag("error", "config", field_path,
                                    f"policy file {raw!r} is malformed: {error}"))
    # Design / discovery policy refs.
    for block in ("design", "discovery"):
        proj_block = entry.get(block)
        org_block = defaults.get(block)
        for value, field_path in (
                (org_block.get("policy") if isinstance(org_block, dict) else None,
                 ["organizations", entry.get("organization"), "defaults", block, "policy"]),
                (proj_block.get("policy") if isinstance(proj_block, dict) else None,
                 ["projects", index, block, "policy"])):
            if value is None:
                continue
            items = value if isinstance(value, list) else [value]
            if not isinstance(value, (str, list)):
                continue
            for raw in items:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                candidate = resolve_policy_ref(raw, config_dir)
                try:
                    if not candidate.is_file():
                        out.append(diag("error", "config", field_path, f"policy file {raw!r} is missing"))
                        continue
                    layer = read_json_file(candidate)
                    if not isinstance(layer, dict):
                        out.append(diag("error", "config", field_path,
                                        f"policy file {raw!r} must be a JSON object"))
                except (OSError, ValueError) as error:
                    out.append(diag("error", "config", field_path,
                                    f"policy file {raw!r} is malformed: {error}"))


def check_billing_warnings(config: dict[str, Any], projects: list[Any], orgs: Any,
                           out: list[dict[str, Any]]) -> None:
    seen_paths: set[str] = set()
    # Global presets and inline globals.
    for kind in ("council", "planner", "design"):
        seats, defining = resolve_seat_layer(config, {}, None, None, None, kind, [])
        emit_billing(seats, defining, out, seen_paths)
    # Per-project (covers org defaults + project layers with provenance).
    for i, entry in enumerate(projects):
        if not isinstance(entry, dict):
            continue
        org_id = entry.get("organization")
        org = orgs.get(org_id) if isinstance(orgs, dict) and isinstance(org_id, str) else None
        defaults = org.get("defaults", {}) if isinstance(org, dict) else {}
        if not isinstance(defaults, dict):
            defaults = {}
        for kind in ("council", "planner", "design"):
            if kind == "design" and "design" not in entry:
                continue
            probe: list[dict[str, Any]] = []
            seats, defining = resolve_seat_layer(config, defaults, entry, i,
                                                 org_id if isinstance(org_id, str) else None, kind, probe)
            emit_billing(seats, defining, out, seen_paths)


def emit_billing(seats: dict[str, Any], defining: dict[str, list[Any]],
                 out: list[dict[str, Any]], seen: set[str]) -> None:
    for lens in sorted(seats.keys() if isinstance(seats, dict) else []):
        seat = seats[lens]
        if not isinstance(seat, dict) or not isinstance(seat.get("target"), dict):
            continue
        target = seat["target"]
        model = target.get("model")
        provider = target.get("providerInstanceId")
        if provider == "opencode" and isinstance(model, str) and not model.startswith(GO_PREFIX):
            path = defining.get(lens, [])
            key = json.dumps(path, sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)
            where = ".".join(map(str, path)) if path else str(lens)
            out.append(diag("warning", "config", path,
                            f"{where} uses {model}, which bills OpenCode Models credits, "
                            f"not OpenCode Go (Go models start with {GO_PREFIX})"))


def run_check(config_path: Any) -> tuple[list[dict[str, Any]], int]:
    try:
        data = Path(str(config_path)).expanduser().read_bytes()
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
        config = json.loads(text)
    except (OSError, ValueError) as error:
        return [diag("error", "config", [], f"cannot read {config_path}: {error}")], 1
    if not isinstance(config, dict):
        return [diag("error", "config", [], "projects.json root must be a JSON object")], 1
    home = factory_home_path()
    diagnostics = check_config(config, config_path, home)
    code = 1 if any(d.get("severity") == "error" for d in diagnostics) else 0
    return diagnostics, code


def main(argv: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Find the projects.json entry for a factory run.")
    parser.add_argument("--ref", help="an upstream ref, such as PCS-6137 or github:owner/repo#12")
    parser.add_argument("--linear-project",
                        help="with --ref, the Factory ticket's Linear project; alone, the one entry "
                             "with that Linear project")
    parser.add_argument("--candidates", action="store_true", help="with --ref, every entry triage chooses among")
    parser.add_argument("--check", action="store_true", help="validate a config file offline")
    parser.add_argument("--config", default=str(factory_home_path() / "projects.json"))
    args = parser.parse_args(argv)
    try:
        if args.check:
            if args.ref or args.linear_project or args.candidates:
                raise ProjectError("--check takes no other selector")
            diagnostics, code = run_check(args.config)
            print(json.dumps({"diagnostics": diagnostics}, indent=2))
            return code
        if args.candidates and (not args.ref or args.linear_project):
            raise ProjectError("--candidates needs --ref and no --linear-project")
        if args.ref is None and args.linear_project is None:
            raise ProjectError("pass --ref, --linear-project, or --check")
        config = read_config(args.config)
        if args.candidates:
            skipped: list[str] = []
            result: Any = candidates(config, args.ref, skipped)
            for line in skipped:
                print(f"warning: skipped {line}", file=sys.stderr)
        else:
            result = find(config, args.ref, args.linear_project)
    except ProjectError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
