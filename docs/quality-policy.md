# Static quality and structural review policy

## Reproducible entry point

Python 3.14, Node 24+ and the manifest-selected pnpm version are required. Install
`uv sync --locked --all-packages` and `pnpm install --frozen-lockfile`, then run:

```sh
uv run --locked --all-packages python scripts/static_checks.py
```

`--group python` and `--group web` use the same definitions for CI. Checks never
start containers, databases, providers or devices, and do not fix product source.
SvelteKit sync and ignored tool caches/reports are expected generated output.
Python dependencies use the workspace lock; direct web and new lint dependencies
are pinned to avoid accidental application upgrades while adding check tools.

## Blocking checks

| Check | Scope and contract |
|---|---|
| Ruff format and lint | Repository Python, including API, tests, migrations, scripts, printer catalogue and deployment tooling; Git-ignored/generated trees excluded |
| Basedpyright | API source, printer-package source, scripts and selected API tests; Python 3.14, standard mode with bounded strict slices, explicit virtualenv/source paths, import cycles are errors |
| mypy | Existing strict `pandary` API contract; retained because it is stricter than Basedpyright standard in this scope |
| Database revision | Existing revision-contract tests compare the runtime readiness constant with the single Alembic head; no database is started |
| Documentation | Public local links, publication visibility, ADR/index integrity, retired/private documents and machine paths |
| Svelte check | Web TypeScript and Svelte compilation, strict project config |
| ESLint | Web source, configs and tests; recommended JS/TS/Svelte rules, typed floating/misused-promise checks in runtime source |
| Knip | pnpm workspaces, SvelteKit route/test/config entries, CSS imports, unused dependencies/exports/types |
| Prettier | Web source, Svelte, CSS, HTML, tests and configs with the Svelte plugin explicitly configured |

Python format/lint/types/cycles, Svelte checking, unresolved/unlisted imports and
check infrastructure failures must be clean. Migrations and API tests are Ruff-checked;
Basedpyright also covers label, processing-proposal and reclassification API tests,
plus audit-pagination integration tests. Label payload encoding, idempotency/outbox
helpers, shared tag handling, node access/event helpers, node models/detail readers,
reclassification models/value helpers, identity services, local password input and
label tests use strict mode. Other selected tests retain standard mode; some
intentionally exercise private helpers. Expand these
scopes with measured diagnostics rather than blanket suppressions.

Ruff's Pyflakes rules check unused Python imports and local variables. Basedpyright
checks import cycles within its configured source roots. These checks do not prove
repository-wide Python function reachability: dynamically registered routes, jobs and
plugins require caller evidence before deletion. Treat a future unused-function scan
as advisory until its entry points and false positives have been reviewed.

Knip uses static imports from `vite.config.ts` with its Vite plugin disabled: executing
this nested config from the repository root makes the locked SvelteKit version look
for a root Svelte config. Route/config entries remain explicit and CSS stays in the
project. The documented external Python tool `uv` is explicitly allowed as a binary;
other undeclared binaries fail the gate. Knip does not prove unused Svelte component
exports; review those manually.
The TypeScript parser configuration covers `.svelte`, `.svelte.ts` and `.svelte.js`
so extracted rune modules retain the same lint rules and typed promise checks.
Typed ESLint allows explicit `void` promise calls; reviewers must still verify that
errors are handled inside the called operation or by an attached catch.

Svelte `prefer-const` uses `destructuring: "all"`: a single `$props()` declaration
can mix a mutable `$bindable` value with readonly props. The pinned compiler rejects
both a `const` bound value and a second `$props()` declaration. Fully immutable
destructuring and ordinary immutable variables still require `const`; other JS/TS
files retain the recommended rule. This prevents suggestions that cannot compile
without weakening binding or introducing component-specific suppressions.

## Baseline and enforcement

