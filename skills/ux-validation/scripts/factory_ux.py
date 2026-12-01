"""Requested UX audit records and independently scored factory candidate intake."""

import argparse
from datetime import date, datetime
import json
import re
from pathlib import Path
import sys
import uuid

import audit

FACTORY = Path(__file__).resolve().parents[2] / "alves-factory-run" / "scripts"
DISCOVERY = Path(__file__).resolve().parents[2] / "alves-factory-discover" / "scripts"
sys.path.insert(0, str(FACTORY))
sys.path.insert(0, str(DISCOVERY))
from issue_kind import AUDIT_LABEL, AUDIT_MARKER, is_audit, require_implementation
import linear as linear_mod
import project
import discovery


def project_name(entry):
    return discovery.linear_project(entry)


def register_audit(root, request, entry, team, linear):
    context, scope = request["context"], request["scope"]
    if context["project"].casefold() != project_name(entry).casefold():
        raise ValueError("Audit ticket destination does not match the requested project")
    identity = "UX-AUDIT-ID: " + context["audit_id"]
    found = [t for t in linear.list_all(team, project_name(entry))
             if identity in (t.get("description") or "") and is_audit(t)]
    if len(found) > 1:
        raise ValueError("multiple Audit tickets share the requested identity")
    ticket = found[0] if found else linear.create(
        team, f"UX Audit: {scope['task']}", project=project_name(entry), state="Backlog",
        labels=[AUDIT_LABEL], description=f"{AUDIT_MARKER}\n\n{identity}\n\n"
        f"Environment: {context['environment']}\nTarget: {scope['url']}\n\n"
        "Requested UX review; progress lives in the Audit manifest.\n"
        "Implementation candidates are separate linked tickets.")
    registration = {"ticket": ticket["identifier"], "url": ticket["url"], "team": team,
                    "project": project_name(entry), "audit_id": context["audit_id"]}
    audit.write(Path(root) / "factory.json", registration)
    return registration


def parse_document(content):
    content = content.strip()
    if content.startswith("```json\n") and content.endswith("```"):
        content = content[len("```json\n"):-3]
    return json.loads(content)


def start(root, scope, context, entry, team, linear):
    root = Path(root)
    request = root / "request.json"
    if request.exists():
        value = audit.read(request)
        if value["scope"] != scope:
            raise ValueError("this run directory already belongs to another requested task")
        context = value["context"]
    else:
        for field in ("url", "section", "user", "task"):
            if not isinstance(scope.get(field), str) or not scope[field].strip():
                raise ValueError(f"scope.{field} is required")
        for field in ("project", "environment", "role", "starting_conditions", "lead_agent_id"):
            if not isinstance(context.get(field), str) or not context[field].strip():
                raise ValueError(f"context.{field} is required")
        context = {**context, "audit_id": context.get("audit_id") or "audit-" + uuid.uuid4().hex,
                   "run_id": "run-" + uuid.uuid4().hex}
        value = {"context": context, "scope": scope, "requested_at": audit.now()}
        audit.write(root / "context.json", context)
        audit.write(request, value)
    registration = register_audit(root, value, entry, team, linear)
    linear.put_doc(registration["ticket"], "Audit request " + context["run_id"],
                   "```json\n" + json.dumps(value, indent=2) + "\n```")
    return value


def begin(root, entry, team, linear):
    root = Path(root)
    record = audit.load(root)
    request = {"context": {**record["context"], "audit_id": record["audit_id"]}, "scope": record["report"]["scope"]}
    state = register_audit(root, request, entry, team, linear)
    sync(root, linear)
    return state


def sync(root, linear):
    root = Path(root)
    record = audit.load(root)
    registration = audit.read(root / "factory.json")
    ticket = linear.issue(registration["ticket"])
    if (not is_audit(ticket) or registration.get("audit_id") != record["audit_id"]
            or f"UX-AUDIT-ID: {record['audit_id']}" not in (ticket.get("description") or "")):
        raise ValueError("registered Audit ticket lost its audit identity")
    manifest = {"audit_id": record["audit_id"], "run_id": record["run_id"], "created_at": record["created_at"],
                "factory": registration,
                "publication": audit.read(root / "publication.json") if (root / "publication.json").exists() else None,
                "acceptance": audit.read(root / "acceptance.json") if (root / "acceptance.json").exists() else None,
                "candidates": audit.read(root / "candidates-filed.json") if (root / "candidates-filed.json").exists() else []}
    content = "```json\n" + json.dumps(manifest, indent=2) + "\n```"
    try:
        latest = parse_document(linear.get_doc(registration["ticket"], "Audit manifest")["content"])
    except linear_mod.LinearError as error:
        if "has no document titled" not in str(error):
            raise
        latest = None
    linear.put_doc(registration["ticket"], f"Audit run {record['run_id']}", content)
    if (latest is None or latest["run_id"] == record["run_id"]
            or record.get("previous_run_id") == latest["run_id"]
            or (latest.get("created_at") and record["created_at"] > latest["created_at"])):
        linear.put_doc(registration["ticket"], "Audit manifest", content)
    return manifest


