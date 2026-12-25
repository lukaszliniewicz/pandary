from __future__ import annotations

import uuid

DEFAULT_TEMPLATE_KEY = "standard"
DEFAULT_TEMPLATE_REVISION = 1
DEFAULT_TEMPLATE_SPECIFICATION: dict[str, object] = {
    "schema_version": 1,
    "layout": "adaptive",
    "code": {
        "format": "qr",
        "payload": "label_token",
        "error_correction": "Q",
        "quiet_zone_modules": 4,
        "minimum_module_dots": 2,
        "preferred_module_dots": 3,
    },
    "fields": {
        "human_code": True,
        "code": True,
        "name": True,
        "kind": True,
        "breadcrumb": False,
    },
    "margins_mm": 1.0,
    "orientation": "auto",
}


def default_template_id(workspace_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(workspace_id, "pandary:label-template:standard:v1")


def default_printing_policy_id(workspace_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(workspace_id, "pandary:printing-policy:v1")
