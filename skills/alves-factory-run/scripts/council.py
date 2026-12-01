"""Resolve Council, Planner, and design Council seats from bundled defaults and project settings.

    python council.py --project PCS- [--config ~/.alves-factory/projects.json] [--policy FILE ...]
                      [--out FILE] [--planner-out FILE]
    python council.py --design --project PCS- [--policy FILE ...] [--out FILE]

Council layers, each replacing whole lenses: the bundled default Council, the
top-level `council`, then the project entry's `council` (an inline object, or the
name of an entry in the top-level `councils`). Planner seats (`plan`, `revise`)
resolve the same way from the bundled default planner, `planner`, and the entry's
`planner` (inline, or a name in `planners`). Every seat names its connection and
exact model; a Council seat may also carry `delta_options`, the options sent in
Delta rounds. Each --policy file is a gate policy layer, as passed to the review: when
the effective `min_models` is above 1 and the Council seats fewer distinct
models, the run cannot pass, so this exits 2 before any review is paid for.

Exit 2 on unusable config. Provider availability and model options are checked
by the orchestrator at dispatch. An OpenCode model outside opencode-go/ is
allowed, but it bills OpenCode Models credits rather than the Go subscription,
so it prints a warning on stderr.
"""

import argparse
import copy
import json
import sys
from pathlib import Path

REVIEW_SKILL = Path(__file__).resolve().parents[2] / "alves-factory-review"
sys.path.insert(0, str(REVIEW_SKILL / "scripts"))
import gate  # noqa: E402  (shares the gate's policy loading and model identity)
from factory_home import factory_home  # noqa: E402

DEFAULT_COUNCIL = REVIEW_SKILL / "assets" / "default-council.json"
DEFAULT_PLANNER = Path(__file__).resolve().parents[2] / "alves-factory-plan" / "assets" / "default-planner.json"
LENSES = {"requirements", "architecture", "testing-risk"}
PLANNER_ROLES = {"plan", "revise"}
DESIGN_REVIEW_SKILL = Path(__file__).resolve().parents[2] / "alves-factory-design-review"
DEFAULT_DESIGN_COUNCIL = DESIGN_REVIEW_SKILL / "assets" / "default-council.json"
DESIGN_SEATS = {"product-designer", "art-director", "design-system"}
TARGET_FIELDS = {"providerInstanceId", "model", "options"}
GO_PREFIX = "opencode-go/"


class ConfigError(Exception):
    pass


def read_object(path):
    try:
        value = json.loads(gate.read_text(path))
    except (OSError, ValueError) as error:
        raise ConfigError(f"cannot read {path}: {error}") from error
    if not isinstance(value, dict):
        raise ConfigError(f"{path} must contain a JSON object")
    return value


def validate_options(options, name):
    if (not isinstance(options, dict)
            or any(not key.strip() or not isinstance(item, (str, bool)) for key, item in options.items())):
        raise ConfigError(f"{name} must map option IDs to strings or booleans")


def validate_seats(value, source, roles, keyed_by, plural, delta=False):
    """Check one layer of seats keyed by `roles`; Council seats (`delta`) may add delta_options."""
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


def validate_council(value, source):
    validate_seats(value, source, LENSES, "reviewer lens", "lenses", delta=True)


def project_layer(config, entry, project_match, key, named_key, label):
    """Return (source, layer) for the entry's own layer of `key`: inline, named or absent."""
    chosen = entry.get(key, {})
    if not isinstance(chosen, str):
        return f"projects[{project_match}].{key}", chosen
    named = config.get(named_key, {})
    if not isinstance(named, dict):
        raise ConfigError(f"{named_key} must be an object of named {label}")
    if chosen not in named:
        raise ConfigError(f"projects[{project_match}].{key} names {chosen!r}, "
                          f"which is not in {named_key} ({sorted(named) or 'none defined'})")
    return f"{named_key}.{chosen}", named[chosen]


def project_council(config, entry, project_match):
    return project_layer(config, entry, project_match, "council", "councils", "Councils")


def project_design_council(config, entry, project_match):
    block = entry.get("design", {})
    if not isinstance(block, dict):
        raise ConfigError(f"projects[{project_match}].design must be an object")
    chosen = block.get("council", {})
    if not isinstance(chosen, str):
        return f"projects[{project_match}].design.council", chosen
    councils = config.get("design_councils", {})
    if not isinstance(councils, dict):
        raise ConfigError("design_councils must be an object of named Councils")
    if chosen not in councils:
        raise ConfigError(f"projects[{project_match}].design.council names {chosen!r}, "
                          f"which is not in design_councils ({sorted(councils) or 'none defined'})")
    return f"design_councils.{chosen}", councils[chosen]


def select_entry(config, project_match, linear_project=None):
    """The one projects.json entry with this match (told apart by `linear_project`, ignoring case)."""
    projects = config.get("projects")
    if not isinstance(projects, list) or any(not isinstance(p, dict) for p in projects):
        raise ConfigError("projects must be a list of objects")
    matches = [p for p in projects if p.get("match") == project_match]
    if linear_project is not None:
        matches = [p for p in matches if isinstance(p.get("linear_project"), str)
                   and p["linear_project"].casefold() == linear_project.casefold()]
    if len(matches) != 1:
        which = f"{project_match!r}" + (f" in Linear project {linear_project!r}" if linear_project else "")
        raise ConfigError(f"project match {which} must select exactly one entry; found {len(matches)}")
    return matches[0]


