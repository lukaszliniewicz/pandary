# Processing execution, retries, and cancellation

Pandary treats a processing run as durable database state rather than as the lifetime
of one broker delivery. A broker message is only permission to try acquiring the run;
the run, its immutable configuration revisions, every provider attempt, and any
operator command remain inspectable independently.

## Ownership and replay

Only one worker may execute a run at a time. `processing_run_leases` stores a
crash-expiring lease keyed by processing-run UUID. A worker acquires it atomically,
heartbeats every 20 seconds, and extends it to 90 seconds. Another delivery receives a
busy result while the lease is live; after a crashed worker's lease expires, replay
can safely continue.

Each provider attempt is committed as a `running` `StageRun` before external I/O.
This deliberately exposes the unavoidable at-least-once boundary: a provider may
have accepted a request immediately before the worker dies. Pandary supplies a stable
attempt idempotency key wherever the adapter can send one, but does not pretend every
provider honors it. On replay, an abandoned `running` attempt becomes
`worker_interrupted`; any remaining automatic-attempt budget is then used.

A successfully parsed proposal, its artifact, metering data, stage outcome, and
catalogue proposal application commit together. Replay skips an already successful
stage. Accepted catalogue facts are separate records and are never silently replaced
by a new model proposal.

## Attempt and retry identity

`StageRun.attempt` is monotonically increasing for a stage within a processing run.
`retry_generation` separates the original automatic budget from an explicit manual
retry:

- generation 0 is the initial run;
- transient failures consume that stage revision's configured `maximum_attempts`;
- an operator retry increments the generation and receives a fresh bounded budget;
- old attempts remain immutable evidence and appear in latency/cost totals.

Transient HTTP statuses are `408`, `429`, `500`, `502`, `503`, and `504`. Transport
errors, timeouts, and malformed structured model output are also retryable. Ordinary
`400`-class request/configuration failures stop immediately. Unsupported evidence MIME
types skip that endpoint before any budget reservation or provider call; when no
configured endpoint supports the media, the stage fails permanently with the stable
`unsupported_media_type` failure code and no invalid-output artifact. Delay is
exponential from one second with bounded jitter and is capped at five minutes. A numeric or
HTTP-date `Retry-After` header, or a typed Google `google.rpc.RetryInfo.retryDelay`,
overrides the fallback within the same cap. Raw provider error bodies are never
persisted.

A rerun freezes its catalogue target in the new run's input manifest. If lineage has
split the source observation across several active records, `target_node_id` is
required and must name one active record linked to that observation. This keeps all
original media/note evidence available without applying new proposals to an arbitrary
split result. A sole active lineage result may be inferred safely.

Before sleeping, the attempt is committed as `retry_wait` with its next available
time and redacted failure code/detail. Once the wait completes it becomes
`superseded`, preserving the historical attempt. A replay observes the stored
available time instead of restarting the full delay.

## Provider concurrency

Connection-level `concurrency_limit` is enforced across workers and runs with
PostgreSQL advisory-lock slots keyed by workspace, provider connection, and slot
number. Waiting workers poll cancellation and lease health every 500 ms. This protects
a local model server or hosted quota even when several worker processes are active.
After acquiring a slot, a worker commits a serialized token/cost reservation before
external I/O. Provider and endpoint RPM/TPM plus UTC spend caps, including crash-safe
accounting, are described in [provider-guardrails.md](provider-guardrails.md).

## Cancellation

`POST /api/v1/processing-runs/{run_id}/cancel` appends one workspace-scoped cancel
command. Repeating the request returns the original command timestamp and creates no
duplicate command or audit entry. Commands deliberately do not foreign-key the live
run row, which lets an operator record cancellation without waiting behind a worker's
long transaction.

The worker checks commands before stages, while waiting for a provider slot, during
retry delay, and every 500 ms during an in-flight HTTP request. Cancellation aborts
the local HTTP task, marks unfinished attempts and the run `cancelled`, updates the
ingestion entry/batch, and leaves already committed successful proposals available
for review. It cannot prove that a remote provider did not finish a request whose
bytes were already sent, and it does not roll back earlier successful stages.

The final run transition takes a row lock and rechecks cancellation, preventing a
late completion write from overwriting `cancelled`. Completed states reject new
cancellation; an already-cancelled run remains idempotently cancellable.

## Usage, cost, and activity

Every response keeps the provider's original usage object and adds
`_pandary.schema = pandary.model-usage.v1` with normalized input, cached input,
cache-write input, visible output, reasoning output, modality, and total counters.
Malformed structured output retains usage when the provider supplied it.

Cost uses the immutable endpoint revision's `pandary.token-pricing.v1` snapshot. A
missing counter or price category stays explicitly `unavailable`; Pandary never
invents an input/output split from a total alone. Stage costs use decimal storage.
The activity ledger sums all attempt latency and cost but counts unique configured
stages, so retries remain financially visible without making a one-stage run look
like several stages. Mixed currencies are not collapsed into a misleading total.

## State outline

```text
runnable -> running -> succeeded / needs_review / partially_succeeded
                    -> retry_wait -> superseded -> next attempt
                    -> failed_permanent
                    -> cancelled
```

A whole run becomes `partially_succeeded` when at least one stage completed and at
least one exhausted its budget. Useful or uncertain proposals lead to `needs_review`.
The Web activity ledger exposes stage count, accumulated latency, estimated cost,
retry, and cancellation.

## Security and current boundaries

- Credential material is decrypted only for the selected call and is never included
  in usage, audit, retry, or diagnostic records.
- HTTP failure details retain the status code but not the response body, request
  headers, or provider credential.
- Raw malformed model text is a protected workspace artifact, bounded to 100,000
  characters; it is not emitted into operational logs.
- The execution lease and provider-slot locks rely on PostgreSQL and therefore do not
  support a non-PostgreSQL production backend.
- A processing profile can rotate through its configured primary and bounded fallback
  endpoints. There is no adaptive routing or automatic model substitution outside that
  configuration. Transactional field and bulk
  decisions, edit provenance, evidence context, multi-record split/merge, and
  per-result representative-image selection are documented in
  [review-workbench.md](review-workbench.md). Guarded catalogue/Web fallback, tool
  request-rate and estimated-cost budgets, durable caching, and hostile-result
  handling are documented in [guarded-research-tools.md](guarded-research-tools.md).
- Cancellation is cooperative and best effort across the external-call boundary; the
  UI must not describe it as provider-side revocation.

## Passive execution

A profile revision can select `execution_mode=passive`. The worker freezes a packet
and enters `waiting_external`, releasing its execution lease. A workspace-authorized
harness claims that packet with a renewable, expiring token and submits schema-checked
output. Submission and the resume outbox event commit atomically. The worker then
uses the frozen evidence contract and normal catalogue write ownership checks to
create reviewable proposals. See [MCP and passive processing](mcp.md) for the protocol,
limits, credentials and drain loop.
