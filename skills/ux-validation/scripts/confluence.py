"""Confluence Cloud native UX publication and feedback, using configured credential references.

Only environment variable names are stored in config. Account/parent/space are checked before
writes; native inline/footer comments are read with pagination, including replies.
"""

import argparse
import base64
from html import unescape
import json
import mimetypes
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

import audit
import publication
from native_report import package_link, LAYOUT_VERSION

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "alves-factory-run" / "scripts"))
from factory_home import factory_home


def credential(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError("credential references must be environment variable names")
    if os.environ.get(name):
        return os.environ[name]
    path = factory_home() / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key.removeprefix("export ").strip() == name:
                return value.strip().strip("\"'")
    raise ValueError(f"Confluence credential {name} is unavailable in the environment or factory .env")


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        if urllib.parse.urlsplit(new_url).scheme != "https":
            raise ValueError("Confluence download redirect must retain HTTPS")
        result = super().redirect_request(request, fp, code, message, headers, new_url)
        if result and urllib.parse.urlsplit(request.full_url).netloc != urllib.parse.urlsplit(new_url).netloc:
            result.remove_header("Authorization")
        return result


class Client:
    def __init__(self, config, opener=None):
        self.config = config
        self.base = config["site"].rstrip("/").removesuffix("/wiki") + "/wiki"
        self.opener = opener or urllib.request.build_opener(SafeRedirect()).open
        auth = config.get("auth", {})
        token_name = auth.get("token_env")
        email_name = auth.get("email_env")
        token = credential(token_name)
        if email_name:
            value = base64.b64encode(f"{credential(email_name)}:{token}".encode()).decode()
            self.authorization = "Basic " + value
        else:
            self.authorization = "Bearer " + token

    def url(self, path):
        if path.startswith("/") and not path.startswith("/wiki/"):
            path = "/wiki" + path
        url = urllib.parse.urljoin(self.base + "/", path)
        if (urllib.parse.urlsplit(url).scheme != "https"
                or urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(self.base).netloc):
            raise ValueError("Confluence pagination/download changed origin")
        return url

    def request(self, method, path, data=None, headers=None, binary=False, with_headers=False):
        payload = json.dumps(data).encode() if isinstance(data, dict) else data
        request = urllib.request.Request(self.url(path), data=payload, method=method,
                                         headers={"Authorization": self.authorization,
                                                  "Accept": "application/json",
                                                  **({"Content-Type": "application/json"} if isinstance(data, dict) else {}),
                                                  **(headers or {})})
        try:
            with self.opener(request, timeout=60) as response:
                content = response.read()
                result = content if binary else json.loads(content)
                return (result, response.headers.get("Link", "")) if with_headers else result
        except urllib.error.HTTPError as error:
            raise ValueError(f"Confluence {method} failed: HTTP {error.code}") from error

    def pages(self, path):
        seen = set()
        while path:
            url = self.url(path)
            if url in seen:
                raise ValueError("Confluence pagination repeated a cursor")
            seen.add(url)
            data, link = self.request("GET", path, with_headers=True)
            if (not isinstance(data, dict) or not isinstance(data.get("results"), list)
                    or any(not isinstance(item, dict) or "id" not in item for item in data["results"])):
                raise ValueError("unexpected Confluence list response; coverage cannot be established")
            yield from data["results"]
            links = data.get("_links") or {}
            if not isinstance(links, dict):
                raise ValueError("unexpected Confluence pagination metadata")
            next_header = re.search(r'<([^>]+)>\s*;\s*rel="?next"?', link)
            path = links.get("next") or (next_header.group(1) if next_header else None)

    def page(self, page_id):
        result = self.request("GET", f"/wiki/api/v2/pages/{page_id}?body-format=storage")
        if (not isinstance(result, dict) or str(result.get("id")) != str(page_id)
                or not isinstance(result.get("body", {}).get("storage", {}).get("value"), str)):
            raise ValueError("Confluence page content could not be established")
        return result

    def upload(self, page_id, path, filename):
        boundary = uuid.uuid4().hex
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        data = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {mime}\r\n\r\n").encode() + Path(path).read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        result = self.request("POST", f"/wiki/rest/api/content/{page_id}/child/attachment", data,
                              {"Content-Type": f"multipart/form-data; boundary={boundary}", "X-Atlassian-Token": "nocheck"})
        return result["results"][0]

    def attachments(self, page_id):
        return list(self.pages(f"/wiki/rest/api/content/{page_id}/child/attachment?limit=100"))


