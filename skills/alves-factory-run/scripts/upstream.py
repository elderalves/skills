"""File a Factory ticket on its Upstream tracker exactly once, and search that tracker.

    python upstream.py file <factory-ticket> --linear-project <name> [--unassigned] [--account <gh-account>] [--config FILE]
    python upstream.py search --linear-project <name> --text <words> [--account <gh-account>] [--config FILE]

The Linear project selects the projects.json entry (project.py --linear-project). Its
`upstream.type` must be `jira` or `github` (references/trackers.md, **Filing a Discovered ticket**).

`file` needs the entry's `upstream.file` object, the owner's opt-in (exit 2 without it; `search`
only reads and runs without it). It follows ADR 0009 (and ADR 0020 with `--unassigned`), and a
restart repeats it safely:
1. Only a link the factory made is the Upstream link: an attachment to this tracker whose ref is
   the one the latest factory `## Filed upstream` comment names, or, while a filing is half done
   (a factory `## Filing upstream` comment exists), one titled exactly the ref of its URL. On a
   `discovered` ticket other links, such as one the owner attached for context, are ignored; on a
   non-`discovered` ticket an existing attachment to this tracker stops with exit 2 (it already
   tracks an external Upstream ticket).
   - Linked and recorded as filed: nothing to do; no tracker command runs.
   - Linked but not recorded: a run died after linking. The Factory ticket is renamed
     `<ref>: <title>` when its title lacks the ref, the Upstream ticket is assigned to the owner
     when nobody holds it (skipped with `--unassigned`), and `## Filed upstream` is posted.
2. The latest factory comment headed `## Filing upstream` holds the filing intent (its Title and
   Since lines); with none, one is posted naming the ticket's title and the current time.
3. A ticket the owner reported with that exact title, created at or after Since less
   CLOCK_SKEW (in UTC), is reused (GitHub: read from the REST issue listing, never the lagging
   search index); otherwise one is created **unassigned**: summary = the title, body = the
   description up to the `## Factory notes` line, then the closing line on `discovered` tickets
   (GitHub: Markdown; Jira: plain text, see jira_text). No Factory URL, factory label or score
   goes upstream.
4. The Factory ticket is renamed `<ref>: <title>`, then linked to it (later stages key on the link).
5. Unless `--unassigned` is set, the Upstream ticket is assigned to the owner; a reused one only
   when nobody holds it.
6. Last, a factory comment `## Filed upstream` records the ref (and any default assignee), so
   later runs never touch the Upstream ticket again.

It prints {"ref", "url", "reused", "already_linked", "assigned", "finished"} ("finished": this
call completed the filing; false when it was already complete), plus "default_assignee" when
Jira gave a new ticket its project's default assignee (the owner should set that to
Unassigned). `search` prints the open Upstream tickets matching the words, as [{"ref", "title", "url"}].

Jira goes through `acli`, after checking that `acli jira auth status` names `upstream.site`; it
never switches sites. GitHub goes through `gh`, with GH_TOKEN from `gh auth token --user
<account>` (--account, else the entry's `github_account`, else the account that reaches the repo).

Exit 1 on a tool or Linear error, 2 on unusable config or arguments, with `error: ...` on stderr.
"""

import argparse
import inspect
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import github_account  # noqa: E402
import linear as linear_mod  # noqa: E402
from issue_kind import require_implementation  # noqa: E402
import project as project_mod  # noqa: E402
from factory_home import factory_home  # noqa: E402

