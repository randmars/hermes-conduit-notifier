# Private unsigned drafts in Needs you

`work_tool.headless_propose_draft` is a Python entry point for a trusted local
producer, not an agent tool, a CLI body argument, or an HTTP route. The producer
passes the exact `bytes` in process, with the immutable conversation and customer
part IDs and four short, public-to-the-card summary fields: customer, one-line
ask, HTTPS conversation link, and open facts. The combined caption must fit in
fewer than 300 characters; oversized captions are rejected, not truncated. Do not
put any draft text in these fields. The runtime supplies the board and card from
`HERMES_KANBAN_BOARD` and `HERMES_KANBAN_TASK`; neither may be missing.

A successful receipt contains the source selectors, `id` (P#), `status`, `sha256`
and `length` in bytes, never the body. `(board, card, conversation, part, sha256)`
identifies exactly one P#. Retries return its current status even if answered or
withdrawn. A different digest gets a new P# and withdraws the prior open revision
for that part in the same transaction. A different part is independent. The
producer must supply the current revision; an unseen digest does not establish
chronological order. A delayed retry of a known digest cannot reopen it.

Starting from the displayed P#, trusted owner-local code on the same Store calls
`Store.private_draft_for_item(id)` to obtain `(sha256, length, bytes)`. It resolves
the immutable reference recorded with that item, not the newest revision of the
part, and does not require the producer receipt. The producer can still use
`Store.private_draft(board, card, conversation, part, id)` to check all selectors.
Missing or mismatched selectors return no draft. Missing, corrupt or non-private
artifacts fail closed. Do not print or serialize the returned tuple.

SQLite commits the proposal and its digest/length reference together. Bytes are
written to `conduit/private-drafts/` (`0700`), in digest-named files (`0600`),
before the reference commits. This works with an existing ordinary registry
created under umask `022` without changing its permissions or writing draft bytes
to SQLite, its sidecars, or ordinary DB-only backups. An interrupted publication
can leave an unreferenced private file; it cannot resolve from any P#. Back up
the artifacts with the registry if exact readback must survive a restore, and
keep artifact backups owner-private. Use a trusted local profile home without
ACLs granting others access. This is local Unix owner isolation, not encryption
or an isolation boundary between programs that run as the same user. A P# or
digest does not grant access; neither an artifact path nor body enters generic
receipts, feed or tool payloads. There is no client viewer or remote read endpoint.

`kanban_draft` is distinct from ordinary `kanban` questions. Native review choices
only record a status in Conduit; they do not wake a chat, route an answer to
Kanban, approve any external action or send anything. This source change does not
wire a producer, deploy a migration or enable a live intake path.