def without_inline_markers(content):
    """Native discussion wrappers may change while the report text and structure stay intact."""
    return re.sub(r"</?ac:inline-comment-marker\b[^>]*>", "", content)


PACKAGE_LINK = r'<p>\s*<ac:link>\s*<ri:attachment\b(?=[^>]*\bri:filename="audit-[a-f0-9]{64}\.zip")[^>]*/>\s*<ac:plain-text-link-body><!\[CDATA\[Download audit package\]\]></ac:plain-text-link-body>\s*</ac:link>\s*</p>'


def comparable_body(content, layout_version):
    content = without_inline_markers(content)
    return re.sub(PACKAGE_LINK, "", content) if layout_version == LAYOUT_VERSION else content


def discussion_headings(content, finding_ids):
    """Keep the exact native selection and parent block for every migrated discussion."""
    kept = {}
    for match in re.finditer(r"<h([1-6])\b[^>]*>.*?</h\1>", content, re.DOTALL):
        block = match.group()
        if "<ac:inline-comment-marker" not in block:
            continue
        matches = [fid for fid in finding_ids if fid in without_inline_markers(block)]
        if len(matches) != 1 or matches[0] in kept:
            raise ValueError("discussion heading cannot be associated with exactly one finding")
        kept[matches[0]] = block
    all_markers = re.findall(r'<ac:inline-comment-marker\b[^>]*>.*?</ac:inline-comment-marker>', content, re.DOTALL)
    if sorted(all_markers) != sorted(m for block in kept.values() for m in re.findall(
            r'<ac:inline-comment-marker\b[^>]*>.*?</ac:inline-comment-marker>', block, re.DOTALL)):
        raise ValueError("retain this layout: discussions outside finding headings require a targeted native migration")
    return kept


