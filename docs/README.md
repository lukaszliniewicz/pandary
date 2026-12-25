# Pandary documentation

## Run a server

- [Installing Pandary Server](server-installation.md): both ways, the first sign-in, backups,
  upgrades and what to do when something doesn't work.
- [Server operations](server-operations.md): certificates, restoring, sign-in protection,
  mail, keys and removal, for servers that the installer set up.
- [User administration](user-administration.md): accounts and forgotten passwords, from the
  command line.
- [Model providers](model-providers.md) and [Provider guardrails](provider-guardrails.md):
  hosted and local models, and limits on what they may cost.
- [Background transcription](background-transcription.md): turning voice notes into text.

## Use Pandary

- [Catalogue semantics](catalogue-semantics.md): kinds, categories, properties, parts, loans,
  stock, values, requests, and how they fit together.
- [Document capture](document-capture.md): letters, invoices and PDFs.
- [Notifications](notifications.md): email, ntfy, Gotify and webhooks.
- [Shared links](share-links.md): show one record to somebody without an account.
- [CSV files](csv.md) and the [workspace export](export-format.md): moving data in and out.
- [Permanent deletion](permanent-deletion.md): emptying the Trash for good, and what stays.

## Connect other programs

- [MCP](mcp.md): let an assistant search, tidy up and work through the queue.
- [Integration access and app passwords](integrations.md)
- [Guarded research tools](guarded-research-tools.md): what a model may look up, and where.

## Label printers and the Android app

- [Android label printing](android-label-printing.md)
- [Printer catalogue](../packages/printer-catalog/README.md)
- [Android synchronization](android-sync-protocol.md)
- [Android development](../apps/android/README.md)

## How it is built

- [Architecture](architecture.md): components, boundaries, durability and trust.
- [Deployment](deployment.md)
- [Authorization and concurrency](authorization-and-concurrency.md)
- [Processing execution](processing-execution.md)
- [Outbox recovery](outbox-recovery.md)
- [Review workbench](review-workbench.md)
- [Image derivatives](image-derivatives.md)
- [Architecture decisions](adr/README.md)

## Contribute

- [Contributing](../CONTRIBUTING.md): run it from source, checks, translations.
- [Quality policy](quality-policy.md)
- [Polish](polish-style.md): style and terms of the Polish translation.
- [API development](../services/api/README.md) and the
  [generated API contract](../packages/contracts/README.md)
- [Development distribution](development-distribution.md): try a commit on your own server.
- [Evaluation harness](../evals/README.md): compare models on your own examples.
