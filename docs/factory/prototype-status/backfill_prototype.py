"""PROTOTYPE, throwaway. Not part of the factory.

Question it helps answer: is a run ledger plus a status page worth building?

Backfills a ledger from what already exists (read-only):
  - Linear: each Factory ticket's status history and the headings of its comments;
  - ~/.factory/runs/<ref>/: Council round decisions, ready checks, CI checks, diff reviews;
  - ~/.factory/triage/<ref>/triage.md: triage decisions.

Writes PROTOTYPE-ledger.jsonl and status-prototype.html next to this file. Wipe them freely.

    python docs/factory/prototype-status/backfill_prototype.py
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2] / "skills" / "alves-factory-run" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from linear import Linear  # noqa: E402

FACTORY = Path.home() / ".factory"
TEAM_KEY = "ALV"
PR_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+)")
REF_RE = re.compile(r"^([A-Z][A-Z0-9]+-\d+):")


def mtime(path):
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def factory_projects():
    entries = (load(FACTORY / "projects.json") or {}).get("projects", [])
    names = {e.get("linear_project") for e in entries} | {
        e["match"].split(":", 1)[1] for e in entries if e["match"].startswith("linear-project:")
    }
    return {n for n in names if n}


def linear_issues():
    query = """query($key: String!) { issues(first: 100, filter: {team: {key: {eq: $key}}}) { nodes {
      identifier title url createdAt state { name } project { name } labels { nodes { name } }
      history(first: 100) { nodes { createdAt fromState { name } toState { name } } }
      comments(first: 100) { nodes { createdAt body user { isMe } } } } } }"""
    return Linear().gql(query, {"key": TEAM_KEY})["issues"]["nodes"]


def heading(body):
    lines = [l.strip() for l in (body or "").splitlines() if l.strip()]
    factory = bool(lines) and lines[0] == "[alves-factory]"
    if factory:
        lines = lines[1:]
    head = next((l.lstrip("#").strip() for l in lines), "")
    return factory, head


def ticket_events(issue, projects):
    project = (issue.get("project") or {}).get("name")
    if project not in projects:
        return [], None
    labels = [l["name"] for l in issue["labels"]["nodes"]]
    m = REF_RE.match(issue["title"])
    ref = m.group(1) if m else issue["identifier"]
    base = {"ticket": issue["identifier"], "ref": ref, "project": project}
    events = []
    for h in issue["history"]["nodes"]:
        if h.get("toState"):
            events.append(base | {"ts": h["createdAt"], "kind": "status",
                                  "from": (h.get("fromState") or {}).get("name"), "to": h["toState"]["name"]})
    for c in issue["comments"]["nodes"]:
        factory, head = heading(c["body"])
        ev = base | {"ts": c["createdAt"], "kind": "note" if factory else "owner", "heading": head[:160]}
        pr = PR_RE.search(c["body"] or "")
        if factory and pr:
            ev["pr"] = int(pr.group(1))
        merged = re.search(r"merged at (\S+?Z)", c["body"] or "")
        if factory and head.startswith("Sweep: merged") and merged:
            ev["kind"], ev["merged_at"] = "merged", merged.group(1)
        events.append(ev)
    meta = base | {"title": issue["title"][len(ref) + 2:] if m else issue["title"], "url": issue["url"],
                   "status": issue["state"]["name"], "labels": labels, "created_at": issue["createdAt"]}
    return events, meta


def round_ts(events, ref, revision):
    # the local run dir holds the latest planning cycle, so take the latest matching round comment
    for e in sorted(events, key=lambda e: e["ts"], reverse=True):
        if e["ref"] == ref and e["kind"] == "note" and re.match(rf"Council round {revision}:", e["heading"]):
            return e["ts"]
    return None


def local_events(ref, base, linear_events):
    run = FACTORY / "runs" / ref
    events = []
    for rd in sorted(run.glob("round-*")):
        d = load(rd / "decision.json")
        if not d:
            continue
        ts = round_ts(linear_events, ref, d.get("revision")) or mtime(rd / "decision.json")
        events.append(base | {"ts": ts, "kind": "gate", "revision": d.get("revision"),
                              "decision": d.get("decision"), "rule": d.get("rule"),
                              "plan_score": d.get("plan_score"), "lowest": d.get("lowest"),
                              "spread": d.get("spread"), "blockers": len(d.get("blockers") or []),
                              "issues": len(d.get("issues") or []),
                              "seats": [{k: r.get(k) for k in ("reviewer", "model", "verdict", "score")}
                                        for r in d.get("reviews") or []],
                              "ts_source": "linear" if round_ts(linear_events, ref, d.get("revision")) else "file mtime"})
    impl = run / "implementation"
    ready = load(impl / "ready.json")
    if ready:
        events.append(base | {"ts": mtime(impl / "ready.json"), "kind": "ready", "ready": ready.get("ready"),
                              "reasons": ready.get("reasons") or [],
                              "checks": load(impl / "checks.json") or [],
                              "diff_review": (load(impl / "diff-review.json") or {}).get("result")})
    return events


def triage_events():
    events = []
    for t in sorted((FACTORY / "triage").glob("*/triage.md")):
        text = t.read_text(encoding="utf-8")
        m = re.search(r"\*\*Decision:\*\*\s*(\S+)", text) or re.search(r"^# Triage: (\w[\w ]*)$", text, re.M)
        events.append({"ts": mtime(t), "kind": "triage", "ref": t.parent.name, "ticket": None,
                       "project": None, "decision": m.group(1) if m else "unknown"})
    return events


def main():
    projects = factory_projects()
    linear_events, tickets = [], []
    for issue in linear_issues():
        ev, meta = ticket_events(issue, projects)
        if meta:
            linear_events += ev
            tickets.append(meta)
    events = list(linear_events)
    for t in tickets:
        events += local_events(t["ref"], {k: t[k] for k in ("ticket", "ref", "project")}, linear_events)
    by_ref = {t["ref"]: t for t in tickets}
    for e in triage_events():
        if e["ref"] in by_ref:
            e["ticket"], e["project"] = by_ref[e["ref"]]["ticket"], by_ref[e["ref"]]["project"]
        events.append(e)
    events.sort(key=lambda e: e["ts"])

    (HERE / "PROTOTYPE-ledger.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events), encoding="utf-8")
    data = {"generated_at": datetime.now(timezone.utc).isoformat(), "tickets": tickets, "events": events}
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = (HERE / "status-prototype.template.html").read_text(encoding="utf-8").replace("/*__LEDGER__*/null", blob)
    (HERE / "status-prototype.html").write_text(html, encoding="utf-8")
    print(f"{len(events)} events, {len(tickets)} tickets -> {HERE / 'status-prototype.html'}")


if __name__ == "__main__":
    main()
