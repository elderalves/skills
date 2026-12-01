"""Decide whether a Plan taken from the record still fits the repo.

    python plan_reuse.py <PLAN.md> [--repo DIR] [--rebase]

A Plan is reusable when it has tasks (not the blocked form), its base_commit
exists in the repo, and no file it names in its File Structure or in a task's
**Files** block changed between that commit and HEAD. --rebase writes HEAD
into the frontmatter's base_commit when the Plan is reusable. Prints one line
of JSON: reusable, blocked_form, base_commit, head, files, changed, reason.
Exit 2 when the Plan cannot be read or the repo is not a git checkout.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PATH_TOKEN = re.compile(r"`([^`\s]+)`")
LINE_SUFFIX = re.compile(r":\d[\d,\-]*$")


def looks_like_path(token):
    return "/" in token or re.search(r"\.[A-Za-z0-9]+$", token) is not None and not token.startswith("-")


def section(text, heading):
    match = re.search(rf"^## {re.escape(heading)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return match.group(1) if match else None


def files_blocks(text):
    """The list items under each task's **Files:** line: the list that follows it, blank lines aside."""
    blocks, lines = [], text.splitlines()
    for number, line in enumerate(lines):
        if not line.startswith("**Files:**"):
            continue
        items, rest = [line], lines[number + 1:]
        for following in rest:
            stripped = following.strip()
            if not stripped and len(items) == 1:
                continue
            if not stripped.startswith(("- ", "* ")):
                break
            items.append(stripped)
        blocks.append("\n".join(items))
    return blocks


def plan_files(text):
    """Every repo path the Plan's File Structure and **Files** blocks name, or None in the blocked form."""
    structure = section(text, "File Structure")
    if structure is None:
        return None
    found = set()
    for chunk in [structure, *files_blocks(text)]:
        for token in PATH_TOKEN.findall(chunk):
            token = LINE_SUFFIX.sub("", token)
            if looks_like_path(token) and not token.startswith(("http", "$")):
                found.add(token.lstrip("./") if token.startswith("./") else token)
    return sorted(found)


def frontmatter_value(text, key):
    match = re.search(rf"^{key}:\s*(\S+)\s*$", text.split("\n---", 2)[0] if text.startswith("---") else "", re.M)
    return match.group(1) if match else None


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def check(plan_path, repo):
    text = Path(plan_path).read_text(encoding="utf-8")
    head = git(repo, "rev-parse", "HEAD")
    if head.returncode:
        raise OSError(f"{repo} is not a git checkout: {head.stderr.strip()}")
    head = head.stdout.strip()
    base = frontmatter_value(text, "base_commit")
    files = plan_files(text)
    result = {"reusable": False, "blocked_form": files is None, "base_commit": base, "head": head,
              "files": files or [], "changed": [], "reason": ""}
    if files is None:
        result["reason"] = "the Plan is in blocked form, with no tasks to reuse"
        return result
    if not files:
        result["reason"] = "the Plan names no files, so staleness cannot be checked"
        return result
    if not base or git(repo, "cat-file", "-e", f"{base}^{{commit}}").returncode:
        result["reason"] = f"base_commit {base!r} is not a commit in this repo"
        return result
    diff = git(repo, "diff", "--name-only", base, head)
    if diff.returncode:
        result["reason"] = f"git diff failed: {diff.stderr.strip()}"
        return result
    changed = set(diff.stdout.split())
    tree = set(git(repo, "ls-tree", "-r", "--name-only", base).stdout.split())
    # Backticked tokens include identifiers; keep what can be a repo path: a nested path,
    # a file at base_commit, or one that appeared since.
    files = [f for f in files if "/" in f or f in tree or f in changed]
    result["files"] = files
    result["changed"] = sorted(f for f in files if f in changed)
    result["reusable"] = not result["changed"]
    result["reason"] = ("no planned file changed since base_commit" if result["reusable"]
                        else "planned files changed since base_commit")
    return result


def rebase(plan_path, head):
    path = Path(plan_path)
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(r"^base_commit:.*$", f"base_commit: {head}", text, count=1, flags=re.M),
                    encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Decide whether a Plan from the record still fits the repo.")
    parser.add_argument("plan", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--rebase", action="store_true", help="when reusable, set base_commit to HEAD")
    args = parser.parse_args(argv)
    try:
        result = check(args.plan, args.repo)
        if args.rebase and result["reusable"]:
            rebase(args.plan, result["head"])
    except (OSError, UnicodeDecodeError) as error:
        print(json.dumps({"error": str(error)}))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
