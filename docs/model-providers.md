# Model providers, generation presets, and embedding profiles

Pandary separates three concerns that are easy to conflate:

1. A **provider connection** stores transport, authentication, privacy, and routing
   settings.
2. A **model endpoint revision** stores a provider model ID, API dialect, declared
   capabilities, and model-specific request defaults.
3. An **embedding projection revision** fixes modality, vector dimensions, distance
   metric, and index generation so catalogue vectors remain reproducible.

Saving any of these objects does not put it into production. Connections and model
endpoints must pass bounded probes, and embedding projections additionally verify the
actual returned vector dimensions before they can be activated.

A connection, model or search model that is no longer wanted is retired, never deleted,
because earlier runs refer to it. Retiring is refused while something still uses it, and
the answer names what does. A restored connection starts as an untested draft with its
settings and key; a restored search model has to be activated again. An active connection
can be renamed and its key replaced. A stored key is only sent to the address it was
saved for: changing the address of a draft asks for the key again.

## Connection profiles

| Profile | Default base URL | Catalogue | Native dialects |
|---|---|---|---|
| OpenAI | `https://api.openai.com/v1` | `GET /models` | Responses, Chat Completions, embeddings |
| Anthropic | `https://api.anthropic.com/v1` | paginated `GET /models` | Messages |
| Google Vertex AI | Google regional endpoint | publisher-model catalogue | `generateContent`, legacy `predict`, Agent Platform `embedContent` |
| OpenRouter | `https://openrouter.ai/api/v1` | `GET /models/user` by default | OpenAI-style chat, Responses, embeddings |
| OpenCode Go | `https://opencode.ai/zen/go/v1` | `GET /models` | per-model Chat, Responses, or Anthropic Messages |
| LM Studio | `http://host.docker.internal:1234/v1` | native `GET /api/v1/models` | OpenAI-compatible chat and embeddings |
| llama.cpp server | `http://host.docker.internal:8080/v1` | `GET /v1/models` | OpenAI-compatible chat and embeddings |
| OpenAI-compatible | configurable | `GET /models` | OpenAI-style chat, Responses, embeddings |

OpenCode Go is not treated as one uniform OpenAI-compatible endpoint. Its base URL is
editable and defaults to the current canonical Go endpoint. Model discovery uses the
configured URL and applies the provider's current exact model-to-protocol table only
as a suggestion: Chat Completions for the documented chat models, Responses for
`gpt-5.6-luna`, and Anthropic Messages for the documented MiniMax M and Qwen entries.
The provider changes this catalogue over time. An unknown discovered model therefore
requires an explicit protocol selection; Pandary never guesses from a name prefix.

OpenRouter connections can persist optional application attribution plus routing
preferences: provider order/allow/ignore lists, fallbacks, parameter compatibility,
data-collection and ZDR policies, distillable-text permission, quantization filters,
price/latency/throughput preferences, and per-million-token price ceilings. Pandary
passes only an explicit allowlist of those fields to inference requests.

## Generation model presets

The Web model editor can load evidence-backed generation presets from
`GET /api/v1/models/presets`. A preset fills an immutable endpoint revision's exact
model ID, API dialect, context/output limits, effective capabilities, dated pricing,
rate/quota metadata, reasoning mappings, and request defaults. Exact model-ID matching
may select a preset on blur; partial or experimental names are never guessed.

Capabilities describe the usable **model plus Pandary adapter** surface. For example,
Gemini 3.6 Flash supports native JSON Schema and tools at the vendor level, but the
current validated preset uses JSON-object mode and does not claim the JSON Schema or
native-tool paths, so it leaves `output.json_schema` and `tools.native` false. This
prevents the orchestrator from routing work to an unverified adapter feature.

Every generation endpoint also records a structured-output transport independent of
its model name. The editor offers schema-guided JSON, JSON-object mode, and
prompt-only parsing. Pandary removes the reserved
`pandary_structured_output_mode` setting before sending model parameters. The first
mode sends the actual catalogue proposal schema and still validates the returned
object with Pandary's tolerant normalizer; OpenAI-compatible `strict: false` and local
model behavior do not justify claiming exact schema adherence. Prompt-only omits
provider response-format controls but retains the conservative JSON instruction and
parser. Existing LM Studio endpoints default to schema-guided mode for compatibility,
while the saved endpoint revision can override that fallback explicitly.

Vertex's schema transport is implemented, but the maintained catalogue preset uses
JSON-object mode and declares `output.json_schema=false`. Anthropic uses prompt-only
parsing for this contract. API validation and the Web editor reject unsupported
transport combinations before queued evidence is sent. A vendor capability alone
does not establish compatibility with Pandary's full proposal schema.

