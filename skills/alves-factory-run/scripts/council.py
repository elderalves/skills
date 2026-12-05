"""Resolve Council, Planner, and design Council seats from bundled defaults and project settings.

    python council.py --linear-project <name> [--config FILE] [--policy FILE ...]
                      [--out FILE] [--planner-out FILE]
    python council.py --design --linear-project <name> [--policy FILE ...] [--out FILE]

Seat layers, each replacing whole lenses: the bundled default seats, the
top-level global seats, the Organization defaults, then the Project entry's
own seats (an inline object, or the name of an entry in the global ``councils``
/ ``planners`` / ``design_councils`` tables). Every seat names its connection
and exact model; a Council seat may also carry ``delta_options``. Each
--policy file is a gate policy layer: when the effective ``min_models`` is
above 1 and the Council seats fewer distinct models, the run cannot pass, so
this exits 2 before any review is paid for.

Exit 2 on unusable config. An OpenCode model outside opencode-go/ is allowed,
but it bills OpenCode Models credits rather than the Go subscription, so it
prints a warning on stderr naming the seat's defining layer.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REVIEW_SKILL = Path(__file__).resolve().parents[2] / "alves-factory-review"
sys.path.insert(0, str(REVIEW_SKILL / "scripts"))
import gate  # noqa: E402  (shares the gate's policy loading and model identity)
import project as project_mod  # noqa: E402  (shared loader: read_config, envelope, org lookup)
from factory_home import factory_home  # noqa: E402

LENSES = {"requirements", "architecture", "testing-risk"}
PLANNER_ROLES = {"plan", "revise"}
DESIGN_REVIEW_SKILL = Path(__file__).resolve().parents[2] / "alves-factory-design-review"
DESIGN_SEATS = {"product-designer", "art-director", "design-system"}
TARGET_FIELDS = {"providerInstanceId", "model", "options"}
GO_PREFIX = "opencode-go/"


class ConfigError(Exception):
    pass


def validate_options(options: Any, name: str) -> None:
    if (not isinstance(options, dict)
            or any(not key.strip() or not isinstance(item, (str, bool)) for key, item in options.items())):
        raise ConfigError(f"{name} must map option IDs to strings or booleans")


def validate_seats(value: Any, source: str, roles: set[str], keyed_by: str, plural: str, delta: bool = False) -> None:
    """Check one seat table keyed by `roles`; Council seats (`delta`) may add delta_options."""
    if not isinstance(value, dict):
        raise ConfigError(f"{source} must be an object keyed by {keyed_by}")
    if value.keys() - roles:
        raise ConfigError(f"{source}: unknown {plural} {sorted(value.keys() - roles)}")
    allowed = {"target", "delta_options"} if delta else {"target"}
    for role, seat in value.items():
        name = f"{source}.{role}"
        if isinstance(seat, dict) and "provider" in seat:
            raise ConfigError(f"{name}.provider was removed; the connection is target.providerInstanceId")
        if not isinstance(seat, dict) or "target" not in seat or seat.keys() - allowed:
            raise ConfigError(f"{name} needs a target and optional delta_options" if delta
                              else f"{name} needs exactly a target")
        target = seat["target"]
        if not isinstance(target, dict) or target.keys() - TARGET_FIELDS:
            raise ConfigError(f"{name}.target accepts providerInstanceId, model and options")
        for field in ("providerInstanceId", "model"):
            if not isinstance(target.get(field), str) or not target[field].strip():
                raise ConfigError(f"{name}.target.{field} must be a non-empty string")
        if "options" in target:
            validate_options(target["options"], f"{name}.target.options")
        if "delta_options" in seat:
            validate_options(seat["delta_options"], f"{name}.delta_options")


def validate_council(value: Any, source: str) -> None:
    validate_seats(value, source, LENSES, "reviewer lens", "lenses", delta=True)


def format_path(path: Any) -> str:
    if not isinstance(path, list) or not path:
        return "bundled"
    return ".".join(str(p) for p in path)


def locate(config: dict[str, Any], linear_project: str) -> tuple[int, dict[str, Any], str, dict[str, Any]]:
    """The raw (index, entry, org_id, defaults) for one Linear project, case-insensitive."""
    try:
        project_mod.validate_runtime_envelope(config)
    except project_mod.ProjectError as error:
        raise ConfigError(str(error)) from error
    projects = config.get("projects")
    if not isinstance(projects, list) or any(not isinstance(p, dict) for p in projects):
        raise ConfigError("projects must be a list of objects")
    if not isinstance(linear_project, str) or not linear_project.strip():
        raise ConfigError("pass --linear-project <name>")
    found: list[tuple[int, dict[str, Any]]] = [
        (i, p) for i, p in enumerate(projects)
        if isinstance(p.get("linear_project"), str)
        and p["linear_project"].casefold() == linear_project.strip().casefold()
    ]
    if not found:
        raise ConfigError(f"no projects.json entry matches Linear project {linear_project!r}")
    if len(found) > 1:
        raise ConfigError(f"{len(found)} entries file tickets in Linear project {linear_project!r}; "
                          "linear_project must be globally unique")
    index, entry = found[0]
    if "match" in entry:
        raise ConfigError("projects.json uses legacy singular match: migrate to matches[] (spec section 2)")
    if "organization" not in entry:
        raise ConfigError("projects.json entry is missing organization (legacy flat config)")
    try:
        org_id, _org, defaults = project_mod.org_of(config, entry)
    except project_mod.ProjectError as error:
        raise ConfigError(str(error)) from error
    if not isinstance(defaults, dict):
        defaults = {}
    return index, entry, org_id, defaults


def resolve_kind(config: dict[str, Any], linear_project: str,
                 kind: str) -> tuple[dict[str, Any], dict[str, list[Any]]]:
    """Resolved seats plus defining-layer paths for one kind (council, planner, design)."""
    index, entry, org_id, defaults = locate(config, linear_project)
    validate_raw_layers(config, defaults, entry, linear_project, kind)
    errors: list[dict[str, Any]] = []
    seats, defining = project_mod.resolve_seat_layer(config, defaults, entry, index, org_id, kind, errors)
    if errors:
        raise ConfigError("; ".join(str(e.get("message", e)) for e in errors))
    if not isinstance(seats, dict):
        raise ConfigError(f"resolved {kind} seats must be an object")
    if kind == "council":
        validate_council(seats, f"resolved council for {linear_project!r}")
    elif kind == "planner":
        validate_seats(seats, f"resolved planner for {linear_project!r}",
                        PLANNER_ROLES, "role", "roles")
    else:
        validate_seats(seats, f"resolved design council for {linear_project!r}",
                        DESIGN_SEATS, "reviewer lens", "lenses")
    return seats, defining


def validate_raw_layers(config: dict[str, Any], defaults: dict[str, Any],
                          entry: dict[str, Any], linear_project: str, kind: str) -> None:
    """Reject nulls and malformed seat tables on the selected layers only."""
    if kind == "council":
        global_key, named_key, roles, delta = "council", "councils", LENSES, True
        org_raw = defaults.get("council") if isinstance(defaults, dict) else None
        proj_raw = entry.get("council")
        org_present = isinstance(defaults, dict) and "council" in defaults
        proj_present = "council" in entry
        org_source = "organizations.<org>.defaults.council"
        proj_source = f"projects[{linear_project}].council"
    elif kind == "planner":
        global_key, named_key, roles, delta = "planner", "planners", PLANNER_ROLES, False
        org_raw = defaults.get("planner") if isinstance(defaults, dict) else None
        proj_raw = entry.get("planner")
        org_present = isinstance(defaults, dict) and "planner" in defaults
        proj_present = "planner" in entry
        org_source = "organizations.<org>.defaults.planner"
        proj_source = f"projects[{linear_project}].planner"
    else:
        global_key, named_key, roles, delta = "design_council", "design_councils", DESIGN_SEATS, False
        org_block = defaults.get("design") if isinstance(defaults, dict) else None
        org_raw = org_block.get("council") if isinstance(org_block, dict) else None
        proj_block = entry.get("design")
        proj_raw = proj_block.get("council") if isinstance(proj_block, dict) else None
        org_present = isinstance(org_block, dict) and "council" in org_block
        proj_present = isinstance(proj_block, dict) and "council" in proj_block
        org_source = "organizations.<org>.defaults.design.council"
        proj_source = f"projects[{linear_project}].design.council"
    global_present = global_key in config
    global_raw = config.get(global_key)
    for raw, present, source in ((global_raw, global_present, global_key),
                                 (org_raw, org_present, org_source),
                                 (proj_raw, proj_present, proj_source)):
        if not present:
            continue
        if raw is None:
            raise ConfigError(f"{source} must be an object or a preset name (null is not allowed)")
        if isinstance(raw, str):
            table = config.get(named_key, {})
            if not isinstance(table, dict) or raw not in table:
                raise ConfigError(f"{source} names {raw!r}, which is not in {named_key} "
                                  f"({sorted(table) if isinstance(table, dict) else 'none defined'})")
            layer = table[raw]
            label = f"{named_key}.{raw}"
        elif isinstance(raw, dict):
            layer = raw
            label = source
        else:
            raise ConfigError(f"{source} must be an object or a preset name")
        if kind == "council":
            validate_council(layer, label)
        else:
            keyed = "reviewer lens" if kind == "design" else "role"
            plural = "lenses" if kind == "design" else "roles"
            validate_seats(layer, label, roles, keyed, plural, delta=delta)


def resolve(config: dict[str, Any], linear_project: str, policy: Any = None,
            warnings: Any = None, design: bool = False) -> dict[str, Any]:
    """Merge the 4 seat layers for one Linear project; check policy; append billing warnings."""
    if design:
        return resolve_design(config, linear_project, policy, warnings)
    seats, defining = resolve_kind(config, linear_project, "council")
    if policy is not None:
        check_model_floor(seats, defining, policy["min_models"])
    if warnings is not None:
        warnings.extend(billing_warnings(seats, defining))
    return seats


def resolve_planner(config: dict[str, Any], linear_project: str, warnings: Any = None) -> dict[str, Any]:
    """Merge the Planner layers for one Linear project; append billing warnings."""
    seats, defining = resolve_kind(config, linear_project, "planner")
    if warnings is not None:
        warnings.extend(billing_warnings(seats, defining))
    return seats


def resolve_design(config: dict[str, Any], linear_project: str, policy: Any = None,
                   warnings: Any = None) -> dict[str, Any]:
    seats, defining = resolve_kind(config, linear_project, "design")
    if policy is not None:
        try:
            design_gate().check_council(seats, policy, "the resolved design Council")
        except design_gate().PolicyError as error:
            seated = ", ".join(f"{lens}={seats[lens]['target']['model']} via "
                               f"{seats[lens]['target']['providerInstanceId']} ({format_path(defining.get(lens))})"
                               for lens in sorted(seats))
            raise ConfigError(f"{error}: {seated}") from error
    if warnings is not None:
        warnings.extend(billing_warnings(seats, defining))
    return seats


def design_gate():  # type: ignore[no-untyped-def]
    """Load the design review's policy and Council gate module."""
    if "design_gate" not in sys.modules:
        sys.path.insert(0, str(DESIGN_REVIEW_SKILL / "scripts"))
    import design_gate as module
    return module


