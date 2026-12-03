"""Read an Upstream ticket into the run's ticket.md, and say whether it is already delivered.

    python ticket.py <upstream-ref> --linear-project <name> --base-commit <sha> --out <work-dir>/ticket.md
                     [--factory-ticket <ALV-12>] [--account <gh-account>] [--config <projects.json>]

Jira through acli (the fields, then the comments with their dates, each one JSON
object), GitHub through gh. The ticket is written in the layout of
references/trackers.md, with the owner answers from the Factory ticket's Linear
comments. A ticket is **delivered** when its status is one of the entry's
`upstream.delivered_statuses` (default "Ready For Deploy" and "Done"; a GitHub
issue when it is closed), or when a PR it links was merged into the entry's
base_branch. Prints one line of JSON: ref, url, title, status, delivered,
delivered_by, linked_prs. Exit 1 on a tracker or Linear error, 2 on unusable config.
Native (Linear) tickets are not read here.
"""

import argparse
import json
import re
import sys
from pathlib import Path

import github_account
import linear as linear_mod
import project as project_mod
import upstream as upstream_mod
from factory_home import factory_home

DELIVERED_STATUSES = ("Ready For Deploy", "Done")
PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/\d+")
ORIGIN = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")
DECISION_HEADING = "## Needs your decision"
DECISION_HEADING_LINE = re.compile(rf"^{re.escape(DECISION_HEADING)}[ \t]*$", re.MULTILINE)


# Atlassian Document Format to Markdown-ish text: keep text, lists, tables and links.

def inline(nodes):
    out = []
    for node in nodes or []:
        kind = node.get("type")
        attrs = node.get("attrs") or {}
        if kind == "text":
            value = node.get("text", "")
            for mark in node.get("marks") or []:
                if mark.get("type") == "code":
                    value = f"`{value}`"
                elif mark.get("type") == "strong":
                    value = f"**{value}**"
                elif mark.get("type") == "em":
                    value = f"_{value}_"
                elif mark.get("type") == "link":
                    value = f"[{value}]({(mark.get('attrs') or {}).get('href', '')})"
            out.append(value)
        elif kind == "hardBreak":
            out.append("\n")
        elif kind in ("inlineCard", "blockCard", "embedCard"):
            out.append(attrs.get("url", ""))
        elif kind in ("mention", "emoji", "status", "date"):
            out.append(attrs.get("text") or attrs.get("shortName") or attrs.get("timestamp") or "")
        else:
            out.append(inline(node.get("content")))
    return "".join(out)


def blocks(nodes, depth=0):
    parts = []
    for node in nodes or []:
        kind = node.get("type")
        attrs = node.get("attrs") or {}
        if kind == "paragraph":
            parts.append(inline(node.get("content")))
        elif kind == "heading":
            parts.append("#" * int(attrs.get("level", 2)) + " " + inline(node.get("content")))
        elif kind in ("bulletList", "orderedList"):
            lines = []
            for number, item in enumerate(node.get("content") or [], 1):
                bullet = f"{number}." if kind == "orderedList" else "-"
                body = blocks(item.get("content"), depth + 1).split("\n")
                lines.append("  " * depth + f"{bullet} {body[0]}")
                lines += ["  " * depth + "  " + line for line in body[1:] if line]
            parts.append("\n".join(lines))
        elif kind == "codeBlock":
            parts.append("```\n" + inline(node.get("content")) + "\n```")
        elif kind == "blockquote":
            parts.append("\n".join("> " + line for line in blocks(node.get("content")).split("\n")))
        elif kind == "rule":
            parts.append("---")
        elif kind == "table":
            rows = []
            for row in node.get("content") or []:
                cells = [blocks(cell.get("content")).replace("\n", " ") for cell in row.get("content") or []]
                rows.append("| " + " | ".join(cells) + " |")
            parts.append("\n".join(rows))
        elif kind in ("mediaSingle", "mediaGroup", "media"):
            parts.append("[attachment]")
        elif kind in ("inlineCard", "blockCard", "embedCard"):
            parts.append(attrs.get("url", ""))
        else:
            parts.append(blocks(node.get("content"), depth) if node.get("content") else inline([node]))
    joiner = "\n" if depth else "\n\n"
    return joiner.join(p for p in parts if p != "")


