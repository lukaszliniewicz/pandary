from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

EXPORT_MARKER = "__PANDARY_PRINTER_CATALOG__"
TRANSFORM_REVISION = 5
NIIMBOT_D11_D110_MEDIA_SOURCE_URL = (
    "https://niimbots.com/collections/label-tape/products/label-tape-set-for-d11-d110-d101"
)
PANDARY_MEDIA_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "key": "pandary_continuous_48x30mm",
        "vendor": "generic",
        "name": "Continuous roll: 48x30mm segment",
        "description": (
            "A conservative fixed-height Pandary identity label for 384-dot "
            "mini thermal printers using a continuous paper roll."
        ),
        "media_type": "continuous",
        "width_mm": 48.0,
        "height_mm": 30.0,
        "rotation": "none",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "pandary_continuous_72x30mm",
        "vendor": "generic",
        "name": "Continuous roll: 72x30mm segment",
        "description": (
            "A conservative fixed-height Pandary identity label for 576-dot "
            "mini thermal printers using a continuous paper roll."
        ),
        "media_type": "continuous",
        "width_mm": 72.0,
        "height_mm": 30.0,
        "rotation": "none",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "niimbot_pre_cut_niimbot_22x12mm",
        "vendor": "niimbot",
        "name": "Pre-cut: Niimbot 22x12mm",
        "description": "Official compact D11/D110 rectangular label size.",
        "media_type": "pre-cut",
        "width_mm": 22.0,
        "height_mm": 12.0,
        "rotation": "rotate_90",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "niimbot_pre_cut_niimbot_30x12mm",
        "vendor": "niimbot",
        "name": "Pre-cut: Niimbot 30x12mm",
        "description": "Official compact D11/D110 rectangular label size.",
        "media_type": "pre-cut",
        "width_mm": 30.0,
        "height_mm": 12.0,
        "rotation": "rotate_90",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "niimbot_pre_cut_niimbot_25x14mm",
        "vendor": "niimbot",
        "name": "Pre-cut: Niimbot 25x14mm",
        "description": "Official compact D11/D110 rectangular label size.",
        "media_type": "pre-cut",
        "width_mm": 25.0,
        "height_mm": 14.0,
        "rotation": "rotate_90",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "niimbot_pre_cut_niimbot_28x14mm",
        "vendor": "niimbot",
        "name": "Pre-cut: Niimbot 28x14mm",
        "description": "Official compact D11/D110 rectangular label size.",
        "media_type": "pre-cut",
        "width_mm": 28.0,
        "height_mm": 14.0,
        "rotation": "rotate_90",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "niimbot_pre_cut_niimbot_30x14mm",
        "vendor": "niimbot",
        "name": "Pre-cut: Niimbot 30x14mm",
        "description": "Official compact D11/D110 rectangular label size.",
        "media_type": "pre-cut",
        "width_mm": 30.0,
        "height_mm": 14.0,
        "rotation": "rotate_90",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "niimbot_pre_cut_niimbot_40x14mm",
        "vendor": "niimbot",
        "name": "Pre-cut: Niimbot 40x14mm",
        "description": "Official D11/D110 rectangular label size, including clear stock.",
        "media_type": "pre-cut",
        "width_mm": 40.0,
        "height_mm": 14.0,
        "rotation": "rotate_90",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "niimbot_pre_cut_niimbot_50x15mm",
        "vendor": "niimbot",
        "name": "Pre-cut: Niimbot 50x15mm",
        "description": "Official full-width D11/D110 rectangular label size.",
        "media_type": "pre-cut",
        "width_mm": 50.0,
        "height_mm": 15.0,
        "rotation": "rotate_90",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
    {
        "key": "niimbot_pre_cut_niimbot_60x14mm",
        "vendor": "niimbot",
        "name": "Pre-cut: Niimbot 60x14mm",
        "description": "Official long D11/D110 rectangular label size.",
        "media_type": "pre-cut",
        "width_mm": 60.0,
        "height_mm": 14.0,
        "rotation": "rotate_90",
        "shape": "rectangle",
        "split_mode": False,
        "border": "none",
    },
)
NIIMBOT_D11_D110_MEDIA_KEYS = (
    "niimbot_pre_cut_niimbot_40x12mm",
    "niimbot_pre_cut_niimbot_22x12mm",
    "niimbot_pre_cut_niimbot_30x12mm",
    "niimbot_pre_cut_niimbot_75x12mm",
    "niimbot_pre_cut_niimbot_cable_109x12_5mm",
    "niimbot_pre_cut_niimbot_25x14mm",
    "niimbot_pre_cut_niimbot_28x14mm",
    "niimbot_pre_cut_niimbot_30x14mm",
    "niimbot_pre_cut_niimbot_40x14mm",
    "niimbot_pre_cut_niimbot_50x14mm",
    "niimbot_pre_cut_niimbot_60x14mm",
    "niimbot_pre_cut_niimbot_30x15mm",
    "niimbot_pre_cut_niimbot_50x15mm",
)
PANDARY_MODEL_MEDIA_KEYS = {
    "pd01_v5g": ("pandary_continuous_48x30mm",),
    "niimbot_d110": NIIMBOT_D11_D110_MEDIA_KEYS,
}
PANDARY_CONTINUOUS_MEDIA_BY_HEAD_WIDTH = {
    384: "pandary_continuous_48x30mm",
    576: "pandary_continuous_72x30mm",
}
PANDARY_ANDROID_DRIVER_FAMILIES = {"niimbot", "v5g"}
PANDARY_VERIFIED_ANDROID_MODELS = {"pd01_v5g", "niimbot_d110"}
CATALOG_FILES = (
    "catlabel/vendors/generic/data/catalog_models.json",
    "catlabel/vendors/generic/data/catalog_profiles.json",
    "catlabel/vendors/generic/data/catalog_paper_presets.json",
    "catlabel/vendors/generic/data/catalog_unsupported.json",
    "catlabel/vendors/generic/data/catalog_origin_apps.json",
    "catlabel/vendors/generic/data/catalog_source.json",
    "catlabel/vendors/niimbot/manifest.py",
    "catlabel/vendors/phomemo/manifest.py",
    "catlabel/devices/bluetooth_profiles.py",
)
CATLABEL_EXPORT = r"""
import dataclasses
import json
import os
import sys

from catlabel.devices.bluetooth_profiles import _PROFILES
from catlabel.vendors import VendorRegistry
from catlabel.vendors.niimbot.manifest import NiimbotManifest
from catlabel.vendors.phomemo.manifest import PhomemoManifest

manifests = (NiimbotManifest(), PhomemoManifest())
prefixes = {
    manifest.vendor_id: {
        str(model["model_id"]): list(manifest._model_prefixes(str(model["model_id"])))
        for model in manifest.get_supported_models()
    }
    for manifest in manifests
}
presets = [
    {"vendor": manifest.vendor_id, **preset}
    for manifest in manifests
    for preset in manifest.get_presets()
]
transport_profiles = {
    str(key): dataclasses.asdict(value)
    for key, value in _PROFILES.items()
}
print(
    "__PANDARY_PRINTER_CATALOG__"
    + json.dumps(
        {
            "models": VendorRegistry.get_all_models(),
            "media_presets": presets,
            "vendor_prefixes": prefixes,
            "transport_profiles": transport_profiles,
        },
        separators=(",", ":"),
    )
)
sys.stdout.flush()
os._exit(0)
"""

