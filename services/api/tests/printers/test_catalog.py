from pandary.api.printers import PrinterCatalogueView
from pandary_printer_catalog import load_catalog


def test_pinned_catlabel_catalogue_is_structurally_valid() -> None:
    catalogue = PrinterCatalogueView.model_validate(load_catalog())

    assert catalogue.schema_version == 1
    assert catalogue.catalog_revision == "catlabel-c193e93d82b1-timiniprint-0.7.3-pandary-5"
    assert catalogue.stats == {
        "generic_executable_model_count": 132,
        "media_preset_count": 29,
        "model_count": 150,
        "paper_preset_count": 38,
        "source_model_count": 143,
        "source_profile_count": 128,
        "unsupported_device_count": 165,
        "vendor_model_count": 18,
    }
    assert len({model.key for model in catalogue.models}) == len(catalogue.models)


def test_catalogue_contains_narrow_and_square_niimbot_targets() -> None:
    catalogue = PrinterCatalogueView.model_validate(load_catalog())
    models = {model.key: model for model in catalogue.models}

    d110 = models["niimbot_d110"]
    assert d110.geometry.head_width_dots == 120
    assert d110.geometry.dpi == 203
    assert d110.protocol.family == "niimbot"
    assert d110.android_support == "verified"
    assert d110.capabilities["density"] == {
        "available": True,
        "default": 3,
        "max": 5,
        "min": 1,
    }

    b1 = models["niimbot_b1"]
    assert b1.geometry.head_width_dots == 384
    assert any(
        preset["width_mm"] == 50.0 and preset["height_mm"] == 50.0
        for preset in catalogue.media_presets
        if preset["key"] in b1.media_preset_keys
    )


def test_d11_has_official_stock_sizes_with_explicit_validation_evidence() -> None:
    catalogue = PrinterCatalogueView.model_validate(load_catalog())
    models = {model.key: model for model in catalogue.models}
    media = {str(value["key"]): value for value in catalogue.media_presets}
    d110 = models["niimbot_d110"]

    assert {
        (media[key]["width_mm"], media[key]["height_mm"]) for key in d110.media_preset_keys
    } == {
        (22.0, 12.0),
        (30.0, 12.0),
        (40.0, 12.0),
        (75.0, 12.0),
        (109.0, 12.5),
        (25.0, 14.0),
        (28.0, 14.0),
        (30.0, 14.0),
        (40.0, 14.0),
        (50.0, 14.0),
        (60.0, 14.0),
        (30.0, 15.0),
        (50.0, 15.0),
    }
    validation = media["niimbot_pre_cut_niimbot_40x12mm"]["validation_by_model"]
    assert validation["niimbot_d110"]["status"] == "physically_verified"
    assert all(
        "niimbot_d110" in media[key]["validation_by_model"] for key in d110.media_preset_keys
    )


def test_pd01_has_a_bounded_pandary_continuous_test_segment() -> None:
    catalogue = PrinterCatalogueView.model_validate(load_catalog())
    models = {model.key: model for model in catalogue.models}
    media = {str(value["key"]): value for value in catalogue.media_presets}

    pd01 = models["pd01_v5g"]
    assert pd01.android_support == "verified"
    assert pd01.media_preset_keys == ["pandary_continuous_48x30mm"]
    assert media[pd01.media_preset_keys[0]]["width_mm"] == 48.0
    assert media[pd01.media_preset_keys[0]]["height_mm"] == 30.0


def test_every_model_has_safe_geometry_and_resolved_presets() -> None:
    catalogue = PrinterCatalogueView.model_validate(load_catalog())
    paper_keys = set(catalogue.paper_presets)
    media_keys = {str(value["key"]) for value in catalogue.media_presets}

    for model in catalogue.models:
        assert model.geometry.printable_width_dots <= model.geometry.head_width_dots
        assert model.geometry.left_offset_dots >= 0
        assert set(model.paper_preset_keys) <= paper_keys
        assert set(model.media_preset_keys) <= media_keys
        assert model.android_support in {"catalogued", "experimental", "verified"}

    assert {model.key for model in catalogue.models if model.android_support == "verified"} == {
        "pd01_v5g",
        "niimbot_d110",
    }
    assert {
        model.protocol.family
        for model in catalogue.models
        if model.android_support == "experimental"
    } == {"niimbot", "v5g"}
    assert sum(model.android_support == "experimental" for model in catalogue.models) == 17
