"""Publish the read-only v1 Workflow definitions used by Control Center.

Print JSON by default, regenerate with --out, or verify the shipped artifact with --check.
"""

import argparse
import json
import sys
from pathlib import Path

from project import WORKFLOWS
from workflow_gate import LARGE_CHANGE, SKIPPING

ARTIFACT = Path(__file__).with_name("workflow-definitions.json")


def stage(id, title, hint, description, *, tone="default", rules=()):
    return {"id": id, "title": title, "hint": hint, "tone": tone,
            "description": description, "rules": list(rules)}


def transition(source, target, short_condition, explanation, *, conditional=False):
    return {"id": f"{source}-to-{target}", "from": source, "to": target,
            "conditional": conditional, "shortCondition": short_condition, "explanation": explanation}


def definition(workflow):
    skipping = workflow == SKIPPING
    stages = [
        stage("ready", "Ready", "Start or resume Planning",
              "The configured Project's effective Workflow governs the next Planning Run.",
              rules=["A resolved Escalation returns here.",
                     "A Plan returned for replanning must receive full Council review."]),
        stage("plan", "Planning", "Publish a verifiable Plan",
              "The Planner investigates the ticket and publishes its Plan, tasks, Risk flags, and Blockers.",
              rules=["Unresolved questions, Blockers, or unaccepted escalate-tier Risk flags escalate to Needs Human."]),
        stage("gate", "Workflow decision", "Choose a review route" if skipping else "Every Plan gets Council review",
              "Every skip requirement must hold; any failure or a replan requires full Council review."
              if skipping else "The standard Workflow sends every Plan to full Council review."),
        stage("council", "Council review", "Review, revise, or escalate",
              "The Council reviews the Plan against the effective Gate policy.",
              rules=["Required revisions receive another Council round unless the Gate chooses a Closing Revise.",
                     "A Closing Revise publishes the final revision and checks declared flags without another Council round.",
                     "Unresolved owner questions or escalate-tier Risk flags escalate to Needs Human.",
                     "At the revision cap, Blockers, escalate-tier flags, a strict Plan, or a seat below weak_below escalate."]),
    ]
    if skipping:
        stages.append(stage("skip", "Council review skipped", "Eligible Plan proceeds to Plan Approved",
                            "Every skip requirement must hold.", tone="positive", rules=[
                                "No Risk flags or Blockers.",
                                "No UX-CANDIDATE or UX-CANDIDATE:* label, UX acceptance document, or Design handoff.",
                                "Verifiable tasks, Plan revision, and base commit, with unambiguous repository file paths.",
                                f"At most {LARGE_CHANGE} files.",
                                "A Plan returned for replanning must receive full Council review.",
                                "Approval binds the exact Plan, ticket requirements, base commit, and effective policy.",
                            ]))
    stages.extend([
        stage("escalation", "Needs Human", "Resolve the Escalation, then return to Ready",
              "Planning pauses while the owner answers the Escalation.", tone="warning",
              rules=["Record the answer on the Factory ticket and return it to Ready to resume Planning."]),
        stage("approved", "Plan Approved", "Implementation can claim the Plan",
              "The Plan has Council approval or a bound skipped-review Gate decision.", tone="positive",
              rules=["A skipped Plan is revalidated against the current approval inputs before implementation."]
              if skipping else []),
        stage("implementation", "Implementation", "Build and verify the approved tasks",
              "Implementation follows the approved Plan and verifies the resulting changes.",
              rules=["A skipped Plan with changed approval inputs returns to Ready for full review.",
                     "Changes outside a skipped Plan's named files require a replan."] if skipping else []),
        stage("checks", "Diff review & PR checks", "Review the exact PR commit",
              "Diff review, local verification, and configured PR checks must pass for the same commit.",
              rules=["Repair actionable findings and rerun the checks for the new commit.",
                     "A replan returns to Ready and then full Council review.",
                     "Exposure holds block publication until resolved.",
                     "A skipped Plan's PR stays a draft until the owner promotes it; automatic promotion is disabled."
                     if skipping else "PR promotion follows the Project's effective pr_ready setting.",
                     "Promotion requires recorded completion and passing checks for the current PR commit."]),
        stage("merge", "PR merge", "Deliver the reviewed change",
              "Merge the approved PR after its review and checks satisfy the repository's requirements.",
              tone="positive"),
        stage("replan", "Replan", "Ready, then full Council review",
              "Keep the implementation attempt's commits and return the Factory ticket to Ready with the findings.",
              tone="warning", rules=["A returned Plan cannot skip Council review.",
                                     "Only one automatic replan is allowed; a second stops Blocked."]),
    ])
    transitions = [
        transition("ready", "plan", "Begin Planning", "Start or resume Planning for the configured Project."),
        transition("plan", "gate", "Plan published", "Evaluate the published Plan under the effective Workflow."),
        transition("plan", "escalation", "Owner input needed",
                   "Unresolved questions, Blockers, or unaccepted escalate-tier Risk flags pause Planning in Needs Human.",
                   conditional=True),
        transition("gate", "council", "Skip requirements fail or after a replan" if skipping else "Full review required",
                   "Full Council review runs whenever any skip requirement fails or after a replan."
                   if skipping else "Every standard Plan receives full Council review.", conditional=skipping),
        transition("council", "approved", "Council approves or Closing Revise completes",
                   "The Gate approves implementation, or the Closing Revise publishes its final Plan and passes the "
                   "declared-flag check without another Council round.",
                   conditional=True),
        transition("council", "council", "Revision required",
                   "Revise the Plan and run the next Council round under the effective policy.", conditional=True),
        transition("council", "escalation", "Owner input needed",
                   "Unresolved owner questions or escalate-tier Risk flags pause Planning in Needs Human. "
                   "At the revision cap, Blockers, escalate-tier flags, a strict Plan, or a seat below weak_below escalate.",
                   conditional=True),
        transition("escalation", "ready", "Escalation resolved",
                   "Record the owner's answer and return the ticket to Ready to resume Planning.", conditional=True),
        transition("approved", "implementation", "Claim approved Plan",
                   "Implementation claims the approved Plan and validates any bound skipped-review inputs."),
        transition("implementation", "checks", "Tasks verified", "Review the diff and PR checks for the exact commit."),
        transition("implementation", "replan", "Approval inputs or scope changed" if skipping else "Plan needs revision",
                   "Changed skipped-review approval inputs or unplanned files require a full replan."
                   if skipping else "Work requiring a revised Plan returns to Ready with its findings.", conditional=True),
        transition("checks", "replan", "Diff review requires a replan",
                   "Preserve the attempt and return through Ready to full Council review.", conditional=True),
        transition("checks", "checks", "Repair or resolve a hold",
                   "Repair findings or resolve exposure holds, then verify and review the new exact commit.",
                   conditional=True),
        transition("checks", "merge", "Reviewed, checked, and promoted",
                   "Completion and promotion require passing evidence for the current PR commit. "
                   + ("A skipped Plan's PR remains draft until the owner promotes it."
                      if skipping else "Promotion follows the Project's effective pr_ready setting."), conditional=True),
        transition("replan", "ready", "First automatic replan",
                   "The ticket returns to Ready. The next Planning Run must take the gate-to-council path. "
                   "A second automatic replan stops Blocked.",
                   conditional=True),
    ]
    if skipping:
        transitions.extend([
            transition("gate", "skip", "All skip requirements hold",
                       "The Plan has no Risk flags or Blockers, no UX-CANDIDATE or UX-CANDIDATE:* label, "
                       "UX acceptance document, or Design handoff, and has verifiable tasks, "
                       f"revision and base commit, unambiguous file paths, at most {LARGE_CHANGE} files, "
                       "and has not returned for a replan.", conditional=True),
            transition("skip", "approved", "Bound approval recorded",
                       "The Gate records approval bound to the exact Plan, requirements, base commit, and policy."),
        ])
    return {"id": workflow, "label": workflow,
            "summary": "Eligible Plans skip Council review; replanned or ineligible Plans receive full Council review."
            if skipping else "Every Plan receives full Council review.",
            "initialStageId": "ready", "stages": stages, "transitions": transitions}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--out", type=Path, help="write generated JSON to this file")
    output.add_argument("--check", action="store_true", help="fail if the shipped artifact differs from generated JSON")
    args = parser.parse_args(argv)
    text = json.dumps({"schemaVersion": 1, "workflows": {name: definition(name) for name in WORKFLOWS}},
                      ensure_ascii=True, indent=2) + "\n"
    if args.check:
        if not ARTIFACT.is_file() or ARTIFACT.read_text(encoding="utf-8") != text:
            print(f"{ARTIFACT} is stale; regenerate with workflow_definitions.py --out {ARTIFACT}", file=sys.stderr)
            return 1
    elif args.out:
        args.out.write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
