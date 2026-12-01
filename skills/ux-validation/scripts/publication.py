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
from urllib.parse import urlsplit

import audit
from native_report import report_sections, render_category, markdown, storage, walk_sections, LAYOUT_VERSION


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
                 "finding_mappings": {}, "create_intent": False, "layout_version": LAYOUT_VERSION}
    sections = report_sections(root)
    asset_names = sorted({a for section in walk_sections(sections) for a in section.get("assets", [])})
    assets = [{"file": name, "sha256": audit.digest(audit.relative_file(root, name).read_bytes()),
               "filename": f"{record['run_id']}-{audit.digest(name.encode())[:8]}-{Path(name).name}"} for name in asset_names]
    for asset in assets:
        previous = state["uploads"].get(asset["file"])
        if previous and isinstance(previous, dict) and previous.get("sha256") != asset["sha256"]:
            raise ValueError("published derived evidence changed; preserve the earlier publication")
    plan = {"title": state.get("title") or f"UX audit — {record['report']['scope']['task'][:100]}",
            "layout_version": LAYOUT_VERSION,
            "run_id": record["run_id"], "destination": config, "sections": sections, "assets": assets,
            "next": "resume" if state["page"] else ("recover-page" if state["create_intent"] else "lookup-before-create")}
    audit.write(root / "publication-plan.json", plan)
    save(root, state)
    (root / "report.md").write_text(markdown(sections, state["uploads"], {**state.get("finding_mappings", {}), **state.get("navigation", {})}), encoding="utf-8")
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


def record_navigation(root, mappings):
    state = audit.read(Path(root) / "publication.json")
    known = {s["key"] for s in walk_sections(report_sections(root))}
    if not set(mappings) <= known:
        raise ValueError("navigation references an unknown report section")
    for mapping in mappings.values():
        validate_notion_link(state, mapping)
    state["navigation"] = {**state.get("navigation", {}), **mappings}
    save(root, state)
    return state


def validate_notion_link(state, mapping):
    url = mapping.get("url", "") if isinstance(mapping, dict) else ""
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.fragment or not state.get("page")
            or state["page"]["id"].replace("-", "") not in parsed.path.replace("-", "")
            or not (parsed.hostname in {"notion.so", "www.notion.so", "app.notion.com"}
                    or (parsed.hostname or "").endswith(".notion.site"))):
        raise ValueError("navigation needs an actual native block URL on this Notion report")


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
    for section in walk_sections(report_sections(root)):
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
    for section in walk_sections(report_sections(root)):
        for link in section.get("links", []):
            if "url" in link and link["url"] not in raw_content:
                raise ValueError("published revalidation is missing its original report link")
            if "target" in link and state.get("layout_version") == LAYOUT_VERSION:
                if state["destination"]["provider"] == "notion":
                    navigation = {**finding_mappings, **state.get("navigation", {})}
                    mapping = navigation.get(link["target"], {})
                    validate_notion_link(state, mapping)
                    if mapping["url"] not in raw_content:
                        raise ValueError("published navigation link is missing")
                elif f'ac:anchor="{link["target"]}"' not in content:
                    raise ValueError("published finding/evidence navigation is missing")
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
    if (state["destination"]["provider"] == "confluence"
            and (not package_receipt.get("filename") or package_receipt["filename"] not in raw_content)):
        raise ValueError("published content is missing its downloadable audit package link")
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
    p = commands.add_parser("navigation")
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
        elif args.command == "navigation":
            result = record_navigation(args.run, audit.read(args.file))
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
