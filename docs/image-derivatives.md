# Image previews and thumbnails

Pandary produces WebP renditions for catalogue cards, previews and model inputs.
Uploaded originals keep their uploaded bytes, MIME type and hash. Original download
links remain available; no source image is recompressed in place.

## Production and serving

Completing an image upload enqueues the preview and thumbnail profiles through the
transactional outbox. Requesting a variant also queues missing work for older images.
The existing dispatcher and worker handle retries and delivery outcomes. No provider
or remote image service is involved.

Authenticated `GET /api/v1/media/assets/{id}?variant=preview` requests a preview;
`variant=thumbnail` requests a catalogue thumbnail; `variant=model` shares the preview
profile. Omitting the variant or selecting `original` returns the uploaded file.
A pending, failed, disabled or unsupported rendition returns the original with
`Cache-Control: no-store`. The `X-Pandary-Media-Variant` header reports `original` or
the selected rendition. A ready rendition has private caching and a hash ETag, and a
request whose `If-None-Match` names that ETag gets `304 Not Modified` without the body.
The web app names a rendition for every image: thumbnails in lists, strips and
filmstrips, previews in large views and the lightbox, the original only for opening
the file and for cropping.
Workspace authorization applies to both source and derivative.

Identity includes the original media ID and hash, profile schema, long-edge bound,
quality, encoding effort and native encoder version. Repeated work reuses a
ready asset. Profile changes create another rendition rather than overwriting one.
The worker verifies source and output integrity and atomically publishes the file
and asset record. Existing crop derivatives retain their separate lineage contract.
If a database commit outcome is uncertain, the completed file is retained for safe
replay; it is not removed from a possibly committed asset.

## Installation settings

The API and worker read these settings from their environment at startup. Configure
both processes alike. There is one output codec, WebP.

They apply when you run the API and worker yourself, from source or with the systemd
examples. An installed server always uses the defaults: `pandaryctl` accepts only its
own keys in `runtime.env`, and the production Compose file does not pass these on. The
development `compose.yaml` does not pass them on either; add them to its `api` and
`worker` services if you need them there.

| Environment setting | Default | Allowed range |
|---|---:|---|
| `PANDARY_IMAGE_DERIVATIVES_ENABLED` | `true` | Boolean |
| `PANDARY_IMAGE_PREVIEW_LONG_EDGE` | `3000` | 512–3000 pixels |
| `PANDARY_IMAGE_THUMBNAIL_LONG_EDGE` | `480` | 128–1024 pixels |
| `PANDARY_IMAGE_WEBP_QUALITY` | `82` | 1–100 |
| `PANDARY_IMAGE_WEBP_EFFORT` | `4` | 0–6 |
| `PANDARY_IMAGE_ENCODING_THREADS` | `2` | 1–4 |
| `PANDARY_IMAGE_ENCODING_CONCURRENCY` | `1` | 1–4 encodes per process |

Encoding uses pinned pyvips with bundled libvips. The native library is loaded on
demand. Images are oriented before sizing, never enlarged, converted to sRGB and
stripped of EXIF/GPS/XMP metadata. Transparency is retained. Resource bounds are
64 MiB of source bytes, 50 million source pixels and 10 MiB of encoded output.
Animated and multipage images keep the original fallback. A cancelled caller does
not release the native concurrency bound until its encoder thread finishes.

## Model evidence

New processing stages reuse a ready WebP preview or encode the same profile off the
event loop. If the encoder or format is unavailable, the verified original remains
usable within the stage's existing media limits. The stage freezes the exact encoded
bytes, MIME type, size and hash, plus the original media ID/hash/type/size. Changing
installation settings later does not regenerate existing frozen passive attachments.
MCP retrieves one such attachment at a time as native media content.
