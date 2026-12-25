# Pandary Android

This directory contains Pandary's native, local-first Android client. The current
alpha is usable without a server: it stores a configurable location tree and captures
in Room, takes photographs with CameraX, records spoken notes, accepts text notes, and
shows a searchable offline catalogue and durable outbox. Once connected, canonical
server records, accepted metadata, tags, labels, quantities, and cached representative
photos are merged with their rough phone captures under the same stable UUID.

Location names are Unicode-normalized and unique among siblings. `Home > Garage >
Blue box` and `Home > Study > Blue box` are therefore valid, while a second `Blue box`
inside the same garage is rejected. Every location and capture receives a UUIDv7 on
the phone before any network work begins.

## Building

Build and test on Linux:

```sh
cd apps/android
./gradlew \
  testDebugUnitTest lintDebug assembleDebug assembleDebugAndroidTest
```

Set `ANDROID_HOME`/`ANDROID_SDK_ROOT` and `JAVA_HOME` for your SDK and a
compatible JDK before running the command; CI uses JDK 17. No repository path is
assumed. From this directory, run the separate Kotlin gate with:

```sh
python3 ../../scripts/android_static_checks.py --download-tools
```

The [quality policy](../../docs/quality-policy.md) defines the pinned formatter,
reviewed diagnostic baseline, package checks and bundled verification cadence. Use
its separate audit-app procedure for database/UI tests on a phone that retains data.

`local.properties`, Gradle caches, APKs, bundles, and signing files are intentionally
ignored. The application ID is `io.github.lukaszliniewicz.pandary`.

The client has `minSdk 30`, so Android 11 and newer are supported. It compiles and
targets stable Android 16 (API 36). Core KTX 1.18 and
Lifecycle 2.10 are intentionally pinned because their next releases require the
Android 17 preview SDK; those pins should be revisited when API 37 is stable.

The debug APK is produced at `app/build/outputs/apk/debug/app-debug.apk`. Install it
on an attached phone with:

```sh
"$ANDROID_HOME/platform-tools/adb" install -r \
  app/build/outputs/apk/debug/app-debug.apk
```

## Current capabilities

- Pick any space or storage unit as the current destination; a room by itself is a
  perfectly valid destination.
- Nest containers and places in one physical hierarchy. When connected, creation
  uses the active server-configured place types, including custom albums and boxes;
  their labels, icons and label defaults remain cached for offline use. A new phone
  without that metadata offers the built-in space/storage choices.
- Capture through one amendable evidence session: add one or more photos, a text note,
  a voice note, or any combination, then explicitly Save & next. A single record can
  keep up to 32 photographic views, and an optional physical unit count remains
  distinct from the number of photographs. Camera and microphone permissions are
  requested only by the actions that need them. On phones with a flash, the camera
  workspace has a one-tap light toggle that stays on while framing and is turned off
  when the workspace closes. Earlier four-mode and writing-only captures remain
  readable as compatibility data rather than separate current workflows.
- Turn on the camera-and-microphone toggle for quick capture: each shot opens the
  recorder, and **Stop and save item** keeps the photo and the voice note together as one
  item. Cancelling or interrupting the recording keeps the draft for later.
- Persist media in app-private storage and metadata/outbox operations in Room before
  returning success to the user.
- Add evidence to an existing cached record using Voice or Photo on its Find card,
  or the voice, photo and written-note actions in its detail view. The record name
  stays visible during capture. Save & next follows the current results order;
  the final record offers Save & return. Additions remain recoverable offline and
  sync as separate observations on the selected record, with optional processing
  into reviewable proposals. Choose Later to retain the addition, then Process in
  the record's detail view after it syncs. Places and containers process additions
  too, as pictures of the place itself: a named one keeps its name and is never split
  into separate items.
- Show record codes (`#12`, `box_3`) beside titles, in breadcrumbs and Find rows,
  list former codes on the record, and put a record whose current or former code
  matches the search first. Codes are assigned on the server or the web; the phone
  does not allocate them offline. Move records into any container: places, boxes and
  records promoted on the server to hold things.
- Name a record that has no accepted name by the server's unreviewed title proposal,
  as the web does, marked "Suggested name" in Find and on the record. It appears in
  paths, the capture sheet and moves, and saving it unchanged in Edit adopts it.
- Capture straight into a synced container (a box, a promoted bag, a room created on
  the server). The capture sheet lists such containers beside local places, with the
  code and parent path, and a capture whose container was deleted or archived on the
  server before upload fails visibly in Queue while its files stay on the phone.
- Show a notification when background sync leaves a change that the server refused or
  that needs a decision. It holds numbers only and opens Queue, which also asks for
  Android's permission.
