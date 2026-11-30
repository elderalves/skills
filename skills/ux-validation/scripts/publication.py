"""Prepare native UX reports and persist resumable, verified publication receipts.

Notion plans are executed with the connected tools; Confluence plans can also be executed
by confluence.py. Credentials and upload URLs never belong in the portable record.
"""

import argparse
from html import escape, unescape
import json
from pathlib import Path
import re
import sys
from contextlib import contextmanager
import tempfile

import audit


def save(root, state):
    audit.write(Path(root) / "publication.json", state)
    if (Path(root) / "factory.json").exists():
        import factory_ux
        try:
            factory_ux.sync(root, factory_ux.linear_mod.Linear())
        except factory_ux.linear_mod.LinearError as error:
            raise ValueError(f"publication checkpoint could not be persisted to Linear: {error}") from error


def destination(entry):
    config = entry.get("ux_audit")
    if not isinstance(config, dict):
        raise ValueError("project needs ux_audit with provider, account and parent_page")
    if config.get("provider") not in {"notion", "confluence"}:
        raise ValueError("ux_audit.provider must be notion or confluence")
    for field in ("account", "parent_page"):
        if not isinstance(config.get(field), str) or not config[field].strip():
            raise ValueError(f"ux_audit.{field} is required")
    if config["provider"] == "confluence":
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/wiki)?/?", config.get("site", "")):
            raise ValueError("ux_audit.site must be an HTTPS Confluence site")
        if not str(config.get("space_id") or config.get("space_key") or "").strip():
            raise ValueError("ux_audit.space_id or space_key is required")
    return dict(config)


def report_sections(root):
    root = Path(root)
    record = audit.load(root)
    report = record["report"]
    evidence = audit.read(root / "evidence.json") if (root / "evidence.json").exists() else {}
    identity = f"UX-AUDIT {record['audit_id']} RUN {record['run_id']}"
    sections = [{"key": "identity", "heading": "Task and outcome", "text": [
        identity, f"Task: {report['scope']['task']}", f"User: {report['scope']['user']}",
        f"Application: {report['scope']['url']}",
        f"Outcome: {report['outcome']['status']} — {report['outcome']['observation']}",
        f"Environment: {record['context']['environment']}; build: {record['context'].get('build') or 'unknown'}",
        f"Captured: {record['created_at']}",
        *[f"Coverage gap: {gap}" for gap in report["coverage"]["gaps"]],
        *[f"Reviewer {lens}: {report['coverage']['reviewers'][lens]['status']}" for lens in audit.LENSES],
    ]}]
    acceptance_path = root / "acceptance.json"
    if record.get("previous_run_id"):
        if acceptance_path.exists():
            result = audit.read(acceptance_path)
            if result.get("run_id") != record["run_id"]:
                raise ValueError("revalidation acceptance belongs to another run")
            sections[0]["text"].extend([
                f"Revalidation acceptance: {result['result']}",
                "Addressed selected source findings: " + (", ".join(result.get("addressed_findings", [])) or "none verified"),
                "Remaining or unverified selected source findings: " + (", ".join(result.get("remaining_findings", [])) or "none"),
                "Other source findings not reassessed for acceptance: " + (", ".join(result.get("not_reassessed_findings", [])) or "none"),
                "Comparability: " + ("same task and stated starting conditions" if result.get("comparable") else "limited or unverified"),
            ])
            sections[0]["text"].extend(f"Acceptance detail: {reason}" for reason in result.get("reasons", []))
        else:
            sections[0]["text"].append("Revalidation acceptance: unverified; selected source finding dispositions are unavailable")
    sections.append({"key": "findings", "heading": "Important findings", "text": []})
    for finding in sorted(report["findings"], key=lambda f: (f.get("priority", "P9"), f["id"])):
        category = render_category(finding["category"])
        label = f"{category}" + (f" · {finding['priority']}" if finding.get("priority") else "")
        text = [label, f"Observation / recommendation: {finding['what']}", f"User impact: {finding['why']}",
                f"Evidence steps: {', '.join(map(str, finding['steps']))}",
                f"Confidence: {finding['confidence']}"]
        if finding.get("review_note"):
            text.append(f"Reviewer disagreement: {finding['review_note']}")
        sections.append({"key": finding["id"], "heading": f"{finding['id']} — {finding['title']}",
                         "text": text})
    sections.append({"key": "walkthrough", "heading": "Annotated walkthrough", "text": []})
    for index, step in enumerate(report["steps"], 1):
        item = {"key": step["id"], "heading": f"Step {index} — {step['action']}",
                "text": [step["observation"]], "assets": []}
        if step["id"] in evidence:
            item["assets"].append(evidence[step["id"]]["annotated"])
            for detail in evidence[step["id"]]["details"]:
                item["text"].append(f"Marker {detail['marker']}: {detail['finding_id'] or 'walkthrough context'}")
                item["assets"].append(detail["file"])
        elif "image" in step:
            raise ValueError("run render_evidence.py before preparing a publication with screenshots")
        if "clip" in step:
            item["assets"].append(step["clip"]["file"])
        sections.append(item)
    sections.extend([
        {"key": "recommendations", "heading": "Recommendations", "text": [
            f"{f['id']}: {f['what']}" for f in report["findings"] if f["category"] != "good"]},
        {"key": "history", "heading": "Assessment history", "text": [
            "Original assessment and evidence are preserved in the audit package.",
            "Human feedback and explained revisions are retained separately.",
            *([f"Previous validation run: {record['previous_run_id']}"] if record.get("previous_run_id") else [])]},
    ])
    source = root / "previous-report.json"
    if source.exists():
        previous = audit.read(source)
        sections[-1]["links"] = [{"label": "Original validation report", "url": previous["url"]}]
    for path in sorted((root / "history" / "assessments").glob("*.json"),
                       key=lambda p: audit.read(p)["captured_at"]):
        content = audit.read(path)["content"]
        sections[-1]["text"].append(f"Revision: {content['reason']}")
        for change in content["changes"]:
            details = "; ".join(f"{key}: {value}" for key, value in change["assessment"].items())
            sections[-1]["text"].append(f"{change['finding_id']} — {details}")
    return sections


