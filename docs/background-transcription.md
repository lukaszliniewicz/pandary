# Background transcription

Pandary can transcribe synced audio notes on the server before a processing run
prepares its evidence. This is a workspace setting in **Settings → Processing →
Background transcription**. It is off by default. Audio stays available to a
passive worker even when a transcript is provided.

**Local** runs CrispASR 0.8.37 with Parakeet TDT 0.6B v3 Q8 on a supported
Linux x86-64 CPU. The worker downloads and verifies the runtime and model on
first use. The roughly 830 MB cache is kept across restarts and left
out of backups; it is downloaded again after a restore. The software is MIT licensed and the model is CC-BY-4.0. No provider credential is
needed. The worker converts the original phone recording to a temporary PCM
WAV for CrispASR; the original uploaded bytes remain unchanged.

**OpenAI-compatible API** uses an existing OpenAI or OpenAI-compatible provider
connection and a transcription model ID. A dedicated OpenAI-compatible ASR
connection can remain in draft state without adding a chat model. Pandary sends
a multipart request to its `/audio/transcriptions` endpoint. `gpt-transcribe`
is a current OpenAI example; custom LAN services can use any model ID their
endpoint supports. To
use an HTTP service on a private network, enable private-network access on that
provider connection. In the container deployment, `localhost` refers to the
Pandary worker container; use `host.docker.internal` for a service on the host,
or a reachable LAN address for another machine. Audio is sent to the chosen
endpoint only when this mode is selected.

Hosted transcription can incur charges. The existing model-generation budget
ledger does not meter these audio requests, so use the provider's billing
controls. Pandary makes one automatic remote submission per audio job; an
ambiguous timeout requires an explicit retry to avoid an unnoticed second
charge. Remote recordings are capped at 25 MB; a larger recording remains
available as audio even if transcription fails.

Each committed audio upload creates a durable job independently of whether a
processing profile is selected. Jobs can be inspected and failed jobs retried
in the same settings panel. An existing linked recording can also be queued
from the item's Evidence tab or with the MCP `transcription_start` tool; a
failed job can be retried from either surface. While a transcription job is active, processing
waits before freezing passive evidence. Success supplies attributable text for
review and later processing; a terminal failure lets processing continue with
the original recording. Changing the workspace setting affects future jobs,
including manually started jobs, not an already frozen passive packet.