def resolve(config, project_match, policy=None, warnings=None, linear_project=None, design=False):
    """Merge the Council layers; check them against `policy`; append billing warnings.

    Entries sharing one match are told apart by `linear_project` (compared ignoring case)."""
    if design:
        return resolve_design(config, project_match, policy, warnings, linear_project)
    entry = select_entry(config, project_match, linear_project)
    council = read_object(DEFAULT_COUNCIL)
    sources = {}
    for source, layer in (("defaults", council), ("council", config.get("council", {})),
                          project_council(config, entry, project_match)):
        validate_council(layer, source)
        council = {**council, **copy.deepcopy(layer)}
        sources.update(dict.fromkeys(layer, source))
    if policy is not None:
        check_model_floor(council, sources, policy["min_models"])
    if warnings is not None:
        warnings.extend(billing_warnings(council, sources))
    return council


def resolve_planner(config, project_match, linear_project=None, warnings=None):
    """Merge the Planner layers (bundled default, `planner`, the entry's own); append billing warnings."""
    entry = select_entry(config, project_match, linear_project)
    planner = read_object(DEFAULT_PLANNER)
    sources = {}
    for source, layer in (("defaults", planner), ("planner", config.get("planner", {})),
                          project_layer(config, entry, project_match, "planner", "planners", "Planners")):
        validate_seats(layer, source, PLANNER_ROLES, "role", "roles")
        planner = {**planner, **copy.deepcopy(layer)}
        sources.update(dict.fromkeys(layer, source))
    if warnings is not None:
        warnings.extend(billing_warnings(planner, sources))
    return planner


def resolve_design(config, project_match, policy=None, warnings=None, linear_project=None):
    entry = select_entry(config, project_match, linear_project)
    council = read_object(DEFAULT_DESIGN_COUNCIL)
    sources = {}
    for source, layer in (("defaults", council), ("design_council", config.get("design_council", {})),
                          project_design_council(config, entry, project_match)):
        validate_seats(layer, source, DESIGN_SEATS, "reviewer lens", "lenses")
        council = {**council, **copy.deepcopy(layer)}
        sources.update(dict.fromkeys(layer, source))
    if policy is not None:
        try:
            design_gate().check_council(council, policy, "the resolved design Council")
        except design_gate().PolicyError as error:
            seated = ", ".join(f"{lens}={council[lens]['target']['model']} via "
                               f"{council[lens]['target']['providerInstanceId']} ({sources[lens]})"
                               for lens in sorted(council))
            raise ConfigError(f"{error}: {seated}") from error
    if warnings is not None:
        warnings.extend(billing_warnings(council, sources))
    return council


def design_gate():
    """Load the design review's policy and Council gate module."""
    if "design_gate" not in sys.modules:
        sys.path.insert(0, str(DESIGN_REVIEW_SKILL / "scripts"))
    import design_gate as module
    return module


def check_model_floor(council, sources, floor):
    models = {gate.model_identity(seat["target"]["model"]) for seat in council.values()}
    if len(models) < floor:
        seated = ", ".join(f"{lens}={council[lens]['target']['model']} ({sources[lens]})"
                           for lens in sorted(council))
        raise ConfigError(f"policy min_models is {floor}, but the Council seats {len(models)} "
                          f"distinct model(s): {seated}. Change the Council or lower min_models "
                          f"in the project's policy file")


def billing_warnings(council, sources):
    """Name each OpenCode seat whose model is not on the Go subscription."""
    found = []
    for lens in sorted(council):
        target = council[lens]["target"]
        model = target["model"]
        if target["providerInstanceId"] == "opencode" and not model.startswith(GO_PREFIX):
            found.append(f"{sources[lens]}.{lens} uses {model}, which bills OpenCode Models "
                         f"credits, not OpenCode Go (Go models start with {GO_PREFIX})")
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description="Resolve the Council targets for one factory project.")
    parser.add_argument("--project", required=True, help="the selected projects.json entry's exact match value")
    parser.add_argument("--linear-project",
                        help="the selected entry's linear_project, when several entries share its match")
    parser.add_argument("--config", type=Path, default=factory_home() / "projects.json")
    parser.add_argument("--policy", action="append", default=[],
                        help="a gate policy layer, as passed to the review; repeat to layer several")
    parser.add_argument("--design", action="store_true",
                        help="resolve the design Council; --policy files are then design policy layers")
    parser.add_argument("--out", type=Path, help="write the resolved Council into the run's work dir")
    parser.add_argument("--planner-out", type=Path, help="write the resolved Planner seats into the run's work dir")
    args = parser.parse_args(argv)
    try:
        warnings = []
        config = read_object(args.config)
        if args.design:
            policy = design_gate().load_policy(args.policy)
            result = resolve_design(config, args.project, policy, warnings, args.linear_project)
            planner = None
        else:
            policy = gate.load_policy(args.policy)
            result = resolve(config, args.project, policy, warnings, args.linear_project)
            planner = resolve_planner(config, args.project, args.linear_project, warnings)
        output = json.dumps(result, indent=2) + "\n"
        if args.out:
            args.out.write_text(output, encoding="utf-8")
        if args.planner_out and planner is not None:
            args.planner_out.write_text(json.dumps(planner, indent=2) + "\n", encoding="utf-8")
    except (ConfigError, gate.PolicyError, OSError, design_gate().PolicyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    # With --out the run keeps only the path in its context; the seats are in the file.
    print("\n".join(str(path) for path in (args.out, args.planner_out) if path) if args.out else output.rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