def render_category(category):
    return {"fix": "Needs to be Fixed", "improvement": "Needs Improvement",
            "idea": "Idea", "good": "Good!"}[category]


def markdown(sections, uploads=None):
    uploads = uploads or {}
    lines = []
    for section in sections:
        lines.extend([f"## {section['heading']}", ""])
        for paragraph in section["text"]:
            lines.extend([paragraph, ""])
        for link in section.get("links", []):
            url, label = escape(link["url"], quote=True), escape(link["label"])
            if "notion.com/" in link["url"] or "notion.so/" in link["url"]:
                lines.extend([f'<mention url="{url}">{label}</mention>', ""])
            else:
                lines.extend([f'[{label}]({link["url"]})', ""])
        for name in section.get("assets", []):
            upload = uploads.get(name)
            source = upload.get("source") if isinstance(upload, dict) else upload
            lines.extend([source or f"UPLOAD_REQUIRED: {name}", ""])
    return "\n".join(lines)


def storage(sections, filenames):
    parts = []
    for section in sections:
        parts.append(f"<h2>{escape(section['heading'])}</h2>")
        parts.extend(f"<p>{escape(text)}</p>" for text in section["text"])
        for link in section.get("links", []):
            parts.append(f'<p><a href="{escape(link["url"], quote=True)}">{escape(link["label"])}</a></p>')
        for name in section.get("assets", []):
            filename = escape(filenames[name], quote=True)
            if Path(name).suffix.lower() in {".mp4", ".webm"}:
                parts.append(f'<p><ac:link><ri:attachment ri:filename="{filename}"/></ac:link></p>')
            else:
                parts.append(f'<ac:image><ri:attachment ri:filename="{filename}"/></ac:image>')
    return "".join(parts)


