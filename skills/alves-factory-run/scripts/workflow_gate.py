"""Decide and record what a project's Workflow lets a ticket do, from planning to promotion.

    python workflow_gate.py <action> --ref <upstream-ref> --project <Linear project> [options]

Every project runs one Workflow (references/workflows.md). Under `standard` every Plan gets a
Council round. Under `risk-based-review` a Plan with no Risk flags, no Blockers and no approved UX
or Design work skips it, with a Gate decision bound to the Plan, the ticket requirements, the base
commit and the effective policy. The implementation path is the same for every Workflow: the
publication, completion and promotion guards check the exact commit, and exposure holds stop
publication until they are cleared.

The Factory ticket holds three documents: the Workflow record (the Workflow and its events, with
each Run's start and finish), the Workflow Gate decision, and the Workflow usage receipts, per
references/usage-record.md. `decide` and `claim` refuse an attempt without its recorded Run start.
`--dry-tracker <dir>` keeps them in local files and never writes to Linear.
"""

import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import linear
import plan_reuse
from usage import FIELDS
from factory_home import factory_home

REVIEW_SCRIPTS = Path(__file__).resolve().parents[2] / "alves-factory-review" / "scripts"
sys.path.insert(0, str(REVIEW_SCRIPTS))
import gate  # noqa: E402

RECORD = "Workflow record"
DECISION = "Workflow Gate decision"
USAGE = "Workflow usage"
VERIFICATION = "Workflow verification"
SKIPPING = "risk-based-review"
LARGE_CHANGE = 15
OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
VOLATILE_TICKET_LINE = re.compile(r"^- \*\*(?:Status|Base commit):\*\* .*\n", re.M)
EVENT_KINDS = ("intervention", "defect", "repair", "replan-claimed", "promotion")
RUNS = ("planning", "implementation")
OUTCOMES = ("succeeded", "needs-human", "blocked", "handoff", "replanned", "failed")
WEB_URL = re.compile(r"https?://\S+")
COLLECTION_FAILED = "Claude collection failed"


class WorkflowError(Exception):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc)


def timestamp(value):
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise WorkflowError("Workflow timestamps require a time zone")
    return moment


def utc(value):
    return timestamp(value).astimezone(timezone.utc).isoformat()


def web_link(value):
    """A finish link given as `<title>=<url>`."""
    title, _, url = value.partition("=")
    if not title.strip() or not WEB_URL.fullmatch(url):
        raise WorkflowError(f"a link is <title>=<url>, not {value!r}")
    return {"title": title.strip(), "url": url}


def parse_receipt(raw):
    """A well-formed receipt's measurement fields. Nothing else reaches the shared record."""
    def fail():
        raise WorkflowError("invalid Claude usage receipt")

    def text(value):
        return value if isinstance(value, str) and value else fail()

    def items(value):
        return value if isinstance(value, list) else fail()

    def fields(value):
        return value if isinstance(value, dict) else fail()

    def count(value):
        return value if type(value) is int and value >= 0 else fail()

    if fields(raw).get("provider") != "claude":
        fail()
    return {
        "provider": "claude",
        "expected": [text(stage) for stage in items(raw.get("expected"))],
        "sessions": [{"id": text(session.get("id")), "stage": text(session.get("stage")),
                      "started_at": utc(text(session.get("started_at"))),
                      "turns": [{"id": text(turn.get("id")), "at": utc(text(turn.get("at"))),
                                 **{name: count(turn.get(name)) for name in FIELDS}}
                                for turn in map(fields, items(session.get("turns")))]}
                     for session in map(fields, items(raw.get("sessions")))],
        "missing": [text(line) for line in items(raw.get("missing"))],
        "gaps": [{"stage": None if gap.get("stage") is None else text(gap.get("stage")),
                  "reason": text(gap.get("reason"))} for gap in map(fields, items(raw.get("gaps")))],
    }


