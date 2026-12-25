# Outbox delivery and dead-letter recovery

Pandary uses PostgreSQL as the durable authority for background work. Valkey and
Taskiq carry wake-up messages, but losing or duplicating a broker message cannot lose
the corresponding work item and must not make a delivery appear successful.

## Records and identity

`outbox_events` stores the logical work item. Each broker publication creates an
immutable `outbox_delivery_attempts` row before broker I/O with:

- a workspace and outbox-event identity;
- a retry generation and generation-local attempt number;
- claim, publication, start, heartbeat, and completion timestamps;
- a bounded state (`claimed`, `published`, `running`, `succeeded`, `failed`,
  `interrupted`, or `superseded`); and
- a classified failure code plus safe operator-facing detail.

`current_delivery_attempt_id` is the event's fencing token. A worker may execute only
the current attempt in the current generation. A duplicate message for an already
running or terminal attempt is acknowledged without running the handler again. A
late worker cannot overwrite the state of a replacement attempt.

The queue is intentionally at-least-once rather than falsely claiming exactly-once
delivery. Catalogue projections, embedding generations, processing-run leases, and
other handlers retain their own idempotency boundaries for the narrow crash window
where domain work committed before the delivery completion record.

## Automatic attempts and leases

The dispatcher claims eligible events with `FOR UPDATE SKIP LOCKED`, increments the
current generation's attempt number, persists the new attempt, and only then asks the
broker to publish it. A confirmed publication receives a work lease. A running worker
heartbeats that lease every minute.

If publication or handling fails, Pandary applies bounded exponential retry. The
tenth automatic failure enters `dead_letter`. If a claim or work lease expires, the
prior attempt becomes `interrupted` with `delivery_lease_expired`; the dispatcher
then creates a distinct attempt. Process termination therefore leaves inspectable
evidence rather than an ambiguous counter update.

Handler success is committed before the event is marked complete. For handlers that
do not commit internally, the worker explicitly commits their domain transaction;
the event cannot report `completed` while silently rolling back the projection.

`notification.send` is a webhook topic. Its handler records a final refusal on the
channel and completes, while a transient answer or connection error is retried like
any other delivery. A dead-lettered notification records a short error on its
channel as well. See [notifications](notifications.md).

## Failure privacy

Raw exception strings are never written to the outbox ledger. They can contain
provider URLs, request material, or credentials. Pandary maps failures to stable codes
such as `broker_publish_failed`, `downstream_timeout`, `downstream_unavailable`,
`database_operation_failed`, and `invalid_work_item`, with deliberately generic
details. The broker receives only a redacted failure code from the task.

## Manual recovery

Only a `dead_letter` event can be manually retried. The mutation requires both the
normal CSRF-or-bearer boundary and an `Idempotency-Key`. A successful recovery:

1. records a workspace audit event with the old generation and attempt count;
2. preserves every prior attempt;
3. increments the retry generation and resets its automatic attempt budget;
4. clears the current-attempt fence and classified failure; and
5. makes the event immediately dispatchable.

Repeating the same idempotency key returns the original response. A different retry
request while the event is no longer dead-lettered receives HTTP 409. Pending,
publishing, published, completed, and automatically waiting events cannot be forced
through this endpoint, preventing accidental duplicate execution.

`GET /api/v1/jobs/{event_id}/attempts` exposes workspace-scoped history. The Activity
screen distinguishes an outbox delivery from its related processing run using
`record_type`, shows generation/attempt identity, and expands the delivery ledger.
This avoids the former ambiguity where both records could have `kind=processing.run`
and the UI could call the wrong retry endpoint.

## Recovery invariants

Relevant integration tests exercise these observable guarantees:

- a real catalogue projection commits before delivery success;
- duplicate in-flight messages do not invoke the handler twice;
- worker cancellation is recorded as an interrupted retry;
- an expired lease is preserved and fenced from its replacement;
- handler and broker exception text containing a synthetic credential never reaches
  stored failure detail;
- the tenth publication failure dead-letters the event; and
- manual retry is state-restricted, idempotent, audited, workspace-scoped, and keeps
  the old generation's history.
