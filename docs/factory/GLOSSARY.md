# Software Factory

A personal factory of agents that plans, reviews and implements work assigned to its owner in any project, and designs it in Figma when the work calls for a design, keeping its own record apart from that project's tracking. It extends the vocabulary of the `software-factory` skill (Task, Trigger, Run, Runner, Orchestrator) and uses those terms with the same meaning.

## Trackers and tickets

**Factory tracker**:
The ticket tracker the factory's owner controls, where the factory keeps its record of every piece of work and where the owner talks to its agents. It is always the same tracker, whichever project the work comes from.
_Avoid_: my tracker, internal tracker, ticket source

**Factory ticket**:
The ticket in the Factory tracker that holds the factory's record of one piece of work: its plan, reviews, decisions and outcome.
_Avoid_: mirror ticket, shadow ticket, internal ticket

**Audit ticket**:
A Factory ticket recording a requested UX audit's execution, publication and feedback history, with links to any proposed implementation work.
_Avoid_: Discovered ticket (for the audit itself), implementation ticket

**Upstream tracker**:
The project's own ticket tracker, which the factory does not control and touches only to read the work, to file an Upstream ticket the owner approved for the factory or sent to the team, and to report its conclusion.
_Avoid_: real tracker, client tracker, ticket source, source tracker

**Upstream ticket**:
The ticket in an Upstream tracker that describes the work to be done. Each Upstream ticket has exactly one Factory ticket.
_Avoid_: original ticket, source ticket, Jira ticket

**Native ticket**:
A Factory ticket that is also the work's Upstream ticket, for a project with no Upstream tracker of its own: the owner, or Discovery, files the work directly in the Factory tracker.
_Avoid_: internal ticket, Linear-only ticket, self-ticket

## Organization and projects

**Organization**:
The mandatory parent entity above Projects: a globally unique lowercase kebab-case slug `id` paired with a required, unique display `name`, holding `0..N` Projects. An empty (`0`-Project) Organization is valid. Deleting one is blocked while any Project belongs to it; renaming edits only the display `name`.
_Avoid_: org

**Project**:
A configured repo checkout belonging to exactly one Organization (`organization`), pairing one globally unique `linear_project` with one `repo`. All behavioral config lives on the Project, which runs in a single Upstream mode: Native (no Upstream tracker) or External (Jira or GitHub) with its Match rules.
_Avoid_: repo (alone)

**Match rule**:
A routing pattern on an External Project (`matches[]`), with no per-match behavioral overrides: a Jira key prefix (`PCS-`) or `github:<owner>/<repo>#`. Sibling Projects within one Organization may share a Match rule when one Upstream tracker feeds several repos; a Match rule never spans two Organizations.
_Avoid_: match (alone), prefix (alone)

## Discovery

**Discovery**:
A scheduled pass over one repo, through one Lens, that looks for improvements worth doing and files each as a Discovered ticket for the owner to approve or reject. A pass that files nothing has succeeded.
_Avoid_: improvement engine, scan, audit

**Discovered ticket**:
A Factory ticket filed in Backlog from Discovery or a requested UX review, before any Upstream ticket exists. Moving it to Ready approves it for factory work (and files its Upstream ticket when the project has an Upstream tracker), moving it to Up Next saves it for later, moving it to Up Next (Team) triggers Team filing, and canceling it keeps the record that later proposals must respect.
_Avoid_: proposal, suggestion, finding, improvement ticket

**Team filing**:
Filing a Factory ticket on the project's Upstream tracker unassigned for the project team to act on, without factory planning or implementation.
_Avoid_: handoff, sync, upstream push

**Lens**:
The one engineering angle a Discovery pass looks through, such as testing or accessibility, taken in turn from the repo's list.
_Avoid_: category, focus, perspective

**Value score**:
How worth doing a Discovered ticket is, from 0 to 100, shown as High, Medium or Low. It measures the improvement, never the Plan, and leaves Effort out.
_Avoid_: priority, confidence, impact score, IVS

**Effort**:
The size of a Discovered ticket's work (S, M or L), shown beside its Value score so the owner can pick by both.
_Avoid_: cost, estimate, complexity

**Quick win**:
A Discovered ticket of High Value score and S Effort.
_Avoid_: low-hanging fruit, easy win

## Plans and review

**Triage**:
The factory's first look at an Upstream ticket assigned to the owner: deciding, before any planning, whether it holds implementation work for a configured repo and, when the ticket's Upstream tracker feeds several repos, which one, from evidence in each repo. Once Triage has chosen, the Factory ticket's project carries that choice for every later stage.
_Avoid_: screening, intake, routing (alone)

**Triage decision**:
The outcome of Triage: Work (planning starts), Unsure (the Factory ticket waits in Backlog for the owner) or Not work (nothing is recorded).
_Avoid_: verdict, classification