FILING_HEADING = "## Filing upstream"
FILED_HEADING = "## Filed upstream"
CLOSING_LINE = "_Found by automated analysis._"
PLAIN_CLOSING_LINE = "Found by automated analysis."
NOTES_HEADING = "## Factory notes"
GITHUB_HOST = "github.com"
SITE_LINE = re.compile(r"Site:\s*(\S+)")
INTENT_LINE = re.compile(r"^- \*\*(Title|Since):\*\*[ \t]*(.*?)\s*$", re.MULTILINE)
FILED_REF_LINE = re.compile(r"^- \*\*Ref:\*\*[ \t]*`?([^`\s]+)`?\s*$", re.MULTILINE)
HEADING_LINE = re.compile(r"^#{1,6}[ \t]+(.*?)[ \t]*#*[ \t]*$")
INLINE_CODE = re.compile(r"`([^`\n]*)`")
# Characters Jira's text search (and GitHub's search syntax) read as operators, not words.
SEARCH_OPERATORS = re.compile(r'[+\-&|!(){}\[\]^~*?\\:"/]')
SEARCH_BOOLEANS = re.compile(r"\b(AND|OR|NOT)\b")
# Since is the runner's clock and `created` the tracker's: a ticket created up to this much
# "before" Since still counts, so a fast runner clock cannot hide the ticket it just created.
# The exact title and the owner as reporter keep the wider window safe.
CLOCK_SKEW = timedelta(minutes=10)
ACLI_TIMEOUT = 120
TIMEOUT_MESSAGE = re.compile(r"\btimed out after \d+(?:\.\d+)? seconds\b")


class UpstreamError(Exception):
    pass


class UpstreamTimeoutError(UpstreamError):
    """An Upstream tracker command timed out."""


class ConfigError(UpstreamError):
    """The entry cannot be filed upstream: exit 2, not a tool failure."""


def _supports_timeout(runner):
    try:
        params = inspect.signature(runner).parameters
    except (TypeError, ValueError):
        return False
    return "timeout" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


# Text

def public_text(description):
    """The description up to the first line that is exactly `## Factory notes`, without a closing line."""
    lines = (description or "").replace("\r\n", "\n").split("\n")
    cut = next((i for i, line in enumerate(lines) if line.rstrip() == NOTES_HEADING), len(lines))
    text = "\n".join(lines[:cut]).strip()
    if text.endswith(CLOSING_LINE):
        text = text[: -len(CLOSING_LINE)].rstrip()
    return text


def public_part(description, discovered=True):
    """The public text as Markdown, then the closing line for Discovered tickets: the GitHub body."""
    text = public_text(description)
    if not discovered:
        return text
    return f"{text}\n\n{CLOSING_LINE}" if text else CLOSING_LINE


def jira_text(description, discovered=True):
    """The public text as plain text, since acli files the body as text, not Markdown: a heading
    line becomes its text followed by a blank line, `- ` bullets stay, inline code loses its
    backticks, and Discovered tickets end with `Found by automated analysis.`."""
    out = []
    for line in public_text(description).split("\n"):
        heading = HEADING_LINE.match(line)
        if heading:
            out += [heading.group(1), ""]
        elif line.strip() or (out and out[-1] != ""):
            out.append(INLINE_CODE.sub(r"\1", line))
    text = "\n".join(out).strip()
    if not discovered:
        return text
    return f"{text}\n\n{PLAIN_CLOSING_LINE}" if text else PLAIN_CLOSING_LINE


def jql_string(text):
    """A double-quoted JQL literal."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def search_words(text):
    """The words of text, without characters a tracker's search would read as operators
    (a hyphen would exclude the word after it, NOT would negate it), so a fuzzy search still
    finds the title."""
    words = SEARCH_BOOLEANS.sub(lambda m: m.group(1).lower(), SEARCH_OPERATORS.sub(" ", text))
    return " ".join(words.split())


def parse_time(value):
    """An ISO timestamp as an aware UTC datetime; Jira's `-0300` offsets and `Z` both read."""
    text = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(value).strip().replace("Z", "+00:00"))
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as error:
        raise UpstreamError(f"cannot read the time {value!r}") from error
    if moment.tzinfo is None:
        raise UpstreamError(f"the time {value!r} has no timezone")
    return moment.astimezone(timezone.utc)


# The Upstream tracker

