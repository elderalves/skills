"""Apply the factory's policy to one Council round and write the Gate decision.

Usage:
    python gate.py <reviews-dir> --revision N --council FILE [--risk-flag ID ...] [--accept-flag ID ...]
                   [--policy FILE ...] [--out FILE]
    python gate.py <reviews-dir> --check [--revision N] [--policy FILE ...]
    python gate.py --declared [--risk-flag ID ...] [--accept-flag ID ...] [--policy FILE ...]

--revision is this run's round; every round above 0 is a Delta round, whose
Issues must each carry a scope. --accept-flag names a Risk flag the owner
accepted on the Factory ticket: it is judged as strict. --declared splits a
Plan's declared flags by effective tier before any round, so the run can
escalate a Plan with an escalate-tier flag without paying for a Council round.

Every *.json file in <reviews-dir> is one Plan review. --council is the round's
resolved Council: each review must come from its lens's configured connection
and model. Each --policy file is merged over the bundled default policy, in the
order given. The decision is written to --out (default: decision.json next to
<reviews-dir>) and printed.

Exit codes: 0 when a decision was written (including escalate), 2 when the
arguments or the policy are unusable, so the caller should mark the run Blocked.
"""

import argparse
import json
import math
import sys
from pathlib import Path


DEFAULT_POLICY = Path(__file__).resolve().parent.parent / "assets" / "default-policy.json"
VERDICTS = {"approve", "revise", "escalate"}
TIERS = {"escalate", "strict"}


def model_identity(model):
    """Normalize a model ID so one model reached through two connections counts once.

    Drops a routing prefix (opencode-go/, copilot/), lowercases, and treats . as -:
    claude-opus-5.5 (Copilot) and claude-opus-5-5 (Claude) are the same model.
    """
    return model.strip().rsplit("/", 1)[-1].lower().replace(".", "-")


class PolicyError(Exception):
    pass


def merge(base, override):
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def read_text(path):
    """A file's text, honouring a UTF-8 or UTF-16 byte-order mark (PowerShell's `>` writes UTF-16)."""
    data = Path(path).expanduser().read_bytes()
    return data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")


def load_policy(paths):
    policy = json.loads(read_text(DEFAULT_POLICY))
    for path in paths:
        try:
            override = json.loads(read_text(path))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise PolicyError(f"cannot read policy {path}: {error}") from error
        if not isinstance(override, dict):
            raise PolicyError(f"policy {path} must be a JSON object")
        policy = merge(policy, override)
    check_policy(policy)
    return policy


def check_policy(policy):
    weights = policy.get("weights")
    if not isinstance(weights, dict) or not weights:
        raise PolicyError("policy.weights must be a non-empty object")
    if any(not is_number(w) or w < 0 for w in weights.values()) or sum(weights.values()) <= 0:
        raise PolicyError("policy.weights must be non-negative numbers with a positive sum")
    retired = [k for k in ("implement", "escalate_below_average") if k in policy]
    if retired:
        raise PolicyError(f"policy.{retired[0]} was retired: the gate decides on votes, not scores "
                          "(ADR 0019); a seat below policy.weak_below marks the Plan too weak")
    if "min_providers" in policy:
        raise PolicyError("policy.min_providers was replaced by min_models (distinct models, default 1)")
    numbers = [
        policy.get("min_reviews"),
        policy.get("min_models"),
        policy.get("weak_below"),
        policy.get("max_revisions"),
    ]
    strict = policy.get("strict", {})
    if any(not is_number(n) for n in numbers + [strict.get("min_risk_score")]):
        raise PolicyError("policy is missing a numeric threshold")
    flags = policy.get("risk_flags", {})
    if not isinstance(flags, dict):
        raise PolicyError("policy.risk_flags must be an object")
    for flag, spec in flags.items():
        if isinstance(spec, dict) and spec.get("tier", "escalate") not in TIERS:
            raise PolicyError(f"policy.risk_flags.{flag}.tier must be one of {sorted(TIERS)}")
    if any(flag_tier(policy, f) == "strict" for f in flags) and "risk" not in weights:
        raise PolicyError("strict-tier Risk flags need a risk criterion in policy.weights")


