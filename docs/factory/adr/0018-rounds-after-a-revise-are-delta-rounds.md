# Rounds after a Revise are Delta rounds

Every Council round after a Revise is a **Delta round**. All three seats still review, so `min_reviews` and Council fidelity hold, at medium reasoning effort. Each seat checks only the previous round's Issues and the parts of the Plan the Revise changed. A new Issue found in text the Revise left untouched can't stop the Plan. When every round was a full fresh review, runs looped: RTP-49542 scored 93.3, then 93.9, then 94.8, and in each round one seat found a single new "major" Issue, until the revision cap escalated a good Plan after 9 reviews and 2 Revises. Round 0 is where the Council reads the whole Plan; later rounds confirm the fixes.

## Considered Options

- Re-run only the seats that voted revise, and carry the other scores forward: rejected, because the gate's `min_reviews` and fidelity checks expect three reviews of each revision.
- Keep full rounds and only lower the revision cap: rejected, because the loop would end sooner at the same outcome, escalating a Plan that scores above 90.

## Consequences

A defect that round 0 missed in untouched text now reaches implementation, where the diff Council and the tests are the remaining checks. To reduce the Issues that drove the loop, the planner is also told the factory's implementer rules (`task <N>` in every commit header, no PR or CI steps inside tasks).