class Upstream:
    def __init__(self, entry, account=None, run=github_account.run):
        self.entry, self.run = entry, run
        # gh reads (a GitHub tracker, or PRs linked from any tracker) use the run's account.
        self.account = account or entry.get("github_account")
        self.token = self.login = None
        tracker = entry.get("upstream") or {}
        self.type = tracker.get("type")
        # The owner's opt-in to filing; search only reads, so it runs without one.
        self.filing = tracker.get("file") if isinstance(tracker.get("file"), dict) else None
        if self.type == "jira":
            self.site = tracker.get("site")
            if not self.site:
                raise ConfigError(f"{entry.get('linear_project')!r}: upstream.site is not set")
            filing = self.filing or {}
            matches = entry.get("matches") or []
            default_key = matches[0].rstrip("-") if matches and isinstance(matches[0], str) else None
            self.project_key = filing.get("project_key") or default_key
            if not self.project_key:
                raise ConfigError(f"{entry.get('linear_project')!r}: a Jira project needs matches[] "
                                  "or an explicit upstream.file.project_key")
            self.issue_type = filing.get("issue_type") or "Task"
            self.labels = list(filing.get("labels") or [])
            self.url_root = f"https://{self.site}/browse/"
            self.site_checked = False
        elif self.type == "github":
            matches = entry.get("matches") or []
            rule = matches[0] if len(matches) == 1 else ""
            if not (isinstance(rule, str) and rule.startswith("github:") and rule.endswith("#")):
                raise ConfigError("a GitHub entry needs exactly one github:<owner>/<repo># match, "
                                  f"not {matches!r}")
            self.repo = rule[len("github:"):-1]
            self.url_root = f"https://{GITHUB_HOST}/{self.repo}/issues/"
            self.account = account or entry.get("github_account")
            self.token = self.login = None
        else:
            raise ConfigError(f"{entry.get('linear_project')!r} has upstream.type {self.type!r}; "
                              "only jira and github tickets are filed upstream")

    # Running commands

    def _run(self, args, env=None, timeout=None):
        if timeout is not None and _supports_timeout(self.run):
            return self.run(args, env=env, timeout=timeout)
        return self.run(args, env=env)

    def call(self, what, args, env=None, timeout=None):
        code, out = self._run(args, env=env, timeout=timeout)
        if code != 0:
            message = out.strip()[:500]
            if TIMEOUT_MESSAGE.search(out or ""):
                raise UpstreamTimeoutError(f"{what} failed: {message}")
            raise UpstreamError(f"{what} failed: {message}")
        return out

    def acli(self, what, *args):
        self.check_site()
        return self.call(what, ["acli", "jira", "workitem", *args], timeout=ACLI_TIMEOUT)

    def gh(self, what, *args):
        """A `gh issue …` command with the account's token."""
        return self.gh_any(what, "issue", *args)

    def gh_any(self, what, *args):
        if self.token is None:
            account, host = self.account, GITHUB_HOST
            if not account:
                try:
                    found = github_account.resolve(self.entry["repo"], None, self.run)
                except github_account.AccountError as error:
                    raise UpstreamError(str(error)) from error
                account, host = found["account"], found["host"]
            code, token = self.run(["gh", "auth", "token", "--hostname", host, "--user", account])
            if code != 0 or not token.strip():
                raise UpstreamError(f"no gh token for account {account!r} on {host}")
            self.token = token.strip()
        return self.call(what, ["gh", *args], env={**os.environ, "GH_TOKEN": self.token})

    def json_out(self, what, out):
        try:
            return json.loads(out)
        except ValueError as error:
            raise UpstreamError(f"{what} printed no JSON: {out.strip()[:300]}") from error

    # Operations

    def require_filing(self):
        """Filing needs the entry's `upstream.file` object: the owner's opt-in."""
        if self.filing is None:
            raise ConfigError(f"{self.entry.get('linear_project')!r} has no upstream.file object: the owner has not "
                              "opted in to filing Discovered tickets on this tracker (add \"file\": {} to "
                              "its upstream)")

    def body(self, description, discovered=True):
        """What filing sends as the ticket's body: plain text for Jira, Markdown for GitHub."""
        return jira_text(description, discovered=discovered) if self.type == "jira" else public_part(description, discovered=discovered)

    def check_site(self):
        """Jira only: acli must be signed in to this project's site. It never switches sites."""
        if self.type != "jira" or self.site_checked:
            return
        code, out = self._run(["acli", "jira", "auth", "status"], timeout=ACLI_TIMEOUT)
        signed_in = SITE_LINE.search(out or "")
        if code != 0 or not signed_in or signed_in.group(1) != self.site:
            raise UpstreamError(f"acli is signed in to {signed_in.group(1) if signed_in else 'no site'}, "
                                f"but this project's Jira is {self.site}; sign acli in to {self.site} "
                                "(the factory never switches sites)")
        self.site_checked = True

    def jira_items(self, what, jql, fields, limit):
        out = self.acli(what, "search", "--jql", jql, "--fields", fields, "--limit", str(limit), "--json")
        items = self.json_out(what, out) or []
        return [i for i in items if isinstance(i, dict) and i.get("key")]

    def search_open(self, text):
        """Open tickets matching text, most recently updated first: [{ref, title, url}]."""
        words = search_words(text)
        if self.type == "jira":
            clause = f" AND text ~ {jql_string(words)}" if words else ""
            jql = f"project = {self.project_key} AND statusCategory != Done{clause} ORDER BY updated DESC"
            return [{"ref": i["key"], "title": (i.get("fields") or {}).get("summary"), "url": self.url_root + i["key"]}
                    for i in self.jira_items("searching open tickets", jql, "key,summary", 20)]
        out = self.gh("searching open issues", "list", "--repo", self.repo, "--state", "open", "--search", words,
                      "--json", "number,title,url", "--limit", "20")
        return [{"ref": self.ref(i["number"]), "title": i["title"], "url": i["url"]}
                for i in self.json_out("searching open issues", out)]

    def find_filed(self, title, since_iso):
        """The earliest ticket the owner reported with exactly this title, created at or after
        since_iso less CLOCK_SKEW (compared in UTC), or None."""
        since = parse_time(since_iso) - CLOCK_SKEW
        what = "looking for a ticket already filed"
        if self.type == "jira":
            words = search_words(title)
            day = (since - timedelta(days=1)).strftime("%Y-%m-%d")
            clause = f" AND summary ~ {jql_string(words)}" if words else ""
            jql = f"project = {self.project_key} AND reporter = currentUser(){clause} AND created >= \"{day}\""
            # acli's search refuses the `created` field, so read it with `view`, only for exact titles.
            same = [i["key"] for i in self.jira_items(what, jql, "key,summary", 50)
                    if isinstance((i.get("fields") or {}).get("summary"), str)
                    and i["fields"]["summary"].strip() == title.strip()]
            hits = [(key, self.url_root + key, title, self.jira_created(what, key)) for key in same]
        else:
            # The REST listing, not the search index: the index lags, and a restart seconds after
            # a create must still find the issue.
            if self.login is None:
                self.login = self.gh_any("reading the gh account's login", "api", "user", "--jq", ".login").strip()
                if not self.login:
                    raise UpstreamError("gh api user printed no login")
            out = self.gh_any(what, "api", f"repos/{self.repo}/issues?state=all&creator={self.login}"
                                            "&sort=created&direction=desc&per_page=100")
            hits = [(self.ref(i["number"]), i.get("html_url"), i.get("title"), i.get("created_at"))
                    for i in self.json_out(what, out) or [] if isinstance(i, dict) and "pull_request" not in i]
        filed = [(parse_time(created), ref, url) for ref, url, summary, created in hits
                 if isinstance(summary, str) and summary.strip() == title.strip()]
        filed = sorted(f for f in filed if f[0] >= since)
        return {"ref": filed[0][1], "url": filed[0][2]} if filed else None

    def jira_created(self, what, key):
        out = self.acli(what, "view", key, "--fields", "created", "--json")
        data = self.json_out(what, out)
        item = data[0] if isinstance(data, list) and data else data
        created = ((item or {}).get("fields") or {}).get("created")
        if not isinstance(created, str):
            raise UpstreamError(f"{what}: acli view {key} printed no created time")
        return created

    def create(self, title, body):
        """A new ticket, left unassigned: {ref, url}. The body goes through a temp file."""
        self.require_filing()
        handle, path = tempfile.mkstemp(suffix=".md", prefix="upstream-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as f:
                f.write(body)
            if self.type == "jira":
                args = ["create", "--project", self.project_key, "--type", self.issue_type, "--summary", title,
                        "--description-file", path]
                if self.labels:
                    args += ["--label", ",".join(self.labels)]
                out = self.acli("creating the ticket", *args, "--json")
            else:
                out = self.gh("creating the issue", "create", "--repo", self.repo, "--title", title,
                              "--body-file", path)
        finally:
            os.unlink(path)
        if self.type == "jira":
            key = self.created_key(out)
            created = {"ref": key, "url": self.url_root + key}
            # acli cannot create "unassigned": the project's default assignee applies. Say so, don't fail.
            try:
                holder = self.assignee(key)
            except UpstreamError:
                holder = None
            return {**created, "default_assignee": holder} if holder else created
        found = re.search(re.escape(self.url_root) + r"(\d+)", out, re.IGNORECASE)
        if not found:
            raise UpstreamError(f"gh issue create printed no issue URL: {out.strip()[:300]}")
        return {"ref": self.ref(found.group(1)), "url": found.group(0)}

    def created_key(self, out):
        try:
            data = json.loads(out)
        except ValueError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("key"), str):
            return data["key"]
        found = re.search(rf"\b{re.escape(self.project_key)}-\d+\b", out)
        if not found:
            raise UpstreamError(f"acli created a ticket but printed no key: {out.strip()[:300]}")
        return found.group(0)

    def assignee(self, ref):
        """Who holds the ticket (a name, email, account ID or login), or None when nobody does."""
        if self.type == "jira":
            out = self.acli("reading the assignee", "view", ref, "--fields", "assignee", "--json")
            data = self.json_out("reading the assignee", out)
            item = data[0] if isinstance(data, list) and data else data
            person = ((item or {}).get("fields") or {}).get("assignee")
            if not person:
                return None
            if isinstance(person, dict):
                return next((person[k] for k in ("displayName", "emailAddress", "accountId") if person.get(k)),
                            "someone")
            return str(person)
        out = self.gh("reading the assignees", "view", ref.rsplit("#", 1)[-1], "--repo", self.repo,
                      "--json", "assignees")
        people = (self.json_out("reading the assignees", out) or {}).get("assignees") or []
        return next((p.get("login") or "someone" for p in people), None)

    def assign_owner(self, ref):
        if self.type == "jira":
            self.acli("assigning the ticket", "assign", "--key", ref, "--assignee", "@me", "--yes")
        else:
            self.gh("assigning the issue", "edit", ref.rsplit("#", 1)[-1], "--repo", self.repo,
                    "--add-assignee", "@me")

    # Refs

    def ref(self, number):
        return f"github:{self.repo}#{number}"

    def ref_of_url(self, url):
        """The ref of a URL on this tracker, or None. Hosts and GitHub owner/repo ignore case."""
        if not isinstance(url, str) or not url.casefold().startswith(self.url_root.casefold()):
            return None
        rest = url[len(self.url_root):].split("?", 1)[0].split("#", 1)[0].strip("/")
        if self.type == "jira":
            return rest if re.fullmatch(r"[A-Z][A-Z0-9_]*-\d+", rest) else None
        return self.ref(rest) if rest.isdigit() else None