## Image input policy

Pandary exposes one semantic image-policy control only when the API can prove an exact
provider, protocol and model mapping. **Provider default** omits the upstream control;
the other choices compile at the final invocation boundary. Reserved Pandary policy
metadata is removed before any request is sent. This is deliberately not a universal
“image token” field: vendors use different request shapes, and several local servers
expose only runtime-level knobs.

The currently verified request-level mappings are:

| Exact route | Choices | Upstream mapping |
|---|---|---|
| Vertex `gemini-3.7-flash` with `generateContent` | provider default, low, balanced, high | omit, `MEDIA_RESOLUTION_LOW`, `MEDIA_RESOLUTION_MEDIUM`, `MEDIA_RESOLUTION_HIGH` |
| Vertex `gemini-3.6-flash` with `generateContent` | provider default, low, balanced, high | omit, `MEDIA_RESOLUTION_LOW`, `MEDIA_RESOLUTION_MEDIUM`, `MEDIA_RESOLUTION_HIGH` |
| Direct OpenAI image-capable model on its supported Chat/Responses route | provider default, low, high | omit, per-image `detail: low`, per-image `detail: high` |
| MiniMax `MiniMax-M3` on an explicitly selected MiniMax-compatible OpenAI Chat connection | provider default, low, balanced, high | omit, per-image `detail: low`, `detail: default`, `detail: high` |

Gemini 3.7 Flash's maintained preset defaults to **high** and may be lowered in the
ordinary model editor or in an immutable successor. Gemini 3.6 Flash remains available
as the retained, verified predecessor. Both Vertex media controls are exact-model
allowlist entries; a preview, dated, or otherwise suffixed model ID stays provider-native.
MiniMax matching is
case-insensitive for the exact `MiniMax-M3` ID, but it is never inferred merely from a
model-name prefix. The MiniMax control is not applied to M2.x, the OpenCode Go
Anthropic route, or an arbitrary OpenAI-compatible endpoint.

LM Studio and Xiaomi MiMo currently remain provider-native because their documented
compatible APIs do not expose a verified per-request image-detail control. Qwen,
Gemma and llama.cpp deployments may expose pixel/token controls at the hosted-provider
or server-runtime layer; those are connection/runtime guidance until Pandary has an
exact tested request adapter. OpenAI-style compatibility alone is never sufficient to
inject `detail` or another vendor parameter.

Use the preset catalogue for available model IDs, context/output bounds, capability
and reasoning mappings, dated pricing, and quota metadata. These are versioned
configuration snapshots; they do not establish current vendor prices or a successful
request from this installation. Before activation, review the selected snapshot and
run the endpoint's bounded probe.

The model editor exposes preset-populated JSON as an advanced configuration. An
administrator may customize it before saving; a saved endpoint revision is immutable.
A changed model ID, API dialect, request policy or pricing snapshot requires a new
revision and its own validation.

## Provider media limits

Before reserving provider budget or sending a request, processing checks that the
selected endpoint's API dialect can carry every evidence MIME type inline. A dialect
that cannot carry the media is skipped in favour of the next configured fallback
endpoint in round-robin order. If no configured endpoint supports the evidence, the
stage fails permanently with the stable `unsupported_media_type` failure code without
creating an invalid-output artifact or a provider budget reservation. Pandary never
drops such evidence from a request. Processing already selects a ready WebP model
rendition for images where one exists.

Testing a Vertex connection with a pasted access token makes one bounded authenticated
publisher-models listing call with that token instead of calling Google OAuth. A
successful probe validates the supplied token; a provider rejection returns the
provider's HTTP reason. Service-account credentials are validated with the OAuth token
endpoint.

## Usage and cost metering

Pandary retains the original Vertex, OpenAI-compatible, or Anthropic usage object and
adds a provider-neutral `pandary.model-usage.v1` report. It distinguishes ordinary,
cached, and cache-write input; visible and reasoning output; and available modality
breakdowns. Reasoning tokens already included in a provider's output total are not
double-counted.

Cost is calculated only when the endpoint revision contains the recognized immutable
`pandary.token-pricing.v1` snapshot and the provider supplies sufficient counters.
Unsupported total-only usage remains visible but explicitly unpriced. The activity UI
aggregates per-attempt latency and estimated cost, while mixed currencies remain
separate rather than being added together.

### Token pricing format

Presets fill this in for you. For any other generation model, open **Advanced model
details**, then **Advanced immutable configuration** in the model editor, and enter it as
**Pricing JSON**. Use your provider's current prices; these are made up:

