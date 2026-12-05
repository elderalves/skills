"""Record which Workflows of a Factory project qualify for token coverage claims.

    python coverage.py show --project <Linear project>
    python coverage.py qualify --project <p> --workflow <w> --cutoff <UTC> --evidence <url> [--evidence <url> ...]
    python coverage.py suspend --project <p> --workflow <w> --from <UTC> --reason <text>
    python coverage.py resume --project <p> --workflow <w> --to <UTC>

The Linear project's `Token coverage` document holds, per Workflow, the UTC cutoff from which
every eligible dispatch has a durable Run start, the links to the Runs that qualified it, and
the periods its coverage claim is suspended (references/usage-record.md). Every command prints
the document. Replaying a change leaves the document as it is; a change that contradicts it is
an error (exit 2). `--dry-tracker <dir>` keeps the document in a local file and never writes
to Linear.
"""

import argparse
import json
import sys
from pathlib import Path

import linear
import workflow_gate
from project import WORKFLOWS
from workflow_gate import WEB_URL, timestamp, utc

TITLE = "Token coverage"


class CoverageError(Exception):
    pass


def same_time(a, b):
    return a is not None and b is not None and timestamp(a) == timestamp(b)


def qualified(document, workflow):
    entry = document["workflows"].get(workflow) or {}
    if not entry.get("cutoff") or not entry.get("evidence"):
        raise CoverageError(f"{workflow} is not qualified in this project")
    entry.setdefault("suspended", [])
    return entry


def qualify(document, workflow, cutoff, evidence):
    entry = document["workflows"].setdefault(workflow, {})
    if not same_time(entry.setdefault("cutoff", cutoff), cutoff):
        raise CoverageError(f"{workflow} is already qualified from {entry['cutoff']}")
    entry["evidence"] = list(dict.fromkeys([*entry.get("evidence", []), *evidence]))
    entry.setdefault("suspended", [])


def suspend(document, workflow, start, reason):
    if not reason:
        raise CoverageError("a suspension needs a reason")
    suspended = qualified(document, workflow)["suspended"]
    if any(same_time(item.get("from"), start) and item.get("reason") == reason for item in suspended):
        return
    still_open = [item for item in suspended if item.get("to") is None]
    if still_open:
        raise CoverageError(f"{workflow} is already suspended from {still_open[0]['from']}")
    suspended.append({"from": start, "to": None, "reason": reason})


def resume(document, workflow, end):
    suspended = qualified(document, workflow)["suspended"]
    still_open = [item for item in suspended if item.get("to") is None]
    if not still_open:
        if any(same_time(item.get("to"), end) for item in suspended):
            return
        raise CoverageError(f"{workflow} has no open suspension")
    if timestamp(end) < timestamp(still_open[0]["from"]):
        raise CoverageError("a suspension cannot end before it starts")
    still_open[0]["to"] = end


def read(store, project):
    source = store.get_project_doc(project, TITLE)
    document = json.loads(source["content"]) if source else {"workflows": {}}
    if not isinstance(document, dict) or not isinstance(document.get("workflows"), dict):
        raise CoverageError(f"invalid {TITLE} document")
    return document


def main(argv=None):
    parser = argparse.ArgumentParser(description="Record which Workflows of a project qualify for token coverage")
    parser.add_argument("action", choices=("show", "qualify", "suspend", "resume"))
    parser.add_argument("--project", required=True, help="the Factory project's Linear project")
    parser.add_argument("--workflow", choices=WORKFLOWS)
    parser.add_argument("--cutoff", help="UTC time from which every eligible dispatch has a durable start")
    parser.add_argument("--evidence", action="append", default=[], help="link to a Run that qualified it")
    parser.add_argument("--from", dest="start", help="when the suspension starts")
    parser.add_argument("--to", dest="end", help="when the open suspension ends")
    parser.add_argument("--reason", help="why the coverage claim is suspended")
    parser.add_argument("--dry-tracker", type=Path, help="use a local document and never write to Linear")
    args = parser.parse_args(argv)
    required = {"qualify": ("workflow", "cutoff", "evidence"), "suspend": ("workflow", "start", "reason"),
                "resume": ("workflow", "end")}
    missing = [name for name in required.get(args.action, ()) if not getattr(args, name)]
    if missing:
        parser.error("missing arguments: " + ", ".join(missing))
    try:
        if not all(WEB_URL.fullmatch(link) for link in args.evidence):
            raise CoverageError("each piece of evidence is a link")
        store = (workflow_gate.DryTracker(args.dry_tracker, args.project) if args.dry_tracker
                 else linear.Linear())
        document = read(store, args.project)
        before = workflow_gate.canonical(document)
        if args.action == "qualify":
            qualify(document, args.workflow, utc(args.cutoff), args.evidence)
        elif args.action == "suspend":
            suspend(document, args.workflow, utc(args.start), args.reason.strip())
        elif args.action == "resume":
            resume(document, args.workflow, utc(args.end))
        if workflow_gate.canonical(document) != before:
            store.put_project_doc(args.project, TITLE, json.dumps(document, indent=2, ensure_ascii=True))
    except (CoverageError, workflow_gate.WorkflowError, linear.LinearError, ValueError, OSError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True), file=sys.stderr)
        return 2
    print(json.dumps(document, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