# Filing a Discovered ticket

def intent_body(title, since):
    """The filing intent comment. The title is a JSON string in a code span, so Markdown
    normalisation (`__init__` to bold, `*` escaped) cannot change it; a backtick is written as
    \\u0060, so it cannot close the span."""
    literal = json.dumps(title, ensure_ascii=False).replace("`", "\\u0060")
    return f"{FILING_HEADING}\n\n- **Title:** `{literal}`\n- **Since:** {since}"


def intent_title(value):
    """The title from an intent's Title line: the JSON code span, or the older plain text."""
    span = re.fullmatch(r"`(\".*\")`", value)
    if span:
        try:
            return json.loads(span.group(1))
        except ValueError:
            pass
    return value


def filing_intent(comments):
    """(title, since) from the latest factory comment headed `## Filing upstream`, or None."""
    for comment in reversed(comments):
        if linear_mod.factory_heading(comment) == FILING_HEADING:
            lines = dict(INTENT_LINE.findall(comment["body"]))
            missing = [name for name in ("Title", "Since") if not lines.get(name)]
            if missing:
                raise UpstreamError(f"the {FILING_HEADING!r} comment of {comment.get('created_at')} has no "
                                    f"{' or '.join(missing)} line; fix it or delete it, then rerun")
            return intent_title(lines["Title"]), lines["Since"]
    return None


