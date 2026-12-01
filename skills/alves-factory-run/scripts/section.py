"""Print one section of a Markdown reference, so a run reads only what a step links to.

    python section.py <file> <heading or anchor>
    python section.py <file>#<anchor>

The section runs from its heading to the next heading of the same or a higher
level; headings inside fenced code blocks don't count. Exit 1 when the heading
is missing.
"""

import re
import sys
from pathlib import Path

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")


def anchor(title):
    return re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-")


def extract(text, wanted):
    lines, out, level, fenced = text.splitlines(keepends=True), [], None, False
    for line in lines:
        if line.lstrip().startswith("```"):
            fenced = not fenced
        heading = None if fenced else HEADING.match(line)
        if heading and level is not None and len(heading.group(1)) <= level:
            break
        if heading and level is None and wanted in (heading.group(2), anchor(heading.group(2))):
            level = len(heading.group(1))
        if level is not None:
            out.append(line)
    return "".join(out) if out else None


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 1 and "#" in args[0]:
        args = args[0].split("#", 1)
    if len(args) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    found = extract(Path(args[0]).read_text(encoding="utf-8"), args[1])
    if found is None:
        print(f"error: no heading {args[1]!r} in {args[0]}", file=sys.stderr)
        return 1
    print(found, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
