# Shared links

A link shows one record to somebody without an account: a photo, a description, the
brand. It is for selling something, asking about it or telling an insurer what was lost.
An owner or administrator makes one with **Share** on a record, on the web or under
**More** in the Android app, and copies it once.

## What a link shows

- The record's name, and whatever was ticked: photos, the description, a book's details
  and confirmed properties. Nothing goes out that was not ticked.
- The cover photo, the description and plain describing properties such as brand, colour
  or condition start ticked. Prices, serial numbers, dates and the workspace's own
  properties are offered but not ticked.
- Some things are never offered: where it is kept, its code, categories, tags and
  collections, notes, recordings and transcripts, who has borrowed it, stock levels, and
  suggestions nobody has confirmed. The quantity of a thing can be shared, unless it is
  kept in stock.
- The name is the confirmed title or the name somebody gave the record. Without either, the
  page says "Unnamed item", even where the catalogue borrows a name from a note.
- The page shows the record as it is now, limited to what was ticked. Correct the brand
  and the link shows the correction; a photo or property added later stays private.
- A box is shared without its contents.

Photos are always re-encoded copies. The originals, which can name the place and time a
photo was taken, are never sent.

## When it ends

A link works for a day, a week, a month or three months. It also stops working:

- when somebody stops it on the record or under Settings, People & access;
- while the record is archived or in the Trash, and for good once it is erased;
- when whoever made it leaves the workspace, is deactivated or is no longer an
  administrator.

A record merged into another is archived, so its links stop as well. They do not move to
the record that was kept.

Everybody in the workspace sees on the web that a record is shared, until when, and how
often the link was opened. The history of the workspace records who made and stopped it.

Stopping a link does not recall what somebody has already seen or saved.

## Safeguards

- The address is `/shared#` followed by 256 random bits. Browsers do not send the part
  after `#`, so it does not reach server or proxy logs, or the preview a chat app makes.
  The page passes it on in the `Authorization` header with a scheme of its own, because
  Caddy and other web servers leave that header out of their logs.
- The server stores only a keyed fingerprint of it, so neither the database nor a backup
  contains a link that works. That is also why it can be copied only once. Removing a
  retired authentication key ends the links made under it.
- Two routes are open without a sign-in: `GET /api/v1/shared` and
  `GET /api/v1/shared/photos/{number}`. They know one record, return no identifiers and
  offer no list or search. A link that expired, was stopped or never existed gets the
  same answer.
- Answers are not cached, and search engines are asked not to index the page.
- Agents and integrations cannot make, list or stop links.

## Backups and exports

A restored backup brings back the links that existed when it was made, including ones
stopped since, until they expire. After restoring, look through Settings, People &
access. Workspace exports contain no links.
