"""Run with: python -m unittest discover -s <this-dir> -p test_workflow_gate.py."""

import contextlib
import io
import json
import subprocess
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
STARTED = "2026-12-01T09:00:00Z"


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


def receipt(fresh=30, expected=("run", "plan 1")):
    return {"provider": "claude", "expected": list(expected),
            "sessions": [{"id": "s" * 64, "stage": "plan 1", "started_at": "2026-12-01T09:01:00Z",
                          "turns": [{"id": "msg_1", "at": "2026-12-01T09:02:00Z", "fresh": fresh,
                                     "cache_read": 60, "cache_write": 10, "output": 20}]}],
            "missing": ["Claude run transcript is missing"], "gaps": [{"stage": "run", "reason": "transcript missing"}]}


def stored_receipt(**options):
    """The receipt as a reader retrieves it: times in UTC, measurement fields only."""
    value = receipt(**options)
    session = value["sessions"][0]
    session["started_at"] = "2026-12-01T09:01:00+00:00"
    session["turns"][0]["at"] = "2026-12-01T09:02:00+00:00"
    return value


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

    def start(self, run, attempt, *args, tracker="tracker", code=0):
        return self.run_cli("start", "--run", run, "--attempt", attempt, "--started-at", STARTED, *args,
                            tracker=tracker, code=code)

    def decide(self, *args, attempt="p1", tracker="tracker", code=0):
        self.start("planning", attempt, *args, tracker=tracker)
        return self.run_cli("decide", "--attempt", attempt, *args, tracker=tracker, code=code)

    def claim(self, *args, attempt="i1", tracker="tracker", code=0):
        self.start("implementation", attempt, *args, tracker=tracker)
        return self.run_cli("claim", "--attempt", attempt, *args, tracker=tracker, code=code)

    def stored(self, title=wg.RECORD, tracker="tracker"):
        """What a reader retrieves from the ticket's document."""
        return wg.document(wg.DryTracker(self.root / tracker, PROJECT), "ALV-1", title)

    def test_standard_reviews_every_plan_and_risk_based_skips_unflagged_plans(self):
        self.set_workflow(None)
        standard = self.decide(tracker="standard")
        self.assertEqual((standard["decision"], standard["workflow"]), ("full-review", "standard"))
        self.set_workflow("risk-based-review")
        skipped = self.decide()
        self.assertEqual((skipped["decision"], skipped["workflow"]), ("review-skipped", "risk-based-review"))
        self.assertEqual(skipped["files"], [WIDGET])
        self.assertEqual(self.claim("--skipped"), skipped)
        self.assertEqual(self.run_cli("status")["workflow"], "risk-based-review")

    def test_dry_runs_can_try_another_workflow(self):
        self.set_workflow(None)
        self.assertEqual(self.decide("--workflow", "risk-based-review")["decision"], "review-skipped")

    def test_unknown_workflow_is_refused(self):
        self.set_workflow("conditional-review")
        self.assertIn("workflow 'conditional-review'", self.run_cli("decide", "--attempt", "p1", code=2)["error"])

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
        decided = self.decide()
        for filename, value in {"PLAN.md": plan(self.base), "ticket.md": TICKET}.items():
            with self.subTest(filename=filename):
                path = self.work / filename
                path.write_text(value + "\nUpdated independently.\n", encoding="utf-8")
                self.assertEqual(self.claim("--skipped")["decision"], "replan")
                path.write_text(value, encoding="utf-8")
        (self.root / "policy.json").write_text('{"max_revisions":3}', encoding="utf-8")
        for arguments in (["--base", "a" * 40], ["--policy", str(self.root / "policy.json")]):
            self.assertEqual(self.claim("--skipped", *arguments)["decision"], "replan")
        self.assertEqual(self.claim("--skipped"), decided)

    def test_in_flight_ticket_keeps_the_workflow_it_was_planned_under(self):
        decided = self.decide()
        self.set_workflow(None)
        self.assertEqual(self.claim("--skipped"), decided)
        replanned = self.decide(attempt="p2")
        self.assertEqual((replanned["decision"], replanned["workflow"]), ("full-review", "standard"))
        self.assertEqual(self.run_cli("status")["workflow"], "standard")

    def test_replan_only_once_then_a_council_round(self):
        self.decide()
        self.assertEqual(self.run_cli("replan")["decision"], "replan")
        self.assertEqual(self.run_cli("replan")["decision"], "stop")
        self.assertEqual(self.decide()["decision"], "full-review")
        self.assertEqual(self.claim("--skipped")["decision"], "replan")

    def test_published_definitions_are_fresh_and_cover_the_gate_workflows(self):
        script = Path(__file__).with_name("workflow_definitions.py")
        published = script.with_name("workflow-definitions.json").read_text(encoding="utf-8")
        generated = subprocess.run([sys.executable, str(script)], capture_output=True, check=True, text=True).stdout
        self.assertEqual(published, generated)
        checked = subprocess.run([sys.executable, str(script), "--check"], capture_output=True)
        self.assertEqual(checked.returncode, 0, checked.stderr.decode())
        definitions = json.loads(published)
        self.assertEqual(definitions["schemaVersion"], 1)
        self.assertEqual(set(definitions["workflows"]), {"standard", "risk-based-review"})
        common = {"ready", "plan", "gate", "council", "escalation", "approved",
                  "implementation", "checks", "merge", "replan"}
        for name, workflow in definitions["workflows"].items():
            with self.subTest(workflow=name):
                self.assertEqual(workflow["id"], name)
                self.assertEqual(workflow["initialStageId"], "ready")
                ids = [stage["id"] for stage in workflow["stages"]]
                self.assertEqual(len(ids), len(set(ids)))
                self.assertEqual(set(ids), common | ({"skip"} if name == "risk-based-review" else set()))
                edges = workflow["transitions"]
                self.assertEqual(len(edges), len({edge["id"] for edge in edges}))
                for edge in edges:
                    self.assertIn(edge["from"], ids)
                    self.assertIn(edge["to"], ids)
                self.assertTrue(all(stage["title"] and stage["description"] for stage in workflow["stages"]))

    def test_published_review_routes_match_dry_run_decisions_and_file_boundary(self):
        definitions = json.loads(Path(__file__).with_name("workflow-definitions.json").read_text(encoding="utf-8"))
        standard = definitions["workflows"]["standard"]
        risk = definitions["workflows"]["risk-based-review"]
        self.set_workflow("standard")
        self.assertEqual(self.decide(tracker="parity-standard")["decision"], "full-review")
        standard_routes = [edge for edge in standard["transitions"] if edge["from"] == "gate"]
        self.assertEqual([(edge["to"], edge["conditional"]) for edge in standard_routes], [("council", False)])
        self.set_workflow("risk-based-review")
        risk_routes = [edge for edge in risk["transitions"] if edge["from"] == "gate"]
        self.assertEqual({(edge["to"], edge["conditional"]) for edge in risk_routes},
                         {("council", True), ("skip", True)})
        skip = next(stage for stage in risk["stages"] if stage["id"] == "skip")
        self.assertIn("At most 15 files.", skip["rules"])
        for count, decision in ((15, "review-skipped"), (16, "full-review")):
            text = plan(self.base, path="src/f0.css").replace("- Modify: `src/f0.css`",
                                                           "\n".join(f"- Modify: `src/f{n}.css`" for n in range(count)))
            (self.work / "PLAN.md").write_text(text, encoding="utf-8")
            with self.subTest(files=count):
                self.assertEqual(self.decide(tracker=f"parity-{count}")["decision"], decision)

    def test_published_skip_prerequisites_fall_back_to_full_review_in_dry_runs(self):
        definitions = json.loads(Path(__file__).with_name("workflow-definitions.json").read_text(encoding="utf-8"))
        skip = next(stage for stage in definitions["workflows"]["risk-based-review"]["stages"] if stage["id"] == "skip")
        self.assertIn("No Risk flags or Blockers.", skip["rules"])
        self.assertIn("No UX-CANDIDATE or UX-CANDIDATE:* label, UX acceptance document, or Design handoff.", skip["rules"])
        self.assertIn("Verifiable tasks, Plan revision, and base commit, with unambiguous repository file paths.",
                      skip["rules"])
        cases = [
            ("risk", plan(self.base, flags="[auth]"), []),
            ("blocker", plan(self.base).replace("blockers: []", "blockers: [q1]"), []),
            ("protected", plan(self.base), ["--protected"]),
            ("ambiguous-path", plan(self.base, path="src/../secret.css"), []),
            ("missing-task-files", plan(self.base).replace("**Files:**", "**Work:**"), []),
            ("missing-revision", plan(self.base).replace("revision: 0", ""), []),
            ("mismatched-base", plan("a" * 40), []),
        ]
        for name, text, options in cases:
            (self.work / "PLAN.md").write_text(text, encoding="utf-8")
            with self.subTest(prerequisite=name):
                self.assertEqual(self.decide(*options, tracker=f"parity-{name}")["decision"], "full-review")

    def test_published_ux_protection_matches_tracker_labels_and_documents(self):
        for index, (labels, documents) in enumerate([
            (["UX-CANDIDATE"], []), (["ux-candidate:wrapping"], []),
            ([], ["UX acceptance"]), ([], ["Design handoff - approved"]),
        ]):
            issue = {"identifier": "ALV-1", "project": {"name": PROJECT},
                     "labels": {"nodes": [{"name": name} for name in labels]},
                     "documents": {"nodes": [{"title": title} for title in documents]}}
            with (self.subTest(labels=labels, documents=documents),
                  patch.object(wg.DryTracker, "work_issue", return_value=issue)):
                self.assertEqual(self.decide(tracker=f"protected-{index}")["decision"], "full-review")
        self.assertEqual(self.decide(tracker="unprotected")["decision"], "review-skipped")

    def test_published_replan_returns_to_ready_and_forces_council(self):
        definitions = json.loads(Path(__file__).with_name("workflow-definitions.json").read_text(encoding="utf-8"))
        risk = definitions["workflows"]["risk-based-review"]
        skip = next(stage for stage in risk["stages"] if stage["id"] == "skip")
        self.assertIn("A Plan returned for replanning must receive full Council review.", skip["rules"])
        self.assertEqual(self.decide()["decision"], "review-skipped")
        self.assertEqual(self.run_cli("replan")["decision"], "replan")
        statuses = [json.loads(path.read_text(encoding="utf-8"))
                    for path in (self.root / "tracker").glob("*-status.json")]
        self.assertEqual(statuses, [{"ticket": "ALV-1", "status": "Ready"}])
        self.assertEqual(self.decide(attempt="p2")["decision"], "full-review")
        routes = {(edge["from"], edge["to"]): edge for edge in risk["transitions"]}
        self.assertIn(("skip", "approved"), routes)
        for edge in (("implementation", "replan"), ("checks", "replan"), ("replan", "ready"),
                     ("ready", "plan"), ("plan", "gate"), ("gate", "council")):
            self.assertIn(edge, routes)
        self.assertIn("next Planning Run must take the gate-to-council path", routes["replan", "ready"]["explanation"])
        self.assertEqual(self.run_cli("replan")["decision"], "stop")

    def test_skipped_claim_without_a_gate_decision_restores_full_review(self):
        self.assertEqual(self.claim("--skipped", tracker="empty")["decision"], "replan")
        self.assertEqual(self.stored(wg.DECISION, tracker="empty")["decision"], "full-review")
        self.assertNotIn("replan", self.stored(tracker="empty")["events"])

    def test_an_eligible_dispatch_has_a_durable_start(self):
        for action, run in (("decide", "planning"), ("claim", "implementation")):
            with self.subTest(action=action):
                error = self.run_cli(action, "--attempt", "a1", code=2)["error"]
                self.assertEqual(error, "attempt a1 has no recorded Run start")
        thread = "https://t3.example/threads/run-1"
        self.start("planning", "p1", "--thread", thread)
        self.assertEqual(self.run_cli("claim", "--attempt", "p1", code=2)["error"],
                         "attempt p1 is not an unfinished implementation Run")
        self.assertEqual(self.run_cli("decide", "--attempt", "p1")["decision"], "review-skipped")
        start = self.stored()["events"]["attempt:p1"]
        self.assertEqual({key: value for key, value in start.items() if key != "at"},
                         {"kind": "attempt", "started_at": "2026-12-01T09:00:00+00:00", "run": "planning",
                          "project": PROJECT, "workflow": "risk-based-review", "thread": thread})
        self.assertEqual(wg.timestamp(start["at"]).utcoffset(), timedelta(0))

    def test_a_replayed_start_keeps_the_stored_one_and_a_changed_one_errors(self):
        first = self.start("planning", "p1")
        replay = self.run_cli("start", "--run", "planning", "--attempt", "p1",
                              "--started-at", "2026-12-01T10:00:00+01:00")
        self.assertEqual(replay, first)
        for changed in (["--run", "implementation", "--started-at", STARTED],
                        ["--run", "planning", "--started-at", "2026-12-01T09:00:01Z"],
                        ["--run", "planning", "--started-at", STARTED, "--thread", "https://t3.example/other"],
                        ["--run", "planning", "--started-at", STARTED, "--workflow", "standard"]):
            with self.subTest(changed=changed):
                self.assertEqual(self.run_cli("start", "--attempt", "p1", *changed, code=2)["error"],
                                 "conflicting Workflow event attempt:p1")
        self.assertEqual(self.stored()["events"], {"attempt:p1": first})
        threaded = self.start("planning", "p2", "--thread", "https://t3.example/threads/p2")
        self.assertEqual(self.start("planning", "p2", code=2)["error"], "conflicting Workflow event attempt:p2")
        self.assertEqual(self.stored()["events"]["attempt:p2"], threaded)

    def test_a_retry_is_a_separate_attempt_on_the_same_ticket(self):
        self.decide()
        self.run_cli("finish", "--attempt", "p1", "--finished-at", "2026-12-01T09:30:00Z", "--outcome", "blocked")
        self.assertEqual(self.run_cli("decide", "--attempt", "p1", code=2)["error"],
                         "attempt p1 is not an unfinished planning Run")
        self.decide(attempt="p2")
        events = self.stored()["events"]
        self.assertEqual(sorted(key for key in events if key.startswith(("attempt:", "finish:"))),
                         ["attempt:p1", "attempt:p2", "finish:p1"])
        self.assertEqual(events["finish:p1"]["outcome"], "blocked")
        self.assertNotIn("finish:p2", events)

    def test_finish_requires_the_start_and_a_replay_keeps_the_stored_finish(self):
        finish = ["finish", "--attempt", "i1", "--finished-at", "2026-12-01T11:00:00Z", "--outcome", "succeeded",
                  "--link", "Pull request=https://github.com/acme/widgets/pull/7?tab=checks"]
        self.assertEqual(self.run_cli(*finish, code=2)["error"], "attempt i1 has no recorded Run start")
        self.start("implementation", "i1")
        self.assertEqual(self.run_cli("finish", "--attempt", "i1", "--finished-at", "2026-12-01T08:59:59Z",
                                      "--outcome", "failed", code=2)["error"],
                         "a Run cannot finish before it started")
        first = self.run_cli(*finish)
        self.assertEqual(self.run_cli(*finish), first)
        self.assertEqual(self.run_cli(*finish[:-2], code=2)["error"], "conflicting Workflow event finish:i1")
        self.assertEqual(self.run_cli(*finish[:6], "handoff", code=2)["error"], "conflicting Workflow event finish:i1")
        stored = self.stored()["events"]["finish:i1"]
        self.assertEqual(stored, first)
        self.assertEqual({key: value for key, value in stored.items() if key != "at"},
                         {"kind": "finish", "attempt": "i1", "finished_at": "2026-12-01T11:00:00+00:00",
                          "outcome": "succeeded",
                          "links": [{"title": "Pull request",
                                     "url": "https://github.com/acme/widgets/pull/7?tab=checks"}]})

    def test_runs_keep_the_project_and_workflow_they_started_with(self):
        self.decide()
        self.set_workflow(None)
        self.start("implementation", "i1")
        self.start("planning", "p2")
        events = self.stored()["events"]
        self.assertEqual([(events[key]["run"], events[key]["project"], events[key]["workflow"])
                          for key in ("attempt:p1", "attempt:i1", "attempt:p2")],
                         [("planning", PROJECT, "risk-based-review"),
                          ("implementation", PROJECT, "risk-based-review"),
                          ("planning", PROJECT, "standard")])

    def test_run_starts_and_finishes_have_their_own_actions(self):
        self.assertIn("start or finish action",
                      self.run_cli("event", "--kind", "repair", "--event-id", "attempt:x", code=2)["error"])
        self.assertIn("a time zone", self.run_cli("start", "--run", "planning", "--attempt", "p1",
                                                  "--started-at", "2026-12-01T09:00:00", code=2)["error"])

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
        self.decide()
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
            decided = self.decide(tracker=workflow)
            claim = ["--skipped"] if decided["decision"] == "review-skipped" else []
            self.claim(*claim, tracker=workflow)
            self.assertTrue(self.run_cli("publish", *options, tracker=workflow)["allowed"])
            self.assertTrue(self.run_cli("complete", *options, tracker=workflow)["allowed"])
            self.assertTrue(self.run_cli("promote", "--head", head, "--ci", str(self.root / "ci.json"),
                                         tracker=workflow)["allowed"])
        skipped = ready.evaluate("auto", {"decision": "review-skipped"}, verification, checks,
                                 diff_review=review_record)
        self.assertFalse(skipped["ready"])
        self.assertTrue(any("skipped the Council round" in reason for reason in skipped["reasons"]))

    def publish(self, attempt, value, code=0):
        path = self.root / f"receipt-{attempt}.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return self.run_cli("usage", "--attempt", attempt, "--file", str(path), code=code)

    def test_a_receipt_needs_its_start_and_replacing_it_never_touches_another_attempt(self):
        self.assertEqual(self.publish("p1", receipt(), code=2)["error"], "attempt p1 has no recorded Run start")
        self.start("planning", "p1")
        self.set_workflow(None)
        self.start("planning", "p2")
        self.publish("p1", {**receipt(), "prompt": "the Plan text"})
        self.publish("p2", receipt(fresh=5))
        self.publish("p1", receipt(fresh=7, expected=["run"]))
        attempts = self.stored(wg.USAGE)["attempts"]
        self.assertEqual(attempts["p1"], {"workflow": "risk-based-review", **stored_receipt(fresh=7, expected=["run"])})
        self.assertEqual(attempts["p2"], {"workflow": "standard", **stored_receipt(fresh=5)})

    def test_a_failed_collection_publishes_a_whole_run_gap(self):
        self.start("implementation", "i1")
        self.run_cli("usage", "--attempt", "i1", "--collection-failed", "--expected-stage", "implementation",
                     "--expected-stage", "diff review 0 requirements")
        self.assertEqual(self.stored(wg.USAGE)["attempts"]["i1"],
                         {"workflow": "risk-based-review", "provider": "claude",
                          "expected": ["implementation", "diff review 0 requirements"], "sessions": [],
                          "missing": ["Claude collection failed"],
                          "gaps": [{"stage": None, "reason": "Claude collection failed"}]})

    def test_a_malformed_receipt_is_refused(self):
        self.start("planning", "p1")
        good = receipt()
        turn = good["sessions"][0]["turns"][0]
        for bad in ({key: value for key, value in good.items() if key != "expected"},
                    {**good, "provider": "codex"},
                    {**good, "gaps": [{"stage": "", "reason": "x"}]},
                    {**good, "sessions": [{**good["sessions"][0], "turns": [{**turn, "output": -1}]}]},
                    {**good, "sessions": [{**good["sessions"][0], "turns": [{**turn, "fresh": 1.5}]}]}):
            with self.subTest(bad=bad):
                self.assertEqual(self.publish("p1", bad, code=2)["error"], "invalid Claude usage receipt")
        self.assertIsNone(self.stored(wg.USAGE))

    def test_the_collector_receipt_publishes_its_turns_and_gaps(self):
        import test_usage
        import usage

        claude, work = self.root / "claude", str(self.work.resolve())
        test_usage.claude_transcript(claude / "p" / "plan.jsonl", f"Factory usage stage: plan 1\nattempt p1 in {work}",
                                     "2026-12-01T09:05:00Z", [(30, 10, 60, 20)], mention=work)
        path = self.root / "collected.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(usage.main([str(self.work), "--since", STARTED, "--until", "2026-12-01T10:00:00Z",
                                         "--claude-receipt", str(path), "--run-marker", "p1",
                                         "--claude-root", str(claude), "--expected-stage", "run",
                                         "--expected-stage", "plan 1",
                                         "--unmeasured-stage", "plan review 0 requirements"]), 0)
        self.start("planning", "p1")
        self.run_cli("usage", "--attempt", "p1", "--file", str(path))
        stored = self.stored(wg.USAGE)["attempts"]["p1"]
        self.assertEqual(stored["expected"], ["run", "plan 1", "plan review 0 requirements"])
        self.assertEqual([turn for session in stored["sessions"] for turn in session["turns"]],
                         [{"id": "m0", "at": "2026-12-01T09:05:00+00:00",
                           "fresh": 30, "cache_read": 60, "cache_write": 10, "output": 20}])
        self.assertEqual(stored["gaps"], [{"stage": "plan review 0 requirements", "reason": "provider not measured"},
                                          {"stage": "run", "reason": "transcript missing"}])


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

    def test_reads_run_starts_finishes_and_structured_receipts(self):
        started = wg.timestamp("2026-12-01T12:00:00Z")
        later = lambda hours: (started + timedelta(hours=hours)).isoformat()
        record = {"workflow": "standard", "events": {
            "attempt:p1": {"kind": "attempt", "at": later(1), "started_at": later(0), "run": "planning",
                           "project": PROJECT, "workflow": "standard"},
            "finish:p1": {"kind": "finish", "attempt": "p1", "at": later(2), "finished_at": later(2),
                          "outcome": "succeeded"},
            "complete:head": {"kind": "complete", "at": later(3)}}}
        usage = {"attempts": {"p1": {"workflow": "standard", **stored_receipt()}}}
        group = workflow_report.report([{"ticket": "ALV-1", "project": PROJECT, "record": record, "usage": usage}],
                                       started + timedelta(days=1))["groups"][f"standard · {PROJECT}"]
        self.assertEqual((group["completed"], group["median_seconds_to_complete"]), (1, 3 * 3600))
        self.assertEqual(group["tokens"], {"fresh": 30, "cache_write": 10, "cache_read": 60, "output": 20})
        self.assertEqual(group["missing"], ["ALV-1: Claude run transcript is missing"])


if __name__ == "__main__":
    unittest.main()