JsonObject = dict[str, Any]


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _git(
    source_root: Path, *arguments: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(source_root), *arguments],
        check=check,
        capture_output=True,
        text=True,
    )


def _assert_catalog_sources_clean(source_root: Path) -> None:
    result = _git(source_root, "diff", "--quiet", "HEAD", "--", *CATALOG_FILES, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            "CatLabel catalogue inputs have uncommitted changes. Commit them or pass "
            "--allow-dirty-source only for an intentional development snapshot."
        )


def _catlabel_runner(source_root: Path) -> list[str]:
    candidates = (
        source_root / "bin" / "pixi.exe",
        source_root / "bin" / "pixi",
    )
    pixi = next((candidate for candidate in candidates if candidate.is_file()), None)
    if pixi is None:
        discovered = shutil.which("pixi")
        pixi = None if discovered is None else Path(discovered)
    if pixi is not None:
        return [str(pixi), "run", "--environment", "default", "--locked", "python"]
    return [sys.executable]


def _export_runtime_catalog(source_root: Path) -> JsonObject:
    result = subprocess.run(
        [*_catlabel_runner(source_root), "-c", CATLABEL_EXPORT],
        cwd=source_root,
        check=True,
        capture_output=True,
        text=True,
    )
    marked = next(
        (
            line[len(EXPORT_MARKER) :]
            for line in result.stdout.splitlines()
            if line.startswith(EXPORT_MARKER)
        ),
        None,
    )
    if marked is None:
        raise RuntimeError("CatLabel did not emit its printer registry export")
    value = json.loads(marked)
    if not isinstance(value, dict):
        raise RuntimeError("CatLabel registry export is not a JSON object")
    return value