def publish(root, entry, client=None, restyle=False):
    root = Path(root)
    plan = publication.prepare(root, entry)
    config = plan["destination"]
    if config["provider"] != "confluence":
        raise ValueError("this project does not publish to Confluence")
    client = client or Client(config)
    parent = client.page(config["parent_page"])
    space_id = str(parent.get("spaceId"))
    if config.get("space_id") and space_id != str(config["space_id"]):
        raise ValueError("configured Confluence parent is not in the configured space")
    if config.get("space_key") and client.request("GET", f"/wiki/api/v2/spaces/{space_id}").get("key") != config["space_key"]:
        raise ValueError("configured Confluence parent does not match the configured space key")
    state = audit.read(root / "publication.json")
    if not state["page"]:
        base_title = plan["title"]
        for number in range(1, 1001):
            query = urllib.parse.urlencode({"title": plan["title"], "space-id": space_id, "limit": 100})
            titled = [p for p in client.pages("/wiki/api/v2/pages?" + query) if p.get("title") == plan["title"]]
            matches = [p for p in titled if str(p.get("parentId")) == str(config["parent_page"])
                       and plan["run_id"] in client.page(str(p["id"]))["body"]["storage"]["value"]]
            if matches or not titled:
                break
            if state["create_intent"]:
                raise ValueError("another run occupies the recorded title; reconcile the ambiguous creation")
            plan["title"] = f"{base_title} ({number + 1})"
        else:
            raise ValueError("no available report title; choose a concise title before publishing")
        state["title"] = plan["title"]
        publication.save(root, state)
        audit.write(root / "publication-plan.json", plan)
        if len(matches) > 1:
            raise ValueError("multiple pages match this run; reconcile before writing")
        if matches:
            page = matches[0]
        else:
            if state["create_intent"]:
                raise ValueError("previous page creation is ambiguous; recover it before retrying creation")
            publication.intent(root)
            page = client.request("POST", "/wiki/api/v2/pages", {
                "spaceId": space_id, "status": "current", "title": plan["title"],
                "parentId": str(config["parent_page"]), "body": {"representation": "storage",
                "value": f"<p>UX-AUDIT RUN {plan['run_id']}</p>"}})
        url = client.url(page.get("_links", {}).get("webui", f"/wiki/pages/{page['id']}"))
        state = publication.record_page(root, str(page["id"]), url)
    pid = state["page"]["id"]
    page = client.page(pid)
    if (str(page.get("parentId")) != str(config["parent_page"])
            or str(page.get("spaceId")) != space_id):
        raise ValueError("recorded page moved outside the configured destination")
    url = client.url(page.get("_links", {}).get("webui", f"/wiki/pages/{pid}"))
    if state["page"]["url"] != url:
        state = publication.record_page(root, pid, url)
    original = page.get("body", {}).get("storage", {}).get("value", "")
    has_body = bool(state.get("body_sha256") or state.get("body_without_inline_markers_sha256"))
    if has_body and audit.digest(original.encode()) != state.get("body_sha256"):
        expected = state.get("body_without_inline_markers_sha256") or state.get("body_sha256")
        pending = state.get("layout_update", {})
        resumed = pending.get("to_sha256") == audit.digest(comparable_body(original, LAYOUT_VERSION).encode())
        if audit.digest(comparable_body(original, state.get("layout_version")).encode()) != expected and not resumed:
            raise ValueError("published text changed; capture it as feedback before any report update")
    if has_body and state.get("layout_version") != LAYOUT_VERSION and not restyle:
        raise ValueError("existing report needs an explicit restyle to migrate its layout")
    if restyle:
        audit.snapshot(root, "published-content", page)
        state["preserved_headings"] = discussion_headings(original, [f["id"] for f in audit.load(root)["report"]["findings"]])
        publication.save(root, state)
    remote = {a["title"]: a for a in client.attachments(pid)}
    filenames = {}
    for asset in plan["assets"]:
        filename = asset["filename"]
        filenames[asset["file"]] = filename
        attachment = remote.get(filename) or client.upload(pid, root / asset["file"], filename)
        # Download bytes before treating an existing attachment as the intended evidence.
        data = client.request("GET", attachment["_links"]["download"], binary=True)
        if audit.digest(data) != asset["sha256"]:
            raise ValueError("Confluence evidence attachment checksum mismatch")
        publication.record_upload(root, asset["file"], filename, data)
    body = publication.storage(plan["sections"], filenames, state.get("preserved_headings"), state.get("package", {}).get("filename"))
    if not has_body or restyle:
        page = client.page(pid)
        current = page.get("body", {}).get("storage", {}).get("value", "")
        placeholder = f"<p>UX-AUDIT RUN {plan['run_id']}</p>"
        if restyle and current != original:
            raise ValueError("page changed during layout preparation; preserve the current content and retry")
        if not restyle and current not in (placeholder, body):
            raise ValueError("page contains unrecognized or edited text; capture it as feedback before updating")
        if current != body or page["title"] != plan["title"]:
            if restyle:
                state = audit.read(root / "publication.json")
                state["layout_update"] = {"from_sha256": audit.digest(current.encode()),
                                          "to_sha256": audit.digest(comparable_body(body, LAYOUT_VERSION).encode())}
                publication.save(root, state)
            client.request("PUT", f"/wiki/api/v2/pages/{pid}", {
                "id": pid, "status": "current", "title": plan["title"],
                "body": {"representation": "storage", "value": body},
                "version": {"number": page["version"]["number"] + 1}})
    fetched = client.page(pid)
    content = fetched["body"]["storage"]["value"]
    state = audit.read(root / "publication.json")
    state.pop("layout_update", None)
    state["page"]["url"] = client.url(fetched.get("_links", {}).get("webui", f"/wiki/pages/{pid}"))
    state["layout_version"] = LAYOUT_VERSION
    state["body_sha256"] = audit.digest(content.encode())
    state["body_without_inline_markers_sha256"] = audit.digest(comparable_body(content, LAYOUT_VERSION).encode())
    publication.save(root, state)
    mappings = {f["id"]: {"page_id": pid, "selected_text": f["id"]}
                for f in audit.load(root)["report"]["findings"]}
    publication.record_anchors(root, mappings)
    package = audit.archive(root, root / "package.zip")
    filename = f"audit-{package['sha256']}.zip"
    attachment = remote.get(filename) or client.upload(pid, root / "package.zip", filename)
    downloaded = root / "downloaded-package.zip"
    downloaded.write_bytes(client.request("GET", attachment["_links"]["download"], binary=True))
    receipt = {"sha256": package["sha256"], "attachment_id": attachment["id"], "filename": filename,
               "page_id": pid, "provider": "confluence"}
    linked = re.sub(PACKAGE_LINK, "", content) + package_link(filename)
    if linked != content:
        current = client.page(pid)
        if current["body"]["storage"]["value"] != content:
            raise ValueError("page changed during publication; preserve the current content and retry")
        client.request("PUT", f"/wiki/api/v2/pages/{pid}", {
            "id": pid, "status": "current", "title": current["title"],
            "body": {"representation": "storage", "value": linked},
            "version": {"number": current["version"]["number"] + 1}})
        content = client.page(pid)["body"]["storage"]["value"]
        state = audit.read(root / "publication.json")
        state["body_sha256"] = audit.digest(content.encode())
        state["body_without_inline_markers_sha256"] = audit.digest(comparable_body(content, LAYOUT_VERSION).encode())
        publication.save(root, state)
    return publication.verify(root, content, downloaded, receipt, mappings)


