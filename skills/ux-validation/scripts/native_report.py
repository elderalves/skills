"""One reading structure, rendered with each report destination's native components."""

from html import escape
from pathlib import Path
import re

import audit


CATEGORIES = {
    "fix": ("Needs to be Fixed", "red", "#b42318"),
    "improvement": ("Needs Improvement", "yellow", "#986000"),
    "idea": ("Ideas", "purple", "#6941c6"),
    "good": ("Good!", "green", "#067647"),
}
LAYOUT_VERSION = 2


def render_category(category):
    return CATEGORIES[category][0]


def walk_sections(sections):
    for section in sections:
        yield section
        yield from walk_sections(section.get("children", []))


def report_sections(root):
    root = Path(root)
    record = audit.load(root)
    report = record["report"]
    evidence = audit.read(root / "evidence.json") if (root / "evidence.json").exists() else {}
    findings = [f for category in CATEGORIES for f in sorted(
        (f for f in report["findings"] if f["category"] == category),
        key=lambda f: f.get("priority", "") if category in {"fix", "improvement"} else "")]
    counts = " · ".join(f"{render_category(c)}: {sum(f['category'] == c for f in findings)}" for c in CATEGORIES
                        if any(f["category"] == c for f in findings)) or "0 established within the recorded coverage"
    outcome = report["outcome"]
    status = {"completed": "Completed", "blocked": "Blocked", "not-tested": "Not tested"}[outcome["status"]]
    gaps = list(report["coverage"]["gaps"])
    for lens, reviewer in report["coverage"]["reviewers"].items():
        if reviewer["status"] != "completed":
            gaps.append(f"{lens}: {reviewer['status']} — {reviewer.get('note') or 'Independent review incomplete.'}")
    sections = [{"key": "identity", "heading": "At a glance", "level": 1,
                 "callout": {"completed": "green", "blocked": "red", "not-tested": "yellow"}[outcome["status"]],
                 "text": [f"Outcome: {status} — {outcome['observation']}", f"Task: {report['scope']['task']}",
                          f"Findings: {counts}", "Review coverage: " + ("Limited — see below" if gaps else "Complete for the stated task")] }]
    if gaps:
        sections.append({"key": "coverage", "heading": "Coverage limitations", "level": 2,
                         "callout": "yellow", "text": gaps})
    acceptance = root / "acceptance.json"
    if record.get("previous_run_id"):
        text = ["Revalidation acceptance: unverified; selected source finding dispositions are unavailable"]
        if acceptance.exists():
            result = audit.read(acceptance)
            if result.get("run_id") != record["run_id"]:
                raise ValueError("revalidation acceptance belongs to another run")
            text = [f"Revalidation acceptance: {result['result']}",
                    "Addressed selected source findings: " + (", ".join(result.get("addressed_findings", [])) or "none verified"),
                    "Remaining or unverified selected source findings: " + (", ".join(result.get("remaining_findings", [])) or "none"),
                    "Other source findings not reassessed for acceptance: " + (", ".join(result.get("not_reassessed_findings", [])) or "none"),
                    "Comparability: " + ("same task and stated starting conditions" if result.get("comparable") else "limited or unverified"),
                    *[f"Acceptance detail: {reason}" for reason in result.get("reasons", [])]]
        sections.append({"key": "acceptance", "heading": "Revalidation", "level": 2, "text": text})
    actions = sorted((f for f in findings if f["category"] != "good"), key=lambda f: f.get("priority", "P9"))
    sections.append({"key": "actions", "heading": "Recommended next steps", "level": 1,
                     "text": ([] if actions else ["No change is recommended from the available evidence."])
                             + ([f"Showing 3 of {len(actions)} next steps; all findings follow below."] if len(actions) > 3 else []),
                     "links": [{"label": f.get("priority", "Idea") + " · " + f["title"], "target": f["id"]} for f in actions[:3]]})
    groups = []
    for category, (label, color, _) in CATEGORIES.items():
        children = []
        for finding in (f for f in findings if f["category"] == category):
            cited = [report["steps"][i - 1] for i in finding["steps"]]
            observation = " ".join(dict.fromkeys(s["observation"] for s in cited))
            action_label = {"good": "What works", "idea": "What to try"}.get(category, "What to change")
            text = [label + (f" · {finding['priority']}" if finding.get("priority") else ""),
                    f"What happened: {observation}", f"Why it matters: {finding['why']}",
                    f"{action_label}: {finding['what']}", f"Confidence: {finding['confidence']}",
                    f"Finding ID: {finding['id']}"]
            if finding.get("review_note"):
                text.append(f"Reviewer disagreement: {finding['review_note']}")
            media = [{"file": d["file"], "caption": f"Detail · Step {i} · Marker {d['marker']} — {finding['title']}"}
                     for i in finding["steps"] for d in evidence.get(report["steps"][i - 1]["id"], {}).get("details", [])
                     if d["finding_id"] == finding["id"]]
            if not media:
                text.append("Evidence: See the cited walkthrough; no finding-specific detail crop was captured.")
            children.append({"key": finding["id"], "heading": finding["title"], "level": 3,
                             "color": color, "text": text, "media": media, "assets": [m["file"] for m in media],
                             "links": [{"label": f"Full context · Step {i}", "target": report["steps"][i - 1]["id"]} for i in finding["steps"]]})
        if children:
            groups.append({"key": "category-" + category, "heading": label, "level": 2,
                           "color": color, "text": [], "children": children})
    sections.append({"key": "findings", "heading": "Findings", "level": 1, "text": [] if findings else [
        "No findings were established within the recorded coverage." if gaps or outcome["status"] == "not-tested"
        else "No issues or opportunities were observed in this scoped walkthrough."], "children": groups})
    steps = []
    for i, step in enumerate(report["steps"], 1):
        media = []
        if step["id"] in evidence:
            media.append({"file": evidence[step["id"]]["annotated"],
                          "caption": f"Full context · Step {i} — {step.get('image', {}).get('alt') or step['action']}"})
            media.extend({"file": d["file"], "caption": f"Walkthrough detail · Step {i} · Marker {d['marker']}"}
                         for d in evidence[step["id"]]["details"] if not d["finding_id"])
        elif "image" in step:
            raise ValueError("run render_evidence.py before preparing a publication with screenshots")
        if "clip" in step:
            media.append({"file": step["clip"]["file"], "caption": step["clip"].get("caption", f"Recording · Step {i}")})
        steps.append({"key": step["id"], "heading": f"Step {i} — {step['action']}", "level": 2,
                      "text": [step["observation"]], "media": media, "assets": [m["file"] for m in media]})
    sections.append({"key": "walkthrough", "heading": "Walkthrough", "level": 1, "collapsed": True,
                     "text": [] if steps else ["No meaningful walkthrough was possible; see coverage limitations."], "children": steps})
    info = [f"Audit ID: {record['audit_id']}", f"Run ID: {record['run_id']}", f"User: {report['scope']['user']}",
            f"Application: {report['scope']['url']}", f"Environment: {record['context']['environment']}",
            f"Build: {record['context'].get('build') or 'unknown'}", f"Captured: {record['created_at']}",
            *[f"Reviewer {lens}: {report['coverage']['reviewers'][lens]['status']}" for lens in audit.LENSES]]
    history = {"key": "history", "heading": "Assessment history", "level": 2,
               "text": ["Original assessment and evidence are preserved in the audit package.",
                        "Human feedback and explained revisions are retained separately.",
                        *([f"Previous validation run: {record['previous_run_id']}"] if record.get("previous_run_id") else [])]}
    if (root / "previous-report.json").exists():
        history["links"] = [{"label": "Original validation report", "url": audit.read(root / "previous-report.json")["url"]}]
    for path in sorted((root / "history" / "assessments").glob("*.json"), key=lambda p: audit.read(p)["captured_at"]):
        content = audit.read(path)["content"]
        history["text"].append(f"Revision: {content['reason']}")
        history["text"].extend(f"{c['finding_id']} — " + "; ".join(f"{k}: {v}" for k, v in c["assessment"].items()) for c in content["changes"])
    sections.append({"key": "supporting", "heading": "Supporting details", "level": 1, "text": [], "children": [
        {"key": "run-info", "heading": "Run information", "level": 2, "collapsed": True, "text": info}, history,
        {"key": "package", "heading": "Recoverable audit package", "level": 2,
         "text": ["Download the original findings, screenshots, reviewer results and recorded assessment history."]}]})
    return sections


