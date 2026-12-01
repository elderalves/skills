# The gate decides on votes, not scores

A Plan goes to Implement when every Council seat approves, and a seat's vote follows from its Blockers and non-minor Issues. The Plan score is kept on the record as a trend but no longer gates, except for Plans with strict-tier flags, which keep every-seat-approves plus a risk score of at least 90. When the revision cap is reached with no Blocker open and no seat below 75, a **Closing Revise** fixes or declines each open Issue and the Plan goes to Implement with no further round; the cap escalates only for Blockers, a strict Plan that misses its bar, or a seat below 75. Under the score bar (average 90, lowest 85, spread 10), RTP-49660 took 4 runs and 13 rounds on a one-line change: the requirements seat never scored above 87.8, three of the four Escalations had no Blocker and missed only the average, Issues about races that already existed were turned into owner questions, and the owner answered "follow your recommendations" every time.

## Considered Options

- Keep the score bar but lower it (average 85, lowest 80): rejected, because round-to-round noise of about 3 points on one Plan, and one seat's systematic strictness, would still decide the outcome.
- Implement on either the lower bar or unanimous approval: rejected as two rules to explain where one suffices.
- Let the run adopt its own recommendation for a Blocker and continue: rejected; material decisions stay with the owner, and the other changes remove the Escalations that weren't Blockers.

## Consequences

A Plan can now reach implementation with an open minor Issue, or with an Issue the planner declined at the cap that no seat confirmed. The Closing Revise's resolution table (Fixed or Declined, with evidence) goes in the Plan Approved comment, and the implementation's Diff review and tests are the remaining checks. Planners and reviewers both follow the Known pre-existing rule: behaviour the base commit already has, which the Plan doesn't make worse, is listed for the owner and never becomes an Issue or a Blocker.
