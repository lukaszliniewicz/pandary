# Provider capacity, token, and spend guardrails

Pandary enforces hosted and self-hosted model capacity by capability and configured
endpoint, not by recognizing a vendor model name. Generation, catalogue embeddings,
interactive semantic queries, background indexing, embedding projection probes, and
billable model-endpoint probes all use the same durable provider-invocation ledger.
Provider catalogue discovery and connection-only tests do not run inference and are
therefore outside this billable-call envelope.

## Policy layers

Each provider connection has an editable `budget_policy`. Its defaults are deliberately
safe for an existing installation: `observe` mode, no request/token/dollar ceilings,
4,096 reserved generated-output tokens, 1,024 reserved tokens per media input, and
denial of unpriced calls if an administrator later enables a dollar cap.

The policy supports:

- aggregate requests per minute and tokens per minute across all endpoints on the
  connection;
- UTC-day and UTC-calendar-month USD caps;
- a minimum USD reservation for an otherwise unpriced call;
- configurable default generated-output and per-media token reservations; and
- `observe` or `enforce` mode.

An immutable model endpoint may add stricter `requests_per_minute`,
`tokens_per_minute`, `input_token_reservation`, `output_token_reservation`, or
`token_reservation_per_request` values. Endpoint limits do not enlarge the provider
envelope. Provider `concurrency_limit` is separately enforced across API and worker
processes with the same PostgreSQL advisory-slot namespace.

`observe` records an allowed decision plus every would-be breach. `enforce` commits a
denied invocation and returns a stable, redacted reason before external I/O.

The would-be breaches are stored in the `policy_decision` column of
`provider_invocations`, and no screen or API endpoint shows them, so compare the totals under **Usage & limits** with the limits you have in mind before you
switch to `enforce`.

## Durable call boundary

Every covered call follows this order:

1. acquire provider concurrency capacity;
2. take a workspace/provider transaction advisory lock, reconcile expired attempts,
   estimate tokens and cost, and evaluate provider plus endpoint limits;
3. commit either a durable `reserved` row or a durable `denied` row;
4. transition the reservation to `running` immediately before external I/O; and
5. reconcile provider counters, pricing, state, and safe failure detail after the
   response or exception.

The transaction lock serializes limit decisions across processes, so simultaneous
workers cannot all observe the same remaining RPM, TPM, or spend allowance. Interactive
embedding work fails quickly when every concurrency slot is occupied; background
delivery can retry it. Processing workers wait for temporary RPM/TPM capacity while
continuing to poll cancellation and lease ownership.

The ledger states are:

- `reserved`: allowed, but bytes have not been sent;
- `running`: external I/O may have begun;
- `succeeded` or `failed`: a terminal response outcome is known;
- `outcome_unknown`: transport/process expiry prevents a reliable billing conclusion;
- `denied`: policy prevented external I/O; and
- `expired`: an unsent reservation expired and its reserved cost was released.

On the next serialized reservation, an expired unsent row becomes `expired`. An
expired `running` row becomes `outcome_unknown` and remains conservatively accounted.
Late code cannot start an expired reservation. Provider HTTP bodies, request headers,
credentials, URLs, and raw exception messages are never copied into the failure fields.

## Token and cost accounting

Text input starts with a conservative four-characters-per-token estimate. Each media
input reserves the larger of its configured media floor or one token per KiB. A
generation call adds the configured output reservation; a bounded model probe uses
its actual eight-token response ceiling instead. Endpoint reservation floors are then
applied.

Cost reservation uses the endpoint revision's immutable
`pandary.token-pricing.v1` snapshot. A USD cap rejects unknown pricing unless the
policy allows it or defines a non-zero minimum USD reservation. Reserved, actual, and
accounted currencies are stored separately: a fallback USD reservation cannot vanish
when an endpoint later reports a non-USD estimate. Actual provider counters replace a
compatible reservation after completion; absent or incompatible counters leave the
conservative reservation accounted.

The limits are safety controls, not a provider invoice. A remote provider can apply
different rounding, cached-token, long-context, service-tier, failure, or asynchronous
billing rules. Pandary never converts currencies and intentionally keeps an uncertain
sent call charged at its reservation until an explicit reconciliation feature exists.

## Administration and API

The Web provider settings screen shows each connection's policy mode and limits.
**Usage & limits** exposes current minute usage, accounted UTC-day/month spend,
remaining caps, active reservations, denials, and the most recent safe denial reasons.
New connections can establish observation/enforcement and basic limits during setup.
Embedding endpoint forms accept the same stricter endpoint-rate JSON as generation
endpoints.

The administrator-only API is:

- `GET /api/v1/providers/{provider_id}/budget` for normalized policy and live usage;
- `PUT /api/v1/providers/{provider_id}/budget` with `expected_version` for an audited,
  optimistic update.

Budget edits remain possible for an active connection because they are operational
controls, while a retired provider is immutable. Other provider/model configuration
continues to use immutable revisions and lifecycle rules.

## Limitations

Pandary does not reconcile provider invoices, convert currencies, export the usage ledger or
send an alert when a limit comes near, and there is no browser for single invocations.