def md_text(text):
    return re.sub(r"([\\`*_{}\[\]()#+!|<>])", r"\\\1", text)


def paragraph(text, html=False):
    label, sep, value = text.partition(": ")
    if sep and len(label) < 65:
        if html:
            return f"<strong>{escape(label)}:</strong> {escape(value)}"
        return f"**{md_text(label)}:** {md_text(value)}"
    return escape(text) if html else md_text(text)


def markdown(sections, uploads=None, navigation=None, package=None):
    uploads, navigation = uploads or {}, navigation or {}
    def render(section):
        heading = md_text(section["heading"])
        level = section.get("level", 2)
        color = section.get("color")
        if color:
            heading = f'<span color="{color}">{heading}</span>'
        lines = ["#" * level + " " + heading, ""]
        body = [paragraph(p) for p in section["text"]]
        if section.get("level") == 3 and section.get("color") and body:
            body[0] = f'<p color="{section["color"]}_bg"><b>{md_text(section["text"][0])}</b></p>'
        if section.get("callout"):
            body = [f'<callout icon="{ "⚠️" if section["callout"] != "green" else "✅" }" color="{section["callout"]}_bg">'
                    + "\n\n".join(body) + "\n</callout>"]
        for link in section.get("links", []):
            url = link.get("url") or navigation.get(link.get("target"), {}).get("url")
            label = md_text(link["label"])
            body.append(f'- [{label}]({escape(url, quote=True)})' if url else f"- {label}")
        for media in section.get("media", []):
            name = media["file"]
            upload = uploads.get(name)
            source = upload.get("source") if isinstance(upload, dict) else upload
            body.extend([f'*{md_text(media["caption"])}*', source or f"UPLOAD_REQUIRED: {name}"])
        if section["key"] == "package" and package:
            body.append(package)
        body.extend(render(child) for child in section.get("children", []))
        content = "\n\n".join(body)
        if section.get("collapsed"):
            return f'<toggle heading="h{level}">{heading}\n\n{content}\n</toggle>'
        return "\n".join(lines) + content + "\n"
    long_report = sum(s.get("level") == 3 for s in walk_sections(sections)) > 3 or sum(s["key"].startswith("step-") for s in walk_sections(sections)) > 3
    return "\n\n".join((('<toggle>Contents\n\n<table-of-contents />\n</toggle>\n\n' if long_report and s["key"] == "findings" else "") + render(s)) for s in sections)


