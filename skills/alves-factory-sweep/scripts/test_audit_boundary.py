import unittest
from unittest.mock import patch

import sweep
from issue_kind import AUDIT_LABEL, AUDIT_MARKER


def jira_entry(**fields):
    entry = {"organization": "acme", "linear_project": "Demo", "repo": "/tmp/unused",
             "matches": ["PCS-"], "upstream": {"type": "jira", "site": "example.atlassian.net"}}
    entry.update(fields)
    return entry


class AuditBoundary(unittest.TestCase):
    def test_native_audit_is_not_implementation_in_any_status(self):
        native = {"organization": "acme", "linear_project": "Demo", "repo": "/tmp/unused",
                  "upstream": {"type": "linear"}}
        for state in sweep.SWEPT_STATES:
            ticket = {"identifier": "ALV-1", "state": state, "labels": [AUDIT_LABEL], "attachment_urls": []}
            self.assertIsNone(sweep.ticket_ref(ticket, native))

    def test_audit_in_up_next_team_is_ignored_even_with_upstream_file(self):
        entry = jira_entry(linear_project="Agile Management",
                           upstream={"type": "jira", "site": "x.atlassian.net", "file": {"project_key": "PCS"}})
        ticket = {"identifier": "ALV-1", "state": "Up Next (Team)", "labels": [AUDIT_LABEL], "attachment_urls": []}
        self.assertIsNone(sweep.ticket_ref(ticket, entry))

    def test_prepared_sweep_action_cannot_mutate_ticket_reclassified_as_audit(self):
        class Linear:
            def issue(self, ref):
                return {"state": {"name": "Ready"}, "description": AUDIT_MARKER}
            def comment(self, *args):
                raise AssertionError("audit was mutated")
            def set_state(self, *args):
                raise AssertionError("audit was mutated")
        result = sweep.apply({"actions": [{"kind": "retrigger", "ticket": "ALV-1", "from_status": "Ready",
                                          "to_status": "Ready", "comment": "restart"}]}, Linear())
        self.assertFalse(result[0]["applied"])

    def test_contextual_audit_link_does_not_suppress_upstream_triage(self):
        class Linear:
            def list_issues(self, *args):
                return []
            def find_by_url(self, url):
                return self.linked
        linear = Linear()
        entry = jira_entry()
        with patch.object(sweep, "jira_assigned", return_value=["PCS-1"]), \
                patch.object(sweep, "triage_decision", return_value=None):
            for linked, expected in (([{"description": AUDIT_MARKER}], False),
                                     ([{"description": AUDIT_MARKER}, {"labels": []}], True)):
                linear.linked = linked
                projects, notes = sweep.gather([entry], "Alves", sweep.DEFAULT_LIMITS, linear)
                self.assertEqual(projects[0]["upstream"][0]["has_factory_ticket"], expected)
                self.assertEqual(notes, [])


if __name__ == "__main__":
    unittest.main()
