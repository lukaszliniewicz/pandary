# Documents and papers

Pandary keeps invoices, letters, receipts and other papers in the same catalogue
as ordinary things. Use general capture to photograph a paper or upload a PDF;
a document-capable processing profile recognises it and continues into extraction.
Choosing the Document kind is optional. Ordered pages belong to one document
revision, rather than becoming child records.

## Capture and processing

New profiles support document recognition and a conditional `document_extract`
stage. Other profiles can create a draft through **Settings → Processing → Enable documents**. Test
and activate it before use. Text-only workflows need an explicit image-capable
role. Ordinary captures can run while that assignment is missing; a recognised
document waits for an executor.

Native provider processing and passive MCP processing share frozen source
identities, page schemas and revision rules. PDFs are rendered to page images,
including their first page for catalogue recognition. Each page has a separate
stage attempt. Manual retry reuses frozen images and successful page outputs.
Missing results prevent assembly; a valid `unreadable` result produces an
explicitly partial document. Cancelled or invalid output cannot become a revision.

Automatic extraction requires a confident document classification without book
or multi-object ambiguity. An explicit Book keeps its book workflow. Mixed
captures do not silently combine selected papers with unrelated objects.
Adding, removing or reordering originals invalidates an earlier source manifest;
start fresh processing for the changed record.

## Reading, review and correction

The record's **Document** tab shows ordered pages, details, uncertainties,
original links and HTML/Markdown exports. Accept or reject the extraction through
review. Acceptance assigns the built-in Document kind. Existing custom kinds
and book bindings are protected from implicit replacement.

Correcting text, document details or page order creates a user revision. Previous
revisions and originals remain available. Reprocessing an accepted or edited
document creates a separate proposal and cannot overwrite the chosen version.
Conflicting saves require a fresh record version. Retry an interrupted save with
the same operation identity and payload to avoid duplicate revisions.

HTML is canonical. The server allows semantic text, headings, lists and tables,
including bounded merged cells, and strips executable content, styling and remote
resources. Readers also disable scripts and network access. Plain text and Markdown
are derived server-side with pinned normalization recipes. Markdown preserves
merged tables as HTML. The transcription does not reproduce the original layout.

Printed facts carry source-page references. Dates and currencies retain what is
printed; totals use exact decimal strings. Conflicting page facts remain in the
text and are omitted from combined metadata. Extraction does not infer payment
status or initiate payment, calendar, email or other external actions.

Server search indexes the entire selected document, including later pages.
Rejected, superseded and stale-source bodies do not replace that text. Semantic
embedding input remains bounded. If PostgreSQL cannot fit a body into its full-text
vector, the complete text is retained and matched at query time. These unusually
large records can search more slowly and use a text prefix for relevance ranking.

Android caches the selected body and latest pending proposal for offline reading.
Historical bodies, original files and correction/review use the web app. The cache
marks incomplete copies; offline Find indexes a bounded prefix and can differ
from server search. Details are isolated by workspace and node identity and do
not replace locally retained capture files.

## Categories

New workspaces seed **Documents** with Personal records, Bills, Manuals,
Warranties, Photographs, Letters, Receipts, Invoices, and Contracts and agreements.
Existing workspaces can preview and explicitly import the Documents pack;
conflicts and previously installed pack revisions require review. Existing category
policies are preserved. Fresh categories suggest date, sender and reference;
invoices and bills also suggest invoice number, due date, total and currency.
Categories organise records independently of kind. Extraction works without a pack.

## MCP and native API

`capture_upload_prepare`, `capture_upload_put`, `capture_upload_status`,
`capture_finalize` and `capture_status` use the durable upload and ingestion API.
Uploads send actual bytes, not a server-side filename or URL. Use stable upload,
batch, entry, observation and operation UUIDs for replay.

`capture:write` permits upload and ingestion. `default` or `pinned` processing also
requires `processing:run`; choose `none` for capture only. Every integration needs
`catalogue:read`. Explicit review and correction need `review:write`. Existing
credentials gain no scope. See [integration permissions](integrations.md#permissions).

Read history with `document_get`, a selected revision with `document_revision_get`,
and export with `document_export`. Compact responses omit bodies; request
`detail="full"` to read the text. Passive packets carry the exact frozen page ID
and schema. Submit one result per page and explicitly review the assembled result.
Native routes appear in the [API contract](../packages/contracts/openapi.json).

For larger local files, `pandary.mcp_upload.upload_file` streams the MCP client's
file to the scoped binary API and returns an upload-session UUID for finalization.
It checks hashes, byte counts and API origin, rejects redirects and does not let
the server read arbitrary client paths.

## Resource boundaries

Original files are capped at 64 MiB. Extraction accepts at most 32 logical pages
and 64 MiB of frozen images. Image originals are oriented at full resolution,
with a 25-million-pixel page limit and a 16 MiB encoded-page limit. PDF rendering
uses 300 DPI, at most 25 million pixels per page and 100 million pixels in total,
a 60-second subprocess timeout and a 1 GiB address-space limit. Pixel limits can
reject a PDF before its logical page limit. Encrypted, corrupt or excessive PDFs
fail explicitly and retain their originals.

Normalized HTML, Markdown and plain text together are capped at 4 MiB per revision.
Detail responses include the selected and latest pending bodies plus at most 20
history summaries; historical bodies can be fetched separately. MCP inline upload
accepts a complete base64 body of at most 8 MiB decoded. Larger files use the helper
or binary API, capped at 64 MiB. Passive packets and page results retain the existing
24 MiB and 1 MiB transport limits.

Database downgrade guards preserve document revisions, used processing-profile
successors and oversized search bodies, including retained history. When a guard
refuses a downgrade, rollback requires restoring a backup made before the upgrade.
