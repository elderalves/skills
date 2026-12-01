# Mention replies are a second Upstream write path

The factory wrote to an Upstream ticket once, at promotion, with the PR summary (`alves-factory-implement/references/upstream-comment.md`). The owner wants an auto-reply when an `RTP-` comment mentions him, gated by a Reply Council for accuracy.

We allow Mention replies as a second write path: a separate Upstream comment posted as the owner, only on unanimous Reply Council approve, audited on its own Factory ticket with the posted comment id, footer-marked as auto-reply. A Council block never posts; the owner's explicit proceed posts verbatim with an override marker.

## Considered Options

- No auto-reply, owner replies by hand: rejected, this is the request.
- Post draft without Council: rejected, hallucinated reply is worse than silence.
- Edit the promotion comment instead of a new comment: rejected, conflates implementation record with conversation.

## Consequences

- Mention runs need loop guards (skip own comments, skip already-replied commentId, ignore edits) and their own Jira rule + token on the same Trigger owner.
- `RTP-` feeds several repos, so the run must resolve the comment's repo by context like Triage does (ADR 0007), and file in that entry's Linear project.