def retrieve_feedback(root, client=None):
    root = Path(root)
    state = audit.read(root / "publication.json")
    config = state["destination"]
    try:
        client = client or Client(config)
    except ValueError as error:
        return audit.feedback(root, {"comments": [], "complete": False, "gaps": [str(error)]})
    pid = state["page"]["id"]
    comments, gaps, seen = [], [], set()
    known = list(state["finding_mappings"])
    for kind in ("inline", "footer"):
        try:
            query = {"body-format": "storage", "limit": 100}
            if kind == "inline":
                query["resolution-status"] = ["open", "resolved", "dangling", "reopened"]
            path = f"/wiki/api/v2/pages/{pid}/{kind}-comments?" + urllib.parse.urlencode(query, doseq=True)
            for comment in client.pages(path):
                stack = [(comment, None)]
                while stack:
                    item, inherited = stack.pop()
                    if str(item["id"]) in seen:
                        continue
                    seen.add(str(item["id"]))
                    body = item.get("body", {}).get("storage", {}).get("value", "")
                    selection = item.get("properties", {}).get("inlineOriginalSelection", "")
                    matches = [fid for fid in known if fid in selection or fid in body]
                    fid = matches[0] if len(matches) == 1 else inherited
                    text = unescape(re.sub("<[^>]+>", " ", body)).strip()
                    if not text:
                        gaps.append(f"Comment {item['id']} has non-text feedback to inspect")
                    comments.append({"id": str(item["id"]), "body": text or "Non-text comment; inspect the original",
                                     "finding_id": fid, "status": item.get("resolutionStatus", "open"), "raw": item})
                    stack.extend((child, fid) for child in client.pages(
                        f"/wiki/api/v2/{kind}-comments/{item['id']}/children?body-format=storage&limit=100"))
        except (ValueError, OSError, KeyError) as error:
            gaps.append(f"Confluence {kind} feedback is incomplete: {error}")
    try:
        audit.snapshot(root, "published-content", client.page(pid))
    except (ValueError, OSError, KeyError) as error:
        gaps.append(f"Confluence page text is unavailable: {error}")
    return audit.feedback(root, {"comments": comments, "gaps": gaps, "complete": not gaps})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["publish", "restyle", "feedback"])
    parser.add_argument("run", type=Path)
    parser.add_argument("--entry", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command in {"publish", "restyle"}:
            if not args.entry:
                raise ValueError("--entry is required to publish")
            result = publish(args.run, audit.read(args.entry), restyle=args.command == "restyle")
        else:
            result = retrieve_feedback(args.run)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (ValueError, KeyError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