def prepare_candidates(root, config, name, model, work, linear):
    root, work = Path(root), Path(work)
    record = audit.load(root)
    # Requested reviews reuse Discovery mechanics without opting the project into scheduling.
    config = json.loads(json.dumps(config))
    entry = project.find(config, linear_project=name)
    for candidate in config["projects"]:
        if (candidate.get("match") == entry["match"]
                and project.expand_repo(candidate.get("repo")) == Path(entry["repo"])):
            candidate.setdefault("discovery", {})
    prepared, tickets = discovery.prepare(config, name, model, date.today(), linear, datetime.now)
    prepared["lens"] = "ux-validation"
    prepared["room"] = min(3, prepared["room"])
    limits = discovery.settings(project.find(config, linear_project=name), prepared["policy"])
    old = audit.read(work / "prepare.json") if (work / "prepare.json").exists() else {}
    request_id = old.get("ux", {}).get("request_id") or "request-" + uuid.uuid4().hex
    prepared["ux"] = {"audit_id": record["audit_id"], "run_id": record["run_id"], "request_id": request_id,
                      "source": str(root.resolve()), "request_model": model,
                      "max_new": min(3, limits["max_new"]), "max_open": min(10, limits["max_open"])}
    work.mkdir(parents=True, exist_ok=True)
    audit.write(work / "prepare.json", prepared)
    audit.write(work / "existing-tickets.json", tickets)
    return prepared


def candidate_marker(audit_id, findings):
    return "UX-CANDIDATE: " + audit.fingerprint({"audit_id": audit_id, "findings": sorted(findings)})


def export_source(ticket_ref, output, linear):
    ticket = require_implementation(linear.issue(ticket_ref))
    description = ticket.get("description") or ""
    if "UX-CANDIDATE:" not in description:
        value = {"required": False}
    else:
        notes = description.split(discovery.NOTES_HEADING, 1)[-1]
        records = re.findall(r"^UX-SOURCE: (.+)$", notes, re.MULTILINE)
        if len(records) != 1:
            raise ValueError("UX candidate source metadata is incomplete; recover its audit before planning")
        source = json.loads(records[0])
        if (not isinstance(source, dict) or any(not isinstance(source.get(key), str) or not source[key]
                for key in ("audit_ticket", "audit_id", "run_id"))
                or not isinstance(source.get("finding_ids"), list) or not source["finding_ids"]
                or any(not isinstance(fid, str) or not fid for fid in source["finding_ids"])):
            raise ValueError("UX source needs explicit audit, run and finding identities")
        findings = source["finding_ids"]
        if candidate_marker(source["audit_id"], findings) not in notes:
            raise ValueError("UX source does not match the candidate's finding group")
        audit_ticket = linear.issue(source["audit_ticket"])
        if (not is_audit(audit_ticket)
                or f"UX-AUDIT-ID: {source['audit_id']}" not in (audit_ticket.get("description") or "")):
            raise ValueError("UX candidate does not reference an Audit ticket")
        manifest = parse_document(linear.get_doc(source["audit_ticket"], "Audit run " + source["run_id"])["content"])
        if manifest["run_id"] != source["run_id"] or manifest["audit_id"] != source["audit_id"]:
            raise ValueError("UX source manifest belongs to a different run")
        value = {"required": True, "audit_ticket": source["audit_ticket"], "source": manifest,
                 "finding_ids": findings, "candidate": ticket["identifier"]}
    audit.write(output, value)
    return value