def normalized_ticket(ticket):
    # Tracker state and base commit have their own lifecycle. Preserve every source section.
    header, separator, body = ticket.partition("\n## Description\n")
    return VOLATILE_TICKET_LINE.sub("", header) + separator + body


def repo_path(value):
    if not isinstance(value, str) or not value or re.search(r"[\\\\:\x00-\x1f*?\[\]]", value):
        return False
    path = PurePosixPath(value)
    return not path.is_absolute() and path.as_posix() == value and all(
        part.casefold() not in {".", "..", ".git"} and not part.endswith((".", " "))
        for part in value.split("/"))


def input_identity(plan, ticket, base, policy):
    return {"plan": digest(plan), "requirements": digest(normalized_ticket(ticket)),
            "base": base, "policy": digest(policy)}


def skip_candidate(workflow, plan, ticket, base, policy, protected=False):
    """Return (bound inputs, reason). Anything unproven sends the Plan to a Council round."""
    if workflow != SKIPPING:
        return None, f"the {workflow} Workflow gives every Plan a Council round"
    if protected:
        return None, "approved UX or Design work gets a Council round"
    task_files = plan_reuse.files_blocks(plan)
    named = plan_reuse.plan_files(plan)
    revision = plan_reuse.frontmatter_value(plan, "revision")
    if (not task_files or not named or not revision or not revision.isdecimal() or
            not OID.fullmatch(base or "") or plan_reuse.frontmatter_value(plan, "base_commit") != base):
        return None, "the Plan has no verifiable tasks, revision or base"
    if (plan_reuse.frontmatter_value(plan, "risk_flags") != "[]" or
            plan_reuse.frontmatter_value(plan, "blockers") != "[]"):
        return None, "the Plan declares Risk flags or Blockers"
    listed = set()
    for block in task_files:
        for line in block.splitlines()[1:]:
            paths = [plan_reuse.LINE_SUFFIX.sub("", token) for token in plan_reuse.PATH_TOKEN.findall(line)]
            if not paths or not all(repo_path(path) for path in paths):
                return None, "a task has an ambiguous file path"
            listed.update(paths)
    files = sorted(listed | set(named))
    if len(files) > LARGE_CHANGE:
        return None, f"the Plan changes more than {LARGE_CHANGE} files (large-change)"
    return {"revision": int(revision), "inputs": input_identity(plan, ticket, base, policy),
            "files": files}, "no Risk flags"


def decision_for(workflow, candidate):
    if candidate:
        return {"decision": "review-skipped", "workflow": workflow, **candidate, "risk_flags": []}
    return {"decision": "full-review", "workflow": workflow}