def storage(sections, filenames, preserved_headings=None, package_filename=None):
    preserved_headings = preserved_headings or {}
    def render(section):
        level = section.get("level", 2)
        key = escape(section["key"], quote=True)
        anchor = f'<ac:structured-macro ac:name="anchor"><ac:parameter ac:name="">{key}</ac:parameter></ac:structured-macro>'
        heading = escape(section["heading"])
        if section.get("color"):
            color = next(c[2] for c in CATEGORIES.values() if c[1] == section["color"])
            heading = f'<span style="color: {color};">{heading}</span>'
        title = preserved_headings.get(section["key"], f"<h{level}>{heading}</h{level}>")
        paragraphs = "".join(f"<p>{paragraph(p, html=True)}</p>" for p in section["text"])
        if section.get("level") == 3 and section["text"]:
            first = f"<p>{paragraph(section['text'][0], html=True)}</p>"
            paragraphs = paragraphs.replace(first, f"<p><strong>{escape(section['text'][0])}</strong></p>", 1)
        if section.get("callout"):
            # A native colored table avoids legacy Cloud panel macro conversion.
            background = {"red": "#ffebe6", "yellow": "#fffae6", "green": "#e3fcef"}[section["callout"]]
            paragraphs = f'<table><tbody><tr><td data-highlight-colour="{background}">{paragraphs}</td></tr></tbody></table>'
        links = []
        for link in section.get("links", []):
            label = escape(link["label"])
            if "url" in link:
                links.append(f'<li><a href="{escape(link["url"], quote=True)}">{label}</a></li>')
            else:
                target = escape(link["target"], quote=True)
                native_label = link["label"].replace("]]>", "]]]]><![CDATA[>")
                links.append(f'<li><ac:link ac:anchor="{target}"><ac:plain-text-link-body><![CDATA[{native_label}]]></ac:plain-text-link-body></ac:link></li>')
        body = paragraphs + ("<ul>" + "".join(links) + "</ul>" if links else "")
        for media in section.get("media", []):
            filename = escape(filenames[media["file"]], quote=True)
            caption = escape(media["caption"])
            body += f"<p><em>{caption}</em></p>"
            if Path(media["file"]).suffix.lower() in {".mp4", ".webm"}:
                body += f'<p><ac:link><ri:attachment ri:filename="{filename}"/></ac:link></p>'
            else:
                body += f'<ac:image ac:alt="{escape(media["caption"], quote=True)}"><ri:attachment ri:filename="{filename}"/></ac:image>'
        if section["key"] == "package" and package_filename:
            body += package_link(package_filename)
        body += "".join(render(child) for child in section.get("children", []))
        if section.get("collapsed"):
            return anchor + f'<ac:structured-macro ac:name="expand"><ac:parameter ac:name="title">{escape(section["heading"])}</ac:parameter><ac:rich-text-body>{body}</ac:rich-text-body></ac:structured-macro>'
        return anchor + title + body
    long_report = sum(s.get("level") == 3 for s in walk_sections(sections)) > 3 or sum(s["key"].startswith("step-") for s in walk_sections(sections)) > 3
    toc = '<ac:structured-macro ac:name="toc"><ac:parameter ac:name="maxLevel">1</ac:parameter></ac:structured-macro>'
    return "".join((toc if long_report and s["key"] == "findings" else "") + render(s) for s in sections)


def package_link(filename):
    return f'<p><ac:link><ri:attachment ri:filename="{escape(filename, quote=True)}"/><ac:plain-text-link-body><![CDATA[Download audit package]]></ac:plain-text-link-body></ac:link></p>'
