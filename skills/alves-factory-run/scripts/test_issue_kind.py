import io
import json
import unittest
from contextlib import redirect_stdout

from issue_kind import AUDIT_LABEL, AUDIT_MARKER, is_audit, require_implementation
import linear
import upstream


class AuditBoundary(unittest.TestCase):
    def test_query_and_list_shapes_both_recognize_audits(self):
        for labels in ([AUDIT_LABEL], {"nodes": [{"name": AUDIT_LABEL}]}):
            issue = {"identifier": "ALV-1", "labels": labels}
            self.assertTrue(is_audit(issue))
            with self.assertRaisesRegex(ValueError, "Audit ticket"):
                require_implementation(issue)

    def test_audit_marker_survives_accidental_label_removal(self):
        self.assertTrue(is_audit({"labels": [], "description": AUDIT_MARKER}))

    def test_ordinary_work_is_unchanged(self):
        issue = {"labels": ["discovered"], "identifier": "ALV-2"}
        self.assertIs(require_implementation(issue), issue)

    def test_get_work_rejects_audit_after_only_a_read(self):
        calls = []
        def transport(query, variables):
            calls.append(query)
            return {"issue": {"identifier": "ALV-3", "labels": {"nodes": [{"name": AUDIT_LABEL}]}}}
        with self.assertRaisesRegex(linear.LinearError, "Audit ticket"):
            linear.Linear(transport).work_issue("ALV-3")
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("query"))

    def test_upstream_lookup_can_exclude_audits_without_hiding_them_from_generic_reads(self):
        issues = [
            {"id": "audit", "createdAt": "2026-01-01", "description": AUDIT_MARKER},
            {"id": "work", "createdAt": "2026-01-02", "labels": []},
        ]
        calls = []
        def transport(query, variables):
            calls.append(query)
            return {"attachmentsForURL": {"nodes": [{"issue": i} for i in issues]}}
        client = linear.Linear(transport)
        for options, expected in (([], ["audit", "work"]), (["--work"], ["work"])):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(linear.main(["find-by-url", "https://example.com/issue", *options], client), 0)
            self.assertEqual([i["id"] for i in json.loads(output.getvalue())], expected)
        self.assertTrue(all(q.startswith("query") and "description" in q and "labels" in q for q in calls))

    def test_upstream_filing_rejects_audit_before_any_remote_action(self):
        class Tracker:
            def require_filing(self):
                pass
            def __getattr__(self, name):
                raise AssertionError(f"unexpected upstream action: {name}")
        class Record:
            def issue(self, ref):
                return {"description": AUDIT_MARKER}
            def __getattr__(self, name):
                raise AssertionError(f"unexpected Linear action: {name}")
        with self.assertRaisesRegex(ValueError, "Audit ticket"):
            upstream.file_discovered(Record(), Tracker(), "ALV-3", "2026-11-29")