`config/static-baseline.json` is a portable machine allowance, not an acceptance
report. Existing ESLint diagnostics are matched by file, rule, message and source
line with multiplicity; moving an unchanged line does not grow debt. Knip matches
file, issue category and symbol. Prettier allowances contain exact file-content
hashes, so editing an unformatted legacy file requires formatting it. New identities,
duplicate growth and changed unformatted files fail even if total counts decrease.
Parser failures, unresolved imports, invalid output, missing tools and config errors
can never enter the baseline.

Normal checks never rewrite allowances. Pruning writes only after every selected
check passes, with no new debt or infrastructure failure; a failed prune leaves the
existing baseline byte-identical. Remove resolved allowances with:

```sh
uv run --locked --all-packages python scripts/static_checks.py --prune-baseline
```

Adding debt or changing check configuration requires explicit review of the raw
findings and an explanation in the change. The deliberate acceptance command is:

```sh
uv run --locked --all-packages python scripts/static_checks.py --accept-baseline "Reviewed reason"
```

It must run all groups and refuses hard/infrastructure failures. Do not call it from
CI, a fix hook or normal verification. Raw diagnostics and summaries belong in the
ignored `.artifacts/static-checks/` tree. A ratchet pass reports retained debt and
must not be described as a zero-diagnostic lint pass. When changing a pinned tool,
compare findings before updating the allowance; avoid broad rule disables/noqa.

## Verification cadence

### Android check ownership

The shared runner's `all` group currently covers Python and web. Android has a
separate Gradle CI job: Kotlin compilation checks types, Android Lint checks Android
and Compose contracts, and JVM tests exercise pure behavior. With the Android SDK
and a compatible JDK selected, run a completed Android code batch from `apps/android`:

```sh
./gradlew --no-daemon :app:lintDebug :app:testDebugUnitTest :app:assembleDebug
```

Compiler failures and Lint errors block acceptance. Dependency-update notices are
advisory; a clean build does not mean zero lint warnings. Preserve raw diagnostics
and distinguish actionable code findings from version notifications. A local JDK
different from CI does not establish compatibility with CI's JDK. Do not upgrade
unrelated dependencies merely to remove update notices.

The separate Kotlin gate runs from the repository root:

```sh
python3 scripts/android_static_checks.py --download-tools
```

`config/android-static-tools.json` pins ktlint and Detekt artifacts by version and
SHA-256; downloads go into ignored local scratch. Ktlint checks main, host-test,
instrumentation and Gradle Kotlin sources using four-space Android Studio style,
Compose naming and trailing commas. Detekt checks main Kotlin source with
`config/android-detekt.yml`. Compilation remains the type gate: the standalone
Detekt run has no Android classpath or type resolution.

Complexity counts, magic numbers and arbitrary method-size limits guide decomposition
reviews rather than blocking useful code. Unused imports and correctness rules stay
enabled. Imports from lower packages into `ui` block the gate; composition-root
imports and package cycles are reported as advisory measurements. A package cycle
does not prove a runtime initialization cycle, and these checks do not establish
whole-program reachability in Android's lifecycle and generated code.

`config/android-static-baseline.json` stores reviewed residual diagnostics. Ktlint
allowances use complete file-content hashes; Detekt allowances use file, rule and
source-line hashes with multiplicity. New or changed debt fails. Normal runs never
rewrite allowances; `--prune-baseline "Reviewed reason"` may only remove debt after
a passing run.
`--accept-baseline "Reviewed reason"` is a deliberate review action, never a CI or
format hook. Tool/configuration failures, malformed reports and invalid exit codes
cannot be accepted as lint debt. A passing ratchet may still contain the residual
findings shown in its summary.

