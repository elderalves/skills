"""Portable UX audit records, immutable evidence, feedback history and scoped acceptance.

The existing report format remains valid for offline HTML. Sealing adds stable identities;
the original report and media are hash-checked before packaging or publication.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
import sys
import tempfile
import uuid
import zipfile

import render_report


LENSES = ("task-friction", "heuristics")


def now():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(value, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write("\n")
        temporary = Path(f.name)
    temporary.replace(path)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode())


def relative_file(root, name):
    root = Path(root).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file() or Path(name).is_absolute():
        raise ValueError(f"audit file must be inside the run directory: {name}")
    return path


def seal(source, context):
    source = Path(source).resolve()
    root = source.parent
    if (root / "audit.json").exists():
        return load(root)
    render_report.load_report(source)
    report = read(source)
    if report.get("format_version") != 2:
        raise ValueError("factory publication requires categorized report format_version 2")
    for field in ("project", "environment", "role", "starting_conditions", "lead_agent_id"):
        if not isinstance(context.get(field), str) or not context[field].strip():
            raise ValueError(f"context.{field} must contain text")
    if context.get("build") is not None and (not isinstance(context["build"], str) or not context["build"].strip()):
        raise ValueError("context.build must be a known revision string or null")
    run_id = context.get("run_id") or "run-" + uuid.uuid4().hex
    audit_id = context.get("audit_id") or "audit-" + uuid.uuid4().hex
    if not re.fullmatch(r"run-[a-f0-9]{32}", run_id) or not re.fullmatch(r"audit-[a-f0-9]{32}", audit_id):
        raise ValueError("audit/run identities must use their generated UUID format")
    for i, finding in enumerate(report["findings"], 1):
        finding["id"] = f"UX-{run_id[4:12]}-{i:03}"
    for i, step in enumerate(report["steps"], 1):
        step["id"] = f"step-{i:03}"
        for marker in step.get("image", {}).get("markers", []):
            index = marker.get("finding")
            marker["finding_id"] = report["findings"][index - 1]["id"] if index else None
    files = {}
    for step in report["steps"]:
        for kind in ("image", "clip"):
            if kind in step:
                name = step[kind]["file"]
                files[name] = digest(relative_file(root, name).read_bytes())
    reviewers = {}
    for lens in LENSES:
        path = root / "reviews" / f"{lens}.json"
        if path.exists():
            name = path.relative_to(root).as_posix()
            files[name] = digest(path.read_bytes())
            review = read(path)
            if (not isinstance(review, dict) or review.get("status") not in render_report.REVIEWS
                    or (review["status"] == "completed" and not (
                        isinstance(review.get("agent_id"), str) and review["agent_id"].strip()))):
                raise ValueError(f"raw reviewer {lens} needs status and its actual agent_id")
            if "criteria" in review and (not isinstance(review["criteria"], dict) or any(
                value not in {"met", "unmet", "unverified"} for value in review["criteria"].values()
            )):
                raise ValueError(f"raw reviewer {lens}.criteria needs criterion verdicts")
            reviewers[lens] = review
    record = {
        "version": 1, "audit_id": audit_id, "run_id": run_id, "created_at": now(),
        "previous_run_id": context.get("previous_run_id"), "context": context,
        "report": report, "report_sha256": fingerprint(report), "files": files,
        "reviewer_results": reviewers,
    }
    write(root / "report.json", report)
    write(root / "audit.json", record)
    return record


def load(root):
    root = Path(root)
    record = read(root / "audit.json")
    if record.get("version") != 1 or fingerprint(record["report"]) != record["report_sha256"]:
        raise ValueError("invalid audit or modified original assessment")
    if fingerprint(read(root / "report.json")) != record["report_sha256"]:
        raise ValueError("original report changed; capture feedback or create an assessment revision")
    for name, expected in record["files"].items():
        if digest(relative_file(root, name).read_bytes()) != expected:
            raise ValueError(f"original evidence changed: {name}")
    return record


def snapshot(root, kind, content):
    load(root)
    path = Path(root) / "history" / kind / (fingerprint(content) + ".json")
    if path.exists():
        return path
    write(path, {"captured_at": now(), "content": content})
    return path


def feedback(root, incoming):
    """Append snapshots; a missing thread never erases a previously captured comment."""
    record = load(root)
    for field in ("comments", "gaps"):
        if not isinstance(incoming.get(field), list):
            raise ValueError(f"feedback.{field} must be a list")
    if type(incoming.get("complete")) is not bool:
        raise ValueError("feedback.complete must be explicit")
    if any(not isinstance(gap, str) or not gap.strip() for gap in incoming["gaps"]):
        raise ValueError("feedback gaps must explain missing coverage")
    known = {f["id"] for f in record["report"]["findings"]}
    for comment in incoming["comments"]:
        if not isinstance(comment, dict) or not all(isinstance(comment.get(k), str) and comment[k] for k in ("id", "body")):
            raise ValueError("each feedback comment needs id and body")
        if comment.get("finding_id") is not None and comment["finding_id"] not in known:
            raise ValueError("feedback references an unknown finding")
    capture = snapshot(root, "feedback", incoming)
    write(Path(root) / "history" / "feedback-events" / (uuid.uuid4().hex + ".json"),
          {"observed_at": now(), "snapshot": capture.relative_to(Path(root)).as_posix()})
    comments = {}
    gaps = []
    events = list((Path(root) / "history" / "feedback-events").glob("*.json"))
    paths = sorted((Path(root) / "history" / "feedback").glob("*.json"),
                   key=lambda p: read(p)["captured_at"])
    paths += [relative_file(root, read(p)["snapshot"]) for p in sorted(events, key=lambda p: read(p)["observed_at"])]
    for path in paths:
        capture = read(path)["content"]
        for comment in capture["comments"]:
            comments[comment["id"]] = comment
    previous = Path(root) / "feedback.json"
    if previous.exists():
        for comment in read(previous)["comments"]:
            comments[comment["id"]] = comment
    # A repeated snapshot is still the most recent observation (for example A → B → A).
    for comment in incoming["comments"]:
        comments[comment["id"]] = comment
    gaps.extend(incoming["gaps"])
    if not incoming["complete"] and not gaps:
        gaps.append("Feedback retrieval was incomplete")
    state = {"comments": list(comments.values()), "gaps": gaps,
             "complete": incoming["complete"], "captured_at": now()}
    write(Path(root) / "feedback.json", state)
    return state


def revise(root, revision):
    record = load(root)
    findings = {f["id"]: f for f in record["report"]["findings"]}
    if not isinstance(revision.get("reason"), str) or not revision["reason"].strip():
        raise ValueError("assessment revision needs a reason")
    if not isinstance(revision.get("changes"), list) or not revision["changes"]:
        raise ValueError("assessment revision needs changes")
    for change in revision["changes"]:
        if change.get("finding_id") not in findings or not isinstance(change.get("assessment"), dict):
            raise ValueError("each revision change needs a known finding_id and assessment")
        for key, value in change["assessment"].items():
            if key not in {"title", "category", "priority", "what", "why", "confidence", "review_note"}:
                raise ValueError(f"unknown revised assessment field: {key}")
            render_report.check_text(value, f"revised {key}")
            choices = {"category": render_report.CATEGORIES, "priority": render_report.PRIORITIES,
                       "confidence": render_report.CONFIDENCE}
            if key in choices:
                render_report.check_choice(value, choices[key], f"revised {key}")
    return snapshot(root, "assessments", revision)


def archive(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    record = load(root)
    paths = {"audit.json", "report.json", *record["files"]}
    for name in ("report.html", "feedback.json", "publication.json", "evidence.json",
                 "acceptance.json", "acceptance-contract.json", "freshness.json", "previous-report.json"):
        if (root / name).exists():
            paths.add(name)
    for folder in ("history", "derived"):
        paths.update(p.relative_to(root).as_posix() for p in (root / folder).rglob("*") if p.is_file())
    content = {name: relative_file(root, name).read_bytes() for name in sorted(paths)}
    if "publication.json" in content:
        publication = json.loads(content["publication.json"])
        for key in ("package", "verified_at", "status"):
            publication.pop(key, None)
        if publication.get("layout_version") == 2:
            # The raw body includes the package's own content-addressed filename.
            # Its canonical digest omits that link, keeping archive retries stable.
            publication.pop("body_sha256", None)
        content["publication.json"] = json.dumps(publication, sort_keys=True, ensure_ascii=False).encode()
    inventory = {name: digest(data) for name, data in content.items()}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as f:
        temporary = Path(f.name)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as bundle:
            for name, data in content.items():
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                bundle.writestr(info, data)
            info = zipfile.ZipInfo("inventory.json", date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(info, json.dumps(inventory, sort_keys=True))
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return {"audit_id": record["audit_id"], "run_id": record["run_id"], "file": str(output),
            "sha256": digest(output.read_bytes()), "files": len(content)}


def recover(source, target, expected_hash=None):
    source, target = Path(source), Path(target)
    if expected_hash and digest(source.read_bytes()) != expected_hash:
        raise ValueError("audit package checksum mismatch")
    if target.exists() and any(target.iterdir()):
        raise ValueError("recover into a new or empty directory")
    with zipfile.ZipFile(source) as bundle:
        names = bundle.namelist()
        if len(names) != len({n.casefold() for n in names}) or any(
            PurePosixPath(n).is_absolute() or PureWindowsPath(n).drive
            or ":" in n or ".." in PurePosixPath(n).parts or "\\" in n for n in names
        ):
            raise ValueError("unsafe or duplicate audit package path")
        if sum(i.file_size for i in bundle.infolist()) > 512 * 1024 * 1024:
            raise ValueError("audit package exceeds 512 MiB recovery limit")
        inventory = json.loads(bundle.read("inventory.json"))
        if set(names) != set(inventory) | {"inventory.json"}:
            raise ValueError("audit package inventory mismatch")
        for name, expected in inventory.items():
            if digest(bundle.read(name)) != expected:
                raise ValueError(f"audit package file checksum mismatch: {name}")
        target.mkdir(parents=True, exist_ok=True)
        for name in inventory:
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(bundle.read(name))
    return load(target)


def acceptance(root, contract, observations, source_root=None):
    record = load(root)
    requirements = contract.get("criteria")
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("UX acceptance contract needs non-empty criteria")
    ids = [c.get("id") for c in requirements]
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("acceptance criterion ids must be unique non-empty strings")
    if contract.get("audit_id") != record["audit_id"]:
        raise ValueError("acceptance contract belongs to another audit")
    if not isinstance(contract.get("source_run_id"), str):
        raise ValueError("acceptance contract needs its original source_run_id")
    source = None
    source_gap = "Original audit source was not recovered"
    if contract["source_run_id"] == record["run_id"]:
        source = record
    elif source_root is not None:
        try:
            source = load(source_root)
        except (OSError, ValueError, KeyError) as error:
            source_gap = f"Original audit source is unavailable: {error}"
        if source and (source["run_id"] != contract["source_run_id"] or source["audit_id"] != record["audit_id"]):
            raise ValueError("recovered source does not match the approved acceptance contract")
    original_findings = {f["id"] for f in source["report"]["findings"]} if source else set()
    for requirement in requirements:
        refs = requirement.get("finding_ids")
        if not isinstance(refs, list) or not refs or any(not isinstance(fid, str) for fid in refs):
            raise ValueError("each acceptance criterion needs original finding_ids")
        if source and not set(refs) <= original_findings:
            raise ValueError("acceptance criterion references an unknown original finding")
    if observations.get("run_id") != record["run_id"]:
        raise ValueError("acceptance observations belong to another run")
    checks = observations.get("criteria", {})
    if not isinstance(checks, dict) or any(not isinstance(v, dict) for v in checks.values()):
        raise ValueError("acceptance observations.criteria must map criterion ids to observations")
    reviewers = record["reviewer_results"]
    steps = {s["id"] for s in record["report"]["steps"]}
    reasons, results = [], []
    reviewer_ids = [reviewers.get(lens, {}).get("agent_id") for lens in LENSES]
    independent = (all(isinstance(i, str) and i for i in reviewer_ids) and len(set(reviewer_ids)) == len(LENSES)
                   and record["context"].get("lead_agent_id") not in reviewer_ids)
    build = record["context"].get("build")
    comparable = observations.get("comparable") is True and bool(build)
    if not source:
        reasons.append(source_gap)
    if not independent:
        reasons.append("Independent reviewer identities are missing or not distinct from the lead")
    if not comparable:
        reasons.append("Changed build or comparable starting conditions are unverified")
    if not all(reviewers.get(lens, {}).get("status") == "completed"
               and record["report"]["coverage"]["reviewers"][lens]["status"] == "completed" for lens in LENSES):
        reasons.append("Independent reviewer coverage is incomplete")
    for requirement in requirements:
        cid = requirement["id"]
        observed = checks.get(cid, {})
        votes = [reviewers.get(lens, {}).get("criteria", {}).get(cid) for lens in LENSES]
        refs = observed.get("steps", [])
        if not isinstance(refs, list) or any(not isinstance(ref, str) for ref in refs):
            raise ValueError("criterion steps must be a list of current step ids")
        sufficient = (refs and set(refs) <= steps and bool(observed.get("observation"))
                      and observed.get("status") in {"met", "unmet"})
        complete = all(reviewers.get(lens, {}).get("status") == "completed"
                       and record["report"]["coverage"]["reviewers"][lens]["status"] == "completed" for lens in LENSES)
        if not (source and independent and comparable and sufficient and complete) or any(v != observed.get("status") for v in votes):
            status = "unverified"
        else:
            status = observed["status"]
        results.append({"id": cid, "status": status, "steps": refs,
                        "observation": observed.get("observation", "Missing criterion evidence")})
        if status != "met":
            reasons.append(f"{cid}: {status}")
    result = "fail" if any(c["status"] == "unmet" for c in results) else (
        "unverified" if reasons else "pass")
    fixes = observations.get("fix_attempts", 0)
    if type(fixes) is not int or fixes not in (0, 1):
        raise ValueError("UX revalidation permits zero or one fix attempt")
    addressed, remaining = set(), set()
    for requirement, observed in zip(requirements, results):
        target = addressed if observed["status"] == "met" else remaining
        target.update(requirement.get("finding_ids", []))
    addressed -= remaining
    return {"required": True, "result": result, "audit_id": record["audit_id"],
            "run_id": record["run_id"], "build": build, "criteria": results,
            "reviewers_complete": bool(independent and all(
                reviewers.get(lens, {}).get("status") == "completed"
                and record["report"]["coverage"]["reviewers"][lens]["status"] == "completed" for lens in LENSES)),
            "fix_attempts": fixes, "reasons": reasons, "addressed_findings": sorted(addressed),
            "remaining_findings": sorted(remaining), "comparable": observations.get("comparable") is True,
            "source_verified": source is not None,
            "not_reassessed_findings": sorted(original_findings - addressed - remaining)}


def freshness(source_root, current_root, checks):
    source, current = load(source_root), load(current_root)
    if source["audit_id"] != current["audit_id"]:
        raise ValueError("freshness walkthrough belongs to another audit")
    known = {f["id"] for f in source["report"]["findings"]}
    steps = {s["id"] for s in current["report"]["steps"]}
    if not isinstance(checks, list) or not checks:
        raise ValueError("freshness needs checks for selected finding ids")
    checked = set()
    for check in checks:
        if not isinstance(check, dict):
            raise ValueError("each freshness check must be an object")
        fid = check.get("finding_id")
        if fid not in known or fid in checked:
            raise ValueError("freshness checks must reference unique original findings")
        checked.add(fid)
        if check.get("status") not in {"present", "absent", "unverified"}:
            raise ValueError("freshness status must be present, absent or unverified")
        if (not check.get("observation") or not check.get("steps")
                or not set(check["steps"]) <= steps):
            raise ValueError("freshness checks need observations citing current walkthrough steps")
    confirmed = bool(current["context"].get("build")) and all(c["status"] == "present" for c in checks)
    result = {"status": "confirmed" if confirmed else "needs-owner", "source_run_id": source["run_id"],
              "checked_run_id": current["run_id"], "build": current["context"].get("build"),
              "checked_at": now(), "checks": checks}
    write(Path(current_root) / "freshness.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("seal")
    p.add_argument("report", type=Path)
    p.add_argument("--context", type=Path, required=True)
    p = commands.add_parser("check")
    p.add_argument("run", type=Path)
    for name in ("feedback", "revise"):
        p = commands.add_parser(name)
        p.add_argument("run", type=Path)
        p.add_argument("input", type=Path)
    p = commands.add_parser("archive")
    p.add_argument("run", type=Path)
    p.add_argument("output", type=Path)
    p = commands.add_parser("recover")
    p.add_argument("archive", type=Path)
    p.add_argument("target", type=Path)
    p.add_argument("--sha256")
    p = commands.add_parser("accept")
    p.add_argument("run", type=Path)
    p.add_argument("--contract", type=Path, required=True)
    p.add_argument("--observations", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--source-run", type=Path, help="recovered original run for revalidation acceptance")
    p = commands.add_parser("freshness")
    p.add_argument("source", type=Path)
    p.add_argument("current", type=Path)
    p.add_argument("--checks", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "seal":
            result = seal(args.report, read(args.context))
        elif args.command == "check":
            result = load(args.run)
        elif args.command == "feedback":
            result = feedback(args.run, read(args.input))
        elif args.command == "revise":
            result = {"revision": str(revise(args.run, read(args.input)))}
        elif args.command == "archive":
            result = archive(args.run, args.output)
        elif args.command == "recover":
            result = recover(args.archive, args.target, args.sha256)
        elif args.command == "freshness":
            result = freshness(args.source, args.current, read(args.checks))
        else:
            contract = read(args.contract)
            result = acceptance(args.run, contract, read(args.observations), args.source_run)
            write(args.run / "acceptance-contract.json", contract)
            write(args.run / "acceptance.json", result)
            write(args.out, result)
        if "report" in result:
            result = {k: result[k] for k in ("audit_id", "run_id", "created_at")}
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, zipfile.BadZipFile) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
