# ADR 0018: Node deletion begins with a reversible server tombstone

Status: Accepted
Date: 2026-08-13

## Context

Archive is an everyday catalogue state, not deletion. A deletion workflow must hide a
record from ordinary use immediately, converge across offline clients, stop new AI and
printing work, preserve enough audit state to diagnose or restore the action, and
prevent a later backup restore from silently resurrecting a record that was finally
purged.

Deleting a `nodes` row directly is unsafe. Catalogue evidence, containment, lineage,
labels, reclassification, processing, embeddings and audit history have deliberately
different ownership and foreign-key rules. Android also needs an authoritative server
timestamp and version; treating any `404` as deletion invents both and cannot
distinguish a tombstone from an unknown identifier.

GDPR storage limitation and erasure rules do not prescribe one universal retention
duration. They require purpose-limited retention and erasure without undue delay when
the right applies, subject to the regulation's exceptions. CNIL additionally advises
either erasing personal data from backups or preventing deleted data from being
restored. These requirements apply according to the deployment and processing context;
“self-hosted” is not a blanket exemption.

## Decision

Pandary starts record deletion with a durable, workspace-scoped tombstone cycle:

- the server atomically sets `Node.deleted_at`, increments the authoritative node
  version, writes a content-free tombstone ledger row and emits deletion change/audit
  events;
- ordinary node, catalogue, ingestion-history, lineage, correction and print paths
  hide or redact the deleted record while retaining their underlying history;
- active processing receives a durable cancellation command. Terminal provider/tool
  writes recheck the live node and cancellation state immediately before persisting an
  artifact or candidate;
- print jobs that have not crossed the explicit send boundary are cancelled. A send
  transition locks and rechecks the live node;
- the receipt exposes only tombstone/node identifiers, authoritative deletion version
  and timestamps, purge deadline and restoration state;
- restore-deleted is a distinct, idempotent mutation. It is accepted only before the
  server-controlled deadline, increments the node version and closes that tombstone
  cycle. It does not restart cancelled AI or print work;
- the default grace is 30 days and the server setting is bounded to 1–365 days. A
  client never chooses or extends its own deadline;
- the first supported deletion is leaf-only. A node with a live child is rejected;
  subtree deletion and matching restore semantics require a separate decision; and
- the tombstone stores the node UUID without a node foreign key so the ledger can
  survive future physical purge and participate in backup non-resurrection.

`Archive` continues to mean retained but inactive. During grace, product language is
**scheduled for permanent deletion** or **hidden and recoverable until …**, never
**permanently deleted**.

## Update: permanent erasure (2026-12-23)

The reversible tombstone remains the first phase. A second, explicit phase now
erases the record's content on request from an owner or administrator, leaving the
`nodes` row as an empty shell for the history that points at it. The registry of table
decisions, the shared-media rules, the erasure ledger and the backup replay are
described in [permanent deletion](../permanent-deletion.md). The paragraph below
records the state at the time of the original decision; the hard purge it said was
unavailable is now implemented with the retention and restore-reconciliation pieces it
required.

## Consequences

The current contract is reversible deletion, not physical erasure. Committed media,
observations, values, lineage snapshots, embeddings and audit rows are not removed by
this change. Hard purge remains unavailable until Pandary has a retention/legal-hold
decision, reference-aware committed-media and embedding garbage collection, a purge
retry ledger, feed/watermark policy, and tested backup-restore reconciliation.

A future explicit data-subject erasure workflow must be able to bypass ordinary product
grace when applicable, record any lawful exception without copying the underlying
content into audit logs, and meet the applicable response deadline. A future purge may
remove the live node while leaving a minimized non-resurrection marker for only as long
as that operational purpose requires.

Pandary must not claim that all copies are gone while a live tombstone, retained
dependent row, backup, export, cache or audit reference remains. It must not present
archive as deletion or claim that every self-hosted deployment is outside data
protection law.

## Policy references

- [GDPR Article 5 (CNIL official text)](https://www.cnil.fr/fr/reglement-europeen-protection-donnees/chapitre2#Article5)
- [GDPR Article 17 (CNIL official text)](https://www.cnil.fr/fr/reglement-europeen-protection-donnees/chapitre3#Article17)
- [European Commission: storage limitation and data minimisation](https://commission.europa.eu/law/law-topic/data-protection/information-business-and-organisations/principles-gdpr_en)
- [European Commission: handling erasure requests](https://commission.europa.eu/law/law-topic/data-protection/information-business-and-organisations/dealing-requests-individuals_en)
- [CNIL: implement rights in applications, including backup non-restoration](https://www.cnil.fr/fr/preparer-lexercice-des-droits-des-personnes)
- [CNIL: retention lifecycle and intermediate archives](https://www.cnil.fr/fr/passer-laction/les-durees-de-conservation-des-donnees)
