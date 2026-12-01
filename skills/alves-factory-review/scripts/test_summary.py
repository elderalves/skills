"""Run with: python -m unittest discover -s <this-dir> -p test_summary.py."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import summary


def issue(criterion, problem, minor=False, **extra):
    return {"criterion": criterion, "problem": problem, "evidence": f"evidence for {problem}",
            "fix": f"fix for {problem}", "minor": minor, **extra}


def decision(**fields):
    record = {
        "decision": "revise", "rule": "open-issues",
        "reasons": ["Plan score 93.3, lowest 92.6, spread 1.6", "requirements voted revise"],
        "revision": 0, "plan_score": 93.3, "lowest": 92.6, "spread": 1.6,
        "reviews": [
            {"reviewer": "requirements", "provider_instance": "codex", "model": "gpt-6.2-sol",
             "verdict": "revise", "score": 94.2},
            {"reviewer": "architecture", "provider_instance": "claudeAgent", "model": "claude-opus-5-5",
             "verdict": "approve", "score": 93.2},
        ],
        "blockers": [], "issues": [], "risk_flags": [], "risk_flag_tiers": {},
    }
    record.update(fields)
    return record


class Render(unittest.TestCase):
    def test_score_table_and_decision(self):
        text = summary.render(decision())
        self.assertIn("| requirements | gpt-6.2-sol (codex) | 94.2 | revise |", text)
        self.assertIn("**Plan score** 93.3 · **lowest** 92.6 · **spread** 1.6", text)
        self.assertIn("**Gate decision: revise** (rule `open-issues`)", text)
        self.assertIn("- requirements voted revise", text)
        self.assertIn("**Blockers:** none.", text)
        self.assertIn("**Failed reviewers:** none.", text)

    def test_issues_group_by_criterion_with_major_first(self):
        text = summary.render(decision(issues=[
            {"reviewer": "architecture", "issue": issue("grounding", "minor path", minor=True)},
            {"reviewer": "requirements", "issue": issue("testing", "missing check")},
            {"reviewer": "architecture", "issue": issue("testing", "small assertion", minor=True)},
        ]))
        major = text.index("_testing (major)_")
        self.assertLess(major, text.index("_grounding (minor)_"))
        self.assertLess(major, text.index("_testing (minor)_"))
        self.assertIn("- **requirements:** missing check _Evidence:_ evidence for missing check "
                      "_Fix:_ fix for missing check", text)

    def test_untouched_issues_are_noted_but_not_blocking(self):
        text = summary.render(decision(issues=[
            {"reviewer": "architecture", "issue": issue("feasibility", "old text", scope="untouched")},
            {"reviewer": "architecture", "issue": issue("feasibility", "new text", scope="delta")},
        ]))
        self.assertIn("**Noted, not blocking**", text)
        self.assertLess(text.index("new text"), text.index("**Noted, not blocking**"))
        self.assertGreater(text.index("old text"), text.index("**Noted, not blocking**"))

    def test_blockers_are_numbered_questions(self):
        text = summary.render(decision(decision="escalate", rule="blockers", blockers=[
            {"reviewer": "requirements",
             "blocker": {"question": "Show an error or retry?", "why_owner": "product choice",
                         "evidence": "ticket says nothing"}},
        ]))
        self.assertIn("1. **Show an error or retry?** (requirements) Why the owner: product choice. "
                      "Evidence: ticket says nothing", text)

    def test_risk_flags_name_their_tier_and_acceptance(self):
        text = summary.render(decision(risk_flags=["auth", "dependency"],
                                       risk_flag_tiers={"auth": "strict", "dependency": "strict"},
                                       accepted_flags=["auth"]))
        self.assertIn("**Risk flags:** `auth` (strict, accepted by the owner), `dependency` (strict)", text)

    def test_failed_reviewers_are_listed(self):
        text = summary.render(decision(), failed={"testing-risk": "no file after two dispatches"})
        self.assertIn("- testing-risk: no file after two dispatches", text)


class Cli(unittest.TestCase):
    def test_writes_summary_next_to_decision(self):
        with tempfile.TemporaryDirectory() as work:
            round_dir = Path(work)
            (round_dir / "decision.json").write_text(json.dumps(decision()), encoding="utf-8")
            with redirect_stdout(io.StringIO()) as out:
                code = summary.main([str(round_dir), "--failed", "testing-risk=timed out"])
            self.assertEqual(code, 0)
            written = (round_dir / "summary.md").read_text(encoding="utf-8")
            self.assertIn("- testing-risk: timed out", written)
            self.assertEqual(out.getvalue().strip(), str(round_dir / "summary.md"))

    def test_missing_decision_exits_2(self):
        with tempfile.TemporaryDirectory() as work:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(summary.main([work]), 2)


if __name__ == "__main__":
    unittest.main()
