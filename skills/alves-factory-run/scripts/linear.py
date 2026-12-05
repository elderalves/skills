"""Read and write the factory's record on Linear (the Factory tracker) via the GraphQL API.

Needs a Linear personal API key: the LINEAR_ALVES_API_KEY environment variable, or a
LINEAR_ALVES_API_KEY=... line in the factory home's .env (factory_home.py). Every command prints JSON.

    python linear.py find-by-url <upstream-url> [--work]
    python linear.py get <issue>
    python linear.py create --team <name> --title <t> [--upstream-url <u>] [--upstream-title <t>] [--state <s>] [--project <name>] [--description-file <f>] [--label <l> ...] [--priority <0-4>]
    python linear.py link <issue> --url <u> --title <t>
    python linear.py update <issue> [--title <t>] [--description-file <f>] [--project <name>]
    python linear.py set-state <issue> <state-name>
    python linear.py set-label <issue> <label>          # replaces any label sharing the prefix before ':'
    python linear.py put-doc <issue> --title <t> --file <f>   # creates, or updates the doc with that title
    python linear.py get-doc <issue> --title <t> [--out <f>]  # prints the doc, or writes its content to <f>
    python linear.py put-project-doc <project> --title <t> --file <f>   # the same for a Linear project's doc
    python linear.py get-project-doc <project> --title <t> [--out <f>]
    python linear.py comment <issue> --file <f>
    python linear.py comments <issue> [--since <iso-datetime>]
    python linear.py list --team <name> --project <name> --state <s> [--state <s> ...]
    python linear.py list-all --team <name> --project <name>
    python linear.py mark-duplicate <issue> --of <original-issue>
    python linear.py upload <file>                      # uploads to Linear, reads it back, prints its asset_url
    python linear.py states --team <name>               # the team's workflow statuses, in board order
    python linear.py ensure-states --team <name> --file <states.json>   # creates only the statuses it lacks

<issue> is an identifier such as ALV-12 or an issue UUID. Exit 1 on any API error.
"""

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

from factory_home import factory_home
from issue_kind import is_audit, require_implementation


API_URL = "https://api.linear.app/graphql"
MARKER = "[alves-factory]"
STATE_TYPES = {"triage", "backlog", "unstarted", "started", "completed", "canceled", "duplicate"}
CONTENT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                 ".webp": "image/webp", ".json": "application/json", ".md": "text/markdown"}
KEY_NAME = "LINEAR_ALVES_API_KEY"
ENV_FILE = factory_home() / ".env"

ISSUE_FIELDS = """
  id identifier title description url createdAt priority
  project { id name }
  parent { identifier title description }
  state { id name type }
  team { id name key }
  labels { nodes { id name } }
  attachments { nodes { id url title } }
  documents { nodes { id title url updatedAt } }
"""


class LinearError(Exception):
    pass


def factory_heading(comment):
    """The first line after the marker of a factory comment, else ''."""
    if not comment.get("from_factory"):
        return ""
    body = (comment.get("body") or "").lstrip()
    if body.startswith(MARKER):
        body = body[len(MARKER):].lstrip()
    return body.split("\n", 1)[0].strip()


def api_key(environ=os.environ, env_file=ENV_FILE):
    """The key from the environment, else from env_file's KEY_NAME=... line."""
    if environ.get(KEY_NAME):
        return environ[KEY_NAME].strip()
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        name, sep, value = line.strip().partition("=")
        if sep and name.strip().removeprefix("export ").strip() == KEY_NAME:
            return value.strip().strip("'\"")
    raise LinearError(f"{KEY_NAME} is not set (environment variable, or a line in {env_file})")