def check_model_floor(council: dict[str, Any], defining: dict[str, list[Any]], floor: Any) -> None:
    models = {gate.model_identity(seat["target"]["model"]) for seat in council.values()}
    if len(models) < floor:
        seated = ", ".join(f"{lens}={council[lens]['target']['model']} ({format_path(defining.get(lens))})"
                           for lens in sorted(council))
        raise ConfigError(f"policy min_models is {floor}, but the Council seats {len(models)} "
                          f"distinct model(s): {seated}. Change the Council or lower min_models "
                          f"in the project's policy file")


def billing_warnings(council: dict[str, Any], defining: dict[str, list[Any]]) -> list[str]:
    """Name each OpenCode seat whose model is not on the Go subscription, at its defining path."""
    found = []
    for lens in sorted(council):
        target = council[lens]["target"]
        model = target["model"]
        if target["providerInstanceId"] == "opencode" and not model.startswith(GO_PREFIX):
            found.append(f"{format_path(defining.get(lens))} uses {model}, which bills OpenCode Models "
                         f"credits, not OpenCode Go (Go models start with {GO_PREFIX})")
    return found


def main(argv: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve the Council targets for one factory project.")
    parser.add_argument("--linear-project", required=True,
                        help="the Linear project naming one projects.json entry (case-insensitive)")
    parser.add_argument("--config", type=Path, default=factory_home() / "projects.json")
    parser.add_argument("--policy", action="append", default=[],
                        help="a gate policy layer, as passed to the review; repeat to layer several")
    parser.add_argument("--design", action="store_true",
                        help="resolve the design Council; --policy files are then design policy layers")
    parser.add_argument("--out", type=Path, help="write the resolved Council into the run's work dir")
    parser.add_argument("--planner-out", type=Path, help="write the resolved Planner seats into the run's work dir")
    args = parser.parse_args(argv)
    try:
        warnings: list[str] = []
        try:
            config = project_mod.read_config(args.config)
        except project_mod.ProjectError as error:
            raise ConfigError(str(error)) from error
        if args.design:
            policy = design_gate().load_policy(args.policy)
            result = resolve_design(config, args.linear_project, policy, warnings)
            planner = None
        else:
            policy = gate.load_policy(args.policy)
            result = resolve(config, args.linear_project, policy, warnings)
            planner = resolve_planner(config, args.linear_project, warnings)
        output = json.dumps(result, indent=2) + "\n"
        if args.out:
            args.out.write_text(output, encoding="utf-8")
        if args.planner_out and planner is not None:
            args.planner_out.write_text(json.dumps(planner, indent=2) + "\n", encoding="utf-8")
    except (ConfigError, gate.PolicyError, OSError, project_mod.ProjectError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except design_gate().PolicyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    # With --out the run keeps only the path in its context; the seats are in the file.
    print("\n".join(str(path) for path in (args.out, args.planner_out) if path) if args.out else output.rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