def adf_text(value):
    if isinstance(value, str) or value is None:
        return value or ""
    return blocks(value.get("content")) if isinstance(value, dict) else ""


# Owner answers from the Factory ticket

def decision_questions(body):
    """An escalation comment's Needs-your-decision lines, without the closing instructions."""
    text = (body or "").replace("\r\n", "\n")
    match = DECISION_HEADING_LINE.search(text)
    if not match:
        return None
    section = text[match.end():].split("**To continue:**", 1)[0]
    return [line for line in section.strip().splitlines()]


def owner_answers(comments):
    lines, escalation = [], None
    for comment in sorted(comments, key=lambda c: c["created_at"]):
        if comment["from_factory"]:
            questions = decision_questions(comment["body"])
            if questions is not None:
                escalation = (comment["created_at"], questions)
            continue
        lines += ["", f"### {comment['created_at']}"]
        if escalation:
            lines.append(f"> Answering the factory's escalation of {escalation[0]}:")
            lines += [f"> {q}" if q else ">" for q in escalation[1]]
            lines.append("")
        lines.append(comment["body"].strip())
    return lines


# Reading

def jira_read(tracker, ref):
    view = tracker.json_out("reading the ticket", tracker.acli("reading the ticket", "view", ref,
                                                               "--fields", "*navigable", "--json"))
    fields = view.get("fields") or {}
    raw = tracker.json_out("reading the comments", tracker.acli("reading the comments", "view", ref,
                                                                "--fields", "comment", "--json"))
    thread = (raw.get("fields") or {}).get("comment") or {}
    comments = [{"author": (c.get("author") or {}).get("displayName", "?"), "date": c.get("created", "?"),
                 "body": adf_text(c.get("body"))} for c in thread.get("comments") or []]
    if thread.get("total", len(comments)) > len(comments):
        comments.append({"author": "factory", "date": "-",
                         "body": f"(Jira holds {thread['total']} comments; only the first {len(comments)} were read.)"})
    parent = None
    if fields.get("parent"):
        key = fields["parent"]["key"]
        found = tracker.json_out("reading the parent", tracker.acli("reading the parent", "view", key, "--fields",
                                                                     "summary,description", "--json"))
        parent = (key, (found.get("fields") or {}).get("summary", ""),
                  adf_text((found.get("fields") or {}).get("description")))
    return {
        "title": fields.get("summary", ""),
        "url": f"{tracker.url_root}{ref}",
        "status": (fields.get("status") or {}).get("name", ""),
        "kind": " / ".join([(fields.get("issuetype") or {}).get("name", "?"),
                            (fields.get("priority") or {}).get("name", "?"),
                            ", ".join(fields.get("labels") or []) or "none"]),
        "description": adf_text(fields.get("description")),
        "comments": comments,
        "attachments": [(a.get("filename", "?"), a.get("content", "")) for a in fields.get("attachment") or []],
        "parent": parent,
    }


def github_read(tracker, ref):
    number = ref.rsplit("#", 1)[1]
    issue = tracker.json_out("reading the issue", tracker.gh("reading the issue", "view", number, "--repo",
                                                             tracker.repo, "--json",
                                                             "title,body,comments,labels,url,state"))
    return {
        "title": issue.get("title", ""), "url": issue.get("url", ""), "status": issue.get("state", ""),
        "kind": "issue / - / " + (", ".join(l.get("name", "") for l in issue.get("labels") or []) or "none"),
        "description": issue.get("body") or "",
        "comments": [{"author": (c.get("author") or {}).get("login", "?"), "date": c.get("createdAt", "?"),
                      "body": c.get("body") or ""} for c in issue.get("comments") or []],
        "attachments": [], "parent": None,
    }


def repo_slug(entry, run):
    """owner/name of the entry's repo from its origin, lowercased, or None when unknown."""
    repo = entry.get("repo")
    if not repo:
        return None
    code, out = run(["git", "-C", str(Path(repo).expanduser()), "remote", "get-url", "origin"])
    found = ORIGIN.search(out.strip()) if code == 0 else None
    return found.group(1).lower() if found else None