def filed_body(ref, default_assignee=None, unassigned=False):
    """The comment that records a filing as complete. The ref sits in a code span, so Markdown
    normalisation cannot change it."""
    body = f"{FILED_HEADING}\n\n- **Ref:** `{ref}`"
    if unassigned and not default_assignee:
        body += "\n- **Assignee:** unassigned (sent to team)"
    if default_assignee:
        body += f"\n- **Default assignee:** {default_assignee}"
    return body


def is_discovered(issue):
    """Whether the Factory ticket carries the `discovered` label."""
    labels = issue.get("labels") or []
    if isinstance(labels, dict):
        labels = labels.get("nodes", [])
    names = [label.get("name", "") if isinstance(label, dict) else label for label in labels]
    return any(name.casefold() == "discovered" for name in names)


def external_link(upstream, attachments):
    """(ref, url) of the first attachment pointing to this tracker, or None."""
    for attachment in attachments:
        ref = upstream.ref_of_url(attachment.get("url"))
        if ref:
            return ref, attachment["url"]
    return None


def filed_ref(comments):
    """The ref the latest factory comment headed `## Filed upstream` names, or None."""
    for comment in reversed(comments):
        if linear_mod.factory_heading(comment) == FILED_HEADING:
            found = FILED_REF_LINE.search(comment["body"])
            if found:
                return found.group(1)
    return None


