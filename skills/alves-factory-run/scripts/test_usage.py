"""Run with: python -m unittest discover -s <this-dir> -p test_usage.py."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import usage

WORK = "/home/u/.alves-factory/runs/RTP-1"


def claude_transcript(path, prompt, start, turns, mention=WORK):
    lines = [{"type": "user", "timestamp": start, "message": {"content": [{"type": "text", "text": prompt}]}}]
    for number, (fresh, write, read, out) in enumerate(turns):
        message = {"id": f"m{number}", "content": [{"type": "text", "text": mention}],
                   "usage": {"input_tokens": fresh, "cache_creation_input_tokens": write,
                             "cache_read_input_tokens": read, "output_tokens": out}}
        lines.append({"type": "assistant", "timestamp": start, "message": message})
        lines.append({"type": "assistant", "timestamp": start, "message": message})  # streamed twice
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")


def codex_rollout(path, prompt, start, total):
    lines = [
        {"type": "response_item", "timestamp": start,
         "payload": {"role": "user", "content": [{"type": "input_text", "text": prompt}]}},
        {"type": "event_msg", "timestamp": start,
         "payload": {"type": "token_count", "info": {"total_token_usage": total}}},
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")


def opencode_db(path, prompt, created_ms, tokens):
    connection = sqlite3.connect(path)
    connection.execute("create table session_v2 (id text, time_created integer, tokens_input integer, "
                       "tokens_cache_read integer, tokens_cache_write integer, tokens_output integer, "
                       "tokens_reasoning integer)")
    connection.execute("create table session_message (session_id text, seq integer, data text)")
    connection.execute("insert into session_v2 values ('s1', ?, ?, ?, ?, ?, ?)", (created_ms, *tokens))
    connection.execute("insert into session_message values ('s1', 0, ?)", (json.dumps({"text": prompt}),))
    connection.commit()
    connection.close()


class Usage(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.claude = self.root / "claude"
        self.codex = self.root / "codex"
        self.db = self.root / "opencode.db"
        claude_transcript(self.claude / "p" / "run.jsonl",
                          "Use the alves-factory-run skill on Factory ticket ALV-1.",
                          "2026-12-01T10:00:00Z", [(10, 1000, 5000, 100), (5, 0, 6000, 50)])
        claude_transcript(self.claude / "q" / "plan.jsonl",
                          f"Use the alves-factory-plan skill: {WORK}.", "2026-12-01T10:01:00Z",
                          [(2, 2000, 3000, 500)])
        claude_transcript(self.claude / "q" / "revise.jsonl",
                          f"Use the alves-factory-plan skill: {WORK} --revise {WORK}/round-0/decision.json.",
                          "2026-12-01T10:20:00Z", [(1, 100, 200, 30)])
        claude_transcript(self.claude / "r" / "arch.jsonl",
                          f"# Reviewer brief ... output {WORK}/round-0/reviews/architecture.json",
                          "2026-12-01T10:10:00Z", [(1, 700, 900, 40)])
        claude_transcript(self.claude / "x" / "other.jsonl", "Use the alves-factory-run skill on ALV-9.",
                          "2026-12-01T10:00:00Z", [(1, 1, 1, 1)], mention="/elsewhere")
        claude_transcript(self.claude / "x" / "old.jsonl", "Use the alves-factory-run skill on ALV-1.",
                          "2026-11-30T10:00:00Z", [(1, 1, 1, 1)])
        codex_rollout(self.codex / "2026" / "12" / "01" / "rollout-a.jsonl",
                      f"brief ... {WORK}/round-0/reviews/requirements.json", "2026-12-01T10:10:00Z",
                      {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 20})
        opencode_db(self.db, f"brief ... {WORK}/round-0/reviews/testing-risk.json",
                    int(usage.parse_time("2026-12-01T10:10:00Z").timestamp() * 1000), (50, 400, 0, 10, 5))

    def collect(self, **paths):
        sources = {"claude_root": self.claude, "codex_root": self.codex, "opencode_db": self.db, **paths}
        return usage.collect(WORK, usage.parse_time("2026-12-01T09:59:00Z"),
                             usage.parse_time("2026-12-01T11:00:00Z"), **sources)

    def test_stages_from_every_source(self):
        report = self.collect()
        stages = report["stages"]
        self.assertEqual(list(stages), ["run", "plan", "round 0 architecture", "round 0 requirements",
                                        "round 0 testing-risk", "revise 1"])
        self.assertEqual(stages["run"]["input"], 10 + 1000 + 5000 + 5 + 6000)
        self.assertEqual(stages["run"]["output"], 150)
        self.assertEqual(stages["round 0 requirements"],
                         {"providers": ["codex"], "fresh": 200, "cache_write": 0, "cache_read": 800,
                          "output": 20, "input": 1000})
        self.assertEqual(stages["round 0 testing-risk"]["output"], 15)
        self.assertEqual(report["missing"], [])

    def test_sessions_outside_the_run_are_ignored(self):
        report = self.collect()
        self.assertEqual(report["total"]["output"], 150 + 500 + 30 + 40 + 20 + 15)

    def test_absent_source_is_missing_not_zero(self):
        report = self.collect(codex_root=self.root / "none")
        self.assertEqual(report["missing"], ["codex"])
        self.assertNotIn("round 0 requirements", report["stages"])
        self.assertIn("not measured: codex", usage.usage_line(report))

    def test_cli_prints_line_and_writes_report(self):
        out = self.root / "usage.json"
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = usage.main([WORK, "--since", "2026-12-01T09:59:00Z", "--until", "2026-12-01T11:00:00Z",
                               "--out", str(out), "--claude-root", str(self.claude),
                               "--codex-root", str(self.codex), "--opencode-db", str(self.db)])
        self.assertEqual(code, 0)
        line = stdout.getvalue().strip()
        self.assertTrue(line.startswith("**Usage:** run 12.0k in / 150 out · plan 5.0k in / 500 out"))
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["line"], line)

    def test_run_thread_that_started_before_the_recorded_start_counts(self):
        claude_transcript(self.claude / "p" / "run.jsonl",
                          f"Use the alves-factory-run skill on RTP-1; plans follow alves-factory-plan in {WORK}.",
                          "2026-12-01T09:58:30Z", [(10, 1000, 5000, 100)])
        report = self.collect()
        self.assertEqual(report["stages"]["run"]["output"], 100)
        self.assertEqual(report["stages"]["plan"]["output"], 500)

    def test_turns_outside_the_window_are_not_counted(self):
        claude_transcript(self.claude / "p" / "early.jsonl", "Use the alves-factory-run skill on ALV-1.",
                          "2026-12-01T09:30:00Z", [(1, 1, 1, 7)])
        self.assertNotIn(7, [e["output"] for e in self.collect()["stages"].values()])

    def test_claude_receipt_marks_missing_stage_and_keeps_native_turn_identity(self):
        work = "C:/factory/runs/RTP-1"
        transcript = self.claude / "pilot" / "stable-session.jsonl"
        claude_transcript(transcript, "Factory usage stage: diff review 0 requirements\nrun-marker",
                          "2026-12-01T10:10:00Z", [(4, 100, 300, 20)], mention=work)
        claude_transcript(self.claude / "pilot" / "not-the-ticket.jsonl",
                          "Factory usage stage: diff review 0 architecture\nrun-marker",
                          "2026-12-01T10:10:00Z", [(1, 1, 1, 1)], mention=work + "0")
        receipt = usage.claude_receipt(self.claude, work, usage.parse_time("2026-12-01T09:59:00Z"),
                                       usage.parse_time("2026-12-01T11:00:00Z"),
                                       ["diff review 0 requirements", "diff review 0 architecture"], "run-marker")
        self.assertEqual(len(receipt["sessions"]), 1)
        self.assertEqual(receipt["sessions"][0]["turns"], [{"id": "m0", "at": "2026-12-01T10:10:00+00:00",
                                                       "fresh": 4, "cache_write": 100, "cache_read": 300, "output": 20}])
        self.assertEqual(receipt["missing"], ["Claude diff review 0 architecture transcript is missing"])
        self.assertEqual((receipt["provider"], receipt["expected"]),
                         ("claude", ["diff review 0 requirements", "diff review 0 architecture"]))
        self.assertEqual(receipt["gaps"], [{"stage": "diff review 0 architecture", "reason": "transcript missing"}])

    def test_claude_receipt_records_each_gap_by_stage_or_for_the_whole_run(self):
        work = "C:/factory/runs/RTP-1"
        since, until = usage.parse_time("2026-12-01T09:59:00Z"), usage.parse_time("2026-12-01T11:00:00Z")
        damaged = self.claude / "pilot" / "damaged.jsonl"
        claude_transcript(damaged, "Factory usage stage: implementation\nrun-marker",
                          "2026-12-01T10:10:00Z", [(4, 0, 0, 2)], mention=work)
        damaged.write_text(damaged.read_text(encoding="utf-8") + "{not json\n", encoding="utf-8")
        receipt = usage.claude_receipt(self.claude, work, since, until, ["implementation"], "run-marker",
                                       ["diff review 0 requirements"])
        self.assertEqual(receipt["expected"], ["implementation", "diff review 0 requirements"])
        self.assertEqual(receipt["sessions"][0]["turns"][0]["output"], 2)
        self.assertEqual(receipt["gaps"], [{"stage": "diff review 0 requirements", "reason": "provider not measured"},
                                           {"stage": "implementation", "reason": "transcript incomplete"}])
        unavailable = usage.claude_receipt(self.root / "none", work, since, until, ["implementation"], "run-marker")
        self.assertEqual((unavailable["expected"], unavailable["sessions"], unavailable["gaps"]),
                         (["implementation"], [], [{"stage": None, "reason": "Claude transcripts unavailable"}]))

    def test_claude_receipt_refuses_a_stage_label_that_is_not_lower_case(self):
        with redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = usage.main([WORK, "--since", "2026-12-01T09:59:00Z", "--claude-receipt", str(self.root / "r.json"),
                               "--expected-stage", "Plan 1", "--claude-root", str(self.claude)])
        self.assertEqual(code, 2)
        self.assertFalse((self.root / "r.json").exists())

    def test_short_numbers(self):
        self.assertEqual([usage.short(n) for n in (950, 12_345, 4_200_000)], ["950", "12.3k", "4.2M"])


if __name__ == "__main__":
    unittest.main()
