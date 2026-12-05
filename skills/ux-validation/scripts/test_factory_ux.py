import copy
from pathlib import Path
import tempfile
import unittest

import audit
import factory_ux
from test_audit import fixture, CONTEXT


class FakeLinear:
    def __init__(self):
        self.tickets = []
        self.docs = {}
        self.fail_after_create = False

    def list_all(self, team, project):
        return copy.deepcopy(self.tickets)

    def create(self, team, title, **fields):
        ref = f"ALV-{len(self.tickets) + 1}"
        ticket = {"identifier": ref, "url": "https://linear.app/test/" + ref,
                  "title": title, "description": fields.get("description", ""),
                  "state": fields.get("state"), "labels": fields.get("labels", [])}
        self.tickets.append(ticket)
        if self.fail_after_create:
            self.fail_after_create = False
            raise factory_ux.linear_mod.LinearError("read-back failed after creation")
        return ticket

    def issue(self, ref):
        return next(t for t in self.tickets if t["identifier"] == ref)

    def put_doc(self, ref, title, content):
        self.docs[(ref, title)] = content

    def get_doc(self, ref, title):
        if (ref, title) not in self.docs:
            raise factory_ux.linear_mod.LinearError(f"{ref} has no document titled {title!r}")
        return {"content": self.docs[(ref, title)]}


class CandidateBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run"
        self.record = fixture(self.root, count=5)
        self.linear = FakeLinear()
        self.entry = {"organization": "elderalves", "linear_project": "Demo"}
        factory_ux.begin(self.root, self.entry, "Alves", self.linear)
        self.work = Path(self.temp.name) / "request"
        scorer = {"providerInstanceId": "reviewer", "model": "independent"}
        policy = factory_ux.discovery.read_json(factory_ux.discovery.DEFAULT_POLICY)
        audit.write(self.work / "prepare.json", {"team": "Alves", "linear_project": "Demo",
            "room": 3, "max_candidates": 5, "scorer": scorer, "policy": policy,
            "ux": {"run_id": self.record["run_id"], "request_id": "request-one"}})
        candidates = []
        for i, finding in enumerate(self.record["report"]["findings"]):
            item = {"id": f"c{i}", "title": f"Fix issue {i}", "problem": "Save is hard to locate",
                    "why": "Members cannot finish reliably", "acceptance_criteria": ["Save is labeled"],
                    "evidence": ["Walkthrough step 1"], "closest": {"identifier": None, "why_different": "No match"},
                    "regression_of": None, "finding_ids": [finding["id"]], "requires_feedback": False}
            candidates.append(item)
            audit.write(self.work / "scores" / f"c{i}.json", {"title": item["title"], "seat": scorer,
                "effort": "S", "scores": {c: 8 for c in factory_ux.discovery.CRITERIA},
                "rationale": {c: "Grounded in the walkthrough" for c in factory_ux.discovery.CRITERIA}})
        audit.write(self.work / "candidates.json", candidates)

    def test_audit_retry_reuses_record_and_does_not_consume_candidate_capacity(self):
        factory_ux.begin(self.root, self.entry, "Alves", self.linear)
        self.assertEqual(len(self.linear.tickets), 1)
        self.assertEqual(factory_ux.discovery.open_backlog(self.linear.tickets), 0)

    def test_syncing_older_report_does_not_replace_newer_run_pointer(self):
        changed = Path(self.temp.name) / "changed"
        record = fixture(changed, context={**CONTEXT, "audit_id": self.record["audit_id"],
                                          "previous_run_id": self.record["run_id"]})
        factory_ux.begin(changed, self.entry, "Alves", self.linear)
        factory_ux.sync(self.root, self.linear)
        latest = factory_ux.parse_document(self.linear.docs[("ALV-1", "Audit manifest")])
        self.assertEqual(latest["run_id"], record["run_id"])
        self.assertIn(("ALV-1", "Audit run " + self.record["run_id"]), self.linear.docs)

    def test_request_identity_survives_audit_create_readback_failure(self):
        root = Path(self.temp.name) / "requested"
        linear = FakeLinear()
        linear.fail_after_create = True
        scope = self.record["report"]["scope"]
        with self.assertRaises(factory_ux.linear_mod.LinearError):
            factory_ux.start(root, scope, self.record["context"], self.entry, "Alves", linear)
        first = audit.read(root / "context.json")
        second = factory_ux.start(root, scope, self.record["context"], self.entry, "Alves", linear)
        self.assertEqual(first, second["context"])
        self.assertEqual(len(linear.tickets), 1)

    def test_repeated_candidate_request_never_exceeds_three_created_tickets(self):
        first = factory_ux.file_candidates(self.root, self.work, self.linear)
        second = factory_ux.file_candidates(self.root, self.work, self.linear)
        self.assertEqual(first, second)
        self.assertEqual(len(self.linear.tickets), 4)
        self.assertEqual(factory_ux.discovery.open_backlog(self.linear.tickets), 3)

    def test_private_ux_provenance_survives_public_ticket_text_extraction(self):
        filed = factory_ux.file_candidates(self.root, self.work, self.linear)
        ticket = self.linear.issue(filed[0]["identifier"])
        public = ticket["description"].split(factory_ux.discovery.NOTES_HEADING, 1)[0]
        self.assertNotIn("UX-CANDIDATE", public)
        source = factory_ux.export_source(ticket["identifier"], self.work / "ux-source.json", self.linear)
        self.assertTrue(source["required"])
        self.assertEqual(source["source"]["run_id"], self.record["run_id"])
        self.assertEqual(source["finding_ids"], filed[0]["finding_ids"])

    def test_create_readback_failure_is_recovered_from_durable_identity(self):
        self.linear.fail_after_create = True
        with self.assertRaises(factory_ux.linear_mod.LinearError):
            factory_ux.file_candidates(self.root, self.work, self.linear)
        factory_ux.file_candidates(self.root, self.work, self.linear)
        self.assertEqual(len(self.linear.tickets), 4)
        descriptions = [t["description"] for t in self.linear.tickets[1:]]
        self.assertEqual(sum("Fix issue 0" == t["title"] for t in self.linear.tickets), 1)

    def test_missing_feedback_withholds_only_candidates_requiring_it(self):
        items = audit.read(self.work / "candidates.json")
        for item in items:
            item["requires_feedback"] = True
        audit.write(self.work / "candidates.json", items)
        self.assertEqual(factory_ux.file_candidates(self.root, self.work, self.linear), [])

    def test_shared_backlog_capacity_is_checked_again_at_filing(self):
        for i in range(10):
            self.linear.create("Alves", f"Other work {i}", state="Backlog", labels=["discovered"])
        self.assertEqual(factory_ux.file_candidates(self.root, self.work, self.linear), [])