def flag_tier(policy, flag, accepted=()):
    """A flag's tier: a plain-string or unknown flag is escalate, the safe default.

    A known flag the owner accepted on the Factory ticket is judged as strict."""
    spec = policy.get("risk_flags", {}).get(flag)
    if flag in accepted and flag in policy.get("risk_flags", {}):
        return "strict"
    return spec.get("tier", "escalate") if isinstance(spec, dict) else "escalate"


def declared_tiers(flags, policy, accepted=()):
    """Split a Plan's declared flags by effective tier, before any Council round."""
    tiers = {flag: flag_tier(policy, flag, accepted) for flag in flags}
    return {"escalate": [f for f in flags if tiers[f] == "escalate"],
            "strict": [f for f in flags if tiers[f] == "strict"]}


def load_council(path):
    try:
        council = json.loads(read_text(path))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PolicyError(f"cannot read council {path}: {error}") from error
    if not isinstance(council, dict) or not council:
        raise PolicyError(f"council {path} must be a non-empty JSON object keyed by lens")
    return council


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load_reviews(reviews_dir):
    """Return (reviews, problems). Unreadable files become problems, never exceptions."""
    reviews, problems = [], []
    for path in sorted(Path(reviews_dir).glob("*.json")):
        try:
            review = json.loads(read_text(path))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            problems.append(f"{path.name}: unreadable ({error})")
            continue
        if isinstance(review, dict):
            review.setdefault("reviewer", path.stem)
        reviews.append(review)
    return reviews, problems


SCOPES = {"delta", "untouched"}


def validate_review(review, weights, delta=False):
    """Return a list of problems with one Plan review.

    In a Delta round (`delta`) every Issue names its scope, and an `untouched` Issue,
    found in text the Revise did not change, never counts toward the verdict."""
    if not isinstance(review, dict):
        return ["review is not a JSON object"]
    name = review.get("reviewer", "?")
    problems = []
    for field in ("provider_instance", "model"):
        if not isinstance(review.get(field), str) or not review[field].strip():
            problems.append(f"{name}: {field} is missing")
    if review.get("verdict") not in VERDICTS:
        problems.append(f"{name}: verdict must be one of {sorted(VERDICTS)}")
    scores = review.get("scores")
    if not isinstance(scores, dict):
        problems.append(f"{name}: scores must be an object")
    else:
        for criterion in weights:
            score = scores.get(criterion)
            if not is_number(score) or not 0 <= score <= 100:
                problems.append(f"{name}: scores.{criterion} must be a number from 0 to 100")
    for field in ("blockers", "issues", "risk_flags"):
        if not isinstance(review.get(field, []), list):
            problems.append(f"{name}: {field} must be a list")
    if problems:
        return problems
    issues, blockers = review.get("issues", []), review.get("blockers", [])
    if any(not isinstance(i, dict) or not isinstance(i.get("minor", False), bool) for i in issues):
        problems.append(f"{name}: each issue must be an object whose minor field, when present, is true or false")
        return problems
    if delta and any(i.get("scope") not in SCOPES for i in issues):
        problems.append(f"{name}: in a Delta round each issue needs a scope of delta or untouched")
        return problems
    if not delta and any(i.get("scope") == "untouched" for i in issues):
        problems.append(f"{name}: an untouched scope exists only in Delta rounds")
        return problems
    major = [i for i in issues if not i.get("minor", False) and i.get("scope") != "untouched"]
    verdict = review["verdict"]
    if verdict == "approve" and (major or blockers):
        problems.append(f"{name}: approve allows only minor issues and no blockers")
    if verdict == "revise" and not major:
        problems.append(f"{name}: revise needs at least one issue that is not minor")
    if verdict == "escalate" and not blockers:
        problems.append(f"{name}: escalate needs at least one blocker")
    return problems


def weighted_score(scores, weights):
    total = sum(weights.values())
    return sum(scores[c] * w for c, w in weights.items()) / total


