# Android label printing contract

Pandary treats label printing as a durable catalogue feature, not as a separate
desktop label-design application. CatLabel and TiMiniPrint are useful sources of
device geometry, stock dimensions, settings, and protocol behaviour; Pandary does
not reproduce CatLabel's canvas editor.

The supported user experience is deliberately bounded:

- select an exact printer model and compatible stock;
- select a versioned template and preview the rendered label;
- adjust only settings the selected model advertises;
- choose a default printer and an automatic, ask, queue, or never-print policy;
- print a test label and inspect queue/attempt diagnostics;
- keep work queued when the phone, printer, or server is unavailable.

## What is implemented

The current foundation includes:

- a generated, checksum-verified catalogue pinned to CatLabel and TiMiniPrint source
  revisions;
- the same generated catalogue in the Python API, web UI, and Android application;
- workspace printer profiles, custom media, immutable template revisions, printing
  policy, Android print-agent registration, durable print jobs, leases, attempts,
  retries, cancellation, and diagnostic records in the API;
- a functional web settings surface for profiles, media, templates, policy, previews,
  test jobs, queue inspection, and attempt logs;
- equivalent Room entities and a compact Android settings surface for model/media
  selection, a real rendered preview, local queues, and simulated print attempts;
- Android 11+ Companion Device Manager association for both BLE and Bluetooth
  Classic, phone-local profile bindings, and permission handling for Android 12+;
- authenticated Android sign-in with an encrypted bearer-token store, print-agent
  registration, catalogue-revision negotiation, and a single transactional pull of
  workspace media, templates, printer profiles, and printing policy;
- server print-agent heartbeats, one-at-a-time lease claims, a Room journal written
  before remote attempt creation, foreground draining after configuration sync, and
  network-constrained WorkManager fallback;
- remote attempt transitions and terminal reports using the same attempt identity on
  phone and server, including restart reconciliation and a conservative rule that any
  delivery with possible printer bytes becomes `outcome_unknown` and cannot
  auto-reprint;
- idempotent push of phone-created printer profiles, followed by a fresh pull so the
  web UI and Android mirror converge on server versions and assignments;
- safe BLE GATT and Bluetooth Classic SDP inspection that records only services,
  characteristic capabilities, a non-address fingerprint, and model suggestions—no
  vendor command, bitmap, feed, or calibration data is sent;
- an Android renderer that converts millimetres to printer dots, generates an actual
  QR symbol, applies the selected template, validates printer geometry, and emits a
  packed one-bit bitmap;
- UUIDv7 allocation and compact labels before any network round trip.
- explicit Android compatibility tiers that distinguish catalogue-only, experimental
  and physically verified targets;
- opt-in experimental writes bound to the exact selected model, sanitized inspected
  fingerprint, catalogue revision, and driver version;
- phone-local physical-output reports (`success`, unreadable QR, garbled, blank, or
  no feed) attached to the immutable print attempt without exposing a Bluetooth
  address.

The Android simulator proves the renderer and state transitions without sending any
Bluetooth commands. It continues to say that it is a simulator until either a
physically verified path resolves or the user explicitly enables a compatible
experimental path.

## Compatibility tiers and current evidence

The catalogue distinguishes presence of metadata from evidence that a printer can
actually print through this Android build:

- **catalogued** means Pandary knows the model, geometry, detection hints, and source
  protocol family, but Android sends no physical commands;
- **experimental** means Android has the family encoder and transport, the user chose
  the exact catalogue model, a read-only inspection found a compatible endpoint, and
  the user opted in for that model/fingerprint/catalogue/driver tuple;
- **verified** means a real label was printed with this Android driver and its result
  was confirmed. Verification is never inferred merely from a Bluetooth name or
  service UUID.

Examples with retained physical-output evidence:

| Catalogue model | Hardware evidence | Android tier | Physical result |
| --- | --- | --- | --- |
| `pd01_v5g` (PD01) | BLE endpoint inspected; 384-dot V5G path | verified | 48 × 30 mm label printed; revised QR/text layout accepted |
| `niimbot_d110` (203 dpi D11/D110) | Exact inspected BLE fingerprint and endpoint; NIIMBOT protocol completion confirmed | verified | 40 × 12 mm stock printed within its edges; QR scanned |

