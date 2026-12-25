# Workspace export format

A full export is a ZIP file with everything in one workspace that belongs to you: records,
places, notes, transcripts, documents and original files. Owners and administrators create
one under **Settings → Import & export**, or with
`GET /api/v1/export/workspace`.

It is meant for leaving Pandary, for keeping a readable copy and for use in other software.
It is not a backup of the server: Pandary cannot read it back in yet, and it has no
accounts, passwords or settings. To recover or move a server, use
[`pandaryctl backup`](server-operations.md#backups).

## Files

| File | Holds |
|---|---|
| `README.txt` | A short explanation for people |
| `definitions.json` | Kinds, properties, categories, tags, collections and saved views |
| `records.jsonl` | One record or place per line |
| `evidence.jsonl` | One note, photo set, recording or barcode per line |
| `documents.jsonl` | The current text of each document, one per line |
| `history.jsonl` | One move, split, merge or crop per line |
| `media.jsonl` | One original file per line, with its checksum |
| `media/` | The original files, unless they were left out |
| `manifest.json` | Format, version, options, counts and problems. Always the last file |

A download that broke off has no `manifest.json` and most programs refuse to open it.

`definitions.json` lists the workspace definitions and its saved views. Each entry in
`saved_views` has `id`, `name`, `query` (the stored search filters), `revision`,
`created_at` and `updated_at`.

Text is UTF-8. `.jsonl` files hold one JSON object per line. IDs are UUIDs and stay the
same between exports. Times are UTC in ISO 8601, such as `2026-12-22T16:30:00Z`. A key is
always present, and `null` means that Pandary has no value. New keys can be added within a
version, so ignore the ones you do not know. The version changes only when an existing key
changes its meaning or disappears.

All data files describe the same moment, even if someone edits the catalogue during the
export.

## Who said it, and has anyone checked it?

Pandary suggests values that nobody may have reviewed yet. Every suggested or entered value
carries:

- `source`: where it came from, for example `user`, `model` (AI) or `asr` (transcription);
- `review_state`: `proposed` (nobody has checked it), `accepted` or `edited`;
- `confidence`: the model's own estimate from 0 to 1, or `null`.

Rejected and replaced values are left out.

## `records.jsonl`

| Key | Meaning |
|---|---|
| `id`, `kind` | The record's ID, and the `key` of its kind in `definitions.json` |
| `title` | The name people see: `{"value", "reviewed"}`. `reviewed` is `false` for an AI suggestion |
| `description` | The description people see, in the same form |
| `entered_name`, `entered_description` | What was typed at capture, if anything |
| `parent_id`, `path` | The place or container it is in, and the titles from the outermost one down to it |
| `holds_items` | `true` if other records can be put into this one |
| `is_part` | `true` if it is fitted in the record named by `parent_id`, rather than kept in it |
| `code`, `former_codes` | The current record code, and earlier ones that still lead here |
| `state` | `captured`, `enriching`, `needs_review`, `ready` or `archived` |
| `created_at`, `updated_at`, `last_confirmed_at`, `archived_at` | Times. An archived record has `archived_at` |
| `left_as` | What became of an archived record: `worn_out`, `thrown_away`, `sold`, `given_away`, `lost`, `taken_apart`, or `null` if nobody said |
| `created_by` | The display name of the person who added it |
| `fields` | Text values: `key` (`title`, `description`, `search_description`, `ocr_text`, `transcription`), `value`, `source`, `review_state`, `confidence`, `evidence_id`, `updated_at` |
| `properties` | Structured values: `key`, `name`, `value`, `unit`, `source`, `review_state`, `confidence`, `evidence_id`, `updated_at` |
| `categories` | `key`, `path`, `source`, `review_state`, `confidence` |
| `tags` | `name`, `source`, `review_state` |
| `collections` | `id`, `name` |
| `book` | For books, the edition: titles, contributors, publisher, dates, identifiers and so on, with `source` and `review_state`. Otherwise `null` |
| `labels` | `token`, `human_code`, `marking_method`, `status`, and `payload`, the exact text in the QR code |
| `main_photo_id`, `photo_order` | IDs in `media.jsonl`. `main_photo_id` is `null` if none was chosen, and `photo_order` is empty if nobody has arranged the photos |
| `evidence_ids` | IDs in `evidence.jsonl`, oldest first |
| `extra` | Values from older versions and the Android app that have no field of their own |

Prices are properties whose `value` is an object with `amount`, `currency` and `basis`.

## `evidence.jsonl`

Evidence is what somebody captured, before anyone or anything interpreted it.

| Key | Meaning |
|---|---|
| `id`, `kind` | `photo`, `audio`, `note`, `barcode`, `scan`, `import` or `mixed` |
| `note`, `barcode` | The text as typed or read |
| `captured_at`, `received_at`, `captured_by` | When it was taken, when the server got it, and the person's display name |
| `records` | The records it belongs to: `id` and `role` (`origin`, `split`, `merged` or `later`) |
| `media` | Its files in order: `id`, `role` |
| `transcripts` | Text the server heard in a recording: `media_id`, `text`, `created_at` |

## `documents.jsonl`

`record_id`, `revision_id`, `source`, `review_state`, `completeness`, `created_at`,
`metadata`, `pages` and `plain_text` of the current revision. `pages` is Pandary's
structured text; see [document capture](document-capture.md).

## `history.jsonl`

| `type` | Other keys |
|---|---|
| `move` | `record_id`, `from_id`, `to_id`, `as_part` (it was fitted there), `reason` |
| `split`, `merge`, `crop` | `records`: `id`, `role`, `position` and a `snapshot` of the record at the time; and `detail` |

Each line also has `id`, `at` and `by`, the person's display name. IDs in the history can
belong to records that were deleted later and are not in the export. Their `snapshot` is
empty, and a merge's `detail` does not quote their values.

## `media.jsonl`

`id`, `sha256`, `bytes`, `mime_type`, `width`, `height`, `duration_ms`, `derived_from` (the
original it was cropped from), `derivation` and `file`. `file` is the path inside the ZIP,
such as `media/3f7a….jpg`, or `null` if files were left out or this one is missing on the
server. Two entries with identical content share one file.

Files are exactly as they were uploaded. Photos can contain the place where they were taken.

## `manifest.json`

`format` is `pandary.workspace-export` and `version` is `1`. The rest is `created_at`,
`pandary_version`, `workspace` (`id`, `name`), `includes_files`, `counts` and `problems`.

`counts` has `records` (with archived ones), `archived_records`, `evidence`, `files` and
`file_bytes`. The last two count what is in `media/`, so they are 0 if files were left out.

`problems` lists files that were missing on the server or no longer match their checksum,
each with `media_id`, `problem` (`missing` or `checksum_mismatch`) and `record_ids`, the
records affected. It is empty if all is well.

## What is left out

- Deleted records, their moves, and evidence that belongs only to them.
- Photos and recordings that were removed from a record, with their transcripts.
- Accounts, email addresses, passwords, sessions, devices, app passwords and notification
  settings.
- AI provider and tool connections, keys, processing settings, AI job history and usage.
- Rejected and replaced values, and earlier revisions of a document's text.
- Where a book's details were looked up.
- Printers, label stock, label designs and print jobs.
- Search indexes, previews and thumbnails.