```json
{
  "schema": "pandary.token-pricing.v1",
  "currency": "USD",
  "unit_tokens": 1000000,
  "input": 0.50,
  "cached_input": 0.05,
  "output": 3.00,
  "input_by_modality": { "audio": 1.00 },
  "long_context": {
    "threshold_input_tokens": 200000,
    "input": 1.00,
    "cached_input": 0.10,
    "output": 4.50
  },
  "source_url": "https://provider.example/pricing",
  "effective_date": "2026-12-01"
}
```

| Key | Value | Meaning |
|---|---|---|
| `schema` | exactly `pandary.token-pricing.v1` | Required. Without it nothing is priced |
| `input`, `output` | rate | Required. Price of ordinary input and of all output, reasoning included |
| `cached_input` | rate | Price of input read from the provider's cache |
| `cache_write_input` | rate | Price of input written to the cache |
| `input_by_modality` | object of rates | Different input prices for `text`, `image`, `audio`, `video` or `pdf`, when the provider reports them separately. Anything not listed costs `input` |
| `long_context` | object | `threshold_input_tokens` and a second set of rates |
| `unit_tokens` | whole number | How many tokens a rate buys. Default 1,000,000 |
| `currency` | text | Default `USD`. Spending caps work only in USD |
| `service_tier`, `source_url`, `effective_date`, `notes` | text | Kept with each estimate for reference; they do not change it |

A rate is a number of zero or more, such as `0.5`, and may be quoted. `unit_tokens` and
`threshold_input_tokens` must be whole numbers without quotes: a quoted threshold is
ignored, and long calls are then charged at the ordinary rates. Other keys are ignored.

- When a call has more input tokens than the threshold, the `long_context` rates apply to
  the whole call. Nothing is carried over from the ordinary rates, so repeat every rate
  you need there, including `cached_input` and `input_by_modality`.
- If the provider reports cached or cache-write tokens and that rate is missing, the call
  is shown as unpriced.
- `input_by_modality` is used only for calls without cached or cache-write tokens. Other
  calls use `input` for all ordinary input.

The estimate saved with each call lists the tokens, rate and amount of every part.

You cannot enter prices for embedding models in the web app yet, so their calls are
unpriced. Under an enforced spending cap they are refused, unless you set
**Minimum reservation** for the provider or allow unpriced calls.

Provider-wide concurrency, RPM, TPM, and UTC spend caps are enforced through a
durable pre-request reservation ledger shared by generation, embeddings, indexing,
semantic queries, and billable probes. Observation mode, endpoint-specific limits,
crash/expiry accounting, and the administrator UI/API are documented in
[`provider-guardrails.md`](provider-guardrails.md).

The operator diagnostic `scripts/probe_generation_model.py` reads configured provider
credentials in a read-only transaction, sends bounded local evidence, and emits a
sanitized manifest, content, usage, cost, and latency report. Use the
[evaluation harness](../evals/README.md) to validate configured revisions against
representative evidence.

## Local servers and Compose

`localhost` inside the API or worker container refers to that container, not the host.
Compose therefore gives both services a `host.docker.internal` host-gateway mapping.
The supplied LM Studio and llama.cpp profiles use that name so the same connection
works from the API and background workers.

LM Studio's OpenAI-compatible `/v1/models` endpoint reports loaded models only.
Pandary intentionally discovers through LM Studio's native `/api/v1/models` endpoint,
which also lists downloaded-but-unloaded models. A saved endpoint can consequently be
configured before its weights are loaded; its bounded probe will fail clearly until
the model is available for inference.

The LM Studio profile defaults to schema-guided output. Its saved endpoint revision
may select another supported transport explicitly; validate that revision against
the actual server and model.

