# The Factory tracker is the factory's record

Every plan, review, decision and escalation lives on the Factory ticket in the owner's Linear, never in the project's repo or Upstream tracker. Runners are disposable and the factory works in projects it does not own, so each run rebuilds its state from the Factory ticket, and a project receives only the implementation (a PR) plus one concluding comment on its Upstream ticket.

*Amended by [ADR 0009](0009-approved-discovered-tickets-are-filed-upstream.md):* a project also receives the Upstream ticket of a Discovered ticket the owner approved.

*Amended by [ADR 0014](0014-publish-ux-reports-in-project-collaboration-tools.md):* a project may also receive a UX report and its human discussion in its configured collaboration tools; the Factory ticket retains the execution record and links to that report.

*Amended by [ADR 0016](0016-distinguish-audit-tickets-from-implementation-work.md):* a requested UX audit has an Audit ticket distinct from the implementation tickets it may propose.

## Considered Options

- Committing `.factory/<ticket>/` artifacts to a branch in the project repo: rejected because client repos would carry factory internals and audit trails would be split across many repos.
- A separate artifacts repo owned by the factory's owner: rejected for v1 because the Factory tracker already gives the owner a human interface, triggers and history in one place.
