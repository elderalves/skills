# Plans specify contracts, not code

A factory Plan's tasks give files, signatures, the behaviour each test pins and the commands to run, but not the implementation itself. Exact code appears only where its exact text matters, such as a regex, a migration or configuration, and a Plan aims to stay under about 30 KB. This is a deliberate departure from `writing-plans`, which asks for complete code in every step and forbids "Similar to Task N". Under that rule, factory Plans grew to 17–143 KB: the implementation was written once in the Plan, read and checked line by line by three Council seats in every round, rewritten in every Revise, and then written again by the implementer. The architecture seat's input went from 0.6M tokens on an 18 KB Plan to 10.4M on a 143 KB one. The Council judges whether the approach is right, and the diff Council judges the code once it exists.

## Considered Options

- Keep full-code Plans and cut only the number of rounds: rejected, because Plan size multiplies the cost of every round and every Revise, so fewer rounds would still each be expensive.
- Contract-level tasks with no exception for exact text: rejected, because a regex, a migration or a config value is the part an unattended implementer most often gets subtly wrong, and the part a reviewer can only check when it is written out.

## Consequences

The implementer has more to work out unattended, and Plan reviewers can no longer catch a defect that exists only in code the Plan used to spell out. The diff Council and the implementer's tests now carry that check.