def factory_link(upstream, attachments, comments):
    """(ref, url, filed) of the Upstream link the factory made, or None. On a Discovered ticket,
    a link to this tracker counts only when its ref is the one `## Filed upstream` names
    (filed), or, while a filing is half done (a `## Filing upstream` intent exists), when its
    title is exactly the ref of its URL, as the factory titles its links. Any other link, such as
    one the owner attached for context, is not the Upstream link."""
    done = filed_ref(comments)
    linked = [(upstream.ref_of_url(a.get("url")), a) for a in attachments]
    linked = [(ref, a) for ref, a in linked if ref]
    if done:
        for ref, attachment in linked:
            if ref == done:
                return ref, attachment["url"], True
    if any(linear_mod.factory_heading(c) == FILING_HEADING for c in comments):
        for ref, attachment in linked:
            if (attachment.get("title") or "").strip() == ref:
                return ref, attachment["url"], False
    return None


def assign_if_unassigned(upstream, ref):
    """Assign the ticket to the owner unless somebody holds it; True when it was assigned now."""
    if upstream.assignee(ref) is not None:
        return False
    upstream.assign_owner(ref)
    return True


def file_discovered(linear, upstream, issue_ref, now_iso, assign=True):
    upstream.require_filing()
    issue = require_implementation(linear.issue(issue_ref))
    comments = linear.comments(issue_ref)
    discovered = is_discovered(issue)
    attachments = issue["attachments"]["nodes"]
    link = factory_link(upstream, attachments, comments)
    if link:
        ref, url, filed = link
        result = {"ref": ref, "url": url, "reused": False, "already_linked": True}
        if filed:
            # Filed and recorded: the Upstream ticket belongs to its team now; touch nothing.
            return {**result, "assigned": False, "finished": False}
        # A run died after linking: finish the rename and (when requested) assignment, then record it.
        if not issue["title"].startswith(f"{ref}: "):
            linear.update(issue_ref, title=f"{ref}: {issue['title']}")
        assigned = assign_if_unassigned(upstream, ref) if assign else False
        linear.comment(issue_ref, filed_body(ref, unassigned=not assign))
        return {**result, "assigned": assigned, "finished": True}
    if not discovered:
        existing = external_link(upstream, attachments)
        if existing:
            raise ConfigError(f"{issue.get('identifier', issue_ref)} already tracks Upstream ticket {existing[0]} "
                              f"({existing[1]}); refusing to file a second one")
    upstream.check_site()
    intent = filing_intent(comments)
    if intent is None:
        intent = (issue["title"], now_iso)
        linear.comment(issue_ref, intent_body(*intent))
    title, since = intent
    found = upstream.find_filed(title, since)
    if found:
        ticket = found
    else:
        try:
            ticket = upstream.create(title, upstream.body(issue.get("description"), discovered=discovered))
        except UpstreamTimeoutError as error:
            try:
                found = upstream.find_filed(title, since)
            except UpstreamError:
                raise error from None
            if not found:
                raise error
            ticket = dict(found)
            if upstream.type == "jira" and not assign:
                try:
                    holder = upstream.assignee(ticket["ref"])
                except UpstreamError:
                    holder = None
                if holder:
                    ticket["default_assignee"] = holder
    linear.update(issue_ref, title=f"{ticket['ref']}: {title}")
    linear.link(issue_ref, ticket["url"], ticket["ref"])
    if assign:
        if found:
            assigned = assign_if_unassigned(upstream, ticket["ref"])
        else:
            upstream.assign_owner(ticket["ref"])  # created unassigned a moment ago
            assigned = True
    else:
        assigned = False
    linear.comment(issue_ref, filed_body(ticket["ref"], ticket.get("default_assignee"), unassigned=not assign))
    result = {"ref": ticket["ref"], "url": ticket["url"], "reused": found is not None, "already_linked": False,
              "assigned": assigned, "finished": True}
    if ticket.get("default_assignee"):
        result["default_assignee"] = ticket["default_assignee"]
    return result


