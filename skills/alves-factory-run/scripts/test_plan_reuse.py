"""Run with: python -m unittest discover -s <this-dir> -p test_plan_reuse.py."""

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import plan_reuse


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def commit(repo, files, message):
    for name, text in files.items():
        path = Path(repo) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


PLAN = """---
ticket: RTP-1
base_commit: {base}
revision: 1
risk_flags: []
blockers: []
---

# Thing Implementation Plan

## File Structure

| File | Change | Responsibility |
| -- | -- | -- |
| `src/a.ts` | modify (lines 3-9) | the change |

## Task 1: thing

**Files:**

- Create: `src/new/b.ts`
- Modify: `src/c.ts:10-12`

Run `npm test` and read `docs/guide.md` for context.
"""


class Paths(unittest.TestCase):
    def test_collects_file_structure_and_files_blocks(self):
        self.assertEqual(plan_reuse.plan_files(PLAN.format(base="x")),
                         ["src/a.ts", "src/c.ts", "src/new/b.ts"])

    def test_bullet_file_structure(self):
        text = "## File Structure\n\n* **Modify** `.husky/pre-commit` — line 3\n* **Create** `src/t.test.ts`\n\n## Next\n"
        self.assertEqual(plan_reuse.plan_files(text), [".husky/pre-commit", "src/t.test.ts"])

    def test_blocked_form_has_no_file_structure(self):
        self.assertIsNone(plan_reuse.plan_files("---\nblockers: [x]\n---\n\n## Context\n"))


class Check(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        git(self.repo, "init", "-q")
        self.base = commit(self.repo, {"src/a.ts": "a", "src/c.ts": "c", "README.md": "r"}, "base")

    def plan(self, base=None):
        path = self.repo.parent / f"{self.repo.name}-PLAN.md"
        path.write_text(PLAN.format(base=base or self.base), encoding="utf-8")
        return path

    def test_unrelated_change_is_reusable(self):
        head = commit(self.repo, {"README.md": "changed"}, "docs")
        result = plan_reuse.check(self.plan(), self.repo)
        self.assertEqual((result["reusable"], result["head"], result["changed"]), (True, head, []))

    def test_change_to_a_planned_file_is_stale(self):
        commit(self.repo, {"src/c.ts": "changed"}, "touch c")
        result = plan_reuse.check(self.plan(), self.repo)
        self.assertFalse(result["reusable"])
        self.assertEqual(result["changed"], ["src/c.ts"])

    def test_a_planned_new_file_appearing_is_stale(self):
        commit(self.repo, {"src/new/b.ts": "someone else made it"}, "add b")
        self.assertFalse(plan_reuse.check(self.plan(), self.repo)["reusable"])

    def test_unknown_base_commit_is_stale(self):
        result = plan_reuse.check(self.plan(base="0" * 40), self.repo)
        self.assertFalse(result["reusable"])
        self.assertIn("base_commit", result["reason"])

    def test_blocked_form_is_not_reusable(self):
        path = self.repo.parent / "blocked.md"
        path.write_text(f"---\nbase_commit: {self.base}\nblockers: [q]\n---\n\n## Context\n", encoding="utf-8")
        result = plan_reuse.check(path, self.repo)
        self.assertEqual((result["reusable"], result["blocked_form"]), (False, True))

    def test_rebase_moves_base_commit_to_head(self):
        head = commit(self.repo, {"README.md": "changed"}, "docs")
        path = self.plan()
        out = io.StringIO()
        with redirect_stdout(out):
            code = plan_reuse.main([str(path), "--repo", str(self.repo), "--rebase"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out.getvalue())["reusable"])
        self.assertIn(f"base_commit: {head}\n", path.read_text(encoding="utf-8"))

    def test_stale_plan_is_not_rewritten(self):
        commit(self.repo, {"src/a.ts": "changed"}, "touch a")
        path = self.plan()
        with redirect_stdout(io.StringIO()):
            plan_reuse.main([str(path), "--repo", str(self.repo), "--rebase"])
        self.assertIn(f"base_commit: {self.base}\n", path.read_text(encoding="utf-8"))

    def test_unreadable_plan_exits_2(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(plan_reuse.main([str(self.repo / "missing.md"), "--repo", str(self.repo)]), 2)


if __name__ == "__main__":
    unittest.main()
