"""Run with: python -m unittest discover -s <this-dir> -p test_ticket.py. No network: fake runner, fake Linear."""

import json
import tempfile
import unittest
from pathlib import Path

import ticket
from test_upstream import SITE, fake_runner, jira_entry

AUTH = (0, f"✓ Authenticated\n  Site: {SITE}\n")


def adf(*paragraphs):
    return {"type": "doc", "version": 1, "content": list(paragraphs)}


def para(*nodes):
    return {"type": "paragraph", "content": list(nodes)}


def text(value, *marks):
    return {"type": "text", "text": value, "marks": [dict(m) for m in marks]} if marks else {"type": "text", "text": value}


def jira_view(status="In Progress", parent=None, description=None):
    fields = {"summary": "Add a typecheck script", "status": {"name": status},
              "issuetype": {"name": "Story"}, "priority": {"name": "Medium"}, "labels": ["ci"],
              "description": description or adf(para(text("Run "), text("tsc", {"type": "code"}), text(" in CI."))),
              "attachment": [{"filename": "log.txt", "content": "https://x/att/1"}]}
    if parent:
        fields["parent"] = {"key": parent, "fields": {"summary": "Quality epic"}}
    return (0, json.dumps({"key": "RTP-7", "fields": fields}))


def jira_comments(*comments):
    return (0, json.dumps({"key": "RTP-7", "fields": {"comment": {"total": len(comments), "comments": [
        {"author": {"displayName": a}, "created": c, "body": b} for a, c, b in comments]}}}))


PR_COMMENT = ("Ana", "2026-11-29T01:54:35.095-0800",
              adf(para(text("Here's the PR")), para({"type": "inlineCard",
                                                      "attrs": {"url": "https://github.com/GridX/ef/pull/525"}})))


def responses(view=None, comments=None, pr=None, **extra):
    answers = {"acli jira auth status": AUTH,
               "acli jira workitem view RTP-7 --fields *navigable": view or jira_view(),
               "acli jira workitem view RTP-7 --fields comment": comments or jira_comments(),
               "gh auth token": (0, "tok\n")}
    if pr:
        answers["gh pr view https://github.com/GridX/ef/pull/525"] = (0, json.dumps(pr))
    answers.update(extra)
    return answers


class FakeLinear:
    def __init__(self, comments=()):
        self.stored = list(comments)

    def comments(self, ref, since=None):
        return list(self.stored)


ESCALATION = {"created_at": "2026-11-30T10:00:00Z", "from_factory": True, "author": "bot",
              "body": "[alves-factory]\n\n## Needs your decision\n\n❓ **Q1**: Retry or fail?\n\n**To continue:** reply here"}
ANSWER = {"created_at": "2026-11-30T12:00:00Z", "from_factory": False, "author": "Owner", "body": "Q1: retry."}


