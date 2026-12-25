## What changes and why

## How I checked it

<!-- List the commands you ran and what they showed. Say what you could not test. -->

## Before merging

- [ ] The static checks pass: `uv run --locked --all-packages python scripts/static_checks.py`
- [ ] A changed API contract includes the regenerated `packages/contracts/openapi.json` and the affected clients
- [ ] A database change has a forward migration and a migration test
- [ ] The documentation describes the new behaviour
- [ ] No credentials, personal records or machine-specific paths are included