def prepare(root, entry):
    root = Path(root)
    record = audit.load(root)
    match = entry.get("match", "")
    project = match.removeprefix("linear-project:") if match.startswith("linear-project:") else entry.get("linear_project")
    if not isinstance(project, str) or project.casefold() != record["context"]["project"].casefold():
        raise ValueError("publication destination does not belong to this audit's configured project")
    config = destination(entry)
    path = root / "publication.json"
    if path.exists():
        state = audit.read(path)
        if state["destination"] != config or state["run_id"] != record["run_id"]:
            raise ValueError("publication already targets another destination or run")
    else:
        state = {"version": 1, "audit_id": record["audit_id"], "run_id": record["run_id"],
                 "destination": config, "status": "pending", "page": None, "uploads": {},
                 "finding_mappings": {}, "create_intent": False}
    sections = report_sections(root)
    asset_names = sorted({a for section in sections for a in section.get("assets", [])})
    assets = [{"file": name, "sha256": audit.digest(audit.relative_file(root, name).read_bytes()),
               "filename": f"{record['run_id']}-{audit.digest(name.encode())[:8]}-{Path(name).name}"} for name in asset_names]
    for asset in assets:
        previous = state["uploads"].get(asset["file"])
        if previous and isinstance(previous, dict) and previous.get("sha256") != asset["sha256"]:
            raise ValueError("published derived evidence changed; preserve the earlier publication")
    plan = {"title": f"UX Audit — {record['report']['scope']['task'][:140]} [{record['run_id']}]",
            "run_id": record["run_id"], "destination": config, "sections": sections, "assets": assets,
            "next": "resume" if state["page"] else ("recover-page" if state["create_intent"] else "lookup-before-create")}
    audit.write(root / "publication-plan.json", plan)
    save(root, state)
    (root / "report.md").write_text(markdown(sections, state["uploads"]), encoding="utf-8")
    filenames = {a["file"]: a["filename"] for a in assets}
    (root / "report.storage.xml").write_text(storage(sections, filenames), encoding="utf-8")
    return plan


def intent(root):
    path = Path(root) / "publication.json"
    state = audit.read(path)
    state["create_intent"] = True
    state["status"] = "incomplete"
    save(root, state)
    return state


def record_page(root, page_id, url):
    path = Path(root) / "publication.json"
    state = audit.read(path)
    if state["page"] and state["page"]["id"] != page_id:
        raise ValueError("audit run already has a different publication page")
    if not page_id or not url.startswith("https://"):
        raise ValueError("publication needs a page id and HTTPS URL")
    state["page"] = {"id": page_id, "url": url}
    state["status"] = "incomplete"
    save(root, state)
    return state


def record_upload(root, name, source, downloaded=None):
    plan = audit.read(Path(root) / "publication-plan.json")
    asset = next((a for a in plan["assets"] if a["file"] == name), None)
    if not asset:
        raise ValueError("upload is not a planned evidence asset")
    verified = False
    if downloaded is not None:
        data = downloaded if isinstance(downloaded, bytes) else Path(downloaded).read_bytes()
        if audit.digest(data) != asset["sha256"]:
            raise ValueError("downloaded evidence checksum mismatch")
        verified = True
    path = Path(root) / "publication.json"
    state = audit.read(path)
    state["uploads"][name] = {"source": source, "sha256": asset["sha256"], "verified": verified}
    save(root, state)
    return state


def record_anchors(root, mappings):
    record = audit.load(root)
    if set(mappings) != {f["id"] for f in record["report"]["findings"]}:
        raise ValueError("destination anchors must identify every finding exactly once")
    state = audit.read(Path(root) / "publication.json")
    state["finding_mappings"] = mappings
    save(root, state)
    return state


def link_source(root, source_receipt):
    record = audit.load(root)
    if (source_receipt.get("audit_id") != record["audit_id"]
            or source_receipt.get("run_id") != record.get("previous_run_id")):
        raise ValueError("source publication is not this revalidation's linked original run")
    page = source_receipt.get("page")
    if not page or not page.get("url", "").startswith("https://"):
        raise ValueError("original publication needs a recoverable HTTPS page")
    value = {"run_id": source_receipt["run_id"], "url": page["url"]}
    audit.write(Path(root) / "previous-report.json", value)
    return value


