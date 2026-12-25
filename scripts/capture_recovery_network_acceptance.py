#!/usr/bin/env python3
"""Run a bounded, destructive-on-purpose capture-recovery acceptance flow.

This is an operator-run check for a disposable Pandary installation.  It bootstraps
the installation, creates a source capture, switches into a new target workspace,
recovers the source capture, and then switches back to prove the source material was
not mutated.  The caller must provide the service origin explicitly; there is no
retained or deployed-server default.

The script intentionally uses only the public HTTP contract.  It does not inspect a
database, use local media paths, or replay an application's private outbox.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx


class AcceptanceError(RuntimeError):
    """A deliberately redacted acceptance failure."""


# A deterministic, valid 1x1 RGB JPEG.  Keeping it in the script makes the check
# independent of Pillow and ensures the same manifest is tested on every run.
SYNTHETIC_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////2wBDAf//////////////////////////////////////////////////////////////////////////////////////wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAf/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIQAxAAAAF//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABBQJ//8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAwEBPwF//8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAgEBPwF//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQAGPwJ//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPyF//9k="
)
SYNTHETIC_JPEG_SHA256 = hashlib.sha256(SYNTHETIC_JPEG).hexdigest()


def _uuid() -> str:
    return str(uuid.uuid4())


def _service_origin(value: str) -> str:
    """Validate and normalize an explicit HTTP(S) service origin."""

    candidate = value.strip()
    if not candidate:
        raise ValueError("--base-url must not be empty")
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("--base-url must be an HTTP(S) origin")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("--base-url must not contain credentials, a query, or a fragment")
    if parsed.path not in {"", "/"}:
        raise ValueError("--base-url must be an origin without a path")
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("--base-url has an invalid port") from error
    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = host if port is None else f"{host}:{port}"
    return f"{parsed.scheme}://{netloc}"


def _json_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except (ValueError, json.JSONDecodeError) as error:
        raise AcceptanceError("The service returned a non-JSON response") from error
    if not isinstance(body, dict):
        raise AcceptanceError("The service returned an unexpected JSON shape")
    return body


def _same_origin(left: httpx.URL, right: httpx.URL) -> bool:
    return left.scheme == right.scheme and left.host == right.host and left.port == right.port


class ApiClient:
    """Small HTTP contract client with redirect and credential-safety guards."""

    def __init__(
        self,
        base_url: str,
        *,
        access_token: str | None = None,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.origin = httpx.URL(_service_origin(base_url))
        self.access_token = access_token
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
        )
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        expected: int | tuple[int, ...] = 200,
        json_body: dict[str, Any] | None = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        if not path.startswith("/") or "//" in path:
            raise AcceptanceError("The acceptance flow constructed an invalid API path")
        headers = {"Accept": "application/json"}
        if self.access_token is not None:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        try:
            response = self._client.request(
                method,
                f"{self.origin}{path}",
                headers=headers,
                json=json_body,
                content=content,
            )
        except httpx.HTTPError as error:
            # Do not print the exception: some transports include the request URL.
            raise AcceptanceError("The service request failed before a response arrived") from error
        if not _same_origin(response.url, self.origin):
            raise AcceptanceError("The service returned a response from an unexpected origin")
        if 300 <= response.status_code < 400:
            raise AcceptanceError("The service returned an unexpected redirect")
        allowed = (expected,) if isinstance(expected, int) else expected
        if response.status_code not in allowed:
            raise AcceptanceError(
                f"{method} {path} returned HTTP {response.status_code}; expected {allowed}"
            )
        return response


@dataclass(frozen=True, slots=True)
class AcceptanceSummary:
    source_workspace_id: str
    target_workspace_id: str
    source_capture_id: str
    recovery_receipt_id: str
    recovered_media_id: str

    def as_dict(self) -> dict[str, str]:
        return {
            "source_workspace_id": self.source_workspace_id,
            "target_workspace_id": self.target_workspace_id,
            "source_capture_id": self.source_capture_id,
            "recovery_receipt_id": self.recovery_receipt_id,
            "recovered_media_id": self.recovered_media_id,
            "assertions": "source_unchanged,replay_completed,manifest_conflict_409",
        }


def _require(body: dict[str, Any], key: str) -> Any:
    value = body.get(key)
    if value is None:
        raise AcceptanceError(f"The service response omitted required field {key!r}")
    return value


def _auth_token(body: dict[str, Any]) -> str:
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise AcceptanceError("Mobile authentication did not return an access token")
    return token


def _stable_batch(body: dict[str, Any]) -> dict[str, Any]:
    entries = body.get("entries")
    if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict):
        raise AcceptanceError("The source batch response did not contain one entry")
    entry = entries[0]
    return {
        "id": _require(body, "id"),
        "client_operation_id": _require(body, "client_operation_id"),
        "mode": _require(body, "mode"),
        "destination_node_id": body.get("destination_node_id"),
        "entry": {
            "id": _require(entry, "id"),
            "client_entry_id": _require(entry, "client_entry_id"),
            "node_id": _require(entry, "node_id"),
            "observation_id": _require(entry, "observation_id"),
            "status": _require(entry, "status"),
        },
    }


def _stable_upload(body: dict[str, Any]) -> dict[str, Any]:
    media = body.get("media")
    if not isinstance(media, dict):
        raise AcceptanceError("The source upload response omitted its committed media")
    return {
        "id": _require(body, "id"),
        "client_upload_id": _require(body, "client_upload_id"),
        "ingestion_entry_id": _require(body, "ingestion_entry_id"),
        "expected_sha256": _require(body, "expected_sha256"),
        "expected_size": _require(body, "expected_size"),
        "mime_type": _require(body, "mime_type"),
        "status": _require(body, "status"),
        "media": {
            "id": _require(media, "id"),
            "sha256": _require(media, "sha256"),
            "mime_type": _require(media, "mime_type"),
            "byte_size": _require(media, "byte_size"),
            "status": _require(media, "status"),
        },
    }


def run_acceptance(
    base_url: str,
    *,
    bootstrap_token: str | None = None,
    timeout: float = 15.0,
    client: httpx.Client | None = None,
) -> AcceptanceSummary:
    """Execute the complete flow against an explicitly supplied service origin."""

    email = f"capture-recovery-{_uuid()}@example.test"
    password = secrets.token_urlsafe(24)
    source_device_id = _uuid()
    source_workspace_id: str
    target_workspace_id: str

    api = ApiClient(base_url, timeout=timeout, client=client)
    try:
        # The bootstrap request is intentionally mobile-only so the rest of this
        # flow tests bearer auth, device identity, and workspace token rotation.
        bootstrap_response = _bootstrap_request(
            api,
            bootstrap_token=bootstrap_token,
            json_body={
                "email": email,
                "password": password,
                "display_name": "Capture recovery acceptance",
                "workspace_name": f"Recovery source {_uuid()[:8]}",
                "client_kind": "mobile",
                "device": {
                    "id": source_device_id,
                    "display_name": "Capture recovery acceptance device",
                    "platform": "android",
                    "app_version": "network-acceptance",
                    "api_version": "v1",
                },
            },
        )
        bootstrap = _json_body(bootstrap_response)
        api.access_token = _auth_token(bootstrap)
        source_workspace = _require(bootstrap, "workspace")
        source_workspace_id = _require(source_workspace, "id")
        source_slug = _require(source_workspace, "slug")

        source_batch_id = _uuid()
        source_operation_id = _uuid()
        source_entry_id = _uuid()
        source_client_entry_id = _uuid()
        source_node_id = _uuid()
        source_observation_id = _uuid()
        source_batch_payload = {
            "id": source_batch_id,
            "client_operation_id": source_operation_id,
            "mode": "single",
            "processing_intent": "none",
            "entries": [
                {
                    "id": source_entry_id,
                    "client_entry_id": source_client_entry_id,
                    "node_id": source_node_id,
                    "observation_id": source_observation_id,
                    "kind": "photo",
                    "node_kind_key": "item",
                    "provisional_name": "Network recovery acceptance source",
                    "expected_upload_count": 1,
                }
            ],
        }
        source_batch = _json_body(
            api.request(
                "POST",
                "/api/v1/ingestion-batches",
                expected=201,
                json_body=source_batch_payload,
            )
        )
        source_batch_snapshot = _stable_batch(source_batch)
        source_entry_id = str(source_batch_snapshot["entry"]["id"])

        source_upload_id = _uuid()
        source_manifest = {
            "client_upload_id": source_upload_id,
            "expected_sha256": SYNTHETIC_JPEG_SHA256,
            "expected_size": len(SYNTHETIC_JPEG),
            "mime_type": "image/jpeg",
        }
        source_upload_created = _json_body(
            api.request(
                "POST",
                "/api/v1/media/uploads",
                expected=201,
                json_body={**source_manifest, "ingestion_entry_id": source_entry_id},
            )
        )
        source_upload_session_id = _require(source_upload_created, "id")
        source_upload = _json_body(
            api.request(
                "PUT",
                f"/api/v1/media/uploads/{source_upload_session_id}",
                expected=200,
                content=SYNTHETIC_JPEG,
            )
        )
        source_upload_snapshot = _stable_upload(source_upload)

        target_workspace = _json_body(
            api.request(
                "POST",
                "/api/v1/identity/workspaces",
                expected=201,
                json_body={
                    "name": f"Recovery target {_uuid()[:8]}",
                    "slug": f"recovery-target-{_uuid()[:8]}",
                },
            )
        )
        target_workspace_id = str(_require(target_workspace, "id"))
        switched_target = _json_body(
            api.request(
                "POST",
                "/api/v1/auth/switch-workspace",
                expected=200,
                json_body={"workspace_id": target_workspace_id},
            )
        )
        api.access_token = _auth_token(switched_target)

        destination = _json_body(
            api.request(
                "POST",
                "/api/v1/nodes",
                expected=201,
                json_body={
                    "id": _uuid(),
                    "operation_id": _uuid(),
                    "kind_key": "place",
                    "provisional_name": "Network recovery acceptance destination",
                },
            )
        )
        destination_node_id = str(_require(destination, "id"))

        target_batch_id = _uuid()
        target_entry_id = _uuid()
        recovery_media = {**source_manifest, "client_upload_id": _uuid()}
        recovery_payload = {
            "source_workspace_id": source_workspace_id,
            "source_capture_id": source_batch_id,
            "manifest_digest": hashlib.sha256(
                json.dumps(
                    {"batch": source_batch_snapshot, "media": source_upload_snapshot},
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest(),
            "target_batch_id": target_batch_id,
            "target_client_operation_id": _uuid(),
            "target_entry_id": target_entry_id,
            "target_client_entry_id": _uuid(),
            "target_node_id": _uuid(),
            "target_observation_id": _uuid(),
            "destination_node_id": destination_node_id,
            "kind": "photo",
            "node_kind_key": "item",
            "provisional_name": "Network recovery acceptance recovered capture",
            "media": [recovery_media],
        }
        accepted = _json_body(
            api.request(
                "POST",
                "/api/v1/capture-recoveries",
                expected=201,
                json_body=recovery_payload,
            )
        )
        receipt_id = str(_require(accepted, "id"))
        if _require(accepted, "state") != "accepted":
            raise AcceptanceError("Recovery was not accepted before its media upload")

        target_upload = _json_body(
            api.request(
                "POST",
                "/api/v1/media/uploads",
                expected=201,
                json_body={**recovery_media, "ingestion_entry_id": target_entry_id},
            )
        )
        target_upload_id = _require(target_upload, "id")
        committed = _json_body(
            api.request(
                "PUT",
                f"/api/v1/media/uploads/{target_upload_id}",
                expected=200,
                content=SYNTHETIC_JPEG,
            )
        )
        recovered_media = _stable_upload(committed)["media"]
        recovered_media_id = str(_require(recovered_media, "id"))
        completed = _json_body(
            api.request(
                "POST",
                f"/api/v1/capture-recoveries/{receipt_id}/complete",
                expected=200,
            )
        )
        if _require(completed, "state") != "completed":
            raise AcceptanceError("Recovery completion did not reach completed state")

        replay = _json_body(
            api.request(
                "POST",
                "/api/v1/capture-recoveries",
                expected=200,
                json_body=recovery_payload,
            )
        )
        if _require(replay, "id") != receipt_id or _require(replay, "state") != "completed":
            raise AcceptanceError("Identical recovery replay did not return the completed receipt")

        changed_manifest = {
            **recovery_payload,
            "media": [{**recovery_media, "expected_size": len(SYNTHETIC_JPEG) + 1}],
        }
        api.request(
            "POST",
            "/api/v1/capture-recoveries",
            expected=409,
            json_body=changed_manifest,
        )

        switched_source = _json_body(
            api.request(
                "POST",
                "/api/v1/auth/switch-workspace",
                expected=200,
                json_body={"workspace_id": source_workspace_id},
            )
        )
        api.access_token = _auth_token(switched_source)
        source_me = _json_body(api.request("GET", "/api/v1/auth/me", expected=200))
        source_me_workspace = _require(source_me, "workspace")
        if (
            _require(source_me_workspace, "id") != source_workspace_id
            or _require(source_me_workspace, "slug") != source_slug
        ):
            raise AcceptanceError("Switching back did not restore the source workspace")
        source_batch_after = _json_body(
            api.request("GET", f"/api/v1/ingestion-batches/{source_batch_id}", expected=200)
        )
        source_upload_after = _json_body(
            api.request(
                "GET",
                f"/api/v1/media/uploads/{source_upload_session_id}",
                expected=200,
            )
        )
        if _stable_batch(source_batch_after) != source_batch_snapshot:
            raise AcceptanceError("Source batch identity changed during recovery")
        if _stable_upload(source_upload_after) != source_upload_snapshot:
            raise AcceptanceError("Source media identity changed during recovery")

        return AcceptanceSummary(
            source_workspace_id=source_workspace_id,
            target_workspace_id=target_workspace_id,
            source_capture_id=source_batch_id,
            recovery_receipt_id=receipt_id,
            recovered_media_id=recovered_media_id,
        )
    finally:
        api.close()


def _bootstrap_request(
    api: ApiClient,
    *,
    bootstrap_token: str | None,
    json_body: dict[str, Any],
) -> httpx.Response:
    """Send bootstrap with its one permitted non-bearer credential header."""

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if bootstrap_token is not None:
        headers["X-Pandary-Bootstrap-Token"] = bootstrap_token
    try:
        response = api._client.request(
            "POST",
            f"{api.origin}/api/v1/auth/bootstrap",
            headers=headers,
            json=json_body,
        )
    except httpx.HTTPError as error:
        raise AcceptanceError("The service request failed before a response arrived") from error
    if not _same_origin(response.url, api.origin):
        raise AcceptanceError("The service returned a response from an unexpected origin")
    if 300 <= response.status_code < 400:
        raise AcceptanceError("The service returned an unexpected redirect")
    if response.status_code != 201:
        raise AcceptanceError(f"POST /api/v1/auth/bootstrap returned HTTP {response.status_code}")
    return response


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        required=True,
        help="Explicit disposable Pandary service origin, for example http://127.0.0.1:8000",
    )
    parser.add_argument(
        "--bootstrap-token",
        default=os.environ.get("PANDARY_BOOTSTRAP_TOKEN"),
        help="Optional bootstrap capability (or PANDARY_BOOTSTRAP_TOKEN); never printed",
    )
    parser.add_argument("--timeout", type=float, default=15.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        summary = run_acceptance(
            args.base_url,
            bootstrap_token=args.bootstrap_token,
            timeout=args.timeout,
        )
    except (AcceptanceError, OSError, ValueError) as error:
        # AcceptanceError messages are constructed above without response bodies,
        # URLs containing credentials, bearer tokens, or bootstrap passwords.
        print(f"capture-recovery acceptance failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary.as_dict(), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
