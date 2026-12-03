import contextlib
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import plan_pilot as pilot
import pilot_report

WIDGET = "src/Widget/style.css"
TICKET = "# RTP-1: Resize widget\n\n## Description\n\nThe widget wraps at 375 pixels.\n"
PROOF = {"widget": "widget", "kind": "presentation", "files": [WIDGET],
         "criteria": ["wraps at 375 pixels"], "checks": ["npm test"], "pattern": "the existing wrapping rule"}
ENV = {"widgets": {"widget": [WIDGET]}, "enabled": False}


def plan(base, path=WIDGET):
    return f"""---
ticket: RTP-1
base_commit: {base}
revision: 0
risk_flags: []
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
    return pilot.git_output(repo, *args).decode().strip()


class Pilot(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.start = pilot.timestamp("2026-12-01T12:00:00Z")
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.base = "b" * 40
        self.work = self.root / "work"
        self.work.mkdir()
        (self.work / "PLAN.md").write_text(plan(self.base), encoding="utf-8")
        (self.work / "ticket.md").write_text(TICKET, encoding="utf-8")
        (self.work / "pilot-evidence.json").write_text(json.dumps(PROOF), encoding="utf-8")
        self.config = self.root / "projects.json"
        self.config.write_text(json.dumps({"linear_team": "Alves", "projects": [
            {"match": "RTP-", "linear_project": pilot.PROJECT, "repo": str(self.repo),
             "upstream": {"type": "jira"}, "plan_review_pilot": ENV},
        ]}), encoding="utf-8")

    def run_cli(self, action, *args, group=None):
        argv = [action, "--ticket", "ALV-1", "--ref", "RTP-1", "--project", pilot.PROJECT,
                "--config", str(self.config), "--work-dir", str(self.work), "--base", self.base]
        if group:
            argv += ["--dry-tracker", str(self.root / group)]
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(pilot, "factory_home", return_value=self.root), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = pilot.main([*argv, *args])
        self.assertEqual(code, 0, stderr.getvalue())
        return json.loads(stdout.getvalue())

    def test_disabled_and_both_dry_paths(self):
        with patch.object(pilot.linear, "Linear", side_effect=AssertionError("no live call")):
            self.assertEqual(self.run_cli("admit")["decision"], "full-review")
            baseline = self.run_cli("admit", "--dry-arm", "baseline", group="baseline")
            self.assertEqual((baseline["decision"], baseline["assignment"]["arm"]), ("full-review", "baseline"))
            skipped = self.run_cli("admit", "--dry-arm", "pilot", group="pilot")
            self.assertEqual(skipped["decision"], "review-skipped")
            self.assertEqual(self.run_cli("claim", "--skipped", group="pilot"), skipped)

    def test_changes_to_each_bound_input_require_full_review(self):
        assigned = self.run_cli("admit", "--dry-arm", "pilot", group="pilot")
        originals = {"PLAN.md": plan(self.base), "ticket.md": TICKET}
        for filename, value in originals.items():
            with self.subTest(filename=filename):
                path = self.work / filename
                path.write_text(value + "\nUpdated independently.\n", encoding="utf-8")
                self.assertEqual(self.run_cli("claim", "--skipped", group="pilot")["decision"], "replan")
                path.write_text(value, encoding="utf-8")
        for arguments in (["--base", "a" * 40], ["--policy", str(self.root / "policy.json")]):
            (self.root / "policy.json").write_text('{"max_revisions":3}', encoding="utf-8")
            self.assertEqual(self.run_cli("claim", "--skipped", *arguments, group="pilot")["decision"], "replan")
        self.assertEqual(self.run_cli("claim", "--skipped", group="pilot"), assigned)

    def test_evidence_and_scope_fail_closed(self):
        self.assertFalse(pilot.admission(ENV, plan(self.base), TICKET, self.base, {}, None)[0])
        self.assertFalse(pilot.admission(ENV, plan(self.base), TICKET, self.base, {}, PROOF, True)[0])
        flagged = plan(self.base).replace("risk_flags: []", "risk_flags: [auth]")
        self.assertFalse(pilot.admission(ENV, flagged, TICKET, self.base, {}, PROOF)[0])
        shared = "src/shared/style.css"
        self.assertFalse(pilot.admission(ENV, plan(self.base, shared), TICKET, self.base, {},
                                        {**PROOF, "files": [shared]})[0])
        self.assertFalse(pilot.repo_path("src/../shared.css"))
        self.assertFalse(pilot.repo_path("src\\\\style.css"))
        self.assertIsNone(pilot.project_settings({"match": "RTP-", "linear_project": "Explore Frontend",
                                                 "plan_review_pilot": ENV}, dry_run=True))
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Fixture")
        git(self.repo, "config", "user.email", "fixture@example.invalid")
        widget = self.repo / WIDGET
        widget.parent.mkdir(parents=True)
        widget.write_text("div {overflow:hidden}\\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "fixture")
        self.base = git(self.repo, "rev-parse", "HEAD")
        path = self.repo / shared
        path.parent.mkdir()
        path.write_text("shared", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "out-of-scope file")
        self.assertEqual(pilot.check_scope(self.repo, self.base, git(self.repo, "rev-parse", "HEAD"), [WIDGET]),
                         [shared])

    def test_serialized_roster_cap_and_retry(self):
        settings = {"id": "fixture", "started_at": self.start.isoformat(), "record_ticket": "roster",
                    "trigger_owner": pilot.socket.gethostname()}
        store = pilot.DryTracker(self.root / "tracker")
        instant = self.start + timedelta(days=1)

        def enroll(index):
            return pilot.enroll(store, settings, f"ALV-{index}", True, instant)

        with patch.object(pilot, "factory_home", return_value=self.root), ThreadPoolExecutor(max_workers=5) as workers:
            self.assertEqual(sum(record is not None for record in workers.map(enroll, range(25))), 20)
            roster = pilot.load_roster(store, settings)
            self.assertEqual({arm: sum(term["arm"] == arm for term in roster["assignments"].values())
                              for arm in pilot.ARMS}, {"baseline": 10, "pilot": 10})
            assigned = next(iter(roster["assignments"]))
            self.assertEqual(pilot.enroll(store, settings, assigned, False, instant)["assignment"],
                             roster["assignments"][assigned])
            reloaded = pilot.DryTracker(self.root / "tracker")
            self.assertEqual(pilot.load_roster(reloaded, settings), roster)
        self.assertIsNone(pilot.assign({"started_at": self.start.isoformat(), "assignments": {}},
                                      "ALV-new", self.start + pilot.DURATION))

    def test_same_commit_and_safety_hold_for_promotion(self):
        self.run_cli("admit", "--dry-arm", "pilot", group="pilot")
        review = self.root / "review.json"
        verification = self.root / "verification.json"
        ci = self.root / "ci.json"
        head = self.base
        review.write_text(json.dumps({"head": head, "result": "clean"}), encoding="utf-8")
        verification.write_text(json.dumps({"head": head, "checks": [{"command": "test", "result": "pass"}]}),
                                encoding="utf-8")
        ci.write_text(json.dumps({"head": head, "checks": [{"bucket": "pass"}]}), encoding="utf-8")
        full = ["--head", head, "--review", str(review), "--verification", str(verification), "--ci", str(ci)]
        self.assertTrue(self.run_cli("complete", *full, group="pilot")["allowed"])
        self.assertFalse(self.run_cli("promote", "--head", "a" * 40, "--ci", str(ci), group="pilot")["allowed"])
        self.assertTrue(self.run_cli("promote", "--head", head, "--ci", str(ci), group="pilot")["allowed"])
        review.write_text(json.dumps({"head": head, "result": "hold", "majors": [{"id": "d" * 64}]}), encoding="utf-8")
        self.assertFalse(self.run_cli("publish", *full, group="pilot")["allowed"])
        self.assertFalse(self.run_cli("promote", "--head", head, "--ci", str(ci), group="pilot")["allowed"])
        self.assertTrue(self.run_cli("adjudicate", "--head", head, group="pilot")["reserved"])
        self.assertFalse(self.run_cli("adjudicate", "--head", head, group="pilot")["reserved"])
        review.write_text(json.dumps({"head": head, "result": "clean", "cleared_exposure": ["e" * 64]}),
                          encoding="utf-8")
        self.assertFalse(self.run_cli("publish", *full, group="pilot")["allowed"])
        review.write_text(json.dumps({"head": head, "result": "clean", "cleared_exposure": ["d" * 64]}),
                          encoding="utf-8")
        self.assertTrue(self.run_cli("publish", *full, group="pilot")["allowed"])

    def test_dry_arms_share_the_diff_gate_completion_and_promotion(self):
        import sys
        impl = pilot.REVIEW_SCRIPTS.parents[1] / "alves-factory-implement" / "scripts"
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
        for arm in pilot.ARMS:
            selected = self.run_cli("admit", "--dry-arm", arm, group=arm)
            claim = ["--skipped"] if selected["decision"] == "review-skipped" else []
            self.run_cli("claim", *claim, group=arm)
            self.assertTrue(self.run_cli("publish", *options, group=arm)["allowed"])
            self.assertTrue(self.run_cli("complete", *options, group=arm)["allowed"])
            self.assertFalse(ready.evaluate("auto", {"decision": "implement"}, verification, checks,
                                            diff_review=review_record, pilot_enrolled=True)["ready"])
            self.assertTrue(self.run_cli("promote", "--head", head, "--ci", str(self.root / "ci.json"),
                                         group=arm)["allowed"])

    def test_replan_only_once_and_pause_routes(self):
        self.run_cli("admit", "--dry-arm", "pilot", group="pilot")
        self.assertEqual(self.run_cli("replan", group="pilot")["decision"], "replan")
        self.assertEqual(self.run_cli("replan", group="pilot")["decision"], "stop")
        self.assertEqual(self.run_cli("admit", group="pilot")["decision"], "full-review")
        store = pilot.DryTracker(self.root / "pilot")
        roster = pilot.document(store, "dry-roster", pilot.ROSTER)
        roster["paused"] = {"at": self.start.isoformat()}
        pilot.put(store, "dry-roster", pilot.ROSTER, roster)
        self.assertEqual(self.run_cli("status", group="pilot")["disposition"], "full-review")
        self.assertEqual(self.run_cli("claim", group="pilot")["decision"], "full-review")
        self.assertEqual(self.run_cli("status", group="pilot")["disposition"], "continue")

    def test_report_deduplicates_and_requires_follow_up(self):
        roster = {"pilot_id": "test", "started_at": self.start.isoformat(), "assignments": {}}
        records, receipts = [], {}
        for index in range(16):
            ref = f"ALV-{index}"
            assignment = pilot.assign(roster, ref, self.start, lambda _: 0)
            at = self.start.isoformat()
            turn = {"id": "turn", "at": at, "fresh": 80 if assignment["arm"] == "pilot" else 100,
                    "cache_write": 0, "cache_read": 0, "output": 0}
            receipt = {"sessions": [{"id": ref, "turns": [turn]}], "missing": []}
            receipts[ref] = {"attempts": {"one": receipt, "duplicate": receipt}}
            records.append({"assignment": assignment, "events": {
                "attempt:one": {"kind": "attempt", "at": at},
                "attempt:duplicate": {"kind": "attempt", "at": at},
                "complete:head": {"kind": "complete", "at": at},
            }})
        early = pilot_report.report(roster, records, self.start + timedelta(days=20), receipts.__getitem__)
        self.assertEqual(early["result"], "inconclusive")
        late = pilot_report.report(roster, records, self.start + timedelta(days=60), receipts.__getitem__)
        self.assertEqual(late["result"], "consider-expansion")
        self.assertEqual(late["groups"]["pilot"]["total_tokens"], 8 * 80)
        receipts["ALV-0"]["attempts"].pop("one")
        self.assertEqual(pilot_report.report(roster, records, self.start + timedelta(days=60),
                                           receipts.__getitem__)["result"], "inconclusive")


if __name__ == "__main__":
    unittest.main()