Bundle presentation edits before one compile/lint and rendered-device pass; reuse
unaffected unit evidence. Repository or worker changes need affected JVM tests.
Room schema, transaction, authority, cursor and durable-retry changes also need
selected database instrumentation on a disposable emulator or device. Assemble
the instrumentation APK once and reuse it while its inputs remain unchanged.
If a headless emulator crashes on start-up in its bundled SwiftShader renderer, start it
with `-gpu host`. Give
a fresh AVD a phone-sized display (`adb shell wm size 1080x2340`, `wm density 420`)
before Compose tests: its default 320×640 screen leaves controls off-screen.
Keep Gradle writers sequential and verify the number of discovered tests. Build a
separate disposable audit app when the available phone retains user data:

```sh
./gradlew --no-daemon -PpandaryDisposableTests=true \
  :app:testAuditUnitTest :app:assembleAudit :app:assembleAuditAndroidTest
```

The property selects the audit test variant, including its host-test task name.
The audit app has a separate `.audit` application ID, database, preferences and
Keystore identity. Explicitly install its APKs and invoke its instrumentation
runner with `adb shell am instrument`; count the executed tests and retain the exact
APK hashes. Do not point database fixtures at the retained main app.

Android builds and device work run on Linux. Never run
`connectedDebugAndroidTest` on a phone whose data must be retained: its cleanup can
uninstall the application. Use `adb install -r` for an update, explicitly install
the test APK and invoke instrumentation directly when retained-device testing is
appropriate. Before retained-device database tests or an update that changes the
schema, preserve a complete, quiesced app-private backup and the installed APK.
Encrypted session recovery also depends on retaining Android Keystore keys; an
archive alone is not proof of a restore on another device. A blocked emulator or
unavailable printer must be reported separately from passing host tests.

### Which checks to run

Group related edits, read the whole diff, then run the checks for what it touches. Tests
cover observable behaviour, not each extracted function or a change of wording.

| Change | Checks |
|---|---|
| Documentation only | The documentation checker |
| Type-checking scope or configuration | The affected type checker, and the check tools' own tests when their behaviour changes |
| Web | The web static group, the complete web unit suite, then the production build; browser tests for the interactions that changed |
| Python | The Python static group and the affected unit tests; the OpenAPI comparison for API contracts; PostgreSQL tests when persistence, permissions, locking or recovery are affected |
| Android | See above |
| Several of these at once, or before a release | `sh scripts/verify.sh` and the relevant PostgreSQL, browser and device tests |

Python and documentation checks may run beside web work, but not two static groups into the
same `.artifacts/static-checks/latest` folder. Run web static checks, the web unit suite and
the production build one after another: they share generated `.svelte-kit` state, and an
overlap can produce HTML and client bundles with different startup identifiers although the
build succeeds. Leave that state alone until the browser tests are done.

## Structural review

Investigate mixed responsibilities and concrete change risk, not line count alone.
For large Python handlers, identify validation, pure transforms, persistence,
provider I/O and commit ownership. Keep external I/O outside long database locks;
keep lease fences, idempotency, workspace authority and proposal review explicit.
Extract pure contracts before moving orchestration. ORM routes must not acquire
shared domain helpers by importing another route module. Record unavoidable boundary
exceptions and test them before enforcing package-wide layering contracts.

For Svelte, keep `$derived` calculations separate from imperative lifecycle effects.
Use stable each-block keys where identity affects drafts/focus; do not mechanically
key positional lists. Remove listeners, streams and object URLs on teardown. Fence
async results against current session/workspace/selection, serialize versioned edits,
and preserve retry identities and drafts during component extraction. Static warnings
about native Map/URL mutation need context: a local calculation is different from
reactive state. Inspect HTML sinks and their provenance before suppressing them.
Preserve native DOM bindings during extraction. Getter/setter function bindings let
a child retain native input/details behavior while the owning route keeps the state;
ordinary prop assignment can behave differently when unrelated props update.
Exercise actual shallow navigation when shell behavior follows the URL; store mocks
alone can miss differences between browser history and framework page state.
Keep extracted rune state local to a route instance, with readonly reads and explicit
transitions. Invalidate pending reads and pagination continuations on teardown;
a shared fetch wrapper alone does not establish a session or workspace fence.
An async finalizer must only clear the busy state owned by that operation, including
when refresh starts a newer traversal. Keep durable writes and retry identities with
their existing authority until their own lifecycle boundary is mapped and tested.

