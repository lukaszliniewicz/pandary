# Contributing to Pandary

Pandary's web app, API and native Android client share one set of contracts. Keep
changes within those boundaries, and update every affected client when a contract
changes.

Bug reports and ideas are welcome as [issues](https://github.com/lukaszliniewicz/pandary/issues),
and so are pull requests. For anything larger than a fix, please open an issue first, so
that we can agree on the shape before you spend an evening on it. Report vulnerabilities
[privately](SECURITY.md), and read the [code of conduct](CODE_OF_CONDUCT.md).

Pandary is under the [MIT licence](LICENSE), and what you contribute will be too.

## Setup

You need Linux, with:

- Git;
- Node.js 24 or newer and pnpm 11;
- [uv](https://docs.astral.sh/uv/) and Python 3.14 (`uv python install 3.14` if your
  system has an older one);
- Docker Engine and Compose v2 for the development database;
- for Android, JDK 17 and an Android SDK with platform 36 and build-tools 36.0.0.

Windows is fine for editing and for the Python, TypeScript and Svelte checks. Use
`scripts/check-env.ps1` and `scripts/bootstrap-windows.ps1` there, and Linux for
containers and Android.

This checks the tools without installing or starting anything. Add `--android` to
include the Android toolchain:

```sh
sh scripts/check-env.sh --containers
```

## Run it from source

Run everything from the root of a fresh clone.

1. Install the locked dependencies. This also copies `.env.example` to `.env`, and
   its defaults work as they are:

   ```sh
   sh scripts/bootstrap-linux.sh
   ```

2. Start PostgreSQL and Valkey, then create the database schema:

   ```sh
   docker compose up -d --wait postgres valkey
   uv run --locked --all-packages alembic -c services/api/alembic.ini upgrade head
   ```

3. Start the API:

   ```sh
   uv run --locked --all-packages uvicorn pandary.main:app --reload --app-dir services/api/src
   ```

4. In a second terminal, start the web app:

   ```sh
   pnpm dev
   ```

5. Open <http://localhost:5173/setup> and create the first owner account within 24
   hours. After that, setup stays closed until you start again with an empty database:
   run `docker compose down --volumes` and repeat from step 2.

You can now capture and browse. Uploaded files go to `data/media`. Classification,
transcription and search indexing run in the background and need two more processes,
each in its own terminal:

```sh
uv run --locked --all-packages python -m pandary.outbox_dispatcher
```

```sh
uv run --locked --all-packages python -m pandary.worker_entrypoint
```

No AI provider is needed to start. To add one, see
[model providers](docs/model-providers.md).

If port 5432 or 6379 is taken, change `PANDARY_POSTGRES_PORT` or `PANDARY_VALKEY_PORT`
in `.env`, and the same port in `PANDARY_DATABASE_URL` or `PANDARY_BROKER_URL`. The web
development server expects the API at `http://127.0.0.1:8000`.

`docker compose down` stops the database and keeps its data; adding `--volumes`
deletes it. The bootstrap script also regenerates `packages/contracts/openapi.json`,
which should leave no diff in a fresh clone.

Commit a change to `packages/contracts/openapi.json` only when a change to the API explains
it.

Use `.env` only for local configuration. Never commit credentials, media, database
files, generated build trees or machine-specific paths.

## Quality gates

Install locked dependencies with `uv sync --locked --all-packages` and
`pnpm install --frozen-lockfile`. Use `--all-packages` on `uv run`: the root is a
non-package workspace, so syncing only the root can remove API runtime dependencies.

Run the static checks on Linux or Windows:

```sh
uv run --locked --all-packages python scripts/static_checks.py
```

It checks repository Python formatting/lint, Basedpyright types and cycles, strict
API mypy, documentation publication/link integrity, Svelte/TypeScript, typed promise
lint, Knip and web formatting. The [quality policy](docs/quality-policy.md) defines
scope and the existing-debt ratchet. A passing ratchet can still contain recorded
legacy diagnostics; the output reports them explicitly.

Then run the tests [for what you changed](docs/quality-policy.md#which-checks-to-run). Before
a larger pull request, `sh scripts/verify.sh` (or `scripts/verify.ps1` in PowerShell 7.4+)
runs the static checks, the API tests that need no database, the tests of the check tools, the
contract comparison, the web tests and the web build. PostgreSQL, browser and Android tests
are separate. Changes to FastAPI
contracts must regenerate `packages/contracts/openapi.json`; the verification step
compares the generated result without changing that file. Database changes require
forward migrations and migration tests.

## Design rules

- Incomplete records remain valid.
- AI and printing never block capture.
- Original evidence is immutable.
- AI output is attributable and reviewable.
- One containment graph represents buildings, rooms, shelves, boxes, and loose things.
- Models receive versioned capabilities and guarded application tools.
- Components use semantic theme tokens and remain usable in both light and dark modes.

## Languages

Pandary is written in English and translated into Polish. The English text stands in the
code, in `t("…")`, and is also the key of its translation:

```ts
t("Save");
t("Move “{title}” to Trash?", { title });
t("{count, plural, one {# photo} other {# photos}}", { count });
tc("verb", "Open"); // for one English word with two meanings
```

The web app has these in `$lib/i18n`, the Android app in the package `text`, with values as
pairs: `t("Move “{title}” to Trash?", "title" to title)`. Write whole sentences: a language
orders and inflects its words in its own way, so pieces cannot be joined.

The server needs no function for a plain error: the message of an `HTTPException` is its key.
One with values is written `phrase("There is already a view called {name}.", name=name)`.

The translations are gettext files, which editors such as [Poedit](https://poedit.net/) open.
After changing a text, update them and translate the new entries. A text without a
translation appears in English.

| | Files | Update |
| --- | --- | --- |
| Web | `apps/web/src/locales/*.po` | `pnpm --dir apps/web i18n:extract` |
| Android | `apps/android/translations/*.po` | `uv run python scripts/collect_texts.py` |
| Server | `services/api/src/pandary/locales/*.po` | `uv run python scripts/collect_texts.py` |

`uv run python scripts/check_translations.py` compares values, plural forms and markup with
the English. For Polish there is a list of [terms and style](docs/polish-style.md).

To add a language, add it to `LANGUAGES` in `apps/web/src/lib/i18n/index.ts` and to
`apps/web/lingui.config.ts`; on Android to `LANGUAGES` in `Translations.kt` and to
`res/xml/locales.xml`, with an empty `.po` file next to the others; and its plural forms to
`scripts/check_translations.py`.

A lint rule finds text outside `t()` in Svelte markup. To look for the rest, write down
everything the web tests show on screen that did not go through it:

```sh
NODE_ENV=test PANDARY_MARKED_LOG=/tmp/texts.log pnpm --dir apps/web exec vitest run --mode marked
```

## Git

Keep each change focused, and leave unrelated work alone. Commit source, locks,
migrations, contracts and deployment definitions together. Use LF line endings.