**Plan**:
The factory's proposal for how to carry out one Upstream ticket, revised until a Gate decision lets it be implemented or escalated.
_Avoid_: spec, design, proposal

**Plan review**:
One reviewer's evaluation of one revision of a Plan, scoring each rubric criterion against evidence and naming its Blockers and Issues.
_Avoid_: council review, vote

**Delta round**:
A Council round after a Revise, in which every seat checks only the previous round's Issues, the planner's Declines and the parts of the Plan the Revise changed. A new Issue in text the Revise left untouched can't stop the Plan.
_Avoid_: re-review, follow-up round

**Closing Revise**:
The Revise a run makes when the revision cap is reached with no Blocker open: it fixes or declines every open Issue, and the Plan goes to Implement with no further Council round.
_Avoid_: final round, last pass

**Planner seat**:
The T3 connection and exact model configured to write a project's Plans (the plan seat) or to revise them (the revise seat).
_Avoid_: planner model, planning target

**Council**:
The set of independent reviewers who each review the same revision in one round: of a Plan, of a diff, or of a design. A design Council has its own seats and rubric.
_Avoid_: panel, review board, design council (as a separate body)

**Council seat**:
The T3 connection and exact model configured to review one lens of a Council. Every review must come from its lens's seat; one model may hold several seats.
_Avoid_: reviewer target, provider slot

**Model floor**:
The minimum number of distinct models a Council round must include (`min_models`), counting one model reached through two connections once. Off by default, so the configured seats decide diversity.
_Avoid_: provider diversity, single-provider policy

**Plan score**:
The weighted rubric result computed from a round's Plan reviews. It measures how well grounded and complete a Plan is, not the probability that it succeeds. It is a trend on the record; only a Plan with strict-tier flags must reach a score bar, and a seat scoring below 75 marks a Plan too weak to close at the cap.
_Avoid_: confidence, confidence score

**Blocker**:
A material product or business question in a Plan that only the factory's owner can answer.
_Avoid_: open question, unknown

**Issue**:
A defect in a Plan that the planner can fix without the owner's input. The planner may instead decline it with evidence (Known pre-existing behaviour, work beyond the ticket, or not a defect); a Decline stands unless the seat re-raises the Issue in the next round.
_Avoid_: finding, comment, nit

**Known pre-existing**:
Behaviour the base commit already has, which a Plan neither causes nor makes worse. It is listed in the Plan for the owner to file separately, and is never an Issue or a Blocker for that Plan.
_Avoid_: existing bug, legacy issue, out of scope (alone)

**Risk flag**:
A declared property of a Plan, such as a data migration or an auth change, that raises the bar the Plan must clear. An **escalate** flag sends the Plan to the owner before any code; a **strict** flag lets it pass on its own only when every reviewer approves and every risk score reaches the strict bar.
_Avoid_: high risk, danger

**Accepted flag**:
An escalate-tier Risk flag that the owner has accepted for one Factory ticket. For that ticket's Plans, it raises the bar the way a strict flag does, instead of sending the Plan to the owner.
_Avoid_: override, waiver

**Gate decision**:
The factory policy's recorded outcome for a Plan, authorizing implementation, requiring a Revise, or sending the Plan to the owner. The Gate considers Council votes for reviewed Plans and, in a Workflow that allows it, can authorize an eligible Plan without a Council round.
_Avoid_: verdict, approval, routing

**Escalation**:
A Gate decision that hands a Plan to the owner, with its Blockers, to answer on the Factory ticket. Only Blockers, escalate-tier Risk flags, a strict Plan that misses its bar, or a Plan too weak to close become an Escalation; an Issue never becomes an owner question.
_Avoid_: human review, handoff

## Implementation

**Evidence block**:
The section of a Plan that names how to serve the app locally and which pages to screenshot before and after the change. Only a Plan that changes what a user sees has one.
_Avoid_: screenshot plan, visual spec

**Evidence branch**:
The orphan branch, beside the factory branch in the project repo, that holds an implementation run's before/after screenshots so the PR body can show them.
_Avoid_: assets branch, screenshot branch

**Ready check**:
The scripted test, at the end of an implementation run, of whether the factory may promote its draft PR on its own: every condition must hold, and any failure keeps the draft for the owner.
_Avoid_: safety check, auto-approve

