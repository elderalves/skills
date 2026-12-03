"""Admission and durable coordination for the Empower Widgets Plan review pilot."""

import hashlib
import json
import re
import secrets
import socket
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

import linear
import plan_reuse
from factory_home import factory_home

REVIEW_SCRIPTS = Path(__file__).resolve().parents[2] / "alves-factory-review" / "scripts"
sys.path.insert(0, str(REVIEW_SCRIPTS))
import gate  # noqa: E402

PROJECT = "Empower Widgets"
MATCH = "RTP-"
ROSTER = "Plan review pilot roster"
RECORD = "Plan review pilot"
DECISION = "Plan review pilot decision"
MAX_TICKETS = 20
DURATION = timedelta(weeks=6)
FOLLOW_UP = timedelta(days=14)
ARMS = ("baseline", "pilot")
OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
VOLATILE_TICKET_LINE = re.compile(r"^- \*\*(?:Status|Base commit):\*\* .*\n", re.M)


class PilotError(Exception):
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
        raise PilotError("pilot timestamps require a time zone")
    return moment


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


def strings(value):
    return isinstance(value, list) and bool(value) and all(
        isinstance(item, str) and item.strip() for item in value)


def project_settings(entry, dry_run=False, existing=False):
    settings = entry.get("plan_review_pilot")
    if (entry.get("match"), entry.get("linear_project")) != (MATCH, PROJECT):
        return None
    if not isinstance(settings, dict) or (not dry_run and settings.get("enabled") is not True
                                          and not (existing and settings.get("id"))):
        return None
    widgets = settings.get("widgets")
    if not isinstance(widgets, dict) or not widgets:
        raise PilotError("configure at least one widget with explicit file paths")
    seen = set()
    for name, paths in widgets.items():
        if not isinstance(name, str) or not name.strip() or not strings(paths) or not all(map(repo_path, paths)):
            raise PilotError("widget paths must be exact, repo-relative file paths")
        folded = {path.casefold() for path in paths}
        if len(folded) != len(paths) or seen & folded:
            raise PilotError("widget paths must be unique across the pilot")
        seen |= folded
    if not dry_run:
        for field in ("id", "record_ticket", "trigger_owner", "started_at"):
            if not isinstance(settings.get(field), str) or not settings[field].strip():
                raise PilotError(f"live enrollment requires {field}")
        timestamp(settings["started_at"])
    return settings


def input_identity(plan, ticket, base, policy, settings):
    return {
        "plan": digest(plan), "requirements": digest(normalized_ticket(ticket)),
        "base": base, "policy": digest(policy), "widgets": digest(settings["widgets"]),
    }


def admission(settings, plan, ticket, base, policy, proof, protected=False):
    """Return (eligibility evidence, reason). A missing fact goes to full review."""
    if protected:
        return None, "an approved UX or design workflow requires full review"
    if not isinstance(proof, dict):
        return None, "eligibility evidence is missing"
    task_files = plan_reuse.files_blocks(plan)
    named = plan_reuse.plan_files(plan)
    revision = plan_reuse.frontmatter_value(plan, "revision")
    if (not task_files or not named or not revision or not revision.isdecimal() or
            not OID.fullmatch(base) or plan_reuse.frontmatter_value(plan, "base_commit") != base):
        return None, "the Plan has no verifiable tasks, revision or base"
    if (plan_reuse.frontmatter_value(plan, "risk_flags") != "[]" or
            plan_reuse.frontmatter_value(plan, "blockers") != "[]"):
        return None, "the Plan has risks, blockers or incomplete declarations"
    widget = proof.get("widget")
    if not isinstance(widget, str) or widget not in settings["widgets"]:
        return None, "the Plan does not name one configured widget"
    if proof.get("kind") not in ("presentation", "existing-behavior-test"):
        return None, "the change is outside the pilot categories"
    files = proof.get("files")
    # Reject ambiguous task file declarations even if the general Plan parser skipped them.
    listed = set()
    for block in task_files:
        for line in block.splitlines()[1:]:
            paths = [plan_reuse.LINE_SUFFIX.sub("", token) for token in plan_reuse.PATH_TOKEN.findall(line)]
            if not paths or not all(repo_path(path) for path in paths):
                return None, "a task has an ambiguous file path"
            listed.update(paths)
    if (not strings(files) or not all(map(repo_path, files)) or
            set(files) != listed or not set(named).issubset(files) or
            not set(files).issubset(settings["widgets"][widget])):
        return None, "the Plan includes files outside the confirmed widget scope"
    criteria = proof.get("criteria")
    description = plan_reuse.section(ticket, "Description")
    requirements = plan_reuse.section(plan, "Requirements")
    if (not strings(criteria) or not description or not requirements or
            any(quote not in description or quote not in requirements for quote in criteria)):
        return None, "the Plan lacks quoted acceptance criteria from the ticket description"
    checks = proof.get("checks")
    pattern = proof.get("pattern")
    if (not strings(checks) or any(command not in plan for command in checks) or
            not isinstance(pattern, str) or not pattern.strip() or pattern not in plan):
        return None, "the Plan lacks its verification commands or an existing pattern"
    evidence = {field: proof[field] for field in ("widget", "kind", "files", "criteria", "checks", "pattern")}
    return {"revision": int(revision), "inputs": input_identity(plan, ticket, base, policy, settings),
            "evidence": evidence}, "eligible"


