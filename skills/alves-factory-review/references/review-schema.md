# Plan review schema

The exact shape of one reviewer's output file. `gate.py` rejects a round with a malformed review, so a review that breaks these rules escalates the whole Plan.

```json
{
  "reviewer": "architecture",
  "provider_instance": "claudeAgent",
  "model": "claude-opus-5-5",
  "scores": {
    "requirements": 90,
    "architecture": 82,
    "grounding": 95,
    "feasibility": 88,
    "testing": 85,
    "risk": 90
  },
  "rationale": {
    "requirements": "All three acceptance criteria map to tasks 1-3.",
    "architecture": "Task 2 adds a second retry helper beside src/http/retry.ts instead of reusing it.",
    "grounding": "Checked every path and both interfaces in the Plan; all exist as described.",
    "feasibility": "Tasks are ordered and independently verifiable; task 4 is large but coherent.",
    "testing": "Each task names its test; no check covers the timeout acceptance criterion.",
    "risk": "Rollback is a revert; no flags apply."
  },
  "verdict": "revise",
  "blockers": [],
  "issues": [
    {
      "criterion": "architecture",
      "problem": "Task 2 duplicates the existing retry helper.",
      "evidence": "src/http/retry.ts exports withRetry(fn, opts), used by 6 callers.",
      "fix": "Reuse withRetry and add the new backoff option there.",
      "minor": false
    }
  ],
  "risk_flags": [],
  "previous_issues": []
}
```

## Fields

- `reviewer`: your lens: `requirements`, `architecture` or `testing-risk`.
- `provider_instance`: the T3 connection your seat dispatched you through, exactly as supplied (`codex`, `claudeAgent`, `opencode`, `acpRegistry_github_copilot`).
- `model`: your seat's model ID, exactly as supplied (`claude-opus-5-5`, `opencode-go/muse-spark-1.3-contributor`). The gate escalates a review whose `provider_instance` and `model` differ from its lens's seat.
- `scores`: an integer from 0 to 100 for every criterion key in the [rubric](rubric.md), no more and no fewer.
- `rationale`: one to three sentences of checked evidence per criterion.
- `verdict`, which `gate.py` checks against the lists below:
  - `approve`: implementable as written; every Issue is minor and `blockers` is empty.
  - `revise`: the planner can fix every problem; at least one Issue is not minor.
  - `escalate`: at least one Blocker.
- `blockers`: each `{question, why_owner, evidence}`. `question` is answerable by the owner in one reply and carries the options you see and your recommendation (`Fail the whole simulation, or keep the results and mark "before" unavailable? Recommend: keep the results.`), so the escalation comment can quote it as it is; `why_owner` says why investigation cannot settle it.
- `issues`: each `{criterion, problem, evidence, fix, minor}`, plus `scope` in a Delta round. `criterion` is a rubric key; `evidence` quotes or cites a file and line, the ticket, or the Plan; for something the Plan leaves out, cite the Plan section where it belongs and the ticket text or code that calls for it. `minor` is `true` when the fix would not change what gets built or how it is verified, per the [reviewer brief](reviewer-brief.md#blockers-and-issues).
- `scope`: Delta rounds only (revision 1 and later), required on every Issue: `delta` when the Issue is in text the Revise changed or is a previous Issue the Revise failed to fix, `untouched` when it is in text the Revise left as it was. An `untouched` Issue is reported to the owner but never counts toward your verdict, so `approve` is right when every `delta` Issue is minor. Leave `scope` out at revision 0.
- `risk_flags`: flags from the policy's list that the work carries but `PLAN.md` does not declare.
- `previous_issues`: on a revision, one `{issue, resolved, note}` per Issue in the previous `decision.json`; otherwise empty. An Issue the planner declined is `resolved: true` when you accept the decline (say so in `note`), and `resolved: false` when you raise it again as a `delta` Issue.
