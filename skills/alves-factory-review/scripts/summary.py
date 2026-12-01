"""Write a Council round's summary.md for the owner from its decision.json.

    python summary.py <round-dir> [--failed <lens>=<reason> ...]

Everything comes from the gate's record, so the orchestrator never reads the
reviews itself. Prints the summary's path. Exit 2 when decision.json is missing
or unreadable.
"""

import argparse
import json
import sys
from pathlib import Path


def issue_line(entry):
    item = entry["issue"]
    return (f"- **{entry['reviewer']}:** {item['problem']} _Evidence:_ {item['evidence']} "
            f"_Fix:_ {item['fix']}")


def issue_groups(entries):
    """Lines grouping Issues by criterion, every major group before every minor one."""
    lines = []
    for minor in (False, True):
        criteria = []
        for entry in entries:
            criterion = entry["issue"]["criterion"]
            if bool(entry["issue"].get("minor")) == minor and criterion not in criteria:
                criteria.append(criterion)
        for criterion in criteria:
            lines += ["", f"_{criterion} ({'minor' if minor else 'major'})_"]
            lines += [issue_line(e) for e in entries
                      if e["issue"]["criterion"] == criterion and bool(e["issue"].get("minor")) == minor]
    return lines


def render(record, failed=None):
    lines = ["| Lens | Model (connection) | Score | Verdict |", "|---|---|---|---|"]
    for review in record.get("reviews", []):
        lines.append(f"| {review['reviewer']} | {review['model']} ({review['provider_instance']}) "
                     f"| {review['score']} | {review['verdict']} |")
    lines += ["", f"**Plan score** {record.get('plan_score')} · **lowest** {record.get('lowest')} "
                  f"· **spread** {record.get('spread')} (a trend: the gate decides on votes)"]
    lines += ["", f"**Gate decision: {record['decision']}** (rule `{record['rule']}`)"]
    lines += [f"- {reason}" for reason in record.get("reasons", [])]

    flags = record.get("risk_flags", [])
    if flags:
        tiers = record.get("risk_flag_tiers", {})
        accepted = set(record.get("accepted_flags", []))
        named = [f"`{flag}` ({tiers.get(flag, 'unknown')}"
                 f"{', accepted by the owner' if flag in accepted else ''})" for flag in flags]
        lines += ["", "**Risk flags:** " + ", ".join(named)]

    blockers = record.get("blockers", [])
    if blockers:
        lines += ["", "**Blockers**", ""]
        for number, entry in enumerate(blockers, 1):
            blocker = entry["blocker"]
            lines.append(f"{number}. **{blocker['question']}** ({entry['reviewer']}) "
                         f"Why the owner: {blocker['why_owner']}. Evidence: {blocker['evidence']}")
    else:
        lines += ["", "**Blockers:** none."]

    issues = record.get("issues", [])
    counted = [e for e in issues if e["issue"].get("scope") != "untouched"]
    noted = [e for e in issues if e["issue"].get("scope") == "untouched"]
    lines += ["", "**Issues**" if counted else "**Issues:** none."]
    lines += issue_groups(counted)
    if noted:
        lines += ["", "**Noted, not blocking** (in text this Revise did not change)"]
        lines += issue_groups(noted)

    if failed:
        lines += ["", "**Failed reviewers**"] + [f"- {lens}: {reason}" for lens, reason in failed.items()]
    else:
        lines += ["", "**Failed reviewers:** none."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Write a Council round's summary.md from its decision.json.")
    parser.add_argument("round_dir", type=Path)
    parser.add_argument("--failed", action="append", default=[],
                        help="<lens>=<reason> for a reviewer that left no valid review; repeatable")
    args = parser.parse_args(argv)
    failed = {}
    for item in args.failed:
        lens, _, reason = item.partition("=")
        failed[lens.strip()] = reason.strip() or "no reason given"
    try:
        record = json.loads((args.round_dir / "decision.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"error: cannot read decision.json: {error}", file=sys.stderr)
        return 2
    out = args.round_dir / "summary.md"
    out.write_text(render(record, failed), encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