def _slug(value: object) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "_", str(value).strip().casefold()).strip("_")
    return normalized or "unnamed"


def _protocol(model: JsonObject, profile: JsonObject) -> tuple[str, str | None]:
    profile_protocol = profile.get("protocol_default") or {}
    override = model.get("protocol_override") or {}
    family = str(override.get("type") or profile_protocol.get("type") or "tiny")
    variant = override.get("packets_type") or override.get("variant")
    if variant is None:
        variant = profile_protocol.get("packets_type") or profile_protocol.get("variant")
    return family, None if variant in (None, "") else str(variant)


def _detection_rules(model: JsonObject) -> list[JsonObject]:
    rules: list[JsonObject] = []
    for entry in model.get("detections") or []:
        detection = entry.get("detection") or {}
        rules.append(
            {
                "display_name": str(entry.get("name") or model["model_key"]),
                "exact_names": [str(value) for value in detection.get("exact_names") or []],
                "prefixes": [str(value) for value in detection.get("prefixes") or []],
                "mac_suffixes": [str(value) for value in detection.get("mac_suffixes") or []],
                "service_uuids": [str(value) for value in detection.get("service_uuids") or []],
            }
        )
    return rules


def _geometry(profile: JsonObject, paper_presets: dict[str, JsonObject]) -> JsonObject:
    keys = [str(value) for value in profile.get("paper_presets") or []]
    if not keys or keys[0] not in paper_presets:
        raise RuntimeError(f"Profile {profile.get('profile_key')!r} has no valid paper preset")
    default = paper_presets[keys[0]]
    head = int(default["paper_width_px"])
    printable = int(default["render_width_px"])
    explicit_offset = default.get("left_padding_px")
    offset = max(0, (head - printable) // 2) if explicit_offset is None else int(explicit_offset)
    maximum = default.get("max_height_px")
    return {
        "dpi": int(profile.get("dev_dpi") or 203),
        "head_width_dots": head,
        "printable_width_dots": printable,
        "left_offset_dots": offset,
        "max_feed_dots": None if maximum is None else int(maximum),
    }


def _generic_models(
    source_models: list[JsonObject],
    profiles: dict[str, JsonObject],
    paper_presets: dict[str, JsonObject],
    runtime_models: list[JsonObject],
) -> list[JsonObject]:
    runtime_by_key = {
        str(model["model_id"]): model
        for model in runtime_models
        if model.get("vendor") == "generic"
    }
    results: list[JsonObject] = []
    for model in source_models:
        model_key = str(model["model_key"])
        runtime = runtime_by_key.get(model_key)
        if runtime is None:
            continue
        profile = profiles[str(model["profile_key"])]
        family, variant = _protocol(model, profile)
        stream = profile.get("stream") or {}
        rules = _detection_rules(model)
        display_name = str(
            runtime.get("name") or next((rule["display_name"] for rule in rules), None) or model_key
        )
        results.append(
            {
                "key": model_key,
                "vendor": "generic",
                "display_name": display_name,
                "marketing_name": model.get("marketing_name"),
                "profile_key": str(model["profile_key"]),
                "protocol": {"family": family, "variant": variant},
                "transport": {
                    "kind": "bluetooth_classic" if profile.get("use_spp") else "ble",
                    "chunk_size": int(stream.get("chunk_size") or 20),
                    "delay_ms": int(stream.get("delay_ms") or 0),
                },
                "geometry": _geometry(profile, paper_presets),
                "image_pipeline": model.get("image_pipeline_override")
                or profile.get("default_image_pipeline")
                or {},
                "capabilities": runtime.get("capabilities") or {},
                "detection_rules": rules,
                "paper_preset_keys": [str(value) for value in profile.get("paper_presets") or []],
                "media_preset_keys": [],
                "origin_app_packages": [
                    str(value) for value in model.get("origin_app_packages") or []
                ],
                "android_support": "catalogued",
            }
        )
    return results


def _media_presets(runtime: JsonObject) -> list[JsonObject]:
    results: list[JsonObject] = []
    for value in runtime.get("media_presets") or []:
        vendor = str(value["vendor"])
        name = str(value["name"])
        results.append(
            {
                "key": f"{vendor}_{_slug(name)}",
                "vendor": vendor,
                "name": name,
                "description": str(value.get("description") or ""),
                "media_type": str(value.get("media_type") or "any"),
                "width_mm": float(value["width_mm"]),
                "height_mm": float(value["height_mm"]),
                "rotation": "rotate_90" if value.get("is_rotated") else "none",
                "shape": "round" if "round" in name.casefold() else "rectangle",
                "split_mode": bool(value.get("split_mode")),
                "border": str(value.get("border") or "none"),
            }
        )
    return results


def _vendor_models(runtime: JsonObject, media_presets: list[JsonObject]) -> list[JsonObject]:
    prefixes_by_vendor = runtime.get("vendor_prefixes") or {}
    media_by_vendor: dict[str, list[str]] = {}
    for preset in media_presets:
        media_by_vendor.setdefault(str(preset["vendor"]), []).append(str(preset["key"]))

    results: list[JsonObject] = []
    for model in runtime.get("models") or []:
        vendor = str(model.get("vendor") or "generic")
        if vendor == "generic":
            continue
        model_id = str(model["model_id"])
        prefixes = [
            str(value) for value in (prefixes_by_vendor.get(vendor) or {}).get(model_id, [model_id])
        ]
        width_dots = int(model["width_px"])
        family = str(model.get("protocol_family") or vendor)
        transport_profile = (runtime.get("transport_profiles") or {}).get(family) or {}
        preferred_service_uuid = str(transport_profile.get("preferred_service_uuid") or "")
        results.append(
            {
                "key": f"{vendor}_{_slug(model_id)}",
                "vendor": vendor,
                "display_name": str(model.get("name") or model_id),
                "marketing_name": None,
                "profile_key": None,
                "protocol": {"family": family, "variant": None},
                "transport": {
                    "kind": "ble",
                    "chunk_size": int(transport_profile.get("standard_chunk_cap") or 20),
                    "delay_ms": int(transport_profile.get("standard_write_delay_ms") or 0),
                },
                "geometry": {
                    "dpi": int(model.get("dpi") or 203),
                    "head_width_dots": width_dots,
                    "printable_width_dots": width_dots,
                    "left_offset_dots": 0,
                    "max_feed_dots": None,
                },
                "image_pipeline": {
                    "formats": ["bw1"],
                    "encoding": "niimbot_d110" if vendor == "niimbot" else "phomemo_esc_raster",
                },
                "capabilities": model.get("capabilities") or {},
                "detection_rules": [
                    {
                        "display_name": str(model.get("name") or model_id),
                        "exact_names": prefixes,
                        "prefixes": prefixes,
                        "mac_suffixes": [],
                        "service_uuids": (
                            [preferred_service_uuid] if preferred_service_uuid else []
                        ),
                    }
                ],
                "paper_preset_keys": [],
                "media_preset_keys": sorted(media_by_vendor.get(vendor, [])),
                "origin_app_packages": [],
                "android_support": "catalogued",
            }
        )
    return results


def _normalize_paper_presets(raw: dict[str, JsonObject]) -> dict[str, JsonObject]:
    results: dict[str, JsonObject] = {}
    for key, value in raw.items():
        head = int(value["paper_width_px"])
        printable = int(value["render_width_px"])
        explicit_offset = value.get("left_padding_px")
        results[key] = {
            "name": str(value.get("label") or key.replace("_", " ").title()),
            "paper_mode": value.get("paper_mode"),
            "head_width_dots": head,
            "printable_width_dots": printable,
            "left_offset_dots": (
                max(0, (head - printable) // 2) if explicit_offset is None else int(explicit_offset)
            ),
            "max_feed_dots": (
                None if value.get("max_height_px") is None else int(value["max_height_px"])
            ),
        }
    return results


def _normalize_transport_policies(runtime: JsonObject) -> JsonObject:
    results: JsonObject = {}
    for family, value in (runtime.get("transport_profiles") or {}).items():
        bulk = value.get("bulk_write")
        results[str(family)] = {
            "standard_chunk_cap": int(value.get("standard_chunk_cap") or 20),
            "standard_write_delay_ms": int(value.get("standard_write_delay_ms") or 0),
            "preferred_service_uuid": str(value.get("preferred_service_uuid") or ""),
            "preferred_write_characteristic_uuid": str(
                value.get("preferred_write_char_uuid") or ""
            ),
            "notify_characteristic_uuid": str(value.get("notify_char_uuid") or ""),
            "prefer_generic_notify": bool(value.get("prefer_generic_notify")),
            "flow_controlled_standard_write": bool(value.get("flow_controlled_standard_write")),
            "write_without_response_payload_reserve": int(
                value.get("write_without_response_payload_reserve") or 0
            ),
            "bulk_write": bulk,
        }
    return results


def _validate(catalog: JsonObject) -> None:
    if catalog.get("schema_version") != 1:
        raise RuntimeError("Unexpected printer catalogue schema version")
    models = catalog.get("models")
    if not isinstance(models, list) or not models:
        raise RuntimeError("Printer catalogue has no models")
    model_keys = [str(model["key"]) for model in models]
    if len(model_keys) != len(set(model_keys)):
        raise RuntimeError("Printer catalogue contains duplicate model keys")
    paper_keys = set((catalog.get("paper_presets") or {}).keys())
    media_keys = {str(value["key"]) for value in catalog.get("media_presets") or []}
    for model in models:
        geometry = model["geometry"]
        if geometry["printable_width_dots"] > geometry["head_width_dots"]:
            raise RuntimeError(f"Model {model['key']} renders wider than its printhead")
        missing = set(model.get("paper_preset_keys") or []) - paper_keys
        if missing:
            raise RuntimeError(f"Model {model['key']} references missing paper presets {missing}")
        missing_media = set(model.get("media_preset_keys") or []) - media_keys
        if missing_media:
            raise RuntimeError(
                f"Model {model['key']} references missing media presets {missing_media}"
            )


def build_catalog(source_root: Path, *, allow_dirty_source: bool = False) -> JsonObject:
    source_root = source_root.resolve()
    data_root = source_root / "catlabel" / "vendors" / "generic" / "data"
    if not data_root.is_dir():
        raise RuntimeError(f"{source_root} is not a CatLabel checkout")
    if not allow_dirty_source:
        _assert_catalog_sources_clean(source_root)

    source_models = _read_json(data_root / "catalog_models.json")
    source_profiles = _read_json(data_root / "catalog_profiles.json")
    source_paper = _read_json(data_root / "catalog_paper_presets.json")
    unsupported = _read_json(data_root / "catalog_unsupported.json")
    source_metadata = _read_json(data_root / "catalog_source.json")
    runtime = _export_runtime_catalog(source_root)

    profiles = {str(value["profile_key"]): value for value in source_profiles}
    paper_presets = {str(key): value for key, value in source_paper.items()}
    runtime_models = runtime.get("models") or []
    media_presets = [*_media_presets(runtime), *PANDARY_MEDIA_PRESETS]
    for preset in media_presets:
        if str(preset["key"]) not in NIIMBOT_D11_D110_MEDIA_KEYS:
            continue
        physically_verified = preset["key"] == "niimbot_pre_cut_niimbot_40x12mm"
        preset["validation_by_model"] = {
            "niimbot_d110": {
                "status": (
                    "physically_verified"
                    if physically_verified
                    else "manufacturer_listed_calculated"
                ),
                "note": (
                    "Printed successfully on inspected 203 dpi D11 hardware; the QR code "
                    "scanned and the 40x12mm layout stayed inside the label."
                    if physically_verified
                    else "Listed by NIIMBOT for D11/D110 stock. Raster dimensions are "
                    "calculated from the physically verified 203 dpi geometry but this exact "
                    "stock size has not been physically tested by Pandary."
                ),
                "source_url": NIIMBOT_D11_D110_MEDIA_SOURCE_URL,
            }
        }
    generic_models = _generic_models(
        source_models,
        profiles,
        paper_presets,
        runtime_models,
    )
    vendor_models = _vendor_models(runtime, media_presets)
    models = sorted([*generic_models, *vendor_models], key=lambda value: str(value["key"]))
    for model in models:
        model_key = str(model["key"])
        if model_key == "niimbot_d110":
            model["display_name"] = "NIIMBOT D11 / D110 (203 dpi)"
            for rule in model["detection_rules"]:
                rule["display_name"] = model["display_name"]
        if model_key in PANDARY_MODEL_MEDIA_KEYS:
            model["media_preset_keys"] = list(PANDARY_MODEL_MEDIA_KEYS[model_key])
        elif model["protocol"]["family"] == "v5g":
            preset_key = PANDARY_CONTINUOUS_MEDIA_BY_HEAD_WIDTH.get(
                int(model["geometry"]["head_width_dots"])
            )
            if preset_key is not None:
                model["media_preset_keys"] = [preset_key]
        if model_key in PANDARY_VERIFIED_ANDROID_MODELS:
            model["android_support"] = "verified"
        elif model["protocol"]["family"] in PANDARY_ANDROID_DRIVER_FAMILIES:
            model["android_support"] = "experimental"
    catlabel_commit = _git(source_root, "rev-parse", "HEAD").stdout.strip()
    upstream_revision = str(source_metadata["revision"])
    catalog: JsonObject = {
        "schema_version": 1,
        "catalog_revision": (
            f"catlabel-{catlabel_commit[:12]}-timiniprint-"
            f"{upstream_revision.removeprefix('v')}-pandary-{TRANSFORM_REVISION}"
        ),
        "source": {
            "catlabel_repository": "https://github.com/lukaszliniewicz/catlabel",
            "catlabel_commit": catlabel_commit,
            "timiniprint_repository": source_metadata["repository"],
            "timiniprint_revision": upstream_revision,
            "timiniprint_commit": source_metadata["commit"],
            "source_date": "2026-07-14",
            "license": source_metadata["license"],
        },
        "stats": {
            "source_model_count": len(source_models),
            "source_profile_count": len(source_profiles),
            "unsupported_device_count": len(unsupported),
            "generic_executable_model_count": len(generic_models),
            "vendor_model_count": len(vendor_models),
            "model_count": len(models),
            "paper_preset_count": len(paper_presets),
            "media_preset_count": len(media_presets),
        },
        "models": models,
        "paper_presets": _normalize_paper_presets(paper_presets),
        "media_presets": media_presets,
        "transport_policies": _normalize_transport_policies(runtime),
        "unsupported_devices": unsupported,
    }
    _validate(catalog)
    return catalog


def main() -> None:
    repository_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Import CatLabel's pinned printer catalogue")
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            repository_root
            / "packages"
            / "printer-catalog"
            / "src"
            / "pandary_printer_catalog"
            / "data"
            / "catalog-v1.json"
        ),
    )
    parser.add_argument("--allow-dirty-source", action="store_true")
    arguments = parser.parse_args()

    catalog = build_catalog(
        arguments.source_root,
        allow_dirty_source=arguments.allow_dirty_source,
    )
    serialized = json.dumps(catalog, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    output = arguments.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(serialized, encoding="utf-8", newline="\n")
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    output.with_suffix(".sha256").write_text(f"{digest}  {output.name}\n", encoding="ascii")
    print(
        f"Wrote {len(catalog['models'])} models to {output} "
        f"({catalog['catalog_revision']}, sha256={digest})"
    )


if __name__ == "__main__":
    main()
