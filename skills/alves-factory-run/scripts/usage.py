"""Total one planning run's token usage per stage from the harnesses' own session logs.

    python usage.py <work-dir> --since <ISO-8601> [--until <ISO-8601>] [--out FILE]
                    [--claude-root DIR] [--codex-root DIR] [--opencode-db FILE]

A session belongs to the run when it mentions the work dir's absolute path and
started inside the window. Its stage comes from its first prompt: the run thread
(alves-factory-run), the planner (alves-factory-plan, a Revise when given
--revise or --answers), or a Council seat (round-<N>/reviews/<lens>.json). For
each stage it reports input (fresh + cache write + cache read), cache_write,
cache_read and output. A source that is absent is listed in `missing`, never
counted as zero. Prints the one-line Usage summary; --out (default
<work-dir>/usage.json) gets the full table.

    python usage.py <work-dir> --since <ISO-8601> --claude-receipt FILE --run-marker <attempt ID>
                    [--expected-stage <stage> ...] [--unmeasured-stage <stage> ...]

writes the attempt's Claude receipt instead (references/usage-record.md): each Claude
turn with its message id, every stage the Run dispatched (--expected-stage to Claude,
--unmeasured-stage to a provider the receipt cannot read), and each known gap.
"""

import argparse
import datetime
import json
import hashlib
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

HOME = Path.home()
REVIEW = re.compile(r"round-(\d+)/reviews/([a-z-]+)\.json")
SKILL = re.compile(r"Use the (alves-factory-[a-z]+) skill")
DIFF = re.compile(r"diff-review-(\d+)/reviews/([a-z-]+)\.json")
STAGE = re.compile(r"^Factory usage stage: ([a-z0-9 -]+)$", re.M)
# The run records its start a few turns into its own session, so Claude turns this long
# before the start still count.
LEAD = datetime.timedelta(minutes=10)
FIELDS = ("fresh", "cache_write", "cache_read", "output")


def parse_time(value):
    moment = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)


def stage_of(prompt):
    """The stage a session's first prompt starts, or None when it is no factory stage."""
    explicit = STAGE.search(prompt)
    if explicit:
        return explicit.group(1)
    diff = DIFF.search(prompt.replace("\\", "/"))
    if diff:
        return f"diff review {diff.group(1)} {diff.group(2)}"
    if "alves-factory-implement" in prompt:
        return "promotion" if "--promote" in prompt else "implementation"
    review = REVIEW.search(prompt.replace("\\", "/"))
    if review:
        return f"round {review.group(1)} {review.group(2)}"
    named = SKILL.search(prompt)
    if named and named.group(1) == "alves-factory-run":
        return "run"
    if "alves-factory-plan" in prompt:
        return "revise" if ("--revise" in prompt or "--answers" in prompt) else "plan"
    if "alves-factory-run" in prompt:
        return "run"
    return None


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def mentions_work(raw, work_dir):
    spellings = {str(work_dir), str(work_dir).replace("\\", "/")}
    spellings |= {json.dumps(path, ensure_ascii=False)[1:-1] for path in spellings}
    return any(re.search(re.escape(path) + r"(?=$|[\\\\/\s.,\x22'\x60])", raw, re.M)
               for path in spellings)


