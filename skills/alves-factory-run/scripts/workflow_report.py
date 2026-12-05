"""Report Claude usage per completed ticket, by Workflow and project, from Factory ticket receipts.

    python workflow_report.py [--linear-project <name> ...] [--since <ISO-8601>] [--config FILE]

Reads each Factory ticket's Workflow record and Workflow usage documents (workflow_gate.py) and
groups tickets by the Workflow they actually ran, not the project's current setting. It makes no
tracker writes and reaches no verdict: the owner compares the numbers (references/workflows.md).
"""

import argparse
import json
import sys
from collections import Counter
from datetime import timedelta
from statistics import median

import linear
import project
import workflow_gate
from factory_home import factory_home
from usage import FIELDS

FOLLOW_UP = timedelta(days=14)


def empty_group():
    return {"tickets": 0, "completed": 0, "tokens": dict.fromkeys(FIELDS, 0), "missing": [],
            "repairs": 0, "replans": 0, "owner_interventions": 0, "defects": 0, "skipped_plans": 0,
            "time_to_complete": []}


def report(tickets, instant):
    """tickets: [{"ticket", "project", "record", "decision", "usage"}]. Returns groups keyed `workflow · project`."""
    groups = {}
    owners = {}
    for item in tickets:
        record = item.get("record") or {}
        if not record:
            continue
        ref = item["ticket"]
        events = record.get("events", {})
        group = groups.setdefault(f"{record.get('workflow', 'standard')} · {item['project']}", empty_group())
        group["tickets"] += 1
        if (item.get("decision") or {}).get("decision") == "review-skipped":
            group["skipped_plans"] += 1
        # A Run start records its actual start; a legacy attempt event only when it was written.
        started = min((workflow_gate.timestamp(event.get("started_at") or event["at"]) for event in events.values()
                       if event.get("kind") == "attempt"), default=None)
        completed = min((workflow_gate.timestamp(event["at"]) for event in events.values()
                         if event.get("kind") == "complete" and workflow_gate.timestamp(event["at"]) <= instant),
                        default=None)
        if completed:
            group["completed"] += 1
            if started:
                group["time_to_complete"].append((completed - started).total_seconds())
        for event in events.values():
            kind = event.get("kind")
            if kind in {"repair", "replan", "intervention"}:
                group[{"repair": "repairs", "replan": "replans", "intervention": "owner_interventions"}[kind]] += 1
            if (kind == "defect" and event.get("material") is True and event.get("evidence") and completed
                    and completed <= workflow_gate.timestamp(event["at"]) <= completed + FOLLOW_UP):
                group["defects"] += 1

        receipts = (item.get("usage") or {}).get("attempts", {})
        attempts = {key.removeprefix("attempt:") for key, event in events.items() if event.get("kind") == "attempt"}
        if not attempts:
            group["missing"].append(f"{ref}: no attempt recorded")
        for attempt in sorted(attempts - receipts.keys()):
            group["missing"].append(f"{ref}: no usage receipt for {attempt}")
        turns = {}
        for attempt, receipt in receipts.items():
            if attempt not in attempts:
                continue
            group["missing"].extend(f"{ref}: {reason}" for reason in receipt.get("missing", []))
            for session in receipt.get("sessions", []):
                for turn in session.get("turns", []):
                    identity = session["id"], turn["id"]
                    if identity in turns and turns[identity] != turn:
                        group["missing"].append(f"{ref}: conflicting receipt for a Claude turn")
                    else:
                        turns[identity] = turn
        sums = Counter()
        for identity, turn in turns.items():
            prior = owners.setdefault(identity, ref)
            if prior != ref:
                group["missing"].append(f"{ref}: Claude usage overlaps ticket {prior}")
                continue
            sums.update({field: turn[field] for field in FIELDS})
        for field in FIELDS:
            group["tokens"][field] += sums[field]

    for group in groups.values():
        group["total_tokens"] = sum(group["tokens"].values())
        group["tokens_per_completed"] = group["total_tokens"] / group["completed"] if group["completed"] else None
        times = group.pop("time_to_complete")
        group["median_seconds_to_complete"] = median(times) if times else None
        for key in ("owner_interventions", "defects", "repairs", "replans"):
            group[f"{key}_per_ticket"] = group[key] / group["tickets"]
        group["missing"] = sorted(set(group["missing"]))
    return {"as_of": instant.isoformat(), "groups": dict(sorted(groups.items()))}


def collect(config, names, store, since=None):
    team = config.get("linear_team")
    if not isinstance(team, str) or not team.strip():
        raise project.ProjectError("projects.json has no linear_team")
    tickets = []
    for name in names:
        for issue in store.list_all(team, name):
            ref = issue["identifier"]
            record = workflow_gate.document(store, ref, workflow_gate.RECORD)
            if not record:
                continue
            if since and not any(workflow_gate.timestamp(event["at"]) >= since
                                 for event in record.get("events", {}).values()):
                continue
            tickets.append({"ticket": ref, "project": name, "record": record,
                            "decision": workflow_gate.document(store, ref, workflow_gate.DECISION, {}),
                            "usage": workflow_gate.document(store, ref, workflow_gate.USAGE, {})})
    return tickets


def main(argv=None):
    parser = argparse.ArgumentParser(description="Report Claude usage per completed ticket by Workflow and project")
    parser.add_argument("--linear-project", action="append", default=[],
                        help="a Linear project to include (default: every configured project)")
    parser.add_argument("--since", help="only tickets with a Workflow event at or after this ISO-8601 time")
    parser.add_argument("--config", default=str(factory_home() / "projects.json"))
    args = parser.parse_args(argv)
    try:
        config = project.read_config(args.config)
        names = args.linear_project or sorted({entry["linear_project"] for entry in project.entries(config)
                                               if entry.get("linear_project")})
        since = workflow_gate.timestamp(args.since) if args.since else None
        result = report(collect(config, names, linear.Linear(), since), workflow_gate.now())
    except (project.ProjectError, linear.LinearError, workflow_gate.WorkflowError, ValueError, KeyError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