The D11/D110 profile exposes NIIMBOT's listed rectangular stock-size union: 22 × 12,
30 × 12, 40 × 12, 75 × 12, 109 × 12.5, 25 × 14, 28 × 14, 30 × 14,
40 × 14, 50 × 14, 60 × 14, 30 × 15, and 50 × 15 mm. Only 40 × 12 mm is
marked physically verified. The other sizes are explicitly marked manufacturer-listed
and calculated from the verified 203 dpi geometry; they are not represented as
individually tested. D101-only 25 mm stock is excluded from this profile.

Implemented V5G and NIIMBOT family drivers make supported catalogue models physically
selectable. Other implemented family members are marked experimental, even when an
upstream project reports them as supported, because they
have not been printed by Pandary. All remaining models stay simulation-only until
their protocol encoder and transport are ported and compared with pinned upstream
golden packets.

## Label identity contract

The first label template remains useful while both phone and server are offline:

- a QR code containing `P1:<26 Crockford Base32 characters>`, a versioned encoding of
  the complete 128-bit label UUID;
- a short human-readable check code in large type;
- the optional location name and kind in smaller type; on 12–15 mm stock the renderer
  deliberately keeps only the human code and name so neither becomes illegible;
- no mutable server URL, network address, or private catalogue metadata.

For example, UUID `018f74d8-8cc8-7db6-b19d-1208a9c05692` becomes
`P1:01HXTDH368FPVB378J12MW0NMJ`. The server also continues to resolve legacy label
tokens. QR content is therefore stable even if Pandary later moves to another host.

The renderer turns this logical document into a monochrome bitmap for the selected
physical stock, DPI, printable width, left offset, rotation, margin, and QR module
size. Protocol drivers consume the bitmap; they do not make layout decisions. This
keeps web preview, Android preview, and physical output consistent. Android retains
the transport-rotated raster for printing but shows the physical label orientation in
the preview.

## Configuration shared by web and Android

The server owns the workspace-level records, and Android keeps an offline Room mirror
plus an outbox. Both clients use the same identifiers and field meanings.

Shared configuration:

- catalogue revision and exact model key;
- stock preset or custom media dimensions;
- immutable template key and revision;
- capability-bounded setting overrides such as density, speed, and rotation;
- display name, lifecycle state, default printer, print-on-create policy, and copies;
- print-job document, template, media, and profile snapshots;
- test status and sanitized attempt diagnostics.

Stock sizes, templates and printers that are no longer wanted are retired in **Settings →
Labels & printers** and can be restored there. Stock or a template that a printer uses
cannot be retired, nor can the default template. Editing a template saves a new revision
and moves whatever uses that template to it. Labels that are already queued keep the size
and layout they were queued with.

Phone-local configuration:

- Companion Device Manager association and Bluetooth address/handle;
- negotiated GATT services, characteristics, MTU, and connection cache;
- permissions and secrets required by a particular transport;
- volatile connectivity and detailed raw protocol traces.
- the experimental-print acknowledgement and user-observed physical outcome.

An Android print agent registers its supported driver keys and catalogue revision.
A shared profile can then be assigned to that agent. Configuration made in the web
UI is visible to Android after sync; configuration made offline on Android uses a
client UUID and is reconciled idempotently. Bluetooth discovery itself stays on the
phone because a server-side web process neither owns Android permissions nor has a
stable connection to the nearby printer.

The API and Room schemas use this shared record shape, and Android now synchronizes it
through the versioned `/api/v1/printing-configuration` bundle. Passwords are never
stored; the mobile bearer token is encrypted with an Android Keystore key. Android
profiles remain explicitly simulated until a verified driver resolves or an
experimental driver is acknowledged for the inspected endpoint. Claimed jobs are
frozen locally before an attempt starts and are rendered only through an implemented
driver for the exact assigned profile and inspected binding. General catalogue,
capture, and media synchronization use the shared Android sync contract.

