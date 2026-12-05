"""Run with: python -m unittest discover -s <this-dir> -p test_workflow_gate.py."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import workflow_gate as wg
import workflow_report

PROJECT = "Empower Widgets"
WIDGET = "src/Widget/style.css"
TICKET = "# RTP-1: Resize widget\n\n## Description\n\nThe widget wraps at 375 pixels.\n"


def plan(base, path=WIDGET, flags="[]"):
    return f"""---
ticket: RTP-1
base_commit: {base}
revision: 0
risk_flags: {flags}
blockers: []
---
## Requirements

It wraps at 375 pixels.

## File Structure

- `{path}`

### Task 1

**Files:**
- Modify: `{path}`

Follow the existing wrapping rule. Run npm test.
"""


def git(repo, *args):
    return wg.git_output(repo, *args).decode().strip()


class WorkflowGate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.base = "b" * 40
        self.work = self.root / "work"
        self.work.mkdir()
        (self.work / "PLAN.md").write_text(plan(self.base), encoding="utf-8")
        (self.work / "ticket.md").write_text(TICKET, encoding="utf-8")
        self.config = self.root / "projects.json"
        self.set_workflow("risk-based-review")

    def set_workflow(self, workflow):
        entry = {"organization": "gridx", "matches": ["RTP-"], "linear_project": PROJECT,
                 "repo": str(self.repo), "upstream": {"type": "jira", "site": "gridxissues.atlassian.net"}}
        if workflow:
            entry["workflow"] = workflow
        self.config.write_text(json.dumps({"linear_team": "Alves",
                                           "organizations": {"gridx": {"name": "GridX"}},
                                           "projects": [entry]}), encoding="utf-8")

    def run_cli(self, action, *args, tracker="tracker", code=0):
        argv = [action, "--ticket", "ALV-1", "--ref", "RTP-1", "--project", PROJECT,
                "--config", str(self.config), "--work-dir", str(self.work), "--base", self.base,
                "--dry-tracker", str(self.root / tracker)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.object(wg.linear, "Linear", side_effect=AssertionError("no live call")),
              contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr)):
            result = wg.main([*argv, *args])
        self.assertEqual(result, code, stderr.getvalue())
        return json.loads(stdout.getvalue()) if code == 0 else json.loads(stderr.getvalue())

    def test_standard_reviews_every_plan_and_risk_based_skips_unflagged_plans(self):
        self.set_workflow(None)
        standard = self.run_cli("decide", tracker="standard")
        self.assertEqual((standard["decision"], standard["workflow"]), ("full-review", "standard"))
        self.set_workflow("risk-based-review")
        skipped = self.run_cli("decide")
        self.assertEqual((skipped["decision"], skipped["workflow"]), ("review-skipped", "risk-based-review"))
        self.assertEqual(skipped["files"], [WIDGET])
        self.assertEqual(self.run_cli("claim", "--skipped"), skipped)
        self.assertEqual(self.run_cli("status")["workflow"], "risk-based-review")

    def test_dry_runs_can_try_another_workflow(self):
        self.set_workflow(None)
        self.assertEqual(self.run_cli("decide", "--workflow", "risk-based-review")["decision"], "review-skipped")

    def test_unknown_workflow_is_refused(self):
        self.set_workflow("conditional-review")
        self.assertIn("workflow 'conditional-review'", self.run_cli("decide", code=2)["error"])

    def test_risk_flags_blockers_large_changes_and_protected_work_get_a_council_round(self):
        flagged = plan(self.base, flags="[auth]")
        blocked = plan(self.base).replace("blockers: []", "blockers: [q1]")
        large = plan(self.base).replace(f"- Modify: `{WIDGET}`",
                                        "\n".join(f"- Modify: `src/f{n}.css`" for n in range(16)))
        for text in (flagged, blocked, large):
            with self.subTest(plan=text[:80]):
                self.assertIsNone(wg.skip_candidate("risk-based-review", text, TICKET, self.base, {})[0])
        self.assertIsNone(wg.skip_candidate("risk-based-review", plan(self.base), TICKET, self.base, {}, True)[0])
        self.assertIsNone(wg.skip_candidate("standard", plan(self.base), TICKET, self.base, {})[0])
        self.assertIsNone(wg.skip_candidate("risk-based-review", plan(self.base), TICKET, "a" * 40, {})[0])
        self.assertTrue(wg.skip_candidate("risk-based-review", plan(self.base), TICKET, self.base, {})[0])
        self.assertTrue(wg.protected_issue({"labels": {"nodes": [{"name": "UX-CANDIDATE"}]}}))
        self.assertFalse(wg.repo_path("src/../shared.css"))

    def test_changes_to_each_bound_input_require_full_review(self):
        decided = self.run_cli("decide")
        for filename, value in {"PLAN.md": plan(self.base), "ticket.md": TICKET}.items():
            with self.subTest(filename=filename):
                path = self.work / filename
                path.write_text(value + "\nUpdated independently.\n", encoding="utf-8")
                self.assertEqual(self.run_cli("claim", "--skipped")["decision"], "replan")
                path.write_text(value, encoding="utf-8")
        (self.root / "policy.json").write_text('{"max_revisions":3}', encoding="utf-8")
        for arguments in (["--base", "a" * 40], ["--policy", str(self.root / "policy.json")]):
            self.assertEqual(self.run_cli("claim", "--skipped", *arguments)["decision"], "replan")
        self.assertEqual(self.run_cli("claim", "--skipped"), decided)

    def test_in_flight_ticket_keeps_the_workflow_it_was_planned_under(self):
        decided = self.run_cli("decide")
        self.set_workflow(None)
        self.assertEqual(self.run_cli("claim", "--skipped"), decided)
        replanned = self.run_cli("decide")
        self.assertEqual((replanned["decision"], replanned["workflow"]), ("full-review", "standard"))
        self.assertEqual(self.run_cli("status")["workflow"], "standard")

    def test_replan_only_once_then_a_council_round(self):
        self.run_cli("decide")
        self.assertEqual(self.run_cli("replan")["decision"], "replan")
        self.assertEqual(self.run_cli("replan")["decision"], "stop")
        self.assertEqual(self.run_cli("decide")["decision"], "full-review")
        self.assertEqual(self.run_cli("claim", "--skipped")["decision"], "replan")

    def test_skipped_claim_without_record_restores_full_review(self):
        result = self.run_cli("claim", "--skipped", tracker="empty")
        self.assertEqual(result["decision"], "replan")

    def test_scope_check_finds_files_the_skipped_plan_did_not_name(self):
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Fixture")
        git(self.repo, "config", "user.email", "fixture@example.invalid")
        widget = self.repo / WIDGET
        widget.parent.mkdir(parents=True)
        widget.write_text("div {overflow:hidden}\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "fixture")
        base = git(self.repo, "rev-parse", "HEAD")
        shared = self.repo / "src/shared/style.css"
        shared.parent.mkdir()
        shared.write_text("shared", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "unplanned file")
        self.assertEqual(wg.check_scope(self.repo, base, git(self.repo, "rev-parse", "HEAD"), [WIDGET]),
                         ["src/shared/style.css"])

    def test_same_commit_completion_promotion_and_exposure_hold(self):
        self.run_cli("decide")
        review = self.root / "review.json"
        verification = self.root / "verification.json"
        ci = self.root / "ci.json"
        head = self.base
        review.write_text(json.dumps({"head": head, "result": "clean"}), encoding="utf-8")
        verification.write_text(json.dumps({"head": head, "checks": [{"command": "test", "result": "pass"}]}),
                                encoding="utf-8")
        ci.write_text(json.dumps({"head": head, "checks": [{"bucket": "pass"}]}), encoding="utf-8")
        full = ["--head", head, "--review", str(review), "--verification", str(verification), "--ci", str(ci)]
        self.assertTrue(self.run_cli("complete", *full)["allowed"])
        self.assertFalse(self.run_cli("promote", "--head", "a" * 40, "--ci", str(ci))["allowed"])
        self.assertTrue(self.run_cli("promote", "--head", head, "--ci", str(ci))["allowed"])
        review.write_text(json.dumps({"head": head, "result": "hold", "majors": [{"id": "d" * 64}]}), encoding="utf-8")
        self.assertFalse(self.run_cli("publish", *full)["allowed"])
        self.assertFalse(self.run_cli("promote", "--head", head, "--ci", str(ci))["allowed"])
        self.assertTrue(self.run_cli("adjudicate", "--head", head)["reserved"])
        self.assertFalse(self.run_cli("adjudicate", "--head", head)["reserved"])
        review.write_text(json.dumps({"head": head, "result": "clean", "cleared_exposure": ["e" * 64]}),
                          encoding="utf-8")
        self.assertFalse(self.run_cli("publish", *full)["allowed"])
        review.write_text(json.dumps({"head": head, "result": "clean", "cleared_exposure": ["d" * 64]}),
                          encoding="utf-8")
        self.assertTrue(self.run_cli("publish", *full)["allowed"])

    def test_both_workflows_share_the_diff_gate_completion_and_promotion(self):
        impl = wg.REVIEW_SCRIPTS.parents[1] / "alves-factory-implement" / "scripts"
        sys.path.insert(0, str(impl))
        self.addCleanup(sys.path.remove, str(impl))
        import diff_gate
        import ready

        head = "c" * 40
        council = {lens: {"target": {"providerInstanceId": lens, "model": "fixture"}}
                   for lens in ("requirements", "architecture", "testing-risk")}
        reviews = [{"reviewer": lens, "provider_instance": lens, "model": "fixture", "head": head,
                    "verdict": "approve", "findings": []} for lens in council]
        review_record = diff_gate.evaluate(reviews, council, 0, head=head)
        self.assertEqual(review_record["result"], "clean")
        verification = {"head": head, "checks": [{"command": "test widget", "result": "pass"}],
                        "evidence": {"required": False}, "process_deviations": []}
        checks = [{"name": "fixture CI", "bucket": "pass"}]
        options = ["--head", head]
        for name, value in (("review", review_record), ("verification", verification),
                            ("ci", {"head": head, "checks": checks})):
            file = self.root / f"{name}.json"
            file.write_text(json.dumps(value), encoding="utf-8")
            options.extend((f"--{name}", str(file)))
        for workflow in ("standard", "risk-based-review"):
            self.set_workflow(workflow)
            decided = self.run_cli("decide", tracker=workflow)
            claim = ["--skipped"] if decided["decision"] == "review-skipped" else []
            self.run_cli("claim", *claim, tracker=workflow)
            self.assertTrue(self.run_cli("publish", *options, tracker=workflow)["allowed"])
            self.assertTrue(self.run_cli("complete", *options, tracker=workflow)["allowed"])
            self.assertTrue(self.run_cli("promote", "--head", head, "--ci", str(self.root / "ci.json"),
                                         tracker=workflow)["allowed"])
        skipped = ready.evaluate("auto", {"decision": "review-skipped"}, verification, checks,
                                 diff_review=review_record)
        self.assertFalse(skipped["ready"])
        self.assertTrue(any("skipped the Council round" in reason for reason in skipped["reasons"]))

    def test_usage_receipts_carry_the_workflow(self):
        self.run_cli("decide")
        receipt = self.root / "receipt.json"
        receipt.write_text(json.dumps({"sessions": [], "missing": []}), encoding="utf-8")
        self.assertEqual(self.run_cli("usage", "--event-id", "one", "--file", str(receipt), code=2)["error"],
                         "usage receipt has no recorded attempt")
        self.run_cli("event", "--kind", "attempt", "--event-id", "attempt:one")
        self.assertEqual(self.run_cli("usage", "--event-id", "one", "--file", str(receipt))["workflow"],
                         "risk-based-review")
        store = wg.DryTracker(self.root / "tracker", PROJECT)
        self.assertEqual(wg.document(store, "ALV-1", wg.USAGE)["attempts"]["one"]["workflow"], "risk-based-review")


class Report(unittest.TestCase):
    def test_groups_by_the_workflow_each_ticket_ran_and_deduplicates_turns(self):
        start = wg.timestamp("2026-12-01T12:00:00Z")
        at = start.isoformat()
        done = (start + timedelta(hours=2)).isoformat()
        tickets = []
        for index, workflow in enumerate(("standard", "standard", "risk-based-review")):
            ref = f"ALV-{index}"
            turn = {"id": "turn", "at": at, "fresh": 100 if workflow == "standard" else 60,
                    "cache_write": 0, "cache_read": 0, "output": 0}
            receipt = {"sessions": [{"id": ref, "turns": [turn]}], "missing": []}
            tickets.append({"ticket": ref, "project": PROJECT,
                            "record": {"workflow": workflow, "events": {
                                "attempt:one": {"kind": "attempt", "at": at},
                                "attempt:two": {"kind": "attempt", "at": at},
                                "complete:head": {"kind": "complete", "at": done},
                                "defect:x": {"kind": "defect", "material": True, "evidence": "link", "at": done}}},
                            "decision": {"decision": "review-skipped" if workflow != "standard" else "full-review"},
                            "usage": {"attempts": {"one": receipt, "two": receipt}}})
        result = workflow_report.report(tickets, start + timedelta(days=1))["groups"]
        standard = result[f"standard · {PROJECT}"]
        risk = result[f"risk-based-review · {PROJECT}"]
        self.assertEqual((standard["tickets"], standard["completed"], standard["total_tokens"]), (2, 2, 200))
        self.assertEqual((risk["tokens_per_completed"], risk["skipped_plans"], risk["defects"]), (60, 1, 1))
        self.assertEqual(risk["median_seconds_to_complete"], 7200)
        self.assertEqual(risk["missing"], [])
        tickets[2]["usage"]["attempts"].pop("two")
        self.assertEqual(workflow_report.report(tickets, start + timedelta(days=1))["groups"]
                         [f"risk-based-review · {PROJECT}"]["missing"], ["ALV-2: no usage receipt for two"])


if __name__ == "__main__":
    unittest.main()
