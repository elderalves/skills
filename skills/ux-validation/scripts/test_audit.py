import copy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from PIL import Image

import audit
import publication
import render_evidence


def report():
    return {
        "format_version": 2,
        "scope": {"url": "http://localhost:8000", "section": "Profile", "user": "Member",
                  "task": "Change display name"},
        "outcome": {"status": "completed", "observation": "New name is shown"},
        "coverage": {"gaps": [], "reviewers": {lens: {"status": "completed"} for lens in audit.LENSES}},
        "steps": [{"action": "Save name", "observation": "Success appears",
                   "image": {"file": "assets/save.png", "alt": "Save button",
                             "markers": [{"label": "Save action", "x": 55, "y": 60, "finding": 1,
                                          "bounds": {"x": 40, "y": 45, "width": 30, "height": 25}}]}}],
        "findings": [{"title": "Save action is hard to locate", "category": "improvement",
                      "priority": "P2", "what": "Give Save a clear label", "why": "Members search for it",
                      "confidence": "observed", "steps": [1]}],
    }


CONTEXT = {"project": "Demo", "environment": "local", "role": "Member", "build": "abc123",
           "starting_conditions": "Existing test profile", "lead_agent_id": "lead"}
ENTRY = {"organization": "elderalves", "linear_project": "Demo", "ux_audit": {"provider": "notion", "account": "personal", "parent_page": "parent"}}


def fixture(root, count=1, context=None):
    root = Path(root)
    (root / "assets").mkdir(parents=True)
    Image.new("RGB", (640, 400), "white").save(root / "assets/save.png")
    source = report()
    source["findings"] = [{**source["findings"][0], "title": f"Save issue {i}"} for i in range(count)]
    audit.write(root / "report.json", source)
    for lens in audit.LENSES:
        audit.write(root / "reviews" / f"{lens}.json", {
            "agent_id": lens, "status": "completed", "criteria": {"save": "met"}})
    return audit.seal(root / "report.json", context or CONTEXT)


class AuditBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run"
        self.record = fixture(self.root)

    def test_sealing_retry_preserves_identity_and_marker_association(self):
        again = audit.seal(self.root / "report.json", CONTEXT)
        self.assertEqual(self.record["run_id"], again["run_id"])
        fid = again["report"]["findings"][0]["id"]
        self.assertEqual(again["report"]["steps"][0]["image"]["markers"][0]["finding_id"], fid)

    def test_changed_originals_cannot_be_published(self):
        (self.root / "assets/save.png").write_bytes(b"different screenshot")
        with self.assertRaisesRegex(ValueError, "original evidence changed"):
            publication.prepare(self.root, ENTRY)

    def test_another_project_destination_is_rejected_before_publication(self):
        entry = {**ENTRY, "linear_project": "Different project"}
        with self.assertRaisesRegex(ValueError, "configured project"):
            publication.prepare(self.root, entry)
        self.assertFalse((self.root / "publication.json").exists())

    def test_changed_assessment_requires_revision(self):
        source = audit.read(self.root / "report.json")
        source["findings"][0]["priority"] = "P3"
        audit.write(self.root / "report.json", source)
        with self.assertRaisesRegex(ValueError, "original report changed"):
            audit.load(self.root)

    def test_feedback_disappearance_preserves_previously_read_comment(self):
        incoming = {"complete": True, "gaps": [], "comments": [{"id": "c1", "body": "Keep this layout"}]}
        audit.feedback(self.root, incoming)
        repeated = audit.feedback(self.root, incoming)
        self.assertEqual(len(list((self.root / "history/feedback").glob("*.json"))), 1)
        partial = audit.feedback(self.root, {"complete": False, "gaps": ["No page access"], "comments": []})
        self.assertEqual(partial["comments"], repeated["comments"])
        self.assertFalse(partial["complete"])

    def test_reverting_a_comment_preserves_the_actual_latest_body(self):
        for body in ("A", "B", "A"):
            state = audit.feedback(self.root, {"complete": True, "gaps": [],
                                               "comments": [{"id": "c1", "body": body}]})
        self.assertEqual(state["comments"][0]["body"], "A")
        (self.root / "feedback.json").unlink()
        state = audit.feedback(self.root, {"complete": False, "gaps": ["Lost access"], "comments": []})
        self.assertEqual(state["comments"][0]["body"], "A")

    def test_archive_can_recover_without_original_directory(self):
        render_evidence.render(self.root)
        fid = self.record["report"]["findings"][0]["id"]
        revision = {"reason": "User clarified impact", "changes": [{"finding_id": fid,
                     "assessment": {"priority": "P3"}}]}
        audit.revise(self.root, revision)
        package = Path(self.temp.name) / "audit.zip"
        receipt = audit.archive(self.root, package)
        recovered = Path(self.temp.name) / "recovered"
        result = audit.recover(package, recovered, receipt["sha256"])
        self.assertEqual(result, self.record)
        self.assertTrue((recovered / "derived/step-001-annotated.png").exists())
        self.assertEqual(len(list((recovered / "history/assessments").glob("*.json"))), 1)

    def test_archive_path_traversal_is_rejected_before_extraction(self):
        path = Path(self.temp.name) / "bad.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("../outside.txt", "bad")
        with self.assertRaisesRegex(ValueError, "unsafe"):
            audit.recover(path, Path(self.temp.name) / "out")

    def test_annotations_and_crops_preserve_original(self):
        original = (self.root / "assets/save.png").read_bytes()
        result = render_evidence.render(self.root)["step-001"]
        self.assertEqual((self.root / "assets/save.png").read_bytes(), original)
        self.assertNotEqual((self.root / result["annotated"]).read_bytes(), original)
        with Image.open(self.root / result["details"][0]["file"]) as crop:
            self.assertLess(crop.width, 640)
            self.assertLess(crop.height, 400)
        with Image.open(self.root / result["annotated"]) as annotated:
            self.assertEqual(annotated.getpixel((352, 240)), (255, 255, 255))

    def test_archive_bytes_are_stable_on_retry(self):
        first = audit.archive(self.root, Path(self.temp.name) / "first.zip")
        second = audit.archive(self.root, Path(self.temp.name) / "second.zip")
        self.assertEqual(first["sha256"], second["sha256"])

    def acceptance(self, **changes):
        observations = {"run_id": self.record["run_id"], "comparable": True,
                        "criteria": {"save": {"status": "met", "steps": ["step-001"],
                                               "observation": "Save has a clear visible label"}}}
        observations.update(changes)
        return audit.acceptance(self.root, {"audit_id": self.record["audit_id"],
                                           "source_run_id": self.record["run_id"],
                                           "criteria": [{"id": "save", "finding_ids": [self.record['report']['findings'][0]['id']]}]}, observations)

    def test_acceptance_requires_reviewer_agreement_and_actual_criterion_evidence(self):
        self.assertEqual(self.acceptance()["result"], "pass")
        self.assertEqual(self.acceptance(criteria={})["result"], "unverified")
        self.assertEqual(self.acceptance(comparable=False)["result"], "unverified")
        with self.assertRaisesRegex(ValueError, "one fix"):
            self.acceptance(fix_attempts=2)

    def test_completed_task_does_not_prove_acceptance(self):
        result = self.acceptance(criteria={"save": {"status": "unmet", "steps": ["step-001"],
                                                   "observation": "Save is still unlabeled"}})
        # Reviewers judged met; disagreement makes the criterion unverified.
        self.assertEqual(result["result"], "unverified")

    def test_revalidation_records_source_finding_disposition(self):
        fid = self.record["report"]["findings"][0]["id"]
        contract = {"audit_id": self.record["audit_id"], "source_run_id": self.record["run_id"],
                    "criteria": [{"id": "save", "finding_ids": [fid]}]}
        result = audit.acceptance(self.root, contract, {"run_id": self.record["run_id"],
            "comparable": True, "criteria": {"save": {"status": "met", "steps": ["step-001"],
                                                        "observation": "Save has a clear label"}}})
        self.assertEqual(result["addressed_findings"], [fid])
        self.assertEqual(result["remaining_findings"], [])

    def test_revalidation_cannot_pass_without_recovering_original_evidence(self):
        changed_root = Path(self.temp.name) / "changed"
        changed = fixture(changed_root, context={**CONTEXT, "audit_id": self.record["audit_id"],
                                               "previous_run_id": self.record["run_id"]})
        contract = {"audit_id": self.record["audit_id"], "source_run_id": self.record["run_id"],
                    "criteria": [{"id": "save", "finding_ids": [self.record["report"]["findings"][0]["id"]]}]}
        obs = {"run_id": changed["run_id"], "comparable": True,
               "criteria": {"save": {"status": "met", "steps": ["step-001"], "observation": "Save works"}}}
        self.assertEqual(audit.acceptance(changed_root, contract, obs)["result"], "unverified")
        self.assertEqual(audit.acceptance(changed_root, contract, obs, self.root)["result"], "pass")

    def test_absent_finding_returns_freshness_to_owner(self):
        check = {"finding_id": self.record["report"]["findings"][0]["id"], "status": "absent",
                 "steps": ["step-001"], "observation": "Could not reproduce this issue"}
        self.assertEqual(audit.freshness(self.root, self.root, [check])["status"], "needs-owner")

    def test_publication_retry_does_not_invent_another_page(self):
        render_evidence.render(self.root)
        self.assertEqual(publication.prepare(self.root, ENTRY)["next"], "lookup-before-create")
        publication.intent(self.root)
        self.assertEqual(publication.prepare(self.root, ENTRY)["next"], "recover-page")
        publication.record_page(self.root, "p1", "https://notion.so/p1")
        self.assertEqual(publication.prepare(self.root, ENTRY)["next"], "resume")
        with self.assertRaisesRegex(ValueError, "different publication"):
            publication.record_page(self.root, "p2", "https://notion.so/p2")

    def test_publication_cannot_be_complete_without_downloaded_package(self):
        render_evidence.render(self.root)
        plan = publication.prepare(self.root, ENTRY)
        publication.record_page(self.root, "p1", "https://notion.so/p1")
        package = Path(self.temp.name) / "audit.zip"
        receipt = audit.archive(self.root, package)
        mappings = {self.record["report"]["findings"][0]["id"]: {"url": "https://notion.so/p1#finding1"}}
        content = publication.markdown(plan["sections"])
        with self.assertRaisesRegex(ValueError, "missing evidence"):
            publication.verify(self.root, content, package, receipt, mappings)
        for asset in plan["assets"]:
            reference = "notion-file-block://page/" + asset["filename"]
            publication.record_upload(self.root, asset["file"], f'<image source="{reference}" />',
                                      (self.root / asset["file"]).read_bytes())
        state = audit.read(self.root / "publication.json")
        navigation = {**mappings, "step-001": {"url": "https://notion.so/p1#step1"}}
        publication.record_navigation(self.root, navigation)
        content = publication.markdown(plan["sections"], state["uploads"], navigation)
        receipt.update(provider="notion", page_id="p1", reference="notion-file-block://page/package")
        content += '\n<file source="notion-file-block://page/package" />'
        self.assertEqual(publication.verify(self.root, content, package, receipt, mappings)["status"], "complete")
        with self.assertRaisesRegex(ValueError, "missing native report text"):
            publication.verify(self.root, self.record["run_id"] + " " + " ".join(mappings), package, receipt, mappings)


if __name__ == "__main__":
    unittest.main()