def claude_receipt(root, work_dir, since, until, expected=(), run_marker=None, unmeasured=()):
    """Read timestamped Claude turns to deduplicate retries and apply a report cutoff.

    Each gap is structured in `gaps` (stage None for the whole Run) and a sentence in `missing`.
    """
    sessions, missing, gaps = [], [], set()

    def gap(stage, reason, sentence):
        gaps.add((stage, reason))
        missing.append(sentence)

    root = Path(root)
    available = root.is_dir()
    if not available:
        gap(None, "Claude transcripts unavailable", "Claude transcripts unavailable")

    for path in sorted(root.glob("**/*.jsonl")) if available else ():
        if datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc) < since:
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        if not mentions_work(raw, work_dir) or (run_marker and run_marker not in raw):
            continue
        rows, damaged = [], False
        for line in raw.splitlines():
            try:
                row = json.loads(line)
                if isinstance(row, dict):
                    rows.append(row)
            except ValueError:
                damaged |= bool(line.strip())
        prompts = [text_of(row.get("message", {}).get("content")) for row in rows
                   if row.get("type") == "user" and not row.get("isMeta")]
        stage = next((name for name in map(stage_of, prompts) if name), None)
        if not stage:
            continue
        session_id = next((row["sessionId"] for row in rows if row.get("sessionId")), path.stem)
        turns, started = {}, None
        for row in rows:
            if not row.get("timestamp"):
                continue
            try:
                at = parse_time(row["timestamp"])
            except (TypeError, ValueError):
                damaged = True
                continue
            if since - LEAD <= at <= until:
                started = at if started is None else min(started, at)
            if not since - LEAD <= at <= until or row.get("type") != "assistant":
                continue
            message = row.get("message") or {}
            tokens = message.get("usage")
            if not isinstance(tokens, dict):
                continue
            counts = {"fresh": tokens.get("input_tokens", 0), "cache_write": tokens.get("cache_creation_input_tokens", 0),
                      "cache_read": tokens.get("cache_read_input_tokens", 0), "output": tokens.get("output_tokens", 0)}
            if not message.get("id") or any(type(n) is not int or n < 0 for n in counts.values()):
                damaged = True
                continue
            turns[message["id"]] = {"id": message["id"], "at": at.isoformat(), **counts}
        if started is None:
            continue
        session_key = hashlib.sha256(str(session_id).encode()).hexdigest()
        if not turns or damaged:
            gap(stage, "transcript incomplete", f"Claude {stage} transcript {session_key[:12]} is incomplete")
        if turns:
            sessions.append({"id": session_key, "stage": stage, "started_at": started.isoformat(),
                             "turns": list(turns.values())})

    observed = {session["stage"] for session in sessions}
    for stage in sorted(set(expected) - observed - set(unmeasured)) if available else ():
        gap(stage, "transcript missing", f"Claude {stage} transcript is missing")
    for stage in sorted(set(unmeasured)):
        gap(stage, "provider not measured", f"{stage} ran on a provider this receipt does not measure")
    return {"provider": "claude", "expected": list(dict.fromkeys([*expected, *unmeasured, *sorted(observed)])),
            "sessions": sessions, "missing": sorted(set(missing)),
            "gaps": [{"stage": stage, "reason": reason}
                     for stage, reason in sorted(gaps, key=lambda item: (item[0] is not None, item[0] or "", item[1]))]}


def claude_sessions(root, work_dir, since, until):
    found = []
    for session in claude_receipt(root, work_dir, since, until)["sessions"]:
        counts = Counter()
        for turn in session["turns"]:
            counts.update({field: turn[field] for field in FIELDS})
        found.append((session["stage"], parse_time(session["started_at"]), counts))
    return found


def codex_sessions(root, work_dir, since, until):
    found = []
    for path in sorted(Path(root).glob("**/rollout-*.jsonl")):
        raw = path.read_text(encoding="utf-8", errors="ignore")
        if work_dir not in raw:
            continue
        lines = [json.loads(line) for line in raw.splitlines() if line.strip().startswith("{")]
        stamps = [parse_time(o["timestamp"]) for o in lines if o.get("timestamp")]
        if not stamps or not since <= min(stamps) <= until:
            continue
        prompts = [text_of(o["payload"].get("content")) for o in lines
                   if o.get("type") == "response_item" and o.get("payload", {}).get("role") == "user"]
        stage = next((s for s in map(stage_of, prompts) if s), None)
        if stage is None:
            continue
        total = {}
        for o in lines:
            payload = o.get("payload") or {}
            if o.get("type") == "event_msg" and payload.get("type") == "token_count" and payload.get("info"):
                total = payload["info"].get("total_token_usage") or total
        cached = total.get("cached_input_tokens", 0)
        found.append((stage, min(stamps), Counter({
            "fresh": total.get("input_tokens", 0) - cached, "cache_read": cached,
            "output": total.get("output_tokens", 0)})))
    return found


def opencode_sessions(db_path, work_dir, since, until):
    found = []
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "select s.id, s.time_created, s.tokens_input, s.tokens_cache_read, s.tokens_cache_write, "
            "s.tokens_output, s.tokens_reasoning from session_v2 s where s.time_created between ? and ? "
            "and exists (select 1 from session_message m where m.session_id = s.id and m.data like ?)",
            (since.timestamp() * 1000, until.timestamp() * 1000, f"%{work_dir}%")).fetchall()
        for sid, created, fresh, cache_read, cache_write, output, reasoning in rows:
            first = connection.execute("select data from session_message where session_id = ? "
                                       "order by seq limit 5", (sid,)).fetchall()
            stage = next((s for s in (stage_of(row[0] or "") for row in first) if s), None)
            if stage is None:
                continue
            found.append((stage, datetime.datetime.fromtimestamp(created / 1000, datetime.timezone.utc),
                          Counter({"fresh": fresh or 0, "cache_read": cache_read or 0,
                                   "cache_write": cache_write or 0,
                                   "output": (output or 0) + (reasoning or 0)})))
    finally:
        connection.close()
    return found


