"""Run with: python -m unittest discover -s <this-dir> -p test_coverage.py."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coverage
import workflow_gate

PROJECT = "Factory: Solo Dev"
PLANNING = "https://linear.app/alves/issue/ALV-150#planning"
IMPLEMENTATION = "https://linear.app/alves/issue/ALV-151#implementation"


class Coverage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tracker = Path(temp.name)

    def run_cli(self, action, *args, code=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.object(coverage.linear, "Linear", side_effect=AssertionError("no live call")),
              contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr)):
            result = coverage.main([action, "--project", PROJECT, "--dry-tracker", str(self.tracker), *args])
        self.assertEqual(result, code, stderr.getvalue())
        return json.loads(stdout.getvalue()) if code == 0 else json.loads(stderr.getvalue())["error"]

    def stored(self):
        """What a reader retrieves from the project's Token coverage document."""
        source = workflow_gate.DryTracker(self.tracker, PROJECT).get_project_doc(PROJECT, coverage.TITLE)
        return json.loads(source["content"]) if source else None

    def qualify(self, *evidence, cutoff="2026-12-05T00:00:00Z", code=0):
        links = [part for link in evidence for part in ("--evidence", link)]
        return self.run_cli("qualify", "--workflow", "standard", "--cutoff", cutoff, *links, code=code)

    def test_an_unqualified_project_has_no_document(self):
        self.assertEqual(self.run_cli("show"), {"workflows": {}})
        self.assertIsNone(self.stored())

    def test_qualifying_records_the_cutoff_and_evidence_and_a_replay_changes_nothing(self):
        self.qualify(PLANNING)
        self.qualify(PLANNING, IMPLEMENTATION, cutoff="2026-12-05T01:00:00+01:00")
        self.assertEqual(self.stored(), {"workflows": {"standard": {
            "cutoff": "2026-12-05T00:00:00+00:00", "evidence": [PLANNING, IMPLEMENTATION], "suspended": []}}})
        self.assertEqual(self.qualify(IMPLEMENTATION, cutoff="2026-12-06T00:00:00Z", code=2),
                         "standard is already qualified from 2026-12-05T00:00:00+00:00")
        self.assertEqual(self.qualify("ALV-150", code=2), "each piece of evidence is a link")
        self.assertEqual(self.stored()["workflows"]["standard"]["evidence"], [PLANNING, IMPLEMENTATION])
        self.assertNotIn("risk-based-review", self.run_cli("show")["workflows"])

    def test_a_suspension_opens_and_closes_once(self):
        suspend = ["suspend", "--workflow", "standard", "--from", "2026-12-09T00:00:00Z",
                   "--reason", "dispatch without a durable start on ALV-160"]
        self.assertEqual(self.run_cli(*suspend, code=2), "standard is not qualified in this project")
        self.qualify(PLANNING, IMPLEMENTATION)
        self.run_cli(*suspend)
        self.run_cli(*suspend)
        self.assertEqual(self.run_cli("suspend", "--workflow", "standard", "--from", "2026-12-10T00:00:00Z",
                                      "--reason", "another gap", code=2),
                         "standard is already suspended from 2026-12-09T00:00:00+00:00")
        self.assertEqual(self.run_cli("resume", "--workflow", "standard", "--to", "2026-12-08T00:00:00Z", code=2),
                         "a suspension cannot end before it starts")
        self.run_cli("resume", "--workflow", "standard", "--to", "2026-12-11T00:00:00Z")
        self.run_cli("resume", "--workflow", "standard", "--to", "2026-12-11T00:00:00Z")
        self.run_cli(*suspend)
        self.assertEqual(self.run_cli("resume", "--workflow", "standard", "--to", "2026-12-12T00:00:00Z", code=2),
                         "standard has no open suspension")
        self.assertEqual(self.stored()["workflows"]["standard"]["suspended"],
                         [{"from": "2026-12-09T00:00:00+00:00", "to": "2026-12-11T00:00:00+00:00",
                           "reason": "dispatch without a durable start on ALV-160"}])
        self.run_cli("suspend", "--workflow", "standard", "--from", "2026-12-20T00:00:00Z", "--reason", "second gap")
        self.assertEqual(self.stored()["workflows"]["standard"]["suspended"][1],
                         {"from": "2026-12-20T00:00:00+00:00", "to": None, "reason": "second gap"})


if __name__ == "__main__":
    unittest.main()
