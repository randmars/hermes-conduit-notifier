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

Owner-local code calls `Store.private_draft(board, card, conversation, part, id)`
on the same store to obtain `(sha256, length, bytes)` after integrity validation.
A mismatched selector returns no draft; corrupt bytes fail closed. Use the receipt
to match the expected digest and length. Do not print or serialize this tuple.
The BLOB is in a separate table inside the owner-only Conduit store directory;
keep the database and its SQLite sidecars and backups private. This is local Unix
owner isolation, not encryption or an isolation boundary between programs that
run as the same user. A P# or digest does not grant access. There is no draft body
in generic receipts, feed or tool payloads, and this change does not add a client
viewer or remote read endpoint.

`kanban_draft` is distinct from ordinary `kanban` questions. Native review choices
only record a status in Conduit; they do not wake a chat, route an answer to
Kanban, approve any external action or send anything. This source change does not
wire a producer, deploy a migration or enable a live intake path.
