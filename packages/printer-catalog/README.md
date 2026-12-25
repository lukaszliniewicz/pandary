# Pandary printer catalogue

This package contains the pinned, generated printer catalogue consumed by the
Pandary API and copied into offline clients. It is generated from CatLabel and
its pinned TiMini-Print snapshot; application builds never download catalogue
data from the network.

Refresh it explicitly from the repository root:

```powershell
uv run --locked --all-packages python scripts/sync_catlabel_catalog.py --source-root C:\path\to\catlabel
```

The generated document records both source commits. A model being present in
the catalogue does not mean that a Pandary client implements or has physically
verified its protocol driver.