def verify(root, content, downloaded_package, package_receipt, finding_mappings):
    root = Path(root)
    record = audit.load(root)
    path = root / "publication.json"
    state = audit.read(path)
    if not state["page"]:
        raise ValueError("publication page has not been recorded")
    if record["run_id"] not in content or any(f["id"] not in content for f in record["report"]["findings"]):
        raise ValueError("published content is missing the run identity or findings")
    def normalized(value, native=False):
        if native:
            value = re.sub(r"\\<", "&lt;", value)
            value = re.sub(r"<[^>]*>", " ", value)
        value = unescape(value)
        value = re.sub(r"\\([\\`*_{}\[\]()#+.!>|-])", r"\1", value)
        value = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value)
        return " ".join(re.findall(r"\w+", value.casefold()))
    actual = normalized(content, native=True)
    for section in report_sections(root):
        for text in [section["heading"], *section["text"]]:
            if normalized(text) not in actual:
                raise ValueError(f"published content is missing native report text in {section['heading']}")
    assets = audit.read(root / "publication-plan.json")["assets"]
    if any(a["file"] not in state["uploads"] for a in assets):
        raise ValueError("publication is missing evidence uploads")
    if any(not isinstance(state["uploads"][a["file"]], dict)
           or state["uploads"][a["file"]].get("verified") is not True
           or state["uploads"][a["file"]].get("sha256") != a["sha256"] for a in assets):
        raise ValueError("published evidence downloads have not been verified")
    raw_content = unescape(content)
    for section in report_sections(root):
        for link in section.get("links", []):
            if link["url"] not in raw_content:
                raise ValueError("published revalidation is missing its original report link")
    for asset in assets:
        source = state["uploads"][asset["file"]]["source"]
        if state["destination"]["provider"] == "notion":
            reference = re.search(r"notion-file-block://[^\s\"<>\)]+", source)
            if not reference or unescape(reference.group()) not in raw_content:
                raise ValueError("published content is missing a stable evidence reference")
        elif asset["filename"] not in raw_content:
            raise ValueError("published content is missing an evidence attachment")
    if any(f["id"] not in finding_mappings for f in record["report"]["findings"]):
        raise ValueError("publication needs a destination anchor for every finding")
    expected = package_receipt.get("sha256")
    if (package_receipt.get("provider") != state["destination"]["provider"]
            or str(package_receipt.get("page_id")) != str(state["page"]["id"])):
        raise ValueError("package receipt belongs to another destination page")
    if state["destination"]["provider"] == "notion" and (
        not str(package_receipt.get("reference", "")).startswith("notion-file-block://")
        or package_receipt["reference"] not in raw_content
    ):
        raise ValueError("published content does not retain the stable audit package reference")
    if not expected or audit.digest(Path(downloaded_package).read_bytes()) != expected:
        raise ValueError("downloaded audit package failed checksum verification")
    # Verify the actual downloaded bundle, not only the caller's success flag.
    with tempfile_recovery(downloaded_package, expected) as recovered:
        if audit.load(recovered)["run_id"] != record["run_id"]:
            raise ValueError("downloaded audit package belongs to another run")
    state.update(status="complete", package=package_receipt, finding_mappings=finding_mappings,
                 verified_at=audit.now())
    save(root, state)
    return state


@contextmanager
def tempfile_recovery(package, expected):
    with tempfile.TemporaryDirectory() as path:
        audit.recover(package, path, expected)
        yield Path(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare")
    p.add_argument("run", type=Path)
    p.add_argument("--entry", type=Path, required=True)
    p = commands.add_parser("intent")
    p.add_argument("run", type=Path)
    p = commands.add_parser("page")
    p.add_argument("run", type=Path)
    p.add_argument("--id", required=True)
    p.add_argument("--url", required=True)
    p = commands.add_parser("upload")
    p.add_argument("run", type=Path)
    p.add_argument("--file", required=True)
    p.add_argument("--source", required=True, help="exact native Markdown returned by the upload")
    p.add_argument("--download", type=Path, help="downloaded published evidence for checksum verification")
    p = commands.add_parser("verify")
    p.add_argument("run", type=Path)
    for key in ("content", "download", "receipt", "mappings"):
        p.add_argument("--" + key, type=Path, required=True)
    p = commands.add_parser("anchors")
    p.add_argument("run", type=Path)
    p.add_argument("--file", type=Path, required=True)
    p = commands.add_parser("link-source")
    p.add_argument("run", type=Path)
    p.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            result = prepare(args.run, audit.read(args.entry))
        elif args.command == "intent":
            result = intent(args.run)
        elif args.command == "page":
            result = record_page(args.run, args.id, args.url)
        elif args.command == "upload":
            result = record_upload(args.run, args.file, args.source, args.download)
        elif args.command == "anchors":
            result = record_anchors(args.run, audit.read(args.file))
        elif args.command == "link-source":
            result = link_source(args.run, audit.read(args.receipt))
        else:
            result = verify(args.run, args.content.read_text(), args.download,
                            audit.read(args.receipt), audit.read(args.mappings))
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, KeyError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