def http_transport(query, variables):
    key = api_key()
    request = urllib.request.Request(
        API_URL,
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": key},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise LinearError(f"HTTP {error.code}: {error.read().decode('utf-8', 'replace')[:500]}") from error
    except urllib.error.URLError as error:
        raise LinearError(f"cannot reach Linear: {error.reason}") from error
    if payload.get("errors"):
        raise LinearError("; ".join(e.get("message", str(e)) for e in payload["errors"]))
    return payload["data"]


def http_request(method, url, data=None, headers=None):
    """(status, body) of one plain HTTP request; an HTTP error returns its status instead of raising."""
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        body = error.read()
        error.close()
        return error.code, body
    except urllib.error.URLError as error:
        raise LinearError(f"cannot reach {url.split('?')[0]}: {error.reason}") from error


class Linear:
    def __init__(self, transport=http_transport, request=http_request, key=None):
        self.gql = transport
        self.request = request
        self.key = key or api_key

    # Reads

    def issue(self, ref):
        return self.gql(f"query($id: String!) {{ issue(id: $id) {{ {ISSUE_FIELDS} }} }}", {"id": ref})["issue"]

    def work_issue(self, ref):
        try:
            return require_implementation(self.issue(ref))
        except ValueError as error:
            raise LinearError(str(error)) from error

    def find_by_url(self, url):
        """Every issue linked to url, oldest first, without repeats."""
        data = self.gql(
            "query($url: String!) { attachmentsForURL(url: $url, first: 50) "
            "{ nodes { issue { id identifier url createdAt description labels { nodes { name } } state { name } } } } }",
            {"url": url},
        )
        seen, issues = set(), []
        for node in data["attachmentsForURL"]["nodes"]:
            issue = node["issue"]
            if issue["id"] not in seen:
                seen.add(issue["id"])
                issues.append(issue)
        return sorted(issues, key=lambda i: i["createdAt"])

    def team_id(self, name):
        teams = self.gql(
            "query($name: String!) { teams(filter: { or: [{ name: { eq: $name } }, { key: { eq: $name } }] }) "
            "{ nodes { id name } } }",
            {"name": name},
        )["teams"]["nodes"]
        if not teams:
            raise LinearError(f"no Linear team named {name!r}")
        return teams[0]["id"]

    def state_id(self, team_id, name):
        states = self.gql(
            "query($team: ID!, $name: String!) { workflowStates(filter: "
            "{ team: { id: { eq: $team } }, name: { eqIgnoreCase: $name } }) { nodes { id name } } }",
            {"team": team_id, "name": name},
        )["workflowStates"]["nodes"]
        if not states:
            raise LinearError(f"the team has no status named {name!r}")
        return states[0]["id"]

    def comments(self, ref, since=None):
        issue_id = self.issue(ref)["id"]
        data = self.gql(
            "query($id: String!) { issue(id: $id) { comments(first: 250) "
            "{ nodes { id body createdAt user { id name isMe } botActor { name } } } } }",
            {"id": issue_id},
        )
        result = []
        for c in sorted(data["issue"]["comments"]["nodes"], key=lambda c: c["createdAt"]):
            if since and c["createdAt"] <= since:
                continue
            result.append({
                "id": c["id"],
                "created_at": c["createdAt"],
                "author": (c.get("user") or {}).get("name") or (c.get("botActor") or {}).get("name"),
                "from_factory": c["body"].lstrip().startswith(MARKER),
                "body": c["body"],
            })
        return result

    def list_issues(self, team, project, states):
        """The project's issues in any of states, oldest first, each with when it entered its status.

        Each issue carries id, identifier, url, state, updated_at, entered_state_at (the latest
        move into its current status, or None when the history does not show one),
        labels (names), attachment_urls, attachments ({url, title}) and comments ({created_at,
        from_factory, body}, oldest first).
        """
        data = self.gql(
            "query($team: ID!, $project: String!, $states: [String!]) { issues(first: 250, filter: "
            "{ team: { id: { eq: $team } }, project: { name: { eqIgnoreCase: $project } }, "
            "state: { name: { in: $states } } }) { nodes { id identifier description url createdAt updatedAt state { name } "
            "labels { nodes { name } } attachments { nodes { url title } } history(first: 100) { nodes { createdAt toState { name } } } "
            "comments(first: 250) { nodes { createdAt body } } } } }",
            {"team": self.team_id(team), "project": project, "states": list(states)},
        )
        result = []
        for node in sorted(data["issues"]["nodes"], key=lambda n: n["createdAt"]):
            state = node["state"]["name"]
            moves = sorted(h["createdAt"] for h in node["history"]["nodes"]
                           if (h.get("toState") or {}).get("name") == state)
            comments = sorted(node["comments"]["nodes"], key=lambda c: c["createdAt"])
            result.append({
                "id": node["id"],
                "identifier": node["identifier"],
                "url": node["url"],
                "state": state,
                "description": node.get("description"),
                "updated_at": node["updatedAt"],
                "entered_state_at": moves[-1] if moves else None,
                "labels": [l["name"] for l in node["labels"]["nodes"]],
                "attachment_urls": [a["url"] for a in node["attachments"]["nodes"]],
                "attachments": [{"url": a["url"], "title": a.get("title")} for a in node["attachments"]["nodes"]],
                "comments": [{"created_at": c["createdAt"],
                              "from_factory": c["body"].lstrip().startswith(MARKER),
                              "body": c["body"]} for c in comments],
            })
        return result

    def list_all(self, team, project):
        """Every issue of the project in any status, oldest first, with its labels and comments.

        Each issue carries id, identifier, url, title, description, state, labels (names),
        priority, attachment_urls and comments ({created_at, author, from_factory, body}, oldest first).
        """
        team_id, nodes, after = self.team_id(team), [], None
        while True:
            page = self.gql(
                "query($team: ID!, $project: String!, $after: String) { issues(first: 250, after: $after, filter: "
                "{ team: { id: { eq: $team } }, project: { name: { eqIgnoreCase: $project } } }) "
                "{ pageInfo { hasNextPage endCursor } "
                "nodes { id identifier url createdAt title description priority state { name } "
                "labels { nodes { name } } attachments { nodes { url title } } "
                "comments(first: 250) { nodes { createdAt body user { name } } } } } }",
                {"team": team_id, "project": project, "after": after},
            )["issues"]
            nodes.extend(page["nodes"])
            info = page.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                break
            after = info["endCursor"]
        result = []
        for node in sorted(nodes, key=lambda n: n["createdAt"]):
            comments = sorted(node["comments"]["nodes"], key=lambda c: c["createdAt"])
            result.append({
                "id": node["id"],
                "identifier": node["identifier"],
                "url": node["url"],
                "title": node["title"],
                "description": node.get("description"),
                "state": node["state"]["name"],
                "labels": [l["name"] for l in node["labels"]["nodes"]],
                "priority": node.get("priority"),
                "attachment_urls": [a["url"] for a in node["attachments"]["nodes"]],
                "comments": [{"created_at": c["createdAt"],
                              "author": (c.get("user") or {}).get("name"),
                              "from_factory": c["body"].lstrip().startswith(MARKER),
                              "body": c["body"]} for c in comments],
            })
        return result

    # Writes

    def project_id(self, name):
        projects = self.gql(
            "query($name: String!) { projects(filter: { name: { eqIgnoreCase: $name } }) { nodes { id name } } }",
            {"name": name},
        )["projects"]["nodes"]
        if not projects:
            raise LinearError(f"no Linear project named {name!r}")
        return projects[0]["id"]

    def create(self, team, title, upstream_url=None, upstream_title=None, state=None, description=None,
               project=None, labels=(), priority=None):
        """File an issue; it is linked to upstream_url only when one is given."""
        team_id = self.team_id(team)
        payload = {"teamId": team_id, "title": title}
        if project:
            payload["projectId"] = self.project_id(project)
        if description:
            payload["description"] = description
        if state:
            payload["stateId"] = self.state_id(team_id, state)
        if labels:
            payload["labelIds"] = [self.label_id(team_id, name) for name in labels]
        if priority is not None:
            payload["priority"] = priority
        created = self.gql(
            "mutation($input: IssueCreateInput!) { issueCreate(input: $input) { success issue { id identifier } } }",
            {"input": payload},
        )["issueCreate"]["issue"]
        if upstream_url:
            self.attach(created["id"], upstream_url, upstream_title or upstream_url)
        return self.issue(created["id"])

    def attach(self, issue_id, url, title):
        self.gql(
            "mutation($issue: String!, $url: String!, $title: String) "
            "{ attachmentLinkURL(issueId: $issue, url: $url, title: $title) { success } }",
            {"issue": issue_id, "url": url, "title": title},
        )

    def link(self, ref, url, title):
        issue = self.issue(ref)
        self.attach(issue["id"], url, title)
        return self.issue(issue["id"])

    def update(self, ref, title=None, description=None, project=None):
        """Set the title, description and/or project, leaving every other field as it is."""
        issue = self.issue(ref)
        payload = {k: v for k, v in (("title", title), ("description", description)) if v is not None}
        if project is not None:
            payload["projectId"] = self.project_id(project)
        if payload:
            self.gql("mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) "
                     "{ success } }", {"id": issue["id"], "input": payload})
        return self.issue(issue["id"])

    def set_state(self, ref, name):
        issue = self.issue(ref)
        state_id = self.state_id(issue["team"]["id"], name)
        self.gql("mutation($id: String!, $state: String!) { issueUpdate(id: $id, input: { stateId: $state }) "
                 "{ success } }", {"id": issue["id"], "state": state_id})
        return self.issue(issue["id"])

    def set_label(self, ref, name):
        """Add label name, removing any other label with the same 'prefix:'."""
        issue = self.issue(ref)
        prefix = name.split(":", 1)[0] + ":" if ":" in name else None
        stale = [l["id"] for l in issue["labels"]["nodes"]
                 if prefix and l["name"].startswith(prefix) and l["name"] != name]
        label_id = self.label_id(issue["team"]["id"], name)
        self.gql(
            "mutation($id: String!, $add: [String!], $remove: [String!]) { issueUpdate(id: $id, input: "
            "{ addedLabelIds: $add, removedLabelIds: $remove }) { success } }",
            {"id": issue["id"], "add": [label_id], "remove": stale},
        )
        return self.issue(issue["id"])

    def label_id(self, team_id, name):
        labels = self.gql(
            "query($name: String!) { issueLabels(filter: { name: { eq: $name } }) "
            "{ nodes { id name team { id } } } }",
            {"name": name},
        )["issueLabels"]["nodes"]
        usable = [l for l in labels if l.get("team") is None or l["team"]["id"] == team_id]
        if usable:
            return usable[0]["id"]
        return self.gql(
            "mutation($input: IssueLabelCreateInput!) { issueLabelCreate(input: $input) "
            "{ issueLabel { id } } }",
            {"input": {"name": name, "teamId": team_id}},
        )["issueLabelCreate"]["issueLabel"]["id"]

    def put_doc(self, ref, title, content):
        issue = self.issue(ref)
        existing = [d for d in issue["documents"]["nodes"] if d["title"] == title]
        if existing:
            doc = self.gql(
                "mutation($id: String!, $input: DocumentUpdateInput!) { documentUpdate(id: $id, input: $input) "
                "{ document { id title url } } }",
                {"id": existing[0]["id"], "input": {"content": content}},
            )["documentUpdate"]["document"]
        else:
            doc = self.gql(
                "mutation($input: DocumentCreateInput!) { documentCreate(input: $input) "
                "{ document { id title url } } }",
                {"input": {"title": title, "content": content, "issueId": issue["id"]}},
            )["documentCreate"]["document"]
        return doc

    def get_doc(self, ref, title):
        issue = self.issue(ref)
        matches = [d for d in issue["documents"]["nodes"] if d["title"] == title]
        if not matches:
            raise LinearError(f"{issue['identifier']} has no document titled {title!r}")
        return self.gql("query($id: String!) { document(id: $id) { id title url content updatedAt } }",
                        {"id": matches[0]["id"]})["document"]

    def project_documents(self, name):
        """The Linear project named name, ignoring case, with its documents' ids and titles."""
        projects = self.gql(
            # One project keeps the query within Linear's complexity limit.
            "query($name: String!) { projects(first: 1, filter: { name: { eqIgnoreCase: $name } }) "
            "{ nodes { id name documents(first: 250) { nodes { id title } } } } }",
            {"name": name},
        )["projects"]["nodes"]
        if not projects:
            raise LinearError(f"no Linear project named {name!r}")
        return projects[0]

    def get_project_doc(self, project, title):
        """The project's document titled title, or None when it has none."""
        matches = [d for d in self.project_documents(project)["documents"]["nodes"] if d["title"] == title]
        if not matches:
            return None
        return self.gql("query($id: String!) { document(id: $id) { id title url content updatedAt } }",
                        {"id": matches[0]["id"]})["document"]

    def put_project_doc(self, project, title, content):
        found = self.project_documents(project)
        existing = [d for d in found["documents"]["nodes"] if d["title"] == title]
        if existing:
            return self.gql(
                "mutation($id: String!, $input: DocumentUpdateInput!) { documentUpdate(id: $id, input: $input) "
                "{ document { id title url } } }",
                {"id": existing[0]["id"], "input": {"content": content}},
            )["documentUpdate"]["document"]
        return self.gql(
            "mutation($input: DocumentCreateInput!) { documentCreate(input: $input) "
            "{ document { id title url } } }",
            {"input": {"title": title, "content": content, "projectId": found["id"]}},
        )["documentCreate"]["document"]

    def comment(self, ref, body):
        if not body.lstrip().startswith(MARKER):
            body = f"{MARKER}\n\n{body}"
        issue = self.issue(ref)
        return self.gql(
            "mutation($input: CommentCreateInput!) { commentCreate(input: $input) "
            "{ comment { id url createdAt } } }",
            {"input": {"issueId": issue["id"], "body": body}},
        )["commentCreate"]["comment"]

    def upload(self, path):
        """Upload a file to Linear's storage, read it back, and return its asset URL for Markdown."""
        path = Path(path)
        data = path.read_bytes()
        content_type = CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
        target = self.gql(
            "mutation($type: String!, $name: String!, $size: Int!) { fileUpload(contentType: $type, "
            "filename: $name, size: $size) { success uploadFile { uploadUrl assetUrl headers { key value } } } }",
            {"type": content_type, "name": path.name, "size": len(data)},
        )["fileUpload"]["uploadFile"]
        headers = {h["key"]: h["value"] for h in target.get("headers") or []}
        headers.update({"Content-Type": content_type, "Cache-Control": "public, max-age=31536000"})
        status, _ = self.request("PUT", target["uploadUrl"], data, headers)
        if not 200 <= status < 300:
            raise LinearError(f"uploading {path.name} failed with HTTP {status}")
        status, body = self.request("GET", target["assetUrl"], None, {"Authorization": self.key()})
        if status != 200 or len(body) != len(data):
            raise LinearError(f"{path.name} did not read back from Linear (HTTP {status}, "
                              f"{len(body)} of {len(data)} bytes)")
        return {"asset_url": target["assetUrl"], "filename": path.name, "size": len(data), "verified": True}

    def states(self, team):
        """The team's workflow statuses in board order."""
        data = self.gql(
            "query($team: ID!) { workflowStates(first: 100, filter: { team: { id: { eq: $team } } }) "
            "{ nodes { id name type color position description } } }",
            {"team": self.team_id(team)},
        )
        return sorted(data["workflowStates"]["nodes"], key=lambda s: s["position"])

    def ensure_states(self, team, wanted):
        """Create each wanted status the team lacks; never rename, retype or delete one it has.

        wanted: [{name, type, color?, description?, after?}]. A status is matched by name,
        ignoring case. `after` names the status it is placed behind on the board (an existing
        one, or one created earlier in this list); without it Linear places it.
        """
        for spec in wanted:
            if not isinstance(spec, dict) or not isinstance(spec.get("name"), str) or spec.get("type") not in STATE_TYPES:
                raise LinearError(f"each status needs a name and a type in {sorted(STATE_TYPES)}: {spec!r}")
        team_id = self.team_id(team)
        board = self.states(team)
        named = lambda name: next((s for s in board if s["name"].casefold() == name.casefold()), None)
        for spec in wanted:
            if spec.get("after") and named(spec["after"]) is None and not any(
                    w["name"].casefold() == spec["after"].casefold() for w in wanted):
                raise LinearError(f"status {spec['name']!r} goes after {spec['after']!r}, which the team does not have")
        result = []
        for spec in wanted:
            found = named(spec["name"])
            if found:
                result.append({"name": found["name"], "id": found["id"], "type": found["type"], "created": False,
                               "type_matches": found["type"] == spec["type"]})
                continue
            payload = {"teamId": team_id, "name": spec["name"], "type": spec["type"],
                       "color": spec.get("color", "#95a2b3")}
            if spec.get("description"):
                payload["description"] = spec["description"]
            after = named(spec["after"]) if spec.get("after") else None
            if after:
                later = [s["position"] for s in board if s["position"] > after["position"]]
                payload["position"] = (after["position"] + min(later)) / 2 if later else after["position"] + 1
            created = self.gql(
                "mutation($input: WorkflowStateCreateInput!) { workflowStateCreate(input: $input) "
                "{ success workflowState { id name type color position } } }",
                {"input": payload},
            )["workflowStateCreate"]["workflowState"]
            board = sorted(board + [created], key=lambda s: s["position"])
            result.append({"name": created["name"], "id": created["id"], "type": created["type"], "created": True,
                           "type_matches": True})
        return result

    def mark_duplicate(self, ref, original):
        issue, keep = self.issue(ref), self.issue(original)
        self.gql(
            "mutation($input: IssueRelationCreateInput!) { issueRelationCreate(input: $input) { success } }",
            {"input": {"issueId": issue["id"], "relatedIssueId": keep["id"], "type": "duplicate"}},
        )
        return self.set_state(issue["id"], "Duplicate")


def main(argv=None, linear=None):
    parser = argparse.ArgumentParser(description="The factory's record on Linear.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("find-by-url")
    p.add_argument("url")
    p.add_argument("--work", action="store_true", help="exclude Audit tickets from implementation lookup")
    sub.add_parser("get").add_argument("issue")
    sub.add_parser("get-work").add_argument("issue")
    p = sub.add_parser("create")
    p.add_argument("--team", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--upstream-url")
    p.add_argument("--upstream-title")
    p.add_argument("--state")
    p.add_argument("--project", help="the Linear project to file the ticket in")
    p.add_argument("--description-file", type=Path)
    p.add_argument("--label", action="append", default=[], dest="labels")
    p.add_argument("--priority", type=int, choices=range(5))
    p = sub.add_parser("link")
    p.add_argument("issue")
    p.add_argument("--url", required=True)
    p.add_argument("--title", required=True)
    p = sub.add_parser("update")
    p.add_argument("issue")
    p.add_argument("--title")
    p.add_argument("--description-file", type=Path)
    p.add_argument("--project")
    p = sub.add_parser("set-state")
    p.add_argument("issue")
    p.add_argument("state")
    p = sub.add_parser("set-label")
    p.add_argument("issue")
    p.add_argument("label")
    p = sub.add_parser("put-doc")
    p.add_argument("issue")
    p.add_argument("--title", required=True)
    p.add_argument("--file", type=Path, required=True)
    p = sub.add_parser("get-doc")
    p.add_argument("issue")
    p.add_argument("--title", required=True)
    p.add_argument("--out", type=Path)
    for name in ("put-project-doc", "get-project-doc"):
        p = sub.add_parser(name)
        p.add_argument("project")
        p.add_argument("--title", required=True)
        p.add_argument(*(("--file",) if name.startswith("put") else ("--out",)), type=Path,
                       required=name.startswith("put"))
    p = sub.add_parser("comment")
    p.add_argument("issue")
    p.add_argument("--file", type=Path, required=True)
    p = sub.add_parser("comments")
    p.add_argument("issue")
    p.add_argument("--since")
    p = sub.add_parser("list")
    p.add_argument("--team", required=True)
    p.add_argument("--project", required=True)
    p.add_argument("--state", action="append", required=True, dest="states")
    p = sub.add_parser("list-all")
    p.add_argument("--team", required=True)
    p.add_argument("--project", required=True)
    p = sub.add_parser("mark-duplicate")
    p.add_argument("issue")
    p.add_argument("--of", required=True, dest="original")
    sub.add_parser("upload").add_argument("file", type=Path)
    sub.add_parser("states").add_argument("--team", required=True)
    p = sub.add_parser("ensure-states")
    p.add_argument("--team", required=True)
    p.add_argument("--file", type=Path, required=True)
    args = parser.parse_args(argv)

    linear = linear or Linear()
    read = lambda path: path.read_text(encoding="utf-8")
    try:
        if args.command == "find-by-url":
            result = linear.find_by_url(args.url)
            if args.work:
                result = [issue for issue in result if not is_audit(issue)]
        elif args.command == "get":
            result = linear.issue(args.issue)
        elif args.command == "get-work":
            result = linear.work_issue(args.issue)
        elif args.command == "create":
            description = read(args.description_file) if args.description_file else None
            result = linear.create(args.team, args.title, args.upstream_url, args.upstream_title,
                                   args.state, description, args.project, args.labels, args.priority)
        elif args.command == "link":
            result = linear.link(args.issue, args.url, args.title)
        elif args.command == "update":
            description = read(args.description_file) if args.description_file else None
            result = linear.update(args.issue, args.title, description, args.project)
        elif args.command == "set-state":
            result = linear.set_state(args.issue, args.state)
        elif args.command == "set-label":
            result = linear.set_label(args.issue, args.label)
        elif args.command == "put-doc":
            result = linear.put_doc(args.issue, args.title, read(args.file))
        elif args.command == "get-doc":
            result = linear.get_doc(args.issue, args.title)
            if args.out:
                args.out.write_text(result.get("content") or "", encoding="utf-8")
                result = {k: v for k, v in result.items() if k != "content"} | {"written": str(args.out)}
        elif args.command == "put-project-doc":
            result = linear.put_project_doc(args.project, args.title, read(args.file))
        elif args.command == "get-project-doc":
            result = linear.get_project_doc(args.project, args.title)
            if result is None:
                raise LinearError(f"project {args.project!r} has no document titled {args.title!r}")
            if args.out:
                args.out.write_text(result.get("content") or "", encoding="utf-8")
                result = {k: v for k, v in result.items() if k != "content"} | {"written": str(args.out)}
        elif args.command == "comment":
            result = linear.comment(args.issue, read(args.file))
        elif args.command == "comments":
            result = linear.comments(args.issue, args.since)
        elif args.command == "list":
            result = linear.list_issues(args.team, args.project, args.states)
        elif args.command == "list-all":
            result = linear.list_all(args.team, args.project)
        elif args.command == "upload":
            result = linear.upload(args.file)
        elif args.command == "states":
            result = linear.states(args.team)
        elif args.command == "ensure-states":
            result = linear.ensure_states(args.team, json.loads(read(args.file).lstrip("\ufeff")))
        else:
            result = linear.mark_duplicate(args.issue, args.original)
    except (LinearError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