Use media identity rather than array position for retained evidence selection. Keep
geometry independent of DOM reads, and release gesture tracking when its source
changes. A status refresh should update only its own projection: do not normalize or
replace unrelated history as a side effect. Distinguish derivative readiness from
whether that derivative is the active cover; neither proves how a cover was selected.
Persist selection provenance at every write site, and preserve it through merge and
lineage snapshots. An explicit clear must fence pending work even when it leaves the
stored value unchanged. Verify historical backfill conservatively and exercise
migration upgrade/downgrade in an isolated database before acceptance.

For idempotent admin imports, snapshot the confirmed request and retain its operation
identity after an ambiguous response, including request timeouts. Abandon it only at
an explicit scope change, a definitive rejection, or confirmed success. Keep a failed
post-commit read separate from a failed write: callbacks must propagate that failure
so recovery refreshes the projection without replaying the mutation. OpenAPI must
state required operation headers and conflict responses enforced by the route.

For creates without server idempotency, prevent duplicate submissions and report an
unknown result honestly. Read back a caller-supplied identity when the API supports
it; a matching name or policy key alone cannot confirm a specific write. Never turn
a failed post-commit refresh into another create. Keep credentials in the mounted
draft only and clear them on success, close, session change and teardown.

New giant components/handlers need a stated boundary reason. Decomposition must
preserve existing tests and add only the missing observable lifecycle or transaction
coverage; do not replace one giant module with a dependency maze. Complexity rules
such as Ruff C901/PLR are advisory measurements until representative thresholds are
chosen. Run the advisory scan with:

```sh
uv run --locked --all-packages ruff check services/api/src --select C901,PLR0911,PLR0912,PLR0913,PLR0915,RET,PERF
```

The web unit suite caps workers at four and fails if no tests are discovered. Run
it after type-aware static checks and before the production build when establishing
timing-sensitive evidence. Scope role queries to their relevant regions in large UI
fixtures; preserve assertions and timeouts when reducing expensive whole-page scans.
Browser acceptance starts a fresh preview of the built artifact with strict port
selection. It never reuses a server from another run or build. If the default 4174
port is occupied, choose an unused port with `PANDARY_E2E_PORT`, for example:

```sh
PANDARY_E2E_PORT=4186 pnpm --dir apps/web exec playwright test e2e/provider-decomposition.spec.ts
```

Static checks say nothing about database, browser, Android, hardware or release
behaviour. CI runs all of them for a pull request except labels and printers, which need the
hardware. Running the ones for your change locally first is quicker.

## Documentation boundary

The documentation describes the product, its operation, its architecture and how to
contribute, as they are now. Plans, test records and dated benchmarks do not belong in the
repository. The documentation checker refuses links to files that Git does not track.

## Tool references

- [Ruff rule selection](https://docs.astral.sh/ruff/linter/)
- [Basedpyright configuration](https://docs.basedpyright.com/latest/configuration/config-files/)
- [Typed ESLint](https://typescript-eslint.io/getting-started/typed-linting/)
- [Svelte ESLint](https://github.com/sveltejs/eslint-plugin-svelte)
- [Svelte function bindings](https://svelte.dev/docs/svelte/bind#Function-bindings)
- [Knip workspaces](https://knip.dev/features/monorepos-and-workspaces)
- [Knip compilers and limitations](https://knip.dev/features/compilers)
- [Android Lint](https://developer.android.com/studio/write/lint)
- [Kotlin compiler options](https://kotlinlang.org/docs/gradle-compiler-options.html)
- [ktlint](https://github.com/ktlint/ktlint)
- [Detekt compatibility](https://detekt.dev/docs/introduction/compatibility/)