Immediately before opening the transport, Android rechecks the workspace, exact
profile, inspected binding, and any frozen model/driver identity. A changed profile
requires a fresh attempt rather than printing with a different configuration. Later
success bookkeeping merges into the current profile without undoing intervening edits.
Bytes reported by the driver, channel, or a wrapped failure survive transport-close
and database-publication errors. Any positive-byte failure remains nonretryable and
requires physical outcome review; cleanup diagnostics retain the original failure.
Cancellation before any bytes preserves the interrupted attempt for normal recovery.

## Driver boundary

“Bluetooth thermal printer” is not a protocol. Keep these pieces separate:

- `LabelRenderer`: logical document and template to a one-bit bitmap;
- `PrinterTransport`: BLE GATT, Bluetooth Classic RFCOMM, TCP, or USB exchange;
- `PrinterDriver`: detection, capabilities, initialization, bitmap framing, status,
  print, cancel, feed, and calibration commands;
- `PrintCoordinator`: profile selection, leases, idempotent transitions, retries, and
  diagnostic records.

Unknown devices never receive guessed commands. A friendly Bluetooth name alone is
not sufficient identification. Experimental printing still requires an exact model
selection, a positive catalogue detection match, a compatible inspected endpoint,
an implemented driver family, and a conspicuous acknowledgement. Unsupported devices
are shown as such and may export a sanitized discovery report.

## Compatibility reports

A physical attempt already records the catalogue model, driver/version, support tier,
endpoint UUIDs, non-address fingerprint, byte count, and completion confidence. The
user can then record whether the result succeeded, had an unreadable QR, was garbled,
was blank, or did not feed. These reports stay on the phone.

One successful report may improve a model's compatibility notes, but promotion to verified or
stable support needs reproducible evidence and does not happen automatically on the phone.

## Support acceptance

Compatibility promotion requires evidence for the selected model and stock, including
permission handling, forget/re-pair, process death, Bluetooth loss and ambiguous
delivery on physical Android devices. Bluetooth Classic RFCOMM requires an exact
supported catalogue family; protocol resemblance alone is insufficient.

Workflow acceptance covers scan-driven identify, bind, move, replacement and unknown
outcomes, alongside printing. Cross-client acceptance creates profiles/policy in Web,
binds and prints in Android, queues online and offline, reboots/reconnects, reconciles
attempts and inspects the same jobs in both clients. Keep each catalogue entry's
`android_support` state (`catalogued`, `implemented`, `experimental`, or `verified`)
based on its own evidence.

Physical tests use inexpensive stock and a conspicuous `TEST` template. Evidence must
record exact model, firmware, advertised services, negotiated MTU, settings, stock,
dimensions, QR result, and known failure modes. One working printer never proves an
entire brand.

## Protocol references

- [Android Bluetooth permissions](https://developer.android.com/develop/connectivity/bluetooth/bt-permissions)
- [Android companion-device pairing](https://developer.android.com/develop/connectivity/bluetooth/companion-device-pairing)
- [CatLabel catalogue and protocol source](https://github.com/lukaszliniewicz/catlabel)
- [TiMini-Print supported-model catalogue](https://github.com/Dejniel/TiMini-Print)
- [NiimBlue compatibility FAQ](https://github.com/MultiMote/niimblue/wiki/Frequently-asked-questions)
- [NIIMBOT community protocol](https://printers.niim.blue/interfacing/proto/)
- [NIIMBOT D11/D110/D101 stock catalogue](https://niimbots.com/collections/label-tape/products/label-tape-set-for-d11-d110-d101)
- [NiimBlueLib](https://github.com/MultiMote/niimbluelib) (MIT, alpha)
- [PD01 cat-printer protocol](https://github.com/rhnvrm/catprinter/blob/master/docs/pd01-protocol.md)

These implementations are protocol references, not drop-in Kotlin dependencies. Any
reused code must be checked against its exact licence. NiimPrintX is GPL-3.0, while
NiimBlueLib and the cited cat-printer implementation are MIT-licensed.