For llama.cpp, start an embedding checkpoint with embedding support enabled (for
example, the server's `--embedding` option). Discovery alone cannot prove that a
loaded model exposes embeddings, so the endpoint and projection probes remain
mandatory.

## Gemini Embedding 2

The `Gemini Embedding 2` profile is designed for catalogue retrieval rather than
generic text similarity:

- model ID `gemini-embedding-2` through Vertex Agent Platform `embedContent`;
- global, EU, or US data-at-rest location, independent of a generation endpoint's
  default location;
- one shared text/image/document/audio/video vector space;
- 8,192 input tokens and 3,072 dimensions by default, with smaller Matryoshka output
  dimensions supported;
- optional PDF OCR and video audio-track extraction;
- query template `task: search result | query: {text}`;
- document template `title: {title} | text: {text}`, using `none` without a title.

Gemini Embedding 2 does not use the older Vertex `task_type` parameter. The retrieval
instruction is part of the text itself. Pandary therefore records query and document
templates separately and selects the correct one at runtime. Inputs beyond the shared
context limit are silently truncated by this model.

## Qwen3 text embeddings

The official Qwen3 text-embedding family has these checkpoints:

| Profile | Native dimensions | Context | Licence |
|---|---:|---:|---|
| Qwen3 Embedding 0.6B | 1,024 | 32K | Apache-2.0 |
| Qwen3 Embedding 4B | 2,560 | 32K | Apache-2.0 |
| Qwen3 Embedding 8B | 4,096 | 32K | Apache-2.0 |

The text family does **not** contain a 2B checkpoint. Qwen3-VL Embedding is a separate
multimodal family with 2B and 8B variants, but no 4B variant.

Qwen recommends instructions on retrieval queries and raw text for documents. Pandary
uses this query form:

    Instruct: Given a search query about household belongings, retrieve relevant inventory catalogue records that describe the item, book, container, or storage location
    Query:{text}

The checkpoints support reduced Matryoshka dimensions, but a local OpenAI-compatible
server may or may not expose the `dimensions` request parameter. The default profiles
therefore use native output dimensions; changing them is safe only after the
projection probe confirms the server's actual response size.

## Qwen3-VL Embedding 2B with llama.cpp

Pandary has a separate, verified `Qwen3-VL Embedding 2B` profile for a current
llama.cpp server. It produces 2,048-dimensional text and image vectors in one shared
space. This is not the ordinary OpenAI image-data-URL envelope: llama.cpp expects a
`prompt_string`, raw base64 `multimodal_data`, and a stable media marker.

The server must use the same marker that Pandary records in the profile. An example
command for a Q8 backbone and FP16 projector is:

```sh
LLAMA_MEDIA_MARKER='<__media__>' llama-server \
  -m Qwen.Qwen3-VL-Embedding-2B.Q8_0.gguf \
  --mmproj mmproj-Qwen.Qwen3-VL-Embedding-2B.f16.gguf \
  --alias qwen3-vl-embedding-2b-q8 \
  --embedding --pooling last --embd-normalize 2 \
  --n-gpu-layers all --parallel 1 --ctx-size 8192 \
  --batch-size 512 --ubatch-size 512 \
  --host 0.0.0.0 --port 8080
```

The example is a starting configuration, not a hardware capacity guarantee. Keep
Pandary's endpoint context limit within the server's configured window, verify vector
dimensions with the projection probe, and measure memory/latency on the intended host.
Parallel slots share server resources; do not configure provider concurrency above
the slots actually available. Retain benchmark results privately with the exact
model, server build, hardware and settings.

Binding to `0.0.0.0` is needed when the Compose API and worker reach the host through
`host.docker.internal`. Restrict the port with the host firewall, or add
`--api-key` and configure the Pandary connection with bearer-token authentication.

The adapter reproduces Qwen's full chat template for both queries and catalogue
images, including the system instruction `Represent the user's input.`. Merely
prefixing that sentence to raw input produces a different embedding space. Older
llama.cpp builds that lack multimodal embeddings or the `LLAMA_MEDIA_MARKER` override
are not compatible with this profile. The endpoint and projection probes test the
actual server before activation.

Current llama.cpp builds (tested with build 10499, commit `6d0549831`) accept both
Pandary request bodies unchanged, on `/embeddings` and on `/v1/embeddings`. The
response envelopes differ: `/embeddings` returns a JSON array whose `embedding`
member is nested (`[[...]]`), which Pandary's adapter rejects, while
`/v1/embeddings` returns the OpenAI object with a flat `data[0].embedding`. Point the
provider base URL at the server's `/v1` root when using this profile.

## SigLIP 2 base with the bundled server

`tools/siglip-embedding-server/` is a small OpenAI-compatible ONNX server for
SigLIP 2 base, a 768-dimensional text-and-image embedding model. It is
Apache-2.0 licensed and the ONNX export comes from
[onnx-community/siglip2-base-patch16-224-ONNX](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX).
Images are resized to 224×224 with mean and standard deviation 0.5; text is
lowercased, truncated and padded to 64 tokens.

Build and run it:

```sh
docker build -t pandary-siglip-embedding tools/siglip-embedding-server
docker run -d --name pandary-siglip-embedding --restart unless-stopped \
  -p 172.17.0.1:8090:8090 -v pandary-siglip-models:/models \
  pandary-siglip-embedding
```

`172.17.0.1` is the host's address on Docker's default bridge, which is where
`host.docker.internal` points on Linux. Containers can reach it and other machines
cannot. Check yours with
`docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'`. On Docker
Desktop, publish on `127.0.0.1:8090:8090` instead. If you run the API and worker directly
on the host, also use `127.0.0.1`, and `http://127.0.0.1:8090/v1` as the base URL below.
The server has no authentication, so do not publish it on `0.0.0.0`.

On first start the server downloads the model at a pinned revision into the
volume and verifies every file against its SHA-256 pin. A present file that does
not match a pin stops the server. For an offline install, pre-provision `/models`
and set `SIGLIP_ALLOW_DOWNLOAD=0`. The service listens on port 8090 and exposes
`/healthz`, `/v1/models` and `/v1/embeddings`; images are decoded in memory and
never written to disk.

Create the Pandary connection as an OpenAI-compatible provider with base URL
`http://host.docker.internal:8090/v1` and model id `siglip2-base-patch16-224`.
Choose the `SigLIP 2 base · local ONNX server · 768 dimensions` profile in the
model form, which fills the `data_url` input envelope, 768 native dimensions, a
64-token context limit and the Apache-2.0 licence. The profile cannot set the base
URL or the distance metric: set the URL on the connection, and choose cosine
distance when creating the Embeddings projection.

Measured on a VM with 6 Haswell vCPUs, with 40 catalogue photos at
480 px and 4 onnxruntime threads: 211 ms per image (261 ms p90), 90 ms per text
query (110 ms p90), recall@1 0.875 and recall@5 0.975 for title-to-photo
retrieval. The process held about 3.1 GB of cgroup memory after warm-up and peaked
at 3.6 GB. The int8 export was slightly faster but fell to recall@1 0.60, so use
the fp32 graphs.

## Retrieval lanes

A multimodal projection stores catalogue text vectors and each attached photograph's
vector in the same versioned vector space. Pandary therefore does not create separate
profiles for text-to-image and image-to-image search:

- a text query can search catalogue-description vectors, photograph vectors, or both;
- an image query searches photograph vectors;
- lexical matching can be fused with either text-query lane;
- every query keeps the chosen lanes independent until reciprocal-rank fusion.

The catalogue UI exposes these choices per query. Photo-backed results retain the
best matching media asset ID, which lets the result card show the photograph that
actually matched. A text-only Qwen3 embedding profile can serve catalogue-description
search, but it cannot serve either photo lane; those require Gemini Embedding 2,
Qwen3-VL Embedding, or another compatible multimodal profile.

## References

- [Anthropic API overview](https://platform.claude.com/docs/en/api/overview)
- [OpenCode Go](https://dev.opencode.ai/docs/go/)
- [Xiaomi MiMo API quick start](https://mimo.mi.com/docs/en-US/quick-start/summary/first-api-call)
- [Xiaomi MiMo model discovery](https://mimo.mi.com/docs/en-US/api/model/list-models)
- [MiniMax OpenAI-compatible multimodal input](https://platform.minimax.io/docs/api-reference/text-openai-api#multimodal-input)
- [MiniMax OpenAI-compatible model catalogue](https://platform.minimax.io/docs/api-reference/models/openai/list-models)
- [LM Studio OpenAI compatibility](https://lmstudio.ai/docs/developer/openai-compat)
- [LM Studio structured output](https://lmstudio.ai/docs/developer/openai-compat/structured-output)
- [llama.cpp server](https://github.com/ggml-org/llama.cpp/tree/master/tools/server)
- [OpenRouter provider routing](https://openrouter.ai/docs/guides/routing/provider-selection)
- [OpenRouter embeddings](https://openrouter.ai/docs/api/reference/embeddings)
- [LiteLLM OpenRouter provider notes](https://docs.litellm.ai/docs/providers/openrouter)
- [Gemini 3.6 Flash](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini-3-6-flash)
- [Gemini 3.7 Flash](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini-3-7-flash)
- [Gemini thinking levels](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/thinking)
- [Google Cloud Gemini model pricing](https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing)
- [Vertex GenerationConfig JSON Schema](https://cloud.google.com/vertex-ai/generative-ai/docs/reference/rest/v1beta1/GenerationConfig)
- [Gemini Embedding 2](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/embedding-2)
- [Gemini multimodal embedding usage](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/embeddings/get-multimodal-embeddings)
- [Qwen3 Embedding](https://github.com/QwenLM/Qwen3-Embedding)
- [Qwen3-VL Embedding](https://github.com/QwenLM/Qwen3-VL-Embedding)
- [llama.cpp Qwen3-VL Embedding support discussion](https://github.com/ggml-org/llama.cpp/discussions/19516)
- [Qwen3-VL Embedding 2B GGUF files used for validation](https://huggingface.co/DevQuasar/Qwen.Qwen3-VL-Embedding-2B-GGUF)
