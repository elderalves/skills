from pathlib import Path
import tempfile
import unittest

from PIL import Image

import audit
import publication
import native_report
import render_evidence
from test_audit import report, CONTEXT, ENTRY


class NativeReportBehavior(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def seal(self, source):
        (self.root / "assets").mkdir(exist_ok=True)
        Image.new("RGB", (640, 400), "white").save(self.root / "assets/save.png")
        audit.write(self.root / "report.json", source)
        for lens in audit.LENSES:
            audit.write(self.root / "reviews" / f"{lens}.json", {"agent_id": lens, "status": "completed"})
        record = audit.seal(self.root / "report.json", CONTEXT)
        render_evidence.render(self.root)
        return record

    def test_outcome_precedes_traceability_and_crop_stays_with_finding(self):
        record = self.seal(report())
        sections = publication.report_sections(self.root)
        output = publication.markdown(sections)
        self.assertLess(output.index("Outcome:"), output.index("Run ID:"))
        self.assertEqual(output.count("Give Save a clear label"), 1)
        finding = next(s for s in native_report.walk_sections(sections) if s["key"] == record["report"]["findings"][0]["id"])
        self.assertTrue(finding["assets"][0].endswith("-detail.png"))
        self.assertIn("What happened: Success appears", finding["text"])
        self.assertIn('<toggle heading="h1">Walkthrough', output)
        self.assertIn('<toggle heading="h2">Run information', output)
        self.assertNotIn("<toggle heading=\"h3\">", output)

    def test_mixed_groups_keep_source_order_for_equal_priorities_and_limit_summary(self):
        source = report()
        base = source["findings"][0]
        source["findings"] = [{**base, "title": f"Finding {i}", "category": category, **({"priority": "P1"} if category in {"fix", "improvement"} else {})}
                              for i, category in enumerate(["good", "idea", "improvement", "fix", "fix", "improvement"])]
        for finding in source["findings"]:
            if finding["category"] in {"idea", "good"}:
                finding.pop("priority", None)
        self.seal(source)
        sections = publication.report_sections(self.root)
        groups = next(s for s in sections if s["key"] == "findings")["children"]
        self.assertEqual([s["key"] for s in groups], ["category-fix", "category-improvement", "category-idea", "category-good"])
        self.assertEqual([s["heading"] for s in groups[0]["children"]], ["Finding 3", "Finding 4"])
        actions = next(s for s in sections if s["key"] == "actions")
        self.assertEqual(len(actions["links"]), 3)
        self.assertIn("Showing 3 of 5 next steps", actions["text"][0])
        self.assertIn("<table-of-contents", publication.markdown(sections))

    def test_not_tested_without_findings_keeps_limitation_visible(self):
        source = report()
        source.update(findings=[], steps=[], outcome={"status": "not-tested", "observation": "Sign-in blocked access"})
        source["coverage"]["gaps"] = ["No authorized account"]
        source["coverage"]["reviewers"]["heuristics"] = {"status": "unavailable", "note": "No walkthrough"}
        self.seal(source)
        sections = publication.report_sections(self.root)
        output = publication.markdown(sections)
        self.assertLess(output.index("No authorized account"), output.index("# Findings"))
        self.assertIn("Review coverage:** Limited", output)
        self.assertIn("No findings were established within the recorded coverage", output)
        self.assertNotIn("Complete for the stated task", output)
        self.assertNotIn("category-fix", output)

    def test_missing_evidence_crop_uses_full_context_link_without_inventing_media(self):
        source = report()
        source["steps"][0]["image"]["markers"] = []
        self.seal(source)
        finding = next(s for s in native_report.walk_sections(publication.report_sections(self.root)) if s.get("level") == 3)
        self.assertEqual(finding["assets"], [])
        self.assertEqual(finding["links"][0]["target"], "step-001")
        self.assertIn("no finding-specific detail crop", finding["text"][-1])

    def test_native_renderers_escape_content_and_keep_image_roles(self):
        self.seal(report())
        sections = publication.report_sections(self.root)
        sections[0]["text"].append("Label: <script>bad</script> **not emphasis**")
        next(s for s in sections if s["key"] == "actions")["links"][0]["label"] = "Save & continue <name>"
        plan = publication.prepare(self.root, ENTRY)
        filenames = {a["file"]: a["filename"] for a in plan["assets"]}
        md = publication.markdown(sections)
        xml = publication.storage(sections, filenames)
        self.assertNotIn("<script>", xml)
        self.assertIn("&lt;script&gt;", xml)
        self.assertIn(r"\*\*not emphasis\*\*", md)
        self.assertIn("ac:alt=\"Detail", xml)
        self.assertIn("ac:alt=\"Full context", xml)
        self.assertIn("<![CDATA[Save & continue <name>]]>", xml)

    def test_notion_navigation_requires_real_page_block_links_before_completion(self):
        self.seal(report())
        publication.prepare(self.root, ENTRY)
        publication.record_page(self.root, "page1", "https://notion.so/page1")
        with self.assertRaisesRegex(ValueError, "actual native block URL"):
            publication.record_navigation(self.root, {"step-001": {"url": "https://notion.so/other#step"}})
        with self.assertRaisesRegex(ValueError, "unknown report section"):
            publication.record_navigation(self.root, {"made-up": {"url": "https://notion.so/page1#block"}})


if __name__ == "__main__":
    unittest.main()