def git_output(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    return result.stdout


def check_scope(repo, base, head, files):
    if not all(isinstance(commit, str) and OID.fullmatch(commit) for commit in (base, head)):
        raise PilotError("scope check requires full commit hashes")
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


def assign(roster, ticket, instant, choose=secrets.randbelow):
    entries = roster["assignments"]
    if ticket in entries:
        return entries[ticket]
    begin = timestamp(roster["started_at"])
    if roster.get("paused") or instant < begin or instant >= begin + DURATION or len(entries) >= MAX_TICKETS:
        return None
    ordered = sorted(entries.values(), key=lambda item: item["order"])
    position = len(ordered)
    arm = (ARMS[choose(2)] if position % 2 == 0 else
           next(arm for arm in ARMS if arm != ordered[-1]["arm"]))
    assignment = {"pilot_id": roster["pilot_id"], "ticket": ticket, "order": position + 1,
                  "arm": arm, "assigned_at": instant.isoformat()}
    entries[ticket] = assignment
    if len(entries) == MAX_TICKETS:
        roster["closed_at"] = instant.isoformat()
    return assignment


@contextmanager
def enrollment_lock(path):
    """Serialize on the configured Trigger owner. The OS releases this lock on exit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def document(store, ticket, title, default=None):
    try:
        source = store.get_doc(ticket, title)
    except linear.LinearError as error:
        if f"has no document titled {title!r}" in str(error):
            return default
        raise
    value = json.loads(source["content"])
    if not isinstance(value, dict):
        raise PilotError(f"invalid {title} document")
    return value


def put(store, ticket, title, value):
    store.put_doc(ticket, title, json.dumps(value, indent=2, ensure_ascii=True))


def load_roster(store, settings):
    roster = document(store, settings["record_ticket"], ROSTER, {
        "pilot_id": settings["id"], "started_at": settings["started_at"], "assignments": {},
    })
    if (roster["pilot_id"] != settings["id"] or
            timestamp(roster["started_at"]) != timestamp(settings["started_at"])):
        raise PilotError("pilot identity or activation time differs from the durable roster")
    return roster


def owner_lock(settings, store):
    if socket.gethostname().casefold() != settings["trigger_owner"].casefold():
        raise PilotError("only the configured Trigger owner can change enrollment or pause")
    state = store.root if isinstance(store, DryTracker) else factory_home() / "runs"
    lock = state / ("plan-review-pilot-" + digest(settings["record_ticket"]) + ".lock")
    return enrollment_lock(lock)


def roster_change(store, settings, change):
    with owner_lock(settings, store):
        roster = load_roster(store, settings)
        before = canonical(roster)
        result = change(roster)
        if canonical(roster) != before:
            put(store, settings["record_ticket"], ROSTER, roster)
        return result


def enroll(store, settings, ticket, candidate, instant):
    issue = store.work_issue(ticket)
    if (issue.get("project") or {}).get("name") != PROJECT:
        raise PilotError("ticket is outside Empower Widgets")
    key = issue["identifier"]
    existing = document(store, key, RECORD, {})
    if existing.get("assignment"):
        roster = load_roster(store, settings)
        if roster["assignments"].get(key) != existing["assignment"]:
            raise PilotError("ticket assignment differs from the durable roster")
        return existing
    with owner_lock(settings, store):
        roster = load_roster(store, settings)
        existing = document(store, key, RECORD, {})
        if existing.get("assignment"):
            if roster["assignments"].get(key) != existing["assignment"]:
                raise PilotError("ticket assignment differs from the durable roster")
            return existing
        assignment = roster["assignments"].get(key)
        if not assignment and candidate:
            assignment = assign(roster, key, instant)
            if assignment:
                put(store, settings["record_ticket"], ROSTER, roster)
        if not assignment:
            return None
        # Recover the same slot after a failure between roster creation and the ticket receipt.
        record = {"assignment": assignment, "events": {}}
        put(store, key, RECORD, record)
        return record


def decision_for(assignment, candidate, paused=False, forced=False):
    if assignment and assignment["arm"] == "pilot" and candidate and not paused and not forced:
        return {"decision": "review-skipped", "assignment": assignment, **candidate, "risk_flags": []}
    return {"decision": "full-review", "assignment": assignment}


def verify_decision(decision, assignment, candidate):
    return (bool(candidate) and assignment.get("arm") == "pilot" and
            decision == decision_for(assignment, candidate))


def protected_issue(issue):
    labels = [item["name"].casefold() for item in issue.get("labels", {}).get("nodes", [])]
    docs = [item["title"].casefold() for item in issue.get("documents", {}).get("nodes", [])]
    return ("ux-candidate" in labels or any(label.startswith("ux-candidate:") for label in labels) or
            any(title == "ux acceptance" or title.startswith("design handoff") for title in docs))


def merge_event(store, ticket, key, event):
    """One workflow owns a ticket at a time. A repeated key keeps the original event."""
    record = document(store, ticket, RECORD)
    if not record or not record.get("assignment"):
        raise PilotError("ticket has no pilot assignment")
    events = record.setdefault("events", {})
    if key not in events:
        events[key] = event
        put(store, ticket, RECORD, record)
    elif events[key] != event and any(
        value != events[key].get(field) for field, value in event.items() if field != "at"
    ):
        raise PilotError(f"conflicting pilot event {key}")
    return events[key]


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def read_text(path):
    return Path(path).read_text(encoding="utf-8-sig")


def disposition(record, roster, started):
    if (not record or record["assignment"]["arm"] != "pilot" or not roster.get("paused")
            or "paused-fallback" in record["events"]):
        return "continue"
    return "hold" if started else "full-review"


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
    """Local tracker document adapter for the normal workflow commands in dry runs."""

    def __init__(self, root):
        self.root = Path(root)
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

    def work_issue(self, ref):
        return {"identifier": ref, "project": {"name": PROJECT}}

    def set_state(self, ref, name):
        write_result(self.root / (digest(ref) + "-status.json"), {"ticket": ref, "status": name})


def files_from(workdir, proof=None):
    return (read_text(workdir / "PLAN.md"), read_text(workdir / "ticket.md"),
            proof if proof is not None else
            read_json(workdir / "pilot-evidence.json") if (workdir / "pilot-evidence.json").is_file() else None)


def restore_full_review(store, ticket, reason):
    issue = store.work_issue(ticket)
    labels = {item.get("name") for item in issue.get("labels", {}).get("nodes", [])}
    if not isinstance(store, DryTracker) and "gate:review-skipped" not in labels:
        raise PilotError("a skipped-Plan recovery requires the skipped-review label")
    put(store, ticket, DECISION, {"decision": "full-review", "forced": True, "reason": reason})
    if not isinstance(store, DryTracker):
        store.set_label(ticket, "gate:revise")
        store.comment(ticket, "## Plan review required\\n\\nThe previous pilot decision could not be verified. "
                      + reason)
    store.set_state(ticket, "Ready")
    return {"decision": "replan", "reason": reason}


def run_action(args, store, settings, instant):
    key = store.work_issue(args.ticket)["identifier"] if args.ticket else None
    if args.action == "admit":
        issue = store.work_issue(key)
        plan, ticket, proof = files_from(args.work_dir)
        candidate, why = admission(settings, plan, ticket, args.base, gate.load_policy(args.policy), proof,
                                   protected_issue(issue) or args.protected)
        if args.dry_arm and candidate:
            record = document(store, key, RECORD)
            if not record:
                assignment = roster_change(store, settings, lambda roster: assign(
                    roster, key, instant, lambda _: ARMS.index(args.dry_arm)))
                if assignment:
                    if assignment["arm"] != args.dry_arm:
                        raise PilotError("use a new dry tracker to set the first assignment for an arm")
                    put(store, key, RECORD, {"assignment": assignment, "events": {}})
            elif record["assignment"]["arm"] != args.dry_arm:
                raise PilotError("use a different dry tracker for each arm")
        record = enroll(store, settings, key, candidate, instant)
        if not record:
            return {"decision": "full-review", "reason": why if not candidate else "enrollment is closed"}
        roster = load_roster(store, settings)
        previous = document(store, key, DECISION, {})
        decision = decision_for(record["assignment"], candidate, roster.get("paused"),
                                "replan" in record["events"] or previous.get("forced") is True)
        if decision["decision"] == "review-skipped":
            if not args.dry_tracker and read_text(args.work_dir / "PLAN.md") != (
                store.get_doc(key, "Plan")["content"].replace("\r\n", "\n")
            ):
                raise PilotError("publish the exact candidate Plan before writing its Gate decision")
            put(store, key, DECISION, decision)
        return decision

    if args.action == "pause":
        details = read_json(args.file)
        assignment_ticket = details.get("ticket")
        if (details.get("material") is not True or details.get("attributed_to_skip") is not True or
                not isinstance(assignment_ticket, str) or not details.get("evidence")):
            raise PilotError("pause requires a confirmed material defect attributed to skipping Plan review")
        def pause(roster):
            if roster["assignments"].get(assignment_ticket, {}).get("arm") != "pilot":
                raise PilotError("the defect must concern a ticket assigned to the pilot")
            if not roster.get("paused"):
                roster["paused"] = {"at": instant.isoformat(), "defect": details}
            return roster["paused"]
        held = roster_change(store, settings, pause)
        merge_event(store, assignment_ticket, "defect:" + digest(details), {
            **details, "kind": "defect", "at": instant.isoformat()})
        return held

    if args.action == "resume":
        details = read_json(args.file)
        if not isinstance(details.get("owner_decision"), str) or not details["owner_decision"].strip():
            raise PilotError("resuming the pilot requires the owner's recorded decision")
        def resume(roster):
            paused = roster.pop("paused", None)
            if paused:
                roster.setdefault("hold_history", []).append({
                    "paused": paused, "resumed_at": instant.isoformat(), "owner_decision": details["owner_decision"],
                })
            return {"resumed": bool(paused)}
        return roster_change(store, settings, resume)

    if args.action == "report":
        from pilot_report import report
        roster = load_roster(store, settings)
        records = [document(store, ref, RECORD, {}) for ref in roster["assignments"]]
        return report(roster, records, instant, load_usage=lambda ref: document(store, ref, "Plan review pilot usage", {}))

    record = document(store, key, RECORD)
    if not record:
        if args.skipped and args.action == "replan":
            return restore_full_review(store, key, args.reason)
        if args.skipped and args.action == "claim":
            return {"decision": "replan", "reason": "ticket has no assignment"}
        return {"decision": "full-review", "reason": "ticket has no assignment"}
    roster = load_roster(store, settings)
    assignment = record["assignment"]
    if roster["assignments"].get(key) != assignment:
        raise PilotError("ticket assignment differs from the durable roster")
    started = "started" in record["events"]

    if args.action == "status":
        return {"assignment": assignment, "events": record["events"], "paused": bool(roster.get("paused")),
                "disposition": disposition(record, roster, started)}

    if args.action == "claim":
        # Read the live gate label as well as honoring a simulated dry-run label.
        issue = store.work_issue(key)
        labels = {item.get("name") for item in issue.get("labels", {}).get("nodes", [])}
        result = {"assignment": assignment, "decision": "full-review"}
        if args.skipped or "gate:review-skipped" in labels:
            decision = document(store, key, DECISION, {})
            plan, ticket, _ = files_from(args.work_dir, decision.get("evidence") or {})
            candidate, why = admission(settings, plan, ticket, args.base, gate.load_policy(args.policy),
                                       decision.get("evidence"), protected_issue(issue))
            if "replan" in record["events"] or not verify_decision(decision, assignment, candidate):
                return {**result, "decision": "replan", "reason": why if not candidate else "the Gate inputs changed"}
            if disposition(record, roster, started) != "continue":
                return {**result, "decision": "hold" if started else "replan", "reason": "enrollment paused"}
            result = decision
        pause_route = disposition(record, roster, started)
        if pause_route == "hold":
            return {**result, "decision": "hold", "reason": "enrollment paused"}
        if pause_route == "full-review":
            merge_event(store, key, "paused-fallback", {"kind": "fallback", "at": instant.isoformat()})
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
            raise PilotError("resolution requires the held commit, a different verified commit, and an owner decision")
        reasons = verification_reasons(args.head, read_json(args.review), read_json(args.verification), True)
        if reasons:
            return {"allowed": False, "reasons": reasons}
        with owner_lock(settings, store):
            merge_event(store, key, f"cleared:{held_head}", {
                "kind": "cleared", "head": held_head, "resolved_in": args.head,
                "at": instant.isoformat(), "owner_decision": approval,
            })
        return {"allowed": True}

    if args.action == "adjudicate":
        if not OID.fullmatch(args.head):
            raise PilotError("an adjudication requires a full commit hash")
        if f"hold:{args.head}" not in record["events"]:
            raise PilotError("the exposure hold must be recorded before adjudication")
        event_id = f"adjudication:{args.head}"
        if event_id in record["events"]:
            return {"reserved": False, "reason": "the exposure recheck was already reserved"}
        merge_event(store, key, event_id, {"kind": "adjudication", "head": args.head, "at": instant.isoformat()})
        return {"reserved": True}

    if args.action == "usage":
        attempts = document(store, key, "Plan review pilot usage", {"attempts": {}})
        receipt = read_json(args.file)
        if not isinstance(receipt.get("sessions"), list) or not isinstance(receipt.get("missing"), list):
            raise PilotError("invalid Claude usage receipt")
        if "attempt:" + args.event_id not in record["events"]:
            raise PilotError("usage receipt has no recorded attempt")
        attempts["attempts"][args.event_id] = receipt
        put(store, key, "Plan review pilot usage", attempts)
        return {"recorded": args.event_id}

    if args.action == "event":
        detail = read_json(args.file) if args.file else {}
        if (args.kind == "defect" and assignment["arm"] == "pilot" and detail.get("material") is True
                and detail.get("attributed_to_skip") is True and detail.get("evidence")):
            def pause_on_defect(current):
                if not current.get("paused"):
                    current["paused"] = {"at": instant.isoformat(), "defect": {**detail, "ticket": key}}
            roster_change(store, settings, pause_on_defect)
        return merge_event(store, key, args.event_id,
                           {**detail, "kind": args.kind, "at": instant.isoformat()})

    if args.action in {"publish", "complete", "promote"}:
        head = args.head
        if args.action == "promote":
            receipt = document(store, key, "Plan review pilot verification", {})
            review, verification = receipt.get("review", {}), receipt.get("verification", {})
        else:
            review = read_json(args.review)
            verification = read_json(args.verification)
        hold_id = f"hold:{head}"
        if review.get("result") == "hold" and review.get("head") == head and OID.fullmatch(head):
            finding_ids = sorted(finding["id"] for finding in review["majors"])
            if not finding_ids or any(not OID.fullmatch(item) for item in finding_ids):
                raise PilotError("invalid exposure finding identities")
            merge_event(store, key, hold_id, {"kind": "hold", "head": head, "findings": finding_ids,
                                              "at": instant.isoformat()})
            return {"allowed": False, "reasons": ["hold the push while the exposure finding is unresolved"]}
        hold = record["events"].get(hold_id)
        if (hold and review.get("head") == head and review.get("cleared_exposure") == hold["findings"]
                and f"adjudication:{head}" in record["events"]):
            resolution_id = f"cleared:{head}"
            merge_event(store, key, resolution_id, {"kind": "cleared", "head": head, "at": instant.isoformat()})
            record = document(store, key, RECORD)
        if args.action == "publish" and args.repo and assignment["arm"] == "pilot" and "replan" not in record["events"]:
            decision = document(store, key, DECISION, {})
            if decision.get("decision") == "review-skipped":
                unexpected = check_scope(args.repo, decision["inputs"]["base"], head, decision["evidence"]["files"])
                if unexpected:
                    return {"allowed": False, "decision": "replan",
                            "reasons": ["branch left the reviewed widget scope"], "unexpected": unexpected}
        reasons = verification_reasons(head, review, verification, args.action != "publish")
        if disposition(record, roster, True) == "hold":
            reasons.append("pilot pushes and promotion are paused")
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
            put(store, key, "Plan review pilot verification", {"review": review, "verification": verification})
        if args.action == "promote" and f"complete:{head}" not in record["events"]:
            reasons.append("the current PR commit has no recorded completion")
        return {"allowed": not reasons, "reasons": reasons}

    raise PilotError(f"unknown pilot action {args.action}")


def main(argv=None):
    import argparse
    import project

    parser = argparse.ArgumentParser(description="Decide and record the Plan review pilot workflow")
    parser.add_argument("action", choices=("admit", "claim", "status", "replan", "pause", "event",
                                           "publish", "complete", "promote", "scope", "usage", "adjudicate",
                                           "resolve-hold", "resume", "report"))
    parser.add_argument("--ref", required=True, help="Upstream ref")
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
    parser.add_argument("--reason", default="the pilot Gate inputs changed")
    parser.add_argument("--protected", action="store_true")
    parser.add_argument("--skipped", action="store_true")
    parser.add_argument("--resume-transition", action="store_true")
    parser.add_argument("--kind", choices=("attempt", "intervention", "defect", "repair", "replan-claimed", "promotion"))
    parser.add_argument("--event-id")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--dry-tracker", type=Path, help="use local tracker documents and never write to Linear")
    parser.add_argument("--dry-arm", choices=ARMS, help="select an arm in a fresh dry tracker")
    args = parser.parse_args(argv)
    required = {
        "admit": ("ticket", "work_dir", "base"), "claim": ("ticket", "work_dir", "base"),
        "status": ("ticket",), "replan": ("ticket",), "pause": ("file",),
        "adjudicate": ("ticket", "head"), "resume": ("file",),
        "resolve-hold": ("ticket", "head", "file", "review", "verification"),
        "event": ("ticket", "kind", "event_id"),
        "usage": ("ticket", "file", "event_id"), "scope": ("base", "head", "file"),
        "publish": ("ticket", "head", "review", "verification"),
        "complete": ("ticket", "head", "review", "verification", "ci"),
        "promote": ("ticket", "head", "ci"),
    }
    missing = [arg for arg in required.get(args.action, ()) if not getattr(args, arg)]
    if missing or (args.dry_arm and not args.dry_tracker):
        parser.error("missing arguments: " + ", ".join(missing or ["dry_tracker"]))
    instant = now()
    try:
        entry = project.find(project.read_config(args.config), ref=args.ref, linear_project=args.project)
        settings = project_settings(entry, bool(args.dry_tracker), existing=args.action != "admit")
        if settings is None:
            # A leftover skip label can never authorize work when the pilot config is unavailable.
            if args.skipped and args.action == "replan" and not args.dry_tracker:
                result = restore_full_review(linear.Linear(), args.ticket, "The pilot configuration is disabled.")
            elif args.action in {"publish", "complete", "promote"}:
                result = {"allowed": False, "reasons": ["restore the enrolled ticket's pilot configuration"]}
            else:
                result = {"decision": "replan" if args.skipped else "full-review", "reason": "pilot disabled"}
        elif args.action == "scope":
            decision = read_json(args.file)
            result = {"unexpected": check_scope(args.repo or entry["repo"], args.base, args.head,
                                                decision["evidence"]["files"])}
        else:
            if args.dry_tracker:
                store = DryTracker(args.dry_tracker)
                settings = {**settings, "trigger_owner": socket.gethostname(), "record_ticket": "dry-roster",
                            "id": "dry-run"}
                existing = document(store, settings["record_ticket"], ROSTER, {})
                settings["started_at"] = existing.get("started_at", instant.isoformat())
            else:
                store = linear.Linear()
            if args.action in {"publish", "resolve-hold"} and (args.repo or not args.dry_tracker):
                args.repo = args.repo or Path(entry["repo"])
                actual = git_output(args.repo, "rev-parse", "HEAD").decode().strip()
                if actual != args.head:
                    raise PilotError("the publication check is for a different worktree commit")
                if git_output(args.repo, "diff", "--name-only", "HEAD", "--"):
                    raise PilotError("the publication worktree has uncommitted tracked changes")
            result = run_action(args, store, settings, instant)
        print(json.dumps(write_result(args.out, result), ensure_ascii=True))
    except (PilotError, linear.LinearError, project.ProjectError, gate.PolicyError,
            OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
