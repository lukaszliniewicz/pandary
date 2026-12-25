# Guarded catalogue research tools

Pandary's models never receive an unrestricted HTTP client. A processing-stage
revision may reference an immutable tool-policy revision, and that policy grants only
named, schema-validated tools through selected connections. Every accepted call is a
workspace-scoped durable `ToolRun`; every usable result is an
`ExternalEvidenceArtifact` explicitly treated as untrusted data.

## Book-enrichment order

The `book_enrichment` task follows one bounded sequence:

1. `books.lookup` queries the configured Google Books and/or Open Library adapter.
2. A non-empty structured candidate list stops the fallback.
3. A catalogue miss or guarded catalogue failure may call `web.search` with the fixed
   purpose `book_metadata`, but only when the policy enables automatic book fallback.
4. The first policy-safe search result may be passed to `web.read` through Jina Reader.
5. Each result is independently attributed and enclosed in a bounded untrusted-data
   envelope before the model sees it.

The fallback query is assembled by the server from an ISBN or title evidence and is
limited by `maximum_query_characters`. If an observation has no provisional title,
its note can become the title evidence; the settings UI says this explicitly. General
automatic Web queries remain denied unless `allow_sensitive_queries` is enabled.

## Connection profiles

### Google Books

- An API key is required and encrypted in the credential vault.
- The standard endpoint is `https://www.googleapis.com/books/v1/volumes`; an override
  must remain on the official hostname.
- Pandary sends at most 20 requested results, below the API's 40-result documented
  maximum, and caps the raw JSON response at 4 MB.
- Google recommends identifying public-data requests with an API key; see the
  [Google Books API usage guide](https://developers.google.com/books/docs/v1/using).

### Open Library

- A contact email address or application URL is required and sent in the `User-Agent`.
- The standard endpoint is `https://openlibrary.org/search.json`; an override must
  remain on the official hostname.
- The UI starts at a conservative 60 requests/minute and one concurrent request.
  Open Library currently documents 1 request/second for unidentified traffic and 3
  requests/second for identified applications, and asks clients to cache responses;
  see the [Open Library API guide](https://openlibrary.org/developers/api).
- Raw JSON is capped at 4 MB before normalization.

### Jina Search and Reader

- Search requires an API key. Credentials are sent only as a bearer header to the
  configured Jina service endpoint.
- Search defaults to `https://s.jina.ai`; regional subdomains such as
  `https://eu.s.jina.ai` are accepted. Reader defaults to `https://r.jina.ai`.
  Overrides cannot point outside those service domains.
- The UI starts at 90 requests/minute and two concurrent requests. This stays below
  the currently documented 100 search requests/minute for a free API key; Reader has
  a separate, higher documented allowance. Limits can change, so administrators
  should verify them in the [Jina Reader and Search documentation](https://jina.ai/en-US/reader/).
- Each raw response is capped at 2 MB. Pandary discards the provider envelope and
  keeps only bounded title, URL, snippet/document fields, safety flags, and a small
  allowlist of primitive usage/rate metadata.

## Budgets and execution controls

A policy enforces:

- maximum calls per stage;
- one wall-time deadline across lock waits and external I/O;
- maximum input and normalized-output bytes;
- an optional estimated USD cost per stage;
- permitted result/read domains;
- maximum outbound query characters;
- separate privacy consent for bibliographic fallback and general automatic search.

Connections enforce a durable sliding one-minute request count and a PostgreSQL
advisory-slot concurrency limit. When a policy has a monetary cap, a Jina connection
must declare `estimated_cost_per_call`; Pandary refuses to pretend an unknown cost is
zero. Catalogue adapters currently use a zero estimated request cost.

## Changing and retiring a connection

An active connection can be renamed, and its key replaced after the new one has passed a
test. Its other settings are fixed, because earlier research refers to them: add a new
connection and retire the old one. Retiring is refused while an active policy grants the
connection. A restored connection is an untested draft that keeps its settings and key.

## Idempotency, cache, and provenance

An idempotency key is serialized by a workspace-scoped PostgreSQL advisory lock. A
replay must match the active policy, tool definition, and canonical argument hash;
otherwise it receives a conflict. The original successful run and artifact are
returned without another request.

When connection caching is enabled, the key also includes workspace, immutable tool
definition, connection, and canonical arguments:

- a fresh match creates a new attributed `ToolRun` with `cache_status=hit` and reuses
  the content-addressed artifact;
- identical concurrent misses serialize behind one cache-key lock, avoiding a
  provider stampede;
- an expired-but-still-eligible result may be returned with `cache_status=stale` only
  after a real refresh attempt fails;
- cache hits and idempotent replays do not consume the connection's external-request
  rate budget;
- a successful revalidation refreshes the artifact timestamp while the new run keeps
  the fact that an external request occurred.

The artifact checksum covers tool/connection identity, source, canonical argument
hash, and normalized result. Run records retain redacted argument keys, byte count,
hash, latency, output size, estimated cost, bounded provider usage, and artifact ID.
Raw query strings and credentials are not stored in `ToolRun` diagnostics.

`expires_at` and the retention class are recorded. Automated evidence garbage
collection remains incomplete; expiry is not presented as deletion.

## Hostile-source handling

Search-result URLs are canonicalized and filtered through the policy's public-HTTPS
and domain rules before they can be selected. Pandary never directly fetches the
result URL: `web.read` sends the validated URL to the fixed Jina Reader endpoint with
redirect following disabled on Pandary's client. A Reader response cannot substitute
a different source URL; the requested validated URL remains authoritative.

Retrieved strings are normalized, stripped of hidden control/bidirectional markers,
bounded, and scanned for instruction overrides, role impersonation, tool requests,
secret requests, and prompt-boundary markers. Suspicious content is preserved as
evidence and flagged rather than silently rewritten. Prompt serialization escapes
all `<`, `>`, and `&` characters and produces complete JSON even when a large result
must be truncated. Consequently retrieved text cannot synthesize a closing
`untrusted-external-evidence` or `user-evidence` marker.

HTTP error bodies, request headers, keys, and URLs are not copied into failure
details. Cooperative cancellation marks an in-flight tool run `cancelled`; replay of
a processing run marks tool attempts attached to an abandoned stage
`worker_interrupted`, so neither path leaves a permanent `running` record.