def git_output(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    return result.stdout


def check_scope(repo, base, head, files):
    """Paths the branch changed that the skipped Plan did not name, or with unusual file modes."""
    if not all(isinstance(commit, str) and OID.fullmatch(commit) for commit in (base, head)):
        raise WorkflowError("scope check requires full commit hashes")
    git_output(repo, "merge-base", "--is-ancestor", base, head)
    rows = git_output(repo, "diff", "--raw", "--no-renames", "-z", base, head, "--").split(b"\0")
    allowed = set(files)
    unexpected = []
    for meta, filename in zip(rows[0:-1:2], rows[1:-1:2]):
        path = filename.decode("utf-8", errors="backslashreplace")
        old_mode, mode, *_ = meta.lstrip(b":").split()
        if path not in allowed or {old_mode, mode} - {b"000000", b"100644", b"100755"}:
            unexpected.append(path)
    return unexpected


def document(store, ticket, title, default=None):
    try:
        source = store.get_doc(ticket, title)
    except linear.LinearError as error:
        if f"has no document titled {title!r}" in str(error):
            return default
        raise
    value = json.loads(source["content"])
    if not isinstance(value, dict):
        raise WorkflowError(f"invalid {title} document")
    return value


def put(store, ticket, title, value):
    store.put_doc(ticket, title, json.dumps(value, indent=2, ensure_ascii=True))


def ensure_record(store, ticket, workflow):
    record = document(store, ticket, RECORD)
    if not record:
        record = {"workflow": workflow, "events": {}}
        put(store, ticket, RECORD, record)
    return record


def merge_event(store, ticket, key, event, exact=False):
    """One run owns a ticket at a time. A repeated key keeps the original event.

    A replay may not change a field it carries; an exact replay may not add or drop one either.
    """
    record = document(store, ticket, RECORD)
    if not record:
        raise WorkflowError("ticket has no Workflow record")
    stored = record.setdefault("events", {}).setdefault(key, event)
    if stored is event:
        put(store, ticket, RECORD, record)
    elif any(event.get(field) != stored.get(field)
             for field in (event.keys() | stored.keys() if exact else event.keys()) if field != "at"):
        raise WorkflowError(f"conflicting Workflow event {key}")
    return stored


def run_start(record, attempt, run=None):
    """The attempt's Run start. With run, the attempt must be an unfinished Run of that kind."""
    events = (record or {}).get("events", {})
    start = events.get("attempt:" + attempt)
    if not start or start.get("run") not in RUNS:
        raise WorkflowError(f"attempt {attempt} has no recorded Run start")
    if run and (start["run"] != run or "finish:" + attempt in events):
        raise WorkflowError(f"attempt {attempt} is not an unfinished {run} Run")
    return start


def protected_issue(issue):
    labels = [item["name"].casefold() for item in issue.get("labels", {}).get("nodes", [])]
    docs = [item["title"].casefold() for item in issue.get("documents", {}).get("nodes", [])]
    return ("ux-candidate" in labels or any(label.startswith("ux-candidate:") for label in labels) or
            any(title == "ux acceptance" or title.startswith("design handoff") for title in docs))


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def read_text(path):
    return Path(path).read_text(encoding="utf-8-sig")


def verification_reasons(head, review, verification, require_clean):
    reasons = []
    if not OID.fullmatch(head or ""):
        reasons.append("a full commit hash is required")
    if review.get("head") != head or review.get("result") not in {"clean", "unresolved", "incomplete"}:
        reasons.append("there is no publishable Diff decision for this commit")
    elif require_clean and review["result"] != "clean":
        reasons.append("the Diff review is not clean")
    checks = verification.get("checks")
    if (verification.get("head") != head or not isinstance(checks, list) or not checks
            or any(not isinstance(check, dict) or not check.get("command") or check.get("result") != "pass"
                   for check in checks)):
        reasons.append("passing local checks are required for this commit")
    return reasons


def ci_reasons(head, ci):
    checks = ci.get("checks")
    if ci.get("head") != head or not isinstance(checks, list):
        return ["CI was not read for this commit"]
    if not checks and ci.get("configured") is not False:
        return ["CI checks were expected"]
    if checks and (any(not isinstance(check, dict) or check.get("bucket") not in {"pass", "skipping"}
                       for check in checks) or not any(check.get("bucket") == "pass" for check in checks)):
        return ["CI must pass"]
    return []


def write_result(path, result):
    if path:
        Path(path).write_text(json.dumps(result, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return result


class DryTracker:
    """Local tracker document adapter for the normal Workflow commands in dry runs."""

    def __init__(self, root, project):
        self.root = Path(root)
        self.project = project
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, ticket, title):
        return self.root / (digest([ticket, title]) + ".json")

    def get_doc(self, ticket, title):
        try:
            return {"content": self.path(ticket, title).read_text(encoding="utf-8")}
        except FileNotFoundError as error:
            raise linear.LinearError(f"{ticket} has no document titled {title!r}") from error

    def put_doc(self, ticket, title, content):
        self.path(ticket, title).write_text(content, encoding="utf-8")

    def get_project_doc(self, project, title):
        path = self.path(["project", project], title)
        return {"content": path.read_text(encoding="utf-8")} if path.exists() else None

    def put_project_doc(self, project, title, content):
        self.path(["project", project], title).write_text(content, encoding="utf-8")

    def work_issue(self, ref):
        return {"identifier": ref, "project": {"name": self.project}}

    def set_state(self, ref, name):
        write_result(self.root / (digest(ref) + "-status.json"), {"ticket": ref, "status": name})


def plan_inputs(workdir):
    return read_text(workdir / "PLAN.md"), read_text(workdir / "ticket.md")


def restore_full_review(store, ticket, reason):
    issue = store.work_issue(ticket)
    labels = {item.get("name") for item in issue.get("labels", {}).get("nodes", [])}
    if not isinstance(store, DryTracker) and "gate:review-skipped" not in labels:
        raise WorkflowError("a skipped-Plan recovery requires the skipped-review label")
    previous = document(store, ticket, DECISION, {})
    put(store, ticket, DECISION, {"decision": "full-review", "forced": True, "reason": reason,
                                  "workflow": previous.get("workflow")})
    if not isinstance(store, DryTracker):
        store.set_label(ticket, "gate:revise")
        store.comment(ticket, "## Plan review required\n\nThe Gate decision that skipped the Council round "
                      "could not be verified. " + reason)
    store.set_state(ticket, "Ready")
    return {"decision": "replan", "reason": reason}


def run_action(args, store, workflow, instant):
    key = store.work_issue(args.ticket)["identifier"] if args.ticket else None
    if args.action in {"decide", "claim"}:
        # Every dispatch after these belongs to a Run whose start is already on the ticket.
        run_start(document(store, key, RECORD), args.attempt,
                  "planning" if args.action == "decide" else "implementation")

    if args.action == "start":
        project_name = (store.work_issue(key).get("project") or {}).get("name")
        if not project_name:
            raise WorkflowError("the Factory ticket has no Linear project")
        started = utc(args.started_at)
        if timestamp(started) > instant:
            raise WorkflowError("a Run cannot start in the future")
        record = ensure_record(store, key, workflow)
        # Implementation follows the Workflow the ticket was planned under; planning takes the project's.
        event = {"kind": "attempt", "at": instant.isoformat(), "started_at": started, "run": args.run,
                 "project": project_name, "workflow": workflow if args.run == "planning" else record["workflow"]}
        if args.thread:
            if not WEB_URL.fullmatch(args.thread):
                raise WorkflowError("the thread must be a URL")
            event["thread"] = args.thread
        return merge_event(store, key, "attempt:" + args.attempt, event, exact=True)

    if args.action == "finish":
        start = run_start(document(store, key, RECORD), args.attempt)
        finished = utc(args.finished_at)
        if timestamp(finished) < timestamp(start["started_at"]):
            raise WorkflowError("a Run cannot finish before it started")
        event = {"kind": "finish", "attempt": args.attempt, "at": instant.isoformat(),
                 "finished_at": finished, "outcome": args.outcome}
        if args.link:
            event["links"] = [web_link(value) for value in args.link]
        return merge_event(store, key, "finish:" + args.attempt, event, exact=True)

    if args.action == "decide":
        issue = store.work_issue(key)
        record = ensure_record(store, key, workflow)
        if record.get("workflow") != workflow:
            # A ticket planned again takes the project's current Workflow.
            record["workflow"] = workflow
            put(store, key, RECORD, record)
        plan, ticket = plan_inputs(args.work_dir)
        candidate, why = skip_candidate(workflow, plan, ticket, args.base, gate.load_policy(args.policy),
                                        protected_issue(issue) or args.protected)
        previous = document(store, key, DECISION, {})
        if candidate and ("replan" in record["events"] or previous.get("forced") is True):
            candidate, why = None, "a returned Plan always gets a Council round"
        decision = decision_for(workflow, candidate)
        if candidate:
            if not args.dry_tracker and read_text(args.work_dir / "PLAN.md") != (
                store.get_doc(key, "Plan")["content"].replace("\r\n", "\n")
            ):
                raise WorkflowError("publish the exact Plan before writing its Gate decision")
            put(store, key, DECISION, decision)
            return decision
        return {**decision, "reason": why}

    if args.action == "usage":
        start = run_start(document(store, key, RECORD), args.attempt)
        receipt = parse_receipt(read_json(args.file)) if args.file else {
            "provider": "claude", "expected": list(dict.fromkeys(args.expected_stage)), "sessions": [],
            "missing": [COLLECTION_FAILED], "gaps": [{"stage": None, "reason": COLLECTION_FAILED}]}
        usage = document(store, key, USAGE, {"attempts": {}})
        usage.setdefault("attempts", {})[args.attempt] = {"workflow": start["workflow"], **receipt}
        put(store, key, USAGE, usage)
        return {"recorded": args.attempt, "workflow": start["workflow"]}

    if args.action == "event":
        if args.event_id.startswith(("attempt:", "finish:")):
            raise WorkflowError("record a Run start or finish with the start or finish action")
        ensure_record(store, key, workflow)
        detail = read_json(args.file) if args.file else {}
        return merge_event(store, key, args.event_id, {**detail, "kind": args.kind, "at": instant.isoformat()})

    record = document(store, key, RECORD)
    if not record:
        if args.skipped and args.action == "replan":
            return restore_full_review(store, key, "the ticket has no Workflow record")
        if args.action in {"publish", "complete", "promote"}:
            return {"allowed": False, "reasons": ["the ticket has no Workflow record"]}
        else:
            return {"decision": "full-review", "workflow": workflow, "reason": "the ticket has no Workflow record"}

    if args.action == "status":
        return {"workflow": record["workflow"], "events": record["events"],
                "decision": document(store, key, DECISION, {})}

    if args.action == "claim":
        # Read the live gate label as well as honoring a simulated dry-run label.
        issue = store.work_issue(key)
        labels = {item.get("name") for item in issue.get("labels", {}).get("nodes", [])}
        result = {"decision": "full-review", "workflow": record["workflow"]}
        if args.skipped or "gate:review-skipped" in labels:
            decision = document(store, key, DECISION, {})
            if not decision:
                return restore_full_review(store, key, "the ticket has no Gate decision")
            # The ticket finishes on the Workflow it was planned under.
            planned = decision.get("workflow") or record["workflow"]
            plan, ticket = plan_inputs(args.work_dir)
            candidate, why = skip_candidate(planned, plan, ticket, args.base, gate.load_policy(args.policy),
                                            protected_issue(issue))
            if "replan" in record["events"] or decision != decision_for(planned, candidate):
                return {**result, "decision": "replan", "reason": why if not candidate else "the Gate inputs changed"}
            result = decision
        merge_event(store, key, "started", {"kind": "started", "at": instant.isoformat()})
        return result

    if args.action == "replan":
        if "replan" in record["events"]:
            if args.resume_transition and not record["events"].get("replan-claimed"):
                store.set_state(key, "Ready")
                return {"decision": "replan", "retry": True}
            return {"decision": "stop", "reason": "the automatic replan was already used"}
        details = read_json(args.file) if args.file else {"reason": args.reason}
        merge_event(store, key, "replan", {"kind": "replan", "at": instant.isoformat(), "findings": details})
        store.set_state(key, "Ready")
        return {"decision": "replan"}

    if args.action == "resolve-hold":
        details = read_json(args.file)
        held_head = details.get("held_head")
        approval = details.get("owner_decision")
        if (not isinstance(held_head, str) or not OID.fullmatch(held_head) or held_head == args.head
                or not isinstance(approval, str) or not approval.strip()
                or f"hold:{held_head}" not in record["events"]):
            raise WorkflowError("resolution requires the held commit, a different verified commit, and an owner decision")
        reasons = verification_reasons(args.head, read_json(args.review), read_json(args.verification), True)
        if reasons:
            return {"allowed": False, "reasons": reasons}
        merge_event(store, key, f"cleared:{held_head}", {
            "kind": "cleared", "head": held_head, "resolved_in": args.head,
            "at": instant.isoformat(), "owner_decision": approval,
        })
        return {"allowed": True}

    if args.action == "adjudicate":
        if not OID.fullmatch(args.head):
            raise WorkflowError("an adjudication requires a full commit hash")
        if f"hold:{args.head}" not in record["events"]:
            raise WorkflowError("the exposure hold must be recorded before adjudication")
        event_id = f"adjudication:{args.head}"
        if event_id in record["events"]:
            return {"reserved": False, "reason": "the exposure recheck was already reserved"}
        merge_event(store, key, event_id, {"kind": "adjudication", "head": args.head, "at": instant.isoformat()})
        return {"reserved": True}

    if args.action in {"publish", "complete", "promote"}:
        head = args.head
        if args.action == "promote":
            receipt = document(store, key, VERIFICATION, {})
            review, verification = receipt.get("review", {}), receipt.get("verification", {})
        else:
            review = read_json(args.review)
            verification = read_json(args.verification)
        hold_id = f"hold:{head}"
        if review.get("result") == "hold" and review.get("head") == head and OID.fullmatch(head):
            finding_ids = sorted(finding["id"] for finding in review["majors"])
            if not finding_ids or any(not OID.fullmatch(item) for item in finding_ids):
                raise WorkflowError("invalid exposure finding identities")
            merge_event(store, key, hold_id, {"kind": "hold", "head": head, "findings": finding_ids,
                                              "at": instant.isoformat()})
            return {"allowed": False, "reasons": ["hold the push while the exposure finding is unresolved"]}
        hold = record["events"].get(hold_id)
        if (hold and review.get("head") == head and review.get("cleared_exposure") == hold["findings"]
                and f"adjudication:{head}" in record["events"]):
            merge_event(store, key, f"cleared:{head}", {"kind": "cleared", "head": head, "at": instant.isoformat()})
            record = document(store, key, RECORD)
        if args.action == "publish" and args.repo and "replan" not in record["events"]:
            decision = document(store, key, DECISION, {})
            if decision.get("decision") == "review-skipped":
                unexpected = check_scope(args.repo, decision["inputs"]["base"], head, decision["files"])
                if unexpected:
                    return {"allowed": False, "decision": "replan",
                            "reasons": ["the branch changed files the skipped Plan did not name"],
                            "unexpected": unexpected}
        reasons = verification_reasons(head, review, verification, args.action != "publish")
        for event in record["events"].values():
            if event["kind"] != "hold":
                continue
            clearance = record["events"].get(f"cleared:{event['head']}")
            if not clearance or (clearance.get("resolved_in") and event["head"] == head):
                reasons.append("the ticket has an unresolved exposure hold for publication")
                break
        if args.action in {"complete", "promote"}:
            reasons.extend(ci_reasons(head, read_json(args.ci)))
        if args.action == "complete" and not reasons:
            receipt = {"head": head, "review": review["result"], "local_checks": verification["checks"],
                       "kind": "complete", "at": instant.isoformat()}
            merge_event(store, key, f"complete:{head}", receipt)
            put(store, key, VERIFICATION, {"review": review, "verification": verification})
        if args.action == "promote" and f"complete:{head}" not in record["events"]:
            reasons.append("the current PR commit has no recorded completion")
        return {"allowed": not reasons, "reasons": reasons}

    raise WorkflowError(f"unknown Workflow action {args.action}")


def main(argv=None):
    import argparse
    import project

    parser = argparse.ArgumentParser(description="Decide and record what a project's Workflow allows")
    parser.add_argument("action", choices=("start", "finish", "decide", "claim", "status", "replan", "event",
                                           "publish", "complete", "promote", "scope", "usage", "adjudicate",
                                           "resolve-hold"))
    parser.add_argument("--ref", help="Upstream ref (omit it for a ticket that has none yet)")
    parser.add_argument("--project", required=True, help="matched Factory project")
    parser.add_argument("--config", type=Path, default=factory_home() / "projects.json")
    parser.add_argument("--ticket", help="Factory ticket identifier")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--repo", type=Path, help="implementation worktree for scope and publication checks")
    parser.add_argument("--base", default="")
    parser.add_argument("--policy", action="append", type=Path, default=[])
    parser.add_argument("--head", default="")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--review", type=Path)
    parser.add_argument("--verification", type=Path)
    parser.add_argument("--ci", type=Path)
    parser.add_argument("--reason", default="the Gate inputs changed")
    parser.add_argument("--protected", action="store_true")
    parser.add_argument("--skipped", action="store_true")
    parser.add_argument("--resume-transition", action="store_true")
    parser.add_argument("--kind", choices=EVENT_KINDS)
    parser.add_argument("--event-id")
    parser.add_argument("--attempt", help="the Run's attempt ID")
    parser.add_argument("--run", choices=RUNS)
    parser.add_argument("--started-at", help="the Run's actual start, ISO-8601 with a time zone")
    parser.add_argument("--finished-at", help="the Run's finish, ISO-8601 with a time zone")
    parser.add_argument("--outcome", choices=OUTCOMES)
    parser.add_argument("--thread", help="the Run's thread URL")
    parser.add_argument("--link", action="append", default=[], help="a finish link, <title>=<url>")
    parser.add_argument("--collection-failed", action="store_true",
                        help="publish a receipt whose whole Run is a gap because collection failed")
    parser.add_argument("--expected-stage", action="append", default=[],
                        help="with --collection-failed, a stage the Run dispatched")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-tracker", type=Path, help="use local tracker documents and never write to Linear")
    parser.add_argument("--workflow", choices=("standard", SKIPPING),
                        help="with --dry-tracker, try this Workflow instead of the project's")
    args = parser.parse_args(argv)
    required = {
        "start": ("ticket", "attempt", "run", "started_at"),
        "finish": ("ticket", "attempt", "finished_at", "outcome"),
        "decide": ("ticket", "work_dir", "base", "attempt"), "claim": ("ticket", "work_dir", "base", "attempt"),
        "status": ("ticket",), "replan": ("ticket",),
        "adjudicate": ("ticket", "head"),
        "resolve-hold": ("ticket", "head", "file", "review", "verification"),
        "event": ("ticket", "kind", "event_id"),
        "usage": ("ticket", "attempt"), "scope": ("base", "head", "file"),
        "publish": ("ticket", "head", "review", "verification"),
        "complete": ("ticket", "head", "review", "verification", "ci"),
        "promote": ("ticket", "head", "ci"),
    }
    missing = [arg for arg in required.get(args.action, ()) if not getattr(args, arg)]
    if missing or (args.workflow and not args.dry_tracker):
        parser.error("missing arguments: " + ", ".join(missing or ["dry_tracker (--workflow is for dry runs)"]))
    if args.action == "usage" and bool(args.file) == args.collection_failed:
        parser.error("usage publishes either --file or --collection-failed")
    instant = now()
    try:
        entry = project.find(project.read_config(args.config), ref=args.ref, linear_project=args.project)
        workflow = args.workflow or entry["workflow"]
        if args.action == "scope":
            decision = read_json(args.file)
            result = {"unexpected": check_scope(args.repo or entry["repo"], args.base, args.head,
                                                decision["files"])}
        else:
            store = DryTracker(args.dry_tracker, args.project) if args.dry_tracker else linear.Linear()
            if args.action in {"publish", "resolve-hold"} and (args.repo or not args.dry_tracker):
                args.repo = args.repo or Path(entry["repo"])
                actual = git_output(args.repo, "rev-parse", "HEAD").decode().strip()
                if actual != args.head:
                    raise WorkflowError("the publication check is for a different worktree commit")
                if git_output(args.repo, "diff", "--name-only", "HEAD", "--"):
                    raise WorkflowError("the publication worktree has uncommitted tracked changes")
            result = run_action(args, store, workflow, instant)
        print(json.dumps(write_result(args.out, result), ensure_ascii=True))
    except (WorkflowError, linear.LinearError, project.ProjectError, gate.PolicyError,
            OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
