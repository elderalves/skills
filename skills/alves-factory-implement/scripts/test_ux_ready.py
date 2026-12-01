import unittest

import ready
from test_ready import DECISION, GREEN, CLEAN, verification


class ScopedUXAcceptance(unittest.TestCase):
    def evaluate(self, acceptance=None, head="new-head"):
        verify = verification(evidence={"required": False, "missing": []})
        if acceptance is not None:
            verify["ux_acceptance"] = acceptance
        return ready.evaluate("auto", DECISION, verify, GREEN, diff_review=CLEAN,
                              ux_contract={"audit_id": "audit1", "criteria": [{"id": "save"}]}, head=head)

    def passed(self):
        return {"result": "pass", "audit_id": "audit1", "build": "new-head",
                "reviewers_complete": True, "source_verified": True,
                "criteria": [{"id": "save", "status": "met"}]}

    def test_approved_ux_scope_cannot_omit_acceptance(self):
        self.assertFalse(self.evaluate()["ready"])

    def test_verified_criteria_for_current_head_can_promote(self):
        self.assertTrue(self.evaluate(self.passed())["ready"])

    def test_a_fix_after_revalidation_invalidates_old_acceptance(self):
        self.assertFalse(self.evaluate(self.passed(), head="later-fix")["ready"])

    def test_claimed_pass_without_complete_criteria_cannot_promote(self):
        passed = self.passed()
        passed["criteria"] = []
        self.assertFalse(self.evaluate(passed)["ready"])

    def test_unverified_review_or_wrong_audit_cannot_promote(self):
        for key, value in (("reviewers_complete", False), ("audit_id", "other"), ("result", "unverified")):
            passed = self.passed()
            passed[key] = value
            self.assertFalse(self.evaluate(passed)["ready"])
