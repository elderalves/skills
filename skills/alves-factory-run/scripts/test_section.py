"""Run with: python -m unittest discover -s <this-dir> -p test_section.py."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import section

DOC = """# Title

## Comments

Intro.

```markdown
## Council round <N>: <decision>
body
```

More.

### Sub

## Owner answers

Answers.
"""


class Section(unittest.TestCase):
    def test_headings_inside_fences_do_not_end_the_section(self):
        found = section.extract(DOC, "Comments")
        self.assertTrue(found.startswith("## Comments"))
        self.assertIn("## Council round <N>: <decision>", found)
        self.assertIn("### Sub", found)
        self.assertNotIn("Owner answers", found)

    def test_last_section_runs_to_the_end(self):
        self.assertEqual(section.extract(DOC, "Owner answers"), "## Owner answers\n\nAnswers.\n")

    def test_heading_by_anchor(self):
        self.assertTrue(section.extract(DOC, "owner-answers").startswith("## Owner answers"))

    def test_missing_heading_exits_1(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "d.md"
            path.write_text(DOC, encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(section.main([str(path), "Nope"]), 1)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(section.main([f"{path}#owner-answers"]), 0)
            self.assertIn("Answers.", out.getvalue())


if __name__ == "__main__":
    unittest.main()