def council_mismatches(reviews, council):
    """Name each review not written by its lens's configured connection and model."""
    found = []
    for review in reviews:
        lens = review["reviewer"]
        seat = council.get(lens)
        if not isinstance(seat, dict):
            found.append(f"{lens}: no Council seat for this reviewer")
            continue
        target = seat.get("target", {})
        expected = (target.get("providerInstanceId"), target.get("model"))
        actual = (review["provider_instance"].strip(), review["model"].strip())
        if actual != expected:
            found.append(f"{lens}: written by {actual[1]} via {actual[0]}, "
                         f"Council seats {expected[1]} via {expected[0]}")
    return found


def evaluate(reviews, revision, plan_risk_flags, policy, council, load_problems=(), accepted_flags=()):
    """Apply the gate rules in order and return the decision record."""
    weights = policy["weights"]
    delta = revision > 0
    problems = list(load_problems)
    for review in reviews:
        problems.extend(validate_review(review, weights, delta))

    valid = not problems
    summaries = []
    blockers, issues, risk_flags = [], [], list(plan_risk_flags)
    for review in reviews:
        if not isinstance(review, dict):
            continue
        name = review.get("reviewer", "?")
        if valid:
            summaries.append({
                "reviewer": name,
                "provider_instance": review["provider_instance"],
                "model": review["model"],
                "verdict": review["verdict"],
                "score": round(weighted_score(review["scores"], weights), 1),
            })
        blockers += [{"reviewer": name, "blocker": b} for b in review.get("blockers", []) if valid]
        issues += [{"reviewer": name, "issue": i} for i in review.get("issues", []) if valid]
        risk_flags += [f for f in review.get("risk_flags", []) if valid and f not in risk_flags]

    scores = [s["score"] for s in summaries]
    average = round(sum(scores) / len(scores), 1) if scores else None
    lowest = min(scores) if scores else None
    spread = round(max(scores) - min(scores), 1) if scores else None
    models = {model_identity(s["model"]) for s in summaries}
    unknown_flags = [f for f in risk_flags if f not in policy.get("risk_flags", {})]
    tiers = {f: flag_tier(policy, f, accepted_flags) for f in risk_flags}
    escalating = [f for f in risk_flags if tiers[f] == "escalate"]
    strict = [f for f in risk_flags if tiers[f] == "strict"]

    def decide(decision, rule, reasons):
        return {
            "decision": decision,
            "rule": rule,
            "reasons": reasons,
            "revision": revision,
            "delta_round": delta,
            "plan_score": average,
            "lowest": lowest,
            "spread": spread,
            "models": sorted(models),
            "reviews": summaries,
            "blockers": blockers,
            "issues": issues,
            "risk_flags": risk_flags,
            "risk_flag_tiers": tiers,
            "accepted_flags": sorted(accepted_flags),
            "closing": False,
            "unknown_risk_flags": unknown_flags,
        }

    # Rule 1: anything that makes the round untrustworthy or needs the owner.
    if problems:
        return decide("escalate", "invalid-reviews", problems)
    mismatches = council_mismatches(reviews, council)
    if mismatches:
        return decide("escalate", "council-mismatch", mismatches)
    if len(reviews) < policy["min_reviews"]:
        return decide("escalate", "too-few-reviews",
                      [f"{len(reviews)} reviews, policy needs {policy['min_reviews']}"])
    if len(models) < policy["min_models"]:
        return decide("escalate", "too-few-models",
                      [f"{len(models)} distinct models, policy needs {policy['min_models']}"])
    if blockers:
        return decide("escalate", "blockers", [f"{len(blockers)} Blocker(s) need the owner"])
    if escalating:
        return decide("escalate", "risk-flags", [f"Risk flag: {f}" for f in escalating])
    # Rule 2: a seat scoring below weak_below marks the Plan too weak to close at the cap:
    # it revises while revisions remain, and goes to the owner at the cap.
    weak = [f"{s['reviewer']} scored {s['score']}, below {policy['weak_below']}"
            for s in summaries if s["score"] < policy["weak_below"]]
    at_cap = revision >= policy["max_revisions"]
    if weak:
        if at_cap:
            return decide("escalate", "too-weak-at-cap",
                          weak + [f"Revision {revision} reached the cap of {policy['max_revisions']}"])
        return decide("revise", "too-weak", weak)

    # Rule 3: every seat approves, so no Blocker and no non-minor Issue is open. Scores don't
    # gate, except that with strict-tier flags every risk score must reach the strict bar; a
    # round that misses only that goes to the owner, since a revision has nothing to fix.
    if all(s["verdict"] == "approve" for s in summaries):
        reasons = [f"All {len(summaries)} seats approve (Plan score {average})"]
        if not strict:
            return decide("implement", "all-approve", reasons)
        floor = policy["strict"]["min_risk_score"]
        low = [f"{r.get('reviewer', '?')} scored risk {r['scores']['risk']}, strict bar is {floor}"
               for r in reviews if r["scores"]["risk"] < floor]
        if low:
            return decide("escalate", "strict-risk-flags",
                          [f"Strict Risk flag: {f}" for f in strict] + low)
        return decide("implement", "meets-strict-bar",
                      reasons + [f"Strict Risk flag: {f}, every risk score at least {floor}" for f in strict])

    # Rule 4: open Issues. Below the cap the planner revises. At the cap a strict Plan goes to
    # the owner; any other Plan gets a Closing Revise and then goes to Implement, no round.
    votes = [f"{s['reviewer']} voted {s['verdict']}" for s in summaries if s["verdict"] != "approve"]
    if at_cap:
        cap = f"Revision {revision} reached the cap of {policy['max_revisions']}"
        if strict:
            return decide("escalate", "revision-cap",
                          [cap] + [f"Strict Risk flag: {f}" for f in strict] + votes)
        record = decide("revise", "closing-revise", [cap, "no Blocker is open"] + votes)
        record["closing"] = True
        return record
    return decide("revise", "open-issues", votes)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Apply the factory policy to one Council round.")
    parser.add_argument("reviews_dir", type=Path, nargs="?")
    parser.add_argument("--revision", type=int,
                        help="this run's round: 0 for its first, 1 after its first Revise, and so on; "
                             "every round above 0 is a Delta round")
    parser.add_argument("--risk-flag", action="append", default=[], dest="risk_flags",
                        help="a Risk flag the Plan declares; repeat for several")
    parser.add_argument("--policy", action="append", default=[],
                        help="a policy override file; repeat to layer several")
    parser.add_argument("--council", type=Path,
                        help="the round's resolved Council (round-N/council.json); required unless --check")
    parser.add_argument("--accept-flag", action="append", default=[], dest="accepted_flags",
                        help="a Risk flag the owner accepted on the Factory ticket (accept:<flag>); "
                             "judged as strict; repeat for several")
    parser.add_argument("--declared", action="store_true",
                        help="only split the --risk-flag values by effective tier, as JSON, before any round")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--check", action="store_true",
                        help="only validate the reviews: print each problem, exit 1 when there is any")
    args = parser.parse_args(argv)

    if args.declared:
        try:
            policy = load_policy(args.policy)
        except PolicyError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        print(json.dumps(declared_tiers(args.risk_flags, policy, args.accepted_flags)))
        return 0
    if args.reviews_dir is None:
        parser.error("reviews_dir is required unless --declared is given")

    if args.check:
        if not args.reviews_dir.is_dir():
            parser.error(f"{args.reviews_dir} is not a directory")
        weights = load_policy(args.policy)["weights"]
        reviews, problems = load_reviews(args.reviews_dir)
        for review in reviews:
            problems.extend(validate_review(review, weights, (args.revision or 0) > 0))
        print("\n".join(problems) or "ok")
        return 1 if problems else 0

    if args.revision is None:
        parser.error("--revision is required unless --check is given")
    if args.council is None:
        parser.error("--council is required unless --check is given")
    if args.revision < 0:
        parser.error("--revision must be 0 or more")
    if not args.reviews_dir.is_dir():
        parser.error(f"{args.reviews_dir} is not a directory")
    try:
        policy = load_policy(args.policy)
        council = load_council(args.council)
    except PolicyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    reviews, problems = load_reviews(args.reviews_dir)
    record = evaluate(reviews, args.revision, args.risk_flags, policy, council, problems, args.accepted_flags)
    record["policy"] = policy

    out = args.out or args.reviews_dir.resolve().parent / "decision.json"
    out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(record["decision"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
