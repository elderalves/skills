from pathlib import Path
import tempfile
import unittest

import audit
import notion_feedback
from test_audit import fixture


class FeedbackCoverage(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "run"
        self.record = fixture(self.root)
        self.fid = self.record["report"]["findings"][0]["id"]
        self.thread = "discussion://page/block/thread"
        self.page = {"text": f'<span discussion-urls="{self.thread}">{self.fid}</span>'}

    def response(self, comments, count=1, suggested="available"):
        return {"suggested_edits_status": suggested, "text":
                f'<discussions total-count="1" shown-count="1"><discussion id="{self.thread}" '
                f'total-comment-count="{count}" comment-count="1" context="inline" resolved="false">{comments}</discussion></discussions>'}

    def test_paginated_replies_are_complete_only_when_every_comment_was_read(self):
        newest = self.response('<comment id="c2">Latest reply</comment>', count=2)
        result = notion_feedback.normalize(self.root, [newest], self.page)
        self.assertFalse(result["complete"])
        older = self.response('<comment id="c1">Original comment</comment>', count=2)
        result = notion_feedback.normalize(self.root, [newest, older], self.page)
        self.assertTrue(result["complete"])
        self.assertEqual({c["finding_id"] for c in result["comments"]}, {self.fid})

    def test_omitted_discussion_gap_clears_after_its_response_is_read(self):
        omitted = {"text": f'<discussions total-count="1" shown-count="0"><omitted-discussion id="{self.thread}"/></discussions>'}
        full = self.response('<comment id="c1">Check label</comment>')
        result = notion_feedback.normalize(self.root, [omitted, full], self.page)
        self.assertTrue(result["complete"])

    def test_suggested_edit_permission_gap_is_visible(self):
        result = notion_feedback.normalize(self.root, [self.response(
            '<comment id="c1">Check label</comment>', suggested="upgrade_required")], self.page)
        self.assertFalse(result["complete"])
        self.assertIn("upgrade_required", result["gaps"][0])

    def test_error_xml_cannot_be_mistaken_for_complete_empty_feedback(self):
        result = notion_feedback.normalize(self.root, [{"text": "<error>Permission denied</error>"}], self.page)
        self.assertFalse(result["complete"])
        self.assertTrue(result["gaps"])

    def test_saved_block_mapping_survives_a_renamed_heading(self):
        audit.write(self.root / "publication.json", {"finding_mappings": {self.fid: {"block_id": "block"}}})
        result = notion_feedback.normalize(self.root, [self.response('<comment id="c1">Keep layout</comment>')],
                                            {"text": "A renamed finding heading"})
        self.assertEqual(result["comments"][0]["finding_id"], self.fid)

    def test_unmapped_inline_comment_remains_a_visible_coverage_gap(self):
        result = notion_feedback.normalize(self.root, [self.response('<comment id="c1">Keep layout</comment>')],
                                            {"text": "A renamed finding heading"})
        self.assertFalse(result["complete"])
        self.assertIn("cannot be mapped", result["gaps"][0])