def linked_prs(tracker, read, base_branch, slug=None):
    """PRs the ticket links; only one in the project's own repo, merged into its base branch, delivers it."""
    found = []
    texts = [read["description"]] + [c["body"] for c in read["comments"]]
    links = dict.fromkeys((m.group(0), m.group(1).lower()) for t in texts for m in PR_URL.finditer(t))
    for url, pr_repo in links:
        if slug and pr_repo != slug:
            found.append({"url": url, "other_repo": True})
            continue
        try:
            pr = tracker.json_out("reading a linked PR", tracker.gh_any(
                "gh pr view", "pr", "view", url, "--json", "state,mergedAt,baseRefName,url"))
        except upstream_mod.UpstreamError as error:
            found.append({"url": url, "error": str(error)[:200]})
            continue
        found.append({"url": url, "state": pr.get("state"), "base": pr.get("baseRefName"),
                      "merged_into_base": pr.get("state") == "MERGED" and pr.get("baseRefName") == base_branch})
    return found


def markdown(ref, read, base_commit, answers):
    lines = [f"# {ref}: {read['title']}", "", f"- **Upstream:** {read['url']}",
             f"- **Type / priority / labels:** {read['kind']}", f"- **Status:** {read['status']}",
             f"- **Base commit:** {base_commit}", "", "## Description", "", read["description"].strip() or "(empty)"]
    if read["attachments"]:
        lines += ["", "**Attachments:**"] + [f"- {name}: {url}" for name, url in read["attachments"]]
    if read["comments"]:
        lines += ["", "## Comments"]
        for comment in read["comments"]:
            lines += ["", f"### {comment['author']} · {comment['date']}", comment["body"].strip()]
    if answers:
        lines += ["", "## Owner answers"] + answers
    if read["parent"]:
        key, title, description = read["parent"]
        lines += ["", "## Parent ticket (context only)", "", f"### {key}: {title}", description.strip()]
    return "\n".join(lines) + "\n"


def read(entry, ref, base_commit, run, linear=None, factory_ticket=None):
    tracker = upstream_mod.Upstream(entry, entry.get("github_account"), run)
    found = jira_read(tracker, ref) if tracker.type == "jira" else github_read(tracker, ref)
    configured = (entry.get("upstream") or {}).get("delivered_statuses")
    statuses = {s.casefold() for s in (configured if isinstance(configured, list) else DELIVERED_STATUSES)}
    if tracker.type == "github":
        statuses = {"closed"}
    prs = linked_prs(tracker, found, entry.get("base_branch") or "master", repo_slug(entry, run))
    delivered_by = ([f"status {found['status']}"] if found["status"].casefold() in statuses else [])
    delivered_by += [f"merged PR {pr['url']}" for pr in prs if pr.get("merged_into_base")]
    answers = owner_answers(linear.comments(factory_ticket)) if linear and factory_ticket else []
    return {"ref": ref, "url": found["url"], "title": found["title"], "status": found["status"],
            "delivered": bool(delivered_by), "delivered_by": delivered_by, "linked_prs": prs,
            "markdown": markdown(ref, found, base_commit, answers)}


def main(argv=None, run=None, linear=None):
    parser = argparse.ArgumentParser(description="Read an Upstream ticket into ticket.md.")
    parser.add_argument("ref")
    parser.add_argument("--linear-project", required=True)
    parser.add_argument("--base-commit", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--factory-ticket", help="read the owner answers from this Factory ticket")
    parser.add_argument("--account", help="the run's gh account, for a GitHub tracker and linked PRs")
    parser.add_argument("--config", default=str(factory_home() / "projects.json"))
    args = parser.parse_args(argv)
    try:
        entry = project_mod.find(project_mod.read_config(args.config), ref=args.ref,
                                 linear_project=args.linear_project)
        if args.account:
            entry = {**entry, "github_account": args.account}
    except (project_mod.ProjectError, upstream_mod.ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    try:
        if args.factory_ticket and linear is None:
            linear = linear_mod.Linear()
        result = read(entry, args.ref, args.base_commit, run or github_account.run, linear, args.factory_ticket)
    except upstream_mod.ConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except (upstream_mod.UpstreamError, linear_mod.LinearError, ValueError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    args.out.write_text(result.pop("markdown"), encoding="utf-8")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