def collect(work_dir, since, until, claude_root, codex_root, opencode_db):
    sessions, missing = [], []
    sources = (("claude", claude_root, claude_sessions), ("codex", codex_root, codex_sessions),
               ("opencode", opencode_db, opencode_sessions))
    for name, location, reader in sources:
        if not Path(location).exists():
            missing.append(name)
            continue
        sessions += [(stage, started, name, counts)
                     for stage, started, counts in reader(location, work_dir, since, until)]
    sessions.sort(key=lambda s: s[1])
    stages, revises = {}, 0
    for stage, _started, provider, counts in sessions:
        if stage == "revise":
            revises += 1
            stage = f"revise {revises}"
        entry = stages.setdefault(stage, {"providers": [], **dict.fromkeys(FIELDS, 0)})
        if provider not in entry["providers"]:
            entry["providers"].append(provider)
        for field in FIELDS:
            entry[field] += counts.get(field, 0)
    for entry in stages.values():
        entry["input"] = entry["fresh"] + entry["cache_write"] + entry["cache_read"]
    total = {field: sum(e[field] for e in stages.values()) for field in (*FIELDS, "input")}
    return {"stages": stages, "total": total, "missing": missing}


def short(number):
    for size, suffix in ((1_000_000, "M"), (1_000, "k")):
        if number >= size:
            return f"{number / size:.1f}{suffix}"
    return str(number)


def usage_line(report):
    parts = [f"{stage} {short(e['input'])} in / {short(e['output'])} out"
             for stage, e in report["stages"].items()]
    total = report["total"]
    line = "**Usage:** " + " · ".join(parts + [f"total {short(total['input'])} in "
                                                f"({short(total['cache_read'])} cache read) / "
                                                f"{short(total['output'])} out"])
    if report["missing"]:
        line += f" · not measured: {', '.join(report['missing'])}"
    return line


def main(argv=None):
    parser = argparse.ArgumentParser(description="Total one planning run's token usage per stage.")
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--since", required=True, help="when the run started, ISO-8601")
    parser.add_argument("--claude-receipt", type=Path, help="write timestamped Claude turns and exit")
    parser.add_argument("--expected-stage", action="append", default=[],
                        help="a stage known to have dispatched Claude in this attempt")
    parser.add_argument("--unmeasured-stage", action="append", default=[],
                        help="a stage this attempt dispatched to a provider the receipt cannot read")
    parser.add_argument("--run-marker", help="unique run identity included in the relevant transcripts")
    parser.add_argument("--until", help="when it ended, ISO-8601 (default: now)")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--claude-root", type=Path, default=HOME / ".claude" / "projects")
    parser.add_argument("--codex-root", type=Path, default=HOME / ".codex" / "sessions")
    parser.add_argument("--opencode-db", type=Path, default=HOME / ".local" / "share" / "opencode" / "opencode.db")
    args = parser.parse_args(argv)
    try:
        since = parse_time(args.since)
        until = parse_time(args.until) if args.until else datetime.datetime.now(datetime.timezone.utc)
        path = args.work_dir.expanduser()
        work_dir = (path.as_posix() if path.root and not path.is_absolute() else str(path.resolve()))
        if args.claude_receipt:
            stages = [*args.expected_stage, *args.unmeasured_stage]
            if not all(STAGE.fullmatch(f"Factory usage stage: {stage}") for stage in stages):
                raise ValueError("a stage label is lower-case letters, digits, spaces and hyphens")
            receipt = claude_receipt(args.claude_root, work_dir, since, until,
                                     args.expected_stage, args.run_marker, args.unmeasured_stage)
            args.claude_receipt.write_text(json.dumps(receipt, separators=(",", ":")) + "\n",
                                           encoding="utf-8")
            print(json.dumps({"sessions": len(receipt["sessions"]), "missing": receipt["missing"]}))
            return 0
        report = collect(work_dir, since, until,
                         args.claude_root, args.codex_root, args.opencode_db)
        report["line"] = usage_line(report)
        out = args.out or args.work_dir / "usage.json"
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except (ValueError, OSError, sqlite3.Error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(report["line"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