def file_candidates(root, work, linear, include_ideas=False):
    root, work = Path(root), Path(work)
    record = audit.load(root)
    problems = discovery.check(work)
    if problems:
        raise ValueError("; ".join(problems))
    prepared = audit.read(work / "prepare.json")
    if prepared.get("ux", {}).get("run_id") != record["run_id"]:
        raise ValueError("candidate preparation belongs to another validation run")
    findings = {f["id"]: f for f in record["report"]["findings"]}
    feedback = audit.read(root / "feedback.json") if (root / "feedback.json").exists() else None
    tickets = linear.list_all(prepared["team"], prepared["linear_project"])
    candidates = audit.read(work / "candidates.json")
    scores = {c["id"]: audit.read(work / "scores" / f"{c['id']}.json") for c in candidates}
    request_marker = "UX-REQUEST: " + prepared["ux"]["request_id"]
    created = sum(request_marker in (t.get("description") or "") for t in tickets)
    maximum = prepared["ux"].get("max_new", 3)
    capacity = prepared["ux"].get("max_open", 10)
    remaining = min(max(0, maximum - created), discovery.room(maximum, capacity, discovery.open_backlog(tickets)))
    ranked = discovery.rank(candidates, scores, prepared["policy"], len(candidates))
    filed = audit.read(root / "candidates-filed.json") if (root / "candidates-filed.json").exists() else []
    for item in ranked:
        if item["outcome"] != "selected":
            continue
        refs = item.get("finding_ids")
        if not isinstance(refs, list) or not refs or len(set(refs)) != len(refs) or not set(refs) <= findings.keys():
            raise ValueError("each UX candidate needs unique known finding_ids")
        for fid in refs:
            finding = findings[fid]
            if finding["category"] == "good" or (finding["category"] == "idea" and not include_ideas):
                raise ValueError("strengths are not work; ideas require explicit --include-ideas")
            if finding["confidence"] != "observed" and item.get("hypothesis_selected") is not True:
                raise ValueError("hypothesis-based candidates need explicit owner selection")
        if item.get("requires_feedback", True) and (feedback is None or not feedback["complete"]):
            continue
        marker = candidate_marker(record["audit_id"], refs)
        matches = [t for t in tickets if marker in (t.get("description") or "")]
        if matches:
            # Canceled and completed candidates remain history; retrying never reopens them.
            match = matches[0]
            result = {"identifier": match["identifier"], "finding_ids": refs, "marker": marker}
        else:
            covered = {fid for t in tickets if t.get("state") != "Done"
                       for fid in findings if f"UX-FINDING: {fid}" in (t.get("description") or "")}
            if covered.intersection(refs) or remaining == 0:
                continue
            item["lens"] = "ux-validation"
            description = discovery.render_description(item) + "\n\n" + marker + "\n" + request_marker + "\n" + "\n".join(
                f"UX-FINDING: {fid}" for fid in refs)
            registration = audit.read(root / "factory.json")
            source = {"audit_ticket": registration["ticket"], "audit_id": record["audit_id"],
                      "run_id": record["run_id"], "finding_ids": refs}
            description += f"\n\nAudit ticket: {registration['url']}\nUX-SOURCE: {json.dumps(source, sort_keys=True)}\n"
            ticket = linear.create(prepared["team"], item["title"], state="Backlog",
                                   project=prepared["linear_project"], description=description,
                                   labels=discovery.labels_for(item), priority=discovery.PRIORITY[item["band"]])
            result = {"identifier": ticket["identifier"], "finding_ids": refs, "marker": marker}
            tickets.append({**ticket, "state": "Backlog", "description": description})
            remaining -= 1
        if result not in filed:
            filed.append(result)
            audit.write(root / "candidates-filed.json", filed)
            sync(root, linear)
    return filed


def recover_ticket(ticket_ref, package, target, linear, run_id=None):
    ticket = linear.issue(ticket_ref)
    if not is_audit(ticket):
        raise ValueError("recovery needs an Audit ticket")
    title = f"Audit run {run_id}" if run_id else "Audit manifest"
    manifest = parse_document(linear.get_doc(ticket_ref, title)["content"])
    receipt = manifest["publication"]["package"]
    record = audit.recover(package, target, receipt["sha256"])
    if record["audit_id"] != manifest["audit_id"] or record["run_id"] != manifest["run_id"]:
        raise ValueError("audit package does not match the Factory record")
    for name, value in (("factory.json", manifest["factory"]),
                        ("publication.json", manifest["publication"]),
                        ("candidates-filed.json", manifest["candidates"])):
        audit.write(Path(target) / name, value)
    if manifest.get("acceptance") is not None:
        audit.write(Path(target) / "acceptance.json", manifest["acceptance"])
    return {"audit_id": record["audit_id"], "run_id": record["run_id"], "directory": str(target)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("start")
    p.add_argument("run", type=Path)
    p.add_argument("--scope", type=Path, required=True)
    p.add_argument("--context", type=Path, required=True)
    p.add_argument("--entry", type=Path, required=True)
    p.add_argument("--team", required=True)
    p = commands.add_parser("begin")
    p.add_argument("run", type=Path)
    p.add_argument("--entry", type=Path, required=True)
    p.add_argument("--team", required=True)
    p = commands.add_parser("sync")
    p.add_argument("run", type=Path)
    p = commands.add_parser("source")
    p.add_argument("--ticket", required=True)
    p.add_argument("--out", type=Path, required=True)
    p = commands.add_parser("recover")
    p.add_argument("--ticket", required=True)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--run-id", help="recover an earlier linked run instead of the latest manifest")
    p = commands.add_parser("prepare-candidates")
    p.add_argument("run", type=Path)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--project", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--out", type=Path, required=True)
    p = commands.add_parser("file-candidates")
    p.add_argument("run", type=Path)
    p.add_argument("work", type=Path)
    p.add_argument("--include-ideas", action="store_true")
    args = parser.parse_args(argv)
    linear = linear_mod.Linear()
    try:
        if args.command == "start":
            result = start(args.run, audit.read(args.scope), audit.read(args.context),
                           audit.read(args.entry), args.team, linear)
        elif args.command == "begin":
            result = begin(args.run, audit.read(args.entry), args.team, linear)
        elif args.command == "sync":
            result = sync(args.run, linear)
        elif args.command == "source":
            result = export_source(args.ticket, args.out, linear)
        elif args.command == "recover":
            result = recover_ticket(args.ticket, args.package, args.out, linear, args.run_id)
        elif args.command == "prepare-candidates":
            result = prepare_candidates(args.run, audit.read(args.config), args.project, args.model, args.out, linear)
        else:
            result = file_candidates(args.run, args.work, linear, args.include_ideas)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, KeyError, OSError, linear_mod.LinearError, discovery.DiscoveryError,
            project.ProjectError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
