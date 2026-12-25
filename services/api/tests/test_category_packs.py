import hashlib
import json
from dataclasses import replace

import pytest

from pandary.domain.bootstrap import DEFAULT_CATEGORIES
from pandary.domain.category_packs import (
    CATEGORY_PACKS,
    CategoryPackEntry,
    CategoryPackManifest,
    category_pack_manifest,
    validate_category_pack_catalogue,
)
from pandary.main import create_app


def test_category_pack_catalogue_is_shallow_namespaced_and_deterministic() -> None:
    assert DEFAULT_CATEGORIES == (
        ("household", "Household"),
        ("tools", "Tools"),
        ("electronics", "Electronics"),
        ("books-media", "Books & media"),
        ("clothing-accessories", "Clothing & accessories"),
    )
    assert {manifest.key for manifest in CATEGORY_PACKS} == {
        "household",
        "electronics",
        "tools",
        "clothing",
        "documents",
        "books-media",
        "kitchen",
        "hobby-craft",
    }
    assert sum(len(manifest.entries) for manifest in CATEGORY_PACKS) == 66
    for manifest in CATEGORY_PACKS:
        assert category_pack_manifest(manifest.key) == manifest
        assert all(
            entry.stable_key.startswith(f"pack-{manifest.key}-") for entry in manifest.entries
        )
        canonical = {
            "key": manifest.key,
            "display_name": manifest.display_name,
            "description": manifest.description,
            "revision": manifest.revision,
            "entries": [
                {
                    "stable_key": entry.stable_key,
                    "display_name": entry.display_name,
                    "parent_stable_key": entry.parent_stable_key,
                    "sort_order": entry.sort_order,
                }
                for entry in manifest.entries
            ],
        }
        assert (
            manifest.digest
            == hashlib.sha256(
                json.dumps(
                    canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode()
            ).hexdigest()
        )


def test_category_pack_digest_covers_user_visible_manifest_names() -> None:
    manifest = CATEGORY_PACKS[0]
    assert replace(manifest, display_name="Household supplies").digest != manifest.digest
    assert replace(manifest, description="Different useful categories.").digest != manifest.digest
    assert (
        replace(
            manifest,
            entries=(
                replace(manifest.entries[0], display_name="Housekeeping"),
                *manifest.entries[1:],
            ),
        ).digest
        != manifest.digest
    )


@pytest.mark.parametrize(
    "manifest",
    (
        CategoryPackManifest("x" * 81, "Valid", "Description", "1", ()),
        CategoryPackManifest("valid", "x" * 241, "Description", "1", ()),
        CategoryPackManifest("valid", "Valid", "Description", "", ()),
        CategoryPackManifest("valid", "Valid", "", "1", ()),
        CategoryPackManifest(
            "valid",
            "Valid",
            "Description",
            "1",
            (CategoryPackEntry("pack-valid-entry", "x" * 241, "", 0),),
        ),
        CategoryPackManifest(
            "valid",
            "Valid",
            "Description",
            "1",
            (CategoryPackEntry("pack-valid-entry", "Entry", "x" * 161, 0),),
        ),
        CategoryPackManifest(
            "valid",
            "Valid",
            "Description",
            "1",
            (CategoryPackEntry("pack-valid-entry", "Entry", "", -1),),
        ),
    ),
)
def test_invalid_category_pack_manifest_fails_before_api_or_storage(
    manifest: CategoryPackManifest,
) -> None:
    with pytest.raises(ValueError):
        validate_category_pack_catalogue((manifest,))


def test_category_pack_routes_are_in_the_openapi_contract() -> None:
    paths = create_app().openapi()["paths"]
    assert "/api/v1/metadata/category-packs" in paths
    assert "/api/v1/metadata/category-packs/{pack_key}/preview" in paths
    assert "/api/v1/metadata/category-packs/{pack_key}/import" in paths
    assert "/api/v1/metadata/category-packs/{pack_key}/update" in paths
    assert "/api/v1/metadata/category-packs/{pack_key}/remove" in paths
    import_operation = paths["/api/v1/metadata/category-packs/{pack_key}/import"]["post"]
    idempotency_header = next(
        parameter
        for parameter in import_operation["parameters"]
        if parameter["in"] == "header" and parameter["name"] == "Idempotency-Key"
    )
    assert idempotency_header["required"] is True
    assert idempotency_header["schema"]["type"] == "string"
    assert "anyOf" not in idempotency_header["schema"]
    assert "409" in import_operation["responses"]
    assert (
        import_operation["responses"]["409"]["description"]
        == "Stale manifest, category conflict, or reused operation identity"
    )
    for action in ("update", "remove"):
        operation = paths[f"/api/v1/metadata/category-packs/{{pack_key}}/{action}"]["post"]
        header = next(
            parameter
            for parameter in operation["parameters"]
            if parameter["in"] == "header" and parameter["name"] == "Idempotency-Key"
        )
        assert header["required"] is True
        assert header["schema"]["type"] == "string"
        assert "anyOf" not in header["schema"]
        assert "409" in operation["responses"]
        dry_run = next(
            parameter
            for parameter in operation["parameters"]
            if parameter["in"] == "query" and parameter["name"] == "dry_run"
        )
        assert dry_run["required"] is False