- Search canonical cached records and unsent captures after a restart, including
  titles, kinds, states, locations, quantities, tags, accepted facts, and label codes.
  A synced record replaces its rough capture without losing the phone's local photo,
  audio, or note, so the Find view never shows that UUID twice.
- Search the authenticated server by words, meaning, text-to-photo similarity, or a
  selected photo. Item/place/photo/note scopes are applied before server ranking,
  result pages can be loaded without moving pending local matches ahead of canonical
  ranks, and the phone falls back to its cached catalogue on sign-out, timeout,
  outage, or unavailable embeddings. The Unsent scope never transmits its text or
  selected image. Typed property and tag filters use the server's active `facetable`
  definitions, with observed-value suggestions and matching cached filters offline.
  Changing scope or filters keeps the selected photo query in memory; text search,
  sign-out/server changes and process death release it.
- Reorder draft photos and browse retained originals in a full-screen gallery with
  swipe/arrow navigation, pinch/double-tap zoom, bounded pan and on-photo controls.
  Albums may remain one record with ordered evidence, or contain separately
  catalogued stamps, coins or other contents.
- Queue label-print jobs when “Print a label” is chosen for a storage unit. A record
  with a code prints it as the first line; the permanent label code becomes the
  smallest line and is dropped first on very narrow stock.
- Configure an exact printer model and stock from the same checksum-verified catalogue
  used by the API/web app, render a true QR label at physical printer resolution, and
  simulate durable attempts without transmitting Bluetooth data.
- Associate BLE or Bluetooth Classic printers through Android's system companion
  picker, bind them to profiles, and inspect advertised GATT/SDP services. Inspection
  is deliberately read-only until an exact protocol driver is positively identified.
- Sign in from the dedicated Account destination, store the mobile session token with
  Android Keystore encryption, register this phone as a client/print agent, and
  synchronize the shared catalogue and printer configuration without storing the
  password. Printer settings link to Account instead of owning authentication.
- Discover compatible Pandary servers automatically while the Account connection
  dialog is visible through
  `_pandary._tcp.local.` DNS-SD. Advertisements are treated as untrusted hints: the
  phone resolves addresses sequentially, validates bounded TXT data, probes the exact
  instance identity plus `/api/v1/meta` and `/api/v1/ready` without redirects, and
  still requires an explicit tap before sign-in. Manual URLs use the same preflight
  and remain available when multicast is filtered.
- Claim server print jobs one at a time, journal their frozen inputs and lease in Room,
  reuse a stable attempt ID across ambiguous HTTP responses, drain immediately while
  the app is active, and use network-constrained WorkManager as a fallback. If bytes
  may have reached a printer, the job becomes unknown and never silently retries.

## Alpha boundaries

- Capture, location, media, catalogue-change, and printer queues are wired to the
  authenticated server with durable idempotent operations and an opaque pull cursor.
  AI processing still runs on the server; the phone keeps rough captures usable while
  offline and replaces them with pulled canonical records when processing completes.
- Pairing, service inspection, forget controls, bounded BLE transport, and V5G/NIIMBOT
  drivers are implemented. A PD01 V5G path and the inspected D11/D110 NIIMBOT path
  were physically verified, including scanned QR codes; other catalogue members stay
  calculated/experimental or simulation-only as documented. Automated tests need no live
  printer.
- The Find view already uses authenticated server lexical, hybrid, semantic, and
  image-to-image search, while returning the cached canonical catalogue immediately
  and falling back to it honestly on sign-out, timeout, outage, or unavailable
  embeddings. Search token refresh is single-flight and time-bounded, image payloads
  stream without a second full-size Base64 buffer, and cancelled or superseded
  searches cannot publish into another workspace. The phone does not run AI processing, take
  the final decision on corrections, or cache thumbnails that only the server has.
- The scan button in Find reads a Pandary label or a book's barcode. A label on a box or
  shelf opens that place with its contents, any other label opens its record, and a
  barcode becomes the search. **Move** can take its destination from a scanned label and
  still waits for **Save move**. Labels of records already on the phone work offline.
- Android's cloud backup and phone-to-phone transfer leave Pandary's data out, because
  the server holds the lasting copy and a copied database would carry the old phone's
  sign-in and sync position. Before changing phones, let the Queue empty on the old one,
  then sign in on the new one.
- The visual tokens mirror the Pandary web client in both light and dark mode.
- The current target SDK 36 receives Android's implicit local-network access. When
  Pandary moves to target SDK 37, discovery must migrate to Android's local-network
  permission or system service picker rather than silently adding a broad permission.
