# Distinguish Audit tickets from implementation work

Each requested UX audit has a dedicated Audit ticket in the target project's Factory tracker for execution, publication and feedback history, including audits that propose zero implementation tickets. Implementation candidates link back to it and alone consume Discovery capacity or enter the Backlog → Ready authorization flow.

Current factory triggers and Sweep infer implementation work from project and status, so the distinction must be checked at every implementation entry point, including direct invocation and promotion. We chose an explicitly enforced audit kind over placing audit records in a separate tracking project or relying on a label/status convention: it keeps related work together while preventing an audit from accidentally starting implementation.