**Diff review**:
The Council's independent reading of a finished branch's diff, before its PR opens, by the same three seats that reviewed the Plan. Only a clean diff review lets the ready check promote a PR; major findings get one fix pass and otherwise keep it a draft.
_Avoid_: code review (the project team's), self-review, second Council round

**Process deviation**:
A time the harness forced an implementation run off its own process, such as a task written in-session because its subagent could not start. Unlike a deviation from the Plan, any process deviation keeps the PR a draft.
_Avoid_: fallback, deviation (alone)

**Promotion**:
Marking the factory's draft PR ready for review by the project team, either by the ready check on a project that allows it or by the owner moving the Factory ticket to Team Review.
_Avoid_: publishing, undrafting, approval

## Design

**Factory Figma file**:
The Figma file, one per project and owned by that project's Figma account, where the factory builds every design using the project team's published library. The team's own design file receives a design only when the owner says so.
_Avoid_: project file, design file, team file

**Gap component**:
A component the factory builds in a Factory Figma file, from the project's code, because the team's published library lacks it. A design that uses one tells the team that the library needs it.
_Avoid_: local component, custom component, missing component

**Design brief**:
The shared statement of one piece of design work that every Variation is built from: the user's goal, the requirements, the design system constraints and the Design hypotheses to explore.
_Avoid_: spec, PRD, prompt

**Variation**:
One of the designs the factory makes for the same piece of design work, built from one Design hypothesis as editable frames in the Factory Figma file.
_Avoid_: concept, direction, option, alternative

**Design hypothesis**:
The premise about what matters most to the user, such as productivity-first or clarity-first, that makes one Variation differ from the others. Variations that differ only in color, type or spacing do not have different Design hypotheses.
_Avoid_: theme, style, approach

**Exploration**:
The mode that produces several Variations of the same work so the owner can choose between them. It aims for diversity, with only enough polish for the owner to judge each one.
_Avoid_: ideation, divergence, brainstorm

**Selection**:
The owner's decision after Exploration: keep one Variation, combine parts of several, ask for more Exploration, or reject them all. Selection always belongs to the owner. The Council may recommend a Variation, but it never selects one.
_Avoid_: approval, pick, design gate

**Refinement**:
The mode that improves only the design the owner selected, through repeated rounds of Council review, until it clears the bar or runs out of rounds.
_Avoid_: hill climbing, polish, iteration

**Design review**:
One reviewer's evaluation of one revision of a design, made from its rendered screenshot and the Design brief alone, never from the designing agent's own rationale. A critical usability or accessibility defect fails the design, whatever its score.
_Avoid_: critique, design QA, visual review

**Design approval**:
The owner's acceptance of a refined design, which ends design work. A design that clears the Council's bar is handed to the owner for Design approval and is never approved without them.
_Avoid_: sign-off, final review, Promotion

**Design handoff**:
The record of an approved design, kept on the Factory ticket, that holds everything planning needs to start from that design at any later time without asking the owner. Every Design approval produces one, including when the owner stops at the design. It holds the design as approved: if the approved frames change afterwards, planning stops until the owner approves again.
_Avoid_: spec, design notes, dev handoff

**Calibration set**:
A fixed set of design briefs, with designs the owner considers excellent and the owner's own scores for them, that the factory's design reviews and any added design skill are measured against.
_Avoid_: benchmark, eval set, golden set

## Operations

**Workflow**:
The named sequence of stages and gates a project's tickets go through, from triage to PR. Each project runs exactly one; the default is the standard Workflow, in which every Plan gets a Council round.
_Avoid_: pipeline, mode, flow, pilot, arm

**Sweep**:
A scheduled pass over the factory's record that catches what the event triggers missed: it restarts a run that died, starts a run whose trigger never fired, closes the Factory ticket of a merged PR, and repairs each repo's Account pin. It acts only on statuses, times and PR states, and starts at most one run per pass.
_Avoid_: cron, reconciler, janitor

**Account pin**:
A repo's own git config naming the GitHub account every plain `git` command in it uses, written by `github_account.py --pin` and kept by the sweep. It lets T3 prepare a worktree before any skill runs, when gh's active account cannot reach the repo.
_Avoid_: credential override, account switch

**Stale limit**:
How long a ticket may sit in a running status (Planning, Plan Review, In Progress) with no factory comment before the sweep judges its run dead and restarts it, once.
_Avoid_: timeout, TTL

**Trigger owner**:
The one Runner whose scheduled tasks receive a project's triggers: its webhooks point there and its sweep runs there. Any Runner may be able to run a project, but each project has exactly one Trigger owner at a time, so no ticket is acted on twice.
_Avoid_: main machine, factory machine, the runner (alone)

**Control Center**:
The owner's own view of the factory, run on whichever machine the owner is at: it shows the factory's record across every project and edits the factory's config. It never starts, moves or decides work; it links out to where that happens.
_Avoid_: dashboard (alone), Factory OS, control plane, admin panel

## Mention replies

**Upstream mention**:
A comment on an Upstream ticket that mentions the factory's owner.
_Avoid_: tag, ping, Jira mention

**Mention reply**:
The factory's comment answering one Upstream mention, posted as the owner.
_Avoid_: auto-reply, bot response, Jira reply

**Reply Council**:
The set of independent reviewers who each judge the same Mention reply draft for accuracy in one round.
_Avoid_: council review, validation council, accuracy panel
