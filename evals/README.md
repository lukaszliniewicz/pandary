# Pandary release evaluations

Evaluation manifests are reviewable source artifacts. They contain fixture hashes,
byte counts, MIME types, task contracts, and human expectations, but never provider
credentials, private filesystem paths, or the media itself.

To run a manifest, place the hash-matching private files in one directory and invoke
the operator script from a Pandary environment. A configured provider example is:

```sh
uv run --locked --all-packages python scripts/evaluate_generation_corpus.py \
  --manifest evals/catalogue-multimodal-v1.json \
  --media-root /private/pandary-eval/media \
  --output /private/pandary-eval/report.json \
  --provider-id <provider-uuid> \
  --endpoint-id <endpoint-uuid> \
  --preset-key vertex_gemini_36_flash_standard \
  --reasoning-preset fast \
  --repeat 3 \
  --concurrency 2 \
  --minimum-pass-rate 0.8
```

An authentication-free local OpenAI-compatible server can use:

```sh
uv run --locked --all-packages python scripts/evaluate_generation_corpus.py \
  --manifest evals/catalogue-multimodal-v1.json \
  --media-root /private/pandary-eval/media \
  --output /private/pandary-eval/local-report.json \
  --provider-type lm_studio \
  --base-url http://127.0.0.1:1234/v1 \
  --model-id <loaded-model-identifier> \
  --api-dialect openai_chat \
  --auth-strategy none
```

LM Studio defaults to Pandary's JSON Schema transport. Use
`--structured-output-mode` only to reproduce or override an endpoint's saved mode.
The command exits nonzero after writing its report when any provider request fails,
or when the automatic pass rate is below 100%, so release automation cannot mistake
an all-error or low-quality report for a successful run. Exploratory comparisons may
set `--minimum-pass-rate` explicitly; the report always records that threshold.

The script verifies every byte count and SHA-256 before a request, uses Pandary's
production invocation, prompt, proposal-normalization, usage, and cost paths, and
writes the manifest, rendered prompt-contract, proposal-schema, resolved-request, and
endpoint-revision evidence into the report together with runtime versions. Full model
content is written only to the requested local report; standard output is a
content-free aggregate. Automatic term/count checks are deliberately transparent;
the manifest's manual-review questions still require a person before quality claims
are accepted.

Generated reports and local media belong under `.artifacts/`, `.pandary/`, or another
private scratch directory already excluded from Git.

Dated results are private evidence tied to an exact manifest and endpoint revision;
rerun the selected evaluation when those inputs change.