class ReadJira(unittest.TestCase):
    def read(self, answers, linear=None, entry=None, factory_ticket=None):
        entry = entry or {**jira_entry(), "base_branch": "master", "github_account": "me"}
        return ticket.read(entry, "RTP-7", "abc123", fake_runner(answers), linear, factory_ticket)

    def test_writes_ticket_with_dated_comments_and_links(self):
        result = self.read(responses(comments=jira_comments(PR_COMMENT),
                                     pr={"state": "OPEN", "baseRefName": "master", "url": "u"}))
        body = result["markdown"]
        self.assertTrue(body.startswith("# RTP-7: Add a typecheck script\n"))
        self.assertIn(f"- **Upstream:** https://{SITE}/browse/RTP-7", body)
        self.assertIn("- **Type / priority / labels:** Story / Medium / ci", body)
        self.assertIn("- **Status:** In Progress", body)
        self.assertIn("- **Base commit:** abc123", body)
        self.assertIn("Run `tsc` in CI.", body)
        self.assertIn("### Ana · 2026-11-29T01:54:35.095-0800", body)
        self.assertIn("https://github.com/GridX/ef/pull/525", body)
        self.assertIn("- log.txt: https://x/att/1", body)
        self.assertFalse(result["delivered"])

    def test_delivered_status(self):
        for status in ("Ready For Deploy", "done"):
            with self.subTest(status):
                result = self.read(responses(view=jira_view(status=status)))
                self.assertTrue(result["delivered"])
                self.assertEqual(result["delivered_by"], [f"status {status}"])

    def test_delivered_statuses_are_configurable(self):
        entry = jira_entry()
        entry["upstream"]["delivered_statuses"] = ["Shipped"]
        result = self.read(responses(view=jira_view(status="Done")), entry={**entry, "base_branch": "master"})
        self.assertFalse(result["delivered"])

    def test_merged_pr_into_base_branch_is_delivered(self):
        result = self.read(responses(comments=jira_comments(PR_COMMENT),
                                     pr={"state": "MERGED", "baseRefName": "master",
                                         "url": "https://github.com/GridX/ef/pull/525"}))
        self.assertTrue(result["delivered"])
        self.assertEqual(result["delivered_by"], ["merged PR https://github.com/GridX/ef/pull/525"])

    def test_pr_merged_elsewhere_is_not_delivered(self):
        result = self.read(responses(comments=jira_comments(PR_COMMENT),
                                     pr={"state": "MERGED", "baseRefName": "release", "url": "u"}))
        self.assertFalse(result["delivered"])

    def test_pr_in_another_repo_is_not_delivered(self):
        answers = responses(comments=jira_comments(PR_COMMENT),
                            pr={"state": "MERGED", "baseRefName": "master", "url": "u"})
        answers["git -C C:/r remote get-url origin"] = (0, "https://github.com/GridX/empower-widgets.git\n")
        result = self.read(answers)
        self.assertFalse(result["delivered"])
        self.assertEqual(result["linked_prs"], [{"url": "https://github.com/GridX/ef/pull/525", "other_repo": True}])

    def test_pr_in_the_projects_repo_matches_ignoring_case(self):
        answers = responses(comments=jira_comments(PR_COMMENT),
                            pr={"state": "MERGED", "baseRefName": "master", "url": "u"})
        answers["git -C C:/r remote get-url origin"] = (0, "git@github.com:gridx/EF.git\n")
        self.assertTrue(self.read(answers)["delivered"])

    def test_unreadable_pr_is_reported_not_fatal(self):
        answers = responses(comments=jira_comments(PR_COMMENT))
        answers["gh pr view"] = (1, "Could not resolve to a Repository")
        result = self.read(answers)
        self.assertFalse(result["delivered"])
        self.assertEqual(result["linked_prs"][0]["error"][:5], "gh pr")

    def test_parent_is_context(self):
        answers = responses(view=jira_view(parent="RTP-1"))
        answers["acli jira workitem view RTP-1 --fields summary,description"] = (0, json.dumps(
            {"key": "RTP-1", "fields": {"summary": "Quality epic", "description": adf(para(text("Why.")))}}))
        body = self.read(answers)["markdown"]
        self.assertIn("## Parent ticket (context only)\n\n### RTP-1: Quality epic\nWhy.", body)

    def test_owner_answers_quote_the_escalation_they_answer(self):
        linear = FakeLinear([ESCALATION, ANSWER, {**ANSWER, "created_at": "2026-11-29T00:00:00Z",
                                                  "body": "early note"}])
        body = self.read(responses(), linear=linear, factory_ticket="ALV-1")["markdown"]
        answers = body.split("## Owner answers", 1)[1]
        self.assertLess(answers.index("early note"), answers.index("Q1: retry."))
        self.assertIn("> Answering the factory's escalation of 2026-11-30T10:00:00Z:\n> ❓ **Q1**: Retry or fail?",
                      answers)
        self.assertNotIn("To continue", answers)

    def test_decision_questions_ignores_inline_heading_mention(self):
        prose = "[alves-factory]\n\n## Blocked\n\nFailed while rendering `## Needs your decision` for the owner."
        self.assertIsNone(ticket.decision_questions(prose))
        crlf = "[alves-factory]\r\n\r\n## Needs your decision\r\n\r\n❓ **Q1**: Ship?\r\n\r\n**To continue:** reply"
        self.assertEqual(ticket.decision_questions(crlf), ["❓ **Q1**: Ship?"])


class Adf(unittest.TestCase):
    def test_lists_headings_links_and_code(self):
        doc = adf({"type": "heading", "attrs": {"level": 2}, "content": [text("Steps")]},
                  {"type": "bulletList", "content": [
                      {"type": "listItem", "content": [para(text("see "), text("docs", {"type": "link", "attrs": {"href": "https://d"}}))]},
                      {"type": "listItem", "content": [para({"type": "mention", "attrs": {"text": "@ana"}})]}]},
                  {"type": "codeBlock", "content": [text("yarn tsc")]})
        self.assertEqual(ticket.adf_text(doc), "## Steps\n\n- see [docs](https://d)\n- @ana\n\n```\nyarn tsc\n```")

    def test_table(self):
        doc = adf({"type": "table", "content": [
            {"type": "tableRow", "content": [{"type": "tableHeader", "content": [para(text("A"))]},
                                             {"type": "tableHeader", "content": [para(text("B"))]}]},
            {"type": "tableRow", "content": [{"type": "tableCell", "content": [para(text("1"))]},
                                             {"type": "tableCell", "content": [para(text("2"))]}]}]})
        self.assertEqual(ticket.adf_text(doc), "| A | B |\n| 1 | 2 |")

    def test_plain_string_passes_through(self):
        self.assertEqual(ticket.adf_text("already text"), "already text")


class Cli(unittest.TestCase):
    def test_writes_file_and_prints_summary(self):
        with tempfile.TemporaryDirectory() as work:
            config = Path(work) / "projects.json"
            config.write_text(json.dumps({"linear_team": "Alves", "organizations": {"acme": {"name": "Acme"}},
                                          "projects": [{**jira_entry(repo=work), "base_branch": "master",
                                                        "github_account": "me"}]}), encoding="utf-8")
            out = Path(work) / "ticket.md"
            import io
            from contextlib import redirect_stdout
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                code = ticket.main(["RTP-7", "--linear-project", "Explore Frontend", "--base-commit", "abc",
                                    "--out", str(out), "--config", str(config)],
                                   run=fake_runner(responses(view=jira_view(status="Done"))))
            self.assertEqual(code, 0)
            summary = json.loads(stdout.getvalue())
            self.assertEqual((summary["delivered"], summary["status"]), (True, "Done"))
            self.assertNotIn("markdown", summary)
            self.assertTrue(out.read_text(encoding="utf-8").startswith("# RTP-7"))


if __name__ == "__main__":
    unittest.main()
