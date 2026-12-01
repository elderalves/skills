"""Normalize exported connected-Notion discussion results without hiding coverage gaps."""

import argparse
from html import unescape
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

import audit


def unwrap(value):
    if isinstance(value, dict) and value.get("structuredContent"):
        return value["structuredContent"]
    if isinstance(value, dict) and "content" in value and isinstance(value["content"], list):
        return json.loads(next(c["text"] for c in value["content"] if c["type"] == "text"))
    return value


def normalize(root, responses, fetched):
    root = Path(root)
    record = audit.load(root)
    page = unwrap(fetched)
    audit.snapshot(root, "published-content", page)
    if not isinstance(page, dict) or not isinstance(page.get("text"), str):
        return audit.feedback(root, {"comments": [], "complete": False,
            "gaps": ["Notion page text could not be retrieved; report edits are unverified"]})
    text = page["text"]
    ids = {f["id"] for f in record["report"]["findings"]}
    receipt = audit.read(root / "publication.json") if (root / "publication.json").exists() else {}
    block_mapping = {str(value["block_id"]).replace("-", ""): fid
                     for fid, value in receipt.get("finding_mappings", {}).items()
                     if isinstance(value, dict) and value.get("block_id")}
    mapping = {}
    for line in text.splitlines():
        matching = [fid for fid in ids if fid in line]
        if len(matching) == 1:
            for ref in re.findall(r"discussion://[^\s\"<>]+", line):
                mapping[unescape(ref)] = matching[0]
    comments, gaps, threads, available, omitted = {}, [], {}, set(), set()
    expected_discussions = 0
    suggested = None
    for raw in responses:
        raw = unwrap(raw)
        audit.snapshot(root, "notion-discussions", raw)
        if not isinstance(raw, dict):
            gaps.append("Unexpected Notion discussion response")
            continue
        suggested = raw.get("suggested_edits_status", suggested)
        try:
            document = ET.fromstring(raw["text"])
            if document.tag != "discussions" or not {"total-count", "shown-count"} <= document.attrib.keys():
                raise ValueError("unexpected discussion schema")
            total, shown = int(document.attrib["total-count"]), int(document.attrib["shown-count"])
            if not 0 <= shown <= total:
                raise ValueError("invalid discussion coverage counts")
        except (ValueError, KeyError, TypeError, ET.ParseError):
            gaps.append("Unexpected Notion discussion response; feedback coverage cannot be established")
            continue
        expected_discussions = max(expected_discussions, total)
        for thread in document.findall(".//discussion"):
            if not {"id", "total-comment-count", "comment-count"} <= thread.attrib.keys():
                gaps.append("Notion discussion lacks required identity or coverage counts")
                continue
            tid = thread.attrib["id"]
            available.add(tid)
            threads[tid] = max(threads.get(tid, 0), int(thread.get("total-comment-count", "0")))
            context = thread.get("text-context", "")
            related = [fid for fid in ids if fid in context]
            block = tid.split("/")[3] if len(tid.split("/")) >= 5 else None
            fid = (mapping.get(tid) or (related[0] if len(related) == 1 else None)
                   or block_mapping.get(str(block).replace("-", "")))
            if fid is None and thread.get("context") in {"inline", "block"}:
                gaps.append(f"Inline discussion {tid} cannot be mapped to an original finding")
            for comment in thread.findall("comment"):
                if not comment.get("id"):
                    gaps.append("Notion comment has no stable identity")
                    continue
                cid = comment.attrib["id"]
                body = "".join(comment.itertext())
                if not body.strip() or any(node.tag in {"file", "image", "video", "audio"} for node in comment.iter()):
                    gaps.append(f"Comment {cid} has non-text feedback to inspect in the original discussion")
                comments[cid] = {"id": cid, "body": body or "Non-text comment; inspect the original discussion",
                                 "finding_id": fid, "discussion_id": tid,
                                 "author": comment.get("user-url"), "created_at": comment.get("datetime"),
                                 "resolved": thread.get("resolved") == "true"}
        omitted.update(node.attrib["id"] for node in document.findall(".//omitted-discussion"))
    if len(available) < expected_discussions:
        gaps.append(f"Retrieved {len(available)}/{expected_discussions} Notion discussions")
    gaps.extend("Discussion not retrieved: " + tid for tid in sorted(omitted - available))
    for tid, total in threads.items():
        count = sum(c["discussion_id"] == tid for c in comments.values())
        if count < total:
            gaps.append(f"Discussion {tid} has {count}/{total} comments; continue its cursor")
    if suggested not in ("available", "supported", "complete"):
        gaps.append(f"Suggested edit discovery is {suggested}; current page text and comments were captured")
    return audit.feedback(root, {"comments": list(comments.values()), "complete": not gaps,
                                  "gaps": list(dict.fromkeys(gaps))})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--comments", type=Path, action="append", required=True)
    parser.add_argument("--page", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = normalize(args.run, [audit.read(p) for p in args.comments], audit.read(args.page))
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, KeyError, OSError, ET.ParseError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
