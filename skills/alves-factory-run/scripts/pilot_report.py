"""Summarize the pilot using the Factory tracker roster and ticket receipts."""

from collections import Counter
from datetime import timedelta
from statistics import median

from plan_pilot import ARMS, DURATION, FOLLOW_UP, MAX_TICKETS, timestamp
from usage import FIELDS


def report(roster, records, instant, load_usage):
    assignments = roster["assignments"]
    by_ticket = {record["assignment"]["ticket"]: record for record in records if record.get("assignment")}
    closed = (timestamp(roster["closed_at"]) if len(assignments) == MAX_TICKETS else
              timestamp(roster["started_at"]) + DURATION)
    cutoff = closed + FOLLOW_UP
    as_of = min(instant, cutoff)
    cohort = {arm: {"assigned": 0, "completed": 0, "tokens": dict.fromkeys(FIELDS, 0), "missing": [],
                    "repairs": 0, "replans": 0, "owner_interventions": 0, "defects": 0, "time_to_complete": []}
              for arm in ARMS}
    followup_ends = cutoff
    usage_owners = {}

    for ref, assignment in assignments.items():
        result = cohort[assignment["arm"]]
        result["assigned"] += 1
        record = by_ticket.get(ref, {})
        events = record.get("events", {})
        earliest_completion = min((timestamp(event["at"]) for event in events.values()
                                   if event.get("kind") == "complete" and timestamp(event["at"]) <= as_of),
                                  default=None)
        if earliest_completion:
            result["completed"] += 1
            result["time_to_complete"].append((earliest_completion - timestamp(assignment["assigned_at"])).total_seconds())
            followup_ends = max(followup_ends, earliest_completion + FOLLOW_UP)
        for event in events.values():
            kind = event.get("kind")
            moment = timestamp(event["at"])
            if moment <= as_of and kind in {"repair", "replan", "intervention"}:
                category = {"repair": "repairs", "replan": "replans", "intervention": "owner_interventions"}
                result[category[kind]] += 1
            if (kind == "defect" and event.get("material") is True and event.get("evidence") and earliest_completion
                    and earliest_completion <= moment <= min(instant, earliest_completion + FOLLOW_UP)):
                result["defects"] += 1

        receipts = load_usage(ref).get("attempts", {})
        needed = {attempt_id.removeprefix("attempt:") for attempt_id, event in events.items()
                  if event.get("kind") == "attempt" and timestamp(event["at"]) <= as_of}
        if not needed or not record:
            result["missing"].append(f"{ref}: no attempt record")
        for attempt_id in sorted(needed - receipts.keys()):
            result["missing"].append(f"{ref}: no usage receipt for {attempt_id}")
        turns = {}
        for attempt_id, receipt in receipts.items():
            if attempt_id not in needed:
                continue
            for reason in receipt.get("missing", []):
                result["missing"].append(f"{ref}: {reason}")
            for session in receipt.get("sessions", []):
                for turn in session["turns"]:
                    if timestamp(turn["at"]) > as_of:
                        continue
                    identity = session["id"], turn["id"]
                    if identity in turns and turns[identity] != turn:
                        result["missing"].append(f"{ref}: conflicting receipt for a Claude turn")
                    else:
                        turns[identity] = turn
        sums = Counter()
        for identity, turn in turns.items():
            prior = usage_owners.setdefault(identity, ref)
            if prior != ref:
                result["missing"].append(f"{ref}: Claude usage overlaps ticket {prior}")
                continue
            sums.update({field: turn[field] for field in FIELDS})
        for field in FIELDS:
            result["tokens"][field] += sums[field]

    for result in cohort.values():
        result["total_tokens"] = sum(result["tokens"].values())
        result["tokens_per_completed"] = (
            result["total_tokens"] / result["completed"] if result["completed"] else None)
        result["median_seconds_to_complete"] = (
            median(result["time_to_complete"]) if result["time_to_complete"] else None)
        del result["time_to_complete"]
        for key in ("owner_interventions", "defects"):
            result[f"{key}_per_assigned"] = result[key] / result["assigned"] if result["assigned"] else None
        result["missing"] = sorted(set(result["missing"]))

    baseline, pilot = (cohort[arm] for arm in ARMS)
    reasons = []
    if instant < followup_ends:
        reasons.append("completion or defect follow-up is open")
    if any(arm["assigned"] < 8 or not arm["completed"] for arm in cohort.values()):
        reasons.append("insufficient assigned or completed tickets")
    if any(arm["missing"] for arm in cohort.values()):
        reasons.append("Claude usage is incomplete")
    if not baseline["tokens_per_completed"]:
        reasons.append("no measured baseline usage per completion")
    saving = None
    if baseline["tokens_per_completed"] and pilot["tokens_per_completed"] is not None:
        saving = 1 - pilot["tokens_per_completed"] / baseline["tokens_per_completed"]
    result = "inconclusive"
    if not reasons:
        reduced = (pilot["total_tokens"] * baseline["completed"] * 100
                   <= baseline["total_tokens"] * pilot["completed"] * 80)
        quality = all(pilot[f"{key}_per_assigned"] <= baseline[f"{key}_per_assigned"]
                      for key in ("owner_interventions", "defects"))
        result = "consider-expansion" if reduced and quality else "threshold-not-met"
    return {"result": result, "reasons": reasons, "usage_reduction": saving, "groups": cohort,
            "enrollment_closes": closed.isoformat(), "completion_deadline": cutoff.isoformat(),
            "defect_follow_up_ends": followup_ends.isoformat(), "paused": bool(roster.get("paused"))}