def main(argv=None, linear=None, run=None):
    parser = argparse.ArgumentParser(description="File a Factory ticket upstream, or search the Upstream tracker.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("file", "search"):
        p = sub.add_parser(name)
        if name == "file":
            p.add_argument("issue", help="the Factory ticket, such as ALV-12")
            p.add_argument("--unassigned", action="store_true",
                           help="leave the Upstream ticket unassigned (Team filing, ADR 0020)")
        else:
            p.add_argument("--text", required=True, help="the words to search open Upstream tickets for")
        p.add_argument("--linear-project", required=True, help="the Factory ticket's Linear project")
        p.add_argument("--account", help="the gh account for a GitHub tracker")
        p.add_argument("--config", default=str(factory_home() / "projects.json"))
    args = parser.parse_args(argv)
    try:
        entry = project_mod.find(project_mod.read_config(args.config), linear_project=args.linear_project)
        tracker = Upstream(entry, args.account, run or github_account.run)
        if args.command == "file":
            tracker.require_filing()
    except (project_mod.ProjectError, ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    try:
        if args.command == "search":
            result = tracker.search_open(args.text)
        else:
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            result = file_discovered(linear or linear_mod.Linear(), tracker, args.issue, now,
                                     assign=not args.unassigned)
    except ConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except (UpstreamError, linear_mod.LinearError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
